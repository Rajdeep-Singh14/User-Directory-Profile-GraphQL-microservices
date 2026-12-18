"""GraphQL Query and Mutation resolvers."""

from typing import Optional

import strawberry
from graphql import GraphQLError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from strawberry.types import Info

from app.config import get_settings
from app.context import GraphQLContext
from app.models import Role, User as UserModel
from app.schemas import CreateUserInput, UserFilterInput, UserType

MAX_FULL_NAME_LEN = 100
MAX_EMAIL_LEN = 150
MAX_DEPARTMENT_LEN = 50
MAX_AVATAR_URL_LEN = 255


def _error(message: str, code: str, field: Optional[str] = None) -> GraphQLError:
    """Create a structured GraphQLError without exposing database internals."""
    extensions: dict[str, str] = {"code": code}
    if field is not None:
        extensions["field"] = field
    return GraphQLError(message, extensions=extensions)


def _require_non_empty(value: str, field_name: str, max_length: int) -> str:
    """Validate and trim a required string field."""
    cleaned = value.strip()
    if not cleaned:
        raise _error(f"{field_name} cannot be empty.", "VALIDATION_ERROR", field_name)
    if len(cleaned) > max_length:
        raise _error(
            f"{field_name} must be at most {max_length} characters.",
            "VALIDATION_ERROR",
            field_name,
        )
    return cleaned


def _validate_email(raw_email: str) -> str:
    """Normalize and validate an email address."""
    cleaned = _require_non_empty(raw_email, "email", MAX_EMAIL_LEN).lower()
    local, sep, domain = cleaned.partition("@")
    if not sep or not local or not domain or "@" in domain or "." not in domain:
        raise _error("Invalid email format.", "VALIDATION_ERROR", "email")
    return cleaned


def _validate_avatar_url(raw_url: Optional[str]) -> Optional[str]:
    """Validate optional avatar URL length and trim whitespace."""
    if raw_url is None:
        return None
    cleaned = raw_url.strip()
    if len(cleaned) > MAX_AVATAR_URL_LEN:
        raise _error(
            f"avatarUrl must be at most {MAX_AVATAR_URL_LEN} characters.",
            "VALIDATION_ERROR",
            "avatarUrl",
        )
    return cleaned or None


def _escape_like(value: str) -> str:
    """Escape SQL LIKE wildcard characters in user-supplied search strings."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def _get_user_by_id(session: AsyncSession, user_id: int) -> Optional[UserModel]:
    """Fetch a single user row by primary key."""
    stmt = select(UserModel).where(UserModel.id == user_id)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


@strawberry.type
class Query:
    """Root GraphQL query type."""

    @strawberry.field
    async def user(
        self,
        info: Info[GraphQLContext, None],
        id: int,
    ) -> Optional[UserType]:
        """Return a single user by ID, or null if not found."""
        record = await _get_user_by_id(info.context.session, id)
        return UserType.from_model(record) if record is not None else None

    @strawberry.field
    async def users(
        self,
        info: Info[GraphQLContext, None],
        filter: Optional[UserFilterInput] = None,
        limit: int = 10,
        offset: int = 0,
    ) -> list[UserType]:
        """Search, filter, and paginate users with stable ID ordering."""
        if offset < 0:
            raise _error("offset must be 0 or more.", "VALIDATION_ERROR", "offset")
        if limit <= 0:
            raise _error("limit must be greater than 0.", "VALIDATION_ERROR", "limit")

        max_limit = get_settings().max_page_limit
        effective_limit = min(limit, max_limit)

        stmt = select(UserModel)

        if filter is not None:
            if filter.department is not None:
                stmt = stmt.where(UserModel.department == filter.department.strip())
            if filter.role is not None:
                stmt = stmt.where(UserModel.role == filter.role)
            if filter.is_active is not None:
                stmt = stmt.where(UserModel.is_active == filter.is_active)
            if filter.full_name is not None:
                escaped = _escape_like(filter.full_name.strip())
                stmt = stmt.where(UserModel.full_name.ilike(f"%{escaped}%", escape="\\"))

        stmt = stmt.order_by(UserModel.id.asc()).limit(effective_limit).offset(offset)
        result = await info.context.session.execute(stmt)
        return [UserType.from_model(record) for record in result.scalars().all()]


@strawberry.type
class Mutation:
    """Root GraphQL mutation type."""

    @strawberry.mutation
    async def create_user(
        self,
        info: Info[GraphQLContext, None],
        input: CreateUserInput,
    ) -> UserType:
        """Create a new user record.

        Enforces unique email and verifies managerId exists when provided.
        """
        session = info.context.session

        full_name = _require_non_empty(input.full_name, "fullName", MAX_FULL_NAME_LEN)
        email = _validate_email(input.email)
        department = _require_non_empty(
            input.department, "department", MAX_DEPARTMENT_LEN
        )
        avatar_url = _validate_avatar_url(input.avatar_url)

        existing = await session.execute(
            select(UserModel.id).where(UserModel.email == email)
        )
        if existing.scalar_one_or_none() is not None:
            raise _error(
                f"A user with email '{email}' already exists.",
                "VALIDATION_ERROR",
                "email",
            )

        if input.manager_id is not None:
            manager = await _get_user_by_id(session, input.manager_id)
            if manager is None:
                raise _error(
                    f"Manager with id {input.manager_id} not found.",
                    "NOT_FOUND",
                    "managerId",
                )

        new_user = UserModel(
            full_name=full_name,
            email=email,
            role=input.role,
            department=department,
            bio=input.bio,
            avatar_url=avatar_url,
            manager_id=input.manager_id,
        )
        session.add(new_user)

        try:
            await session.commit()
            await session.refresh(new_user)
        except IntegrityError as exc:
            await session.rollback()
            detail = str(exc.orig).lower() if exc.orig else ""
            if "email" in detail or "unique" in detail:
                raise _error(
                    f"A user with email '{email}' already exists.",
                    "VALIDATION_ERROR",
                    "email",
                ) from None
            if "manager_id" in detail or "foreign key" in detail:
                raise _error(
                    f"Manager with id {input.manager_id} not found.",
                    "NOT_FOUND",
                    "managerId",
                ) from None
            raise _error(
                "Unable to create user due to a data integrity error.",
                "INTEGRITY_ERROR",
            ) from None

        return UserType.from_model(new_user)

    @strawberry.mutation
    async def update_my_profile(
        self,
        info: Info[GraphQLContext, None],
        bio: Optional[str] = strawberry.UNSET,
        avatar_url: Optional[str] = strawberry.UNSET,
    ) -> UserType:
        """Update bio and/or avatarUrl on the caller's own profile (X-User-Id)."""
        caller_id = info.context.user_id
        if caller_id is None:
            raise _error("Authentication required", "UNAUTHORIZED")

        session = info.context.session
        record = await _get_user_by_id(session, caller_id)
        if record is None:
            raise _error(f"User with id {caller_id} not found.", "NOT_FOUND")

        changed = False
        if bio is not strawberry.UNSET:
            record.bio = bio
            changed = True
        if avatar_url is not strawberry.UNSET:
            record.avatar_url = _validate_avatar_url(avatar_url)
            changed = True

        if changed:
            await session.commit()
            await session.refresh(record)

        return UserType.from_model(record)

    @strawberry.mutation
    async def deactivate_user(
        self,
        info: Info[GraphQLContext, None],
        user_id: int,
    ) -> UserType:
        """Soft-delete a user by setting is_active = False (ADMIN only)."""
        if info.context.user_role != Role.ADMIN:
            raise _error("Admin role required", "FORBIDDEN")

        session = info.context.session
        record = await _get_user_by_id(session, user_id)
        if record is None:
            raise _error(f"User with id {user_id} not found.", "NOT_FOUND", "userId")

        if record.is_active:
            record.is_active = False
            await session.commit()
            await session.refresh(record)

        return UserType.from_model(record)

"""Strawberry GraphQL enums, input types, and object types."""

from datetime import datetime
from typing import Optional

import strawberry
from strawberry.types import Info

from app.context import GraphQLContext
from app.models import Role, User as UserModel

MASKED_EMAIL = "***@hidden"

# Register the domain Role enum with Strawberry so DB and GraphQL stay in sync.
strawberry.enum(Role, name="Role")


def mask_email(
    raw_email: str,
    target_user_id: int,
    caller_user_id: Optional[int],
    caller_role: Optional[Role],
) -> str:
    """Return the real email only for ADMIN callers or the record owner."""
    if caller_role == Role.ADMIN:
        return raw_email
    if caller_user_id is not None and caller_user_id == target_user_id:
        return raw_email
    return MASKED_EMAIL


@strawberry.input
class UserFilterInput:
    """Optional filter criteria combined with logical AND."""

    department: Optional[str] = None
    role: Optional[Role] = None
    is_active: Optional[bool] = None
    full_name: Optional[str] = None


@strawberry.input
class CreateUserInput:
    """Input payload for creating a new user record."""

    full_name: str
    email: str
    role: Role
    department: str
    bio: Optional[str] = None
    avatar_url: Optional[str] = None
    manager_id: Optional[int] = None


@strawberry.type(name="User")
class UserType:
    """GraphQL representation of a user profile and org-chart node."""

    id: int
    full_name: str
    _email: strawberry.Private[str]
    role: Role
    department: str
    bio: Optional[str]
    avatar_url: Optional[str]
    is_active: bool
    manager_id: Optional[int]
    created_at: datetime
    updated_at: datetime

    @strawberry.field
    def email(self, info: Info[GraphQLContext, None]) -> str:
        """Mask email unless the caller is ADMIN or owns the record."""
        return mask_email(
            raw_email=self._email,
            target_user_id=self.id,
            caller_user_id=info.context.user_id,
            caller_role=info.context.user_role,
        )

    @strawberry.field
    async def manager(
        self, info: Info[GraphQLContext, None]
    ) -> Optional["UserType"]:
        """Resolve reporting manager via the per-request DataLoader."""
        if self.manager_id is None:
            return None
        record = await info.context.loaders.manager_loader.load(self.manager_id)
        return UserType.from_model(record) if record is not None else None

    @strawberry.field
    async def direct_reports(
        self, info: Info[GraphQLContext, None]
    ) -> list["UserType"]:
        """Resolve direct reports via the per-request DataLoader."""
        records = await info.context.loaders.direct_reports_loader.load(self.id)
        return [UserType.from_model(record) for record in records]

    @classmethod
    def from_model(cls, model: UserModel) -> "UserType":
        """Convert a SQLAlchemy User ORM instance to a GraphQL UserType."""
        return cls(
            id=model.id,
            full_name=model.full_name,
            _email=model.email,
            role=model.role,
            department=model.department,
            bio=model.bio,
            avatar_url=model.avatar_url,
            is_active=model.is_active,
            manager_id=model.manager_id,
            created_at=model.created_at,
            updated_at=model.updated_at,
        )

"""GraphQL request context and API Gateway header parsing."""

from collections.abc import AsyncGenerator
from typing import Optional

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession
from strawberry.fastapi import BaseContext

from app.database import async_session_factory
from app.dataloaders import UserLoaders, create_user_loaders
from app.models import Role


def parse_user_id(raw_value: Optional[str]) -> Optional[int]:
    """Parse X-User-Id header as a positive integer.

    Missing, blank, non-numeric, or non-positive values are treated as missing (None).
    """
    if raw_value is None:
        return None
    cleaned = raw_value.strip()
    if not cleaned:
        return None
    try:
        user_id = int(cleaned)
    except ValueError:
        return None
    return user_id if user_id > 0 else None


def parse_user_role(raw_value: Optional[str]) -> Optional[Role]:
    """Parse X-User-Role header into a Role enum value (case-insensitive)."""
    if raw_value is None:
        return None
    cleaned = raw_value.strip().upper()
    if not cleaned:
        return None
    try:
        return Role(cleaned)
    except ValueError:
        return None


class GraphQLContext(BaseContext):
    """Per-request GraphQL context holding DB session, gateway identity, and loaders."""

    def __init__(
        self,
        session: AsyncSession,
        user_id: Optional[int],
        user_role: Optional[Role],
        loaders: UserLoaders,
    ) -> None:
        super().__init__()
        self.session = session
        self.user_id = user_id
        self.user_role = user_role
        self.loaders = loaders


async def get_context(request: Request) -> AsyncGenerator[GraphQLContext, None]:
    """FastAPI dependency / Strawberry context_getter creating request-scoped resources."""
    user_id = parse_user_id(request.headers.get("x-user-id"))
    user_role = parse_user_role(request.headers.get("x-user-role"))

    async with async_session_factory() as session:
        loaders = create_user_loaders(session)
        try:
            yield GraphQLContext(
                session=session,
                user_id=user_id,
                user_role=user_role,
                loaders=loaders,
            )
        except Exception:
            await session.rollback()
            raise

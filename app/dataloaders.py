"""Per-request Strawberry DataLoaders to eliminate N+1 org-hierarchy queries."""

from collections import defaultdict
from dataclasses import dataclass
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from strawberry.dataloader import DataLoader

from app.models import User


@dataclass(slots=True)
class UserLoaders:
    """Container for request-scoped DataLoaders."""

    manager_loader: DataLoader[int, Optional[User]]
    direct_reports_loader: DataLoader[int, list[User]]


def create_user_loaders(session: AsyncSession) -> UserLoaders:
    """Create fresh DataLoaders bound to a single request's AsyncSession.

    Creating loaders per request prevents stale data and cross-user cache leaks.
    """

    async def load_managers(keys: list[int]) -> list[Optional[User]]:
        """Batch load managers by user ID using a single WHERE id IN (...) query."""
        if not keys:
            return []

        unique_ids = list(dict.fromkeys(keys))
        stmt = select(User).where(User.id.in_(unique_ids))
        result = await session.execute(stmt)
        users_by_id = {user.id: user for user in result.scalars().all()}
        return [users_by_id.get(key) for key in keys]

    async def load_direct_reports(keys: list[int]) -> list[list[User]]:
        """Batch load direct reports using a single WHERE manager_id IN (...) query."""
        if not keys:
            return []

        unique_manager_ids = list(dict.fromkeys(keys))
        stmt = (
            select(User)
            .where(User.manager_id.in_(unique_manager_ids))
            .order_by(User.id.asc())
        )
        result = await session.execute(stmt)

        reports_by_manager: dict[int, list[User]] = defaultdict(list)
        for user in result.scalars().all():
            if user.manager_id is not None:
                reports_by_manager[user.manager_id].append(user)

        return [reports_by_manager.get(key, []) for key in keys]

    return UserLoaders(
        manager_loader=DataLoader(load_fn=load_managers),
        direct_reports_loader=DataLoader(load_fn=load_direct_reports),
    )

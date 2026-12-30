from collections.abc import Callable

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.security import (
    create_access_token,
    create_refresh_token,
    hash_password,
    verify_password,
)
from app.db.models import User
from app.repositories.users import UserRepository


class AuthService:
    def __init__(self, session: AsyncSession) -> None:
        self.users = UserRepository(session)

    async def authenticate(self, username: str, password: str) -> User | None:
        user = await self.users.get_by_username(username)
        if user is None or not user.is_active:
            return None
        if not verify_password(password, user.password_hash):
            return None
        return user

    async def get_user(self, username: str) -> User | None:
        return await self.users.get_by_username(username)

    @staticmethod
    def issue_token(user: User, settings: Settings) -> str:
        return create_access_token(user.username, settings)

    @staticmethod
    def issue_refresh_token(user: User, settings: Settings) -> str:
        return create_refresh_token(user.username, settings)


async def bootstrap_users(
    session_factory: Callable[..., AsyncSession],
    settings: Settings,
) -> None:
    async with session_factory() as session:
        repo = UserRepository(session)
        existing = await repo.get_by_username(settings.admin_username)
        if existing is None:
            await repo.create(
                settings.admin_username,
                hash_password(settings.admin_password),
                role="admin",
            )
        existing_superadmin = await repo.get_by_username(settings.superadmin_username)
        if existing_superadmin is None:
            await repo.create(
                settings.superadmin_username,
                hash_password(settings.superadmin_password),
                role="superadmin",
            )
        elif existing_superadmin.role != "superadmin":
            existing_superadmin.role = "superadmin"
            await session.commit()

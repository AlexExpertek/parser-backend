from typing import Any

from app.core.config import get_settings
from app.db.session import get_session_factory
from app.services.mailing_service import MailingService


async def run_mailing_job(ctx: dict[str, Any], mailing_id: int) -> None:
    settings = get_settings()
    async with get_session_factory()() as session:
        service = MailingService(session, settings)
        await service.deliver(mailing_id)

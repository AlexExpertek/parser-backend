from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Contact
from app.parser.filter.industries import IndustryClassifier, IndustryRule
from app.repositories.contacts import ContactRepository
from app.repositories.industries import IndustryRepository


async def load_industry_classifier(session: AsyncSession) -> IndustryClassifier:
    industries = await IndustryRepository(session).list_all()
    rules = [
        IndustryRule(
            id=row.id,
            parent_id=row.parent_id,
            name=row.name,
            keywords=tuple(row.keywords or []),
        )
        for row in industries
    ]
    return IndustryClassifier(rules)


async def classify_contacts(session: AsyncSession, contacts: list[Contact]) -> None:
    if not contacts:
        return
    classifier = await load_industry_classifier(session)
    mapping = {
        int(contact.id): classifier.match(contact.context_name, contact.company_name)
        for contact in contacts
        if contact.id is not None
    }
    if mapping:
        await ContactRepository(session).sync_auto_links(mapping)

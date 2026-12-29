from typing import Any

from sqlalchemy import delete, false, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import Company, Contact, ContactIndustry, Industry
from app.repositories.industries import IndustryRepository

CONTACT_SOURCE_TYPES = ("product", "company_site", "checko", "catalog")


def _contact_key(
    run_id: int | None,
    company_id: int | None,
    source_type: str,
    source_url: str | None,
    email: str | None,
    phone: str | None,
    context_name: str | None,
) -> tuple[Any, ...]:
    return (
        run_id,
        company_id,
        source_type,
        source_url or "",
        email or "",
        phone or "",
        context_name or "",
    )


class ContactRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _conditions(
        self,
        *,
        run_id: int | None = None,
        company_id: int | None = None,
        q: str | None = None,
        source_type: str | None = None,
        email_only: bool = False,
        industry_id: int | None = None,
    ) -> list[Any]:
        conditions: list[Any] = []
        if run_id is not None:
            conditions.append(Contact.run_id == run_id)
        if company_id is not None:
            conditions.append(Contact.company_id == company_id)
        if source_type:
            conditions.append(Contact.source_type == source_type)
        if email_only:
            conditions.append(Contact.email.is_not(None))
        if q and q.strip():
            pattern = f"%{q.strip()}%"
            conditions.append(
                or_(
                    Contact.email.ilike(pattern),
                    Contact.phone.ilike(pattern),
                    Contact.context_name.ilike(pattern),
                    Contact.source_url.ilike(pattern),
                    Contact.company.has(Company.name.ilike(pattern)),
                )
            )
        if industry_id is not None:
            subtree_ids = await IndustryRepository(self.session).subtree_ids(industry_id)
            if subtree_ids:
                conditions.append(Contact.industries.any(Industry.id.in_(subtree_ids)))
            else:
                conditions.append(false())
        return conditions

    async def list_contacts(
        self,
        *,
        run_id: int | None = None,
        company_id: int | None = None,
        q: str | None = None,
        source_type: str | None = None,
        email_only: bool = False,
        industry_id: int | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Contact], int]:
        conditions = await self._conditions(
            run_id=run_id,
            company_id=company_id,
            q=q,
            source_type=source_type,
            email_only=email_only,
            industry_id=industry_id,
        )
        count_stmt = select(func.count()).select_from(Contact).where(*conditions)
        total = int((await self.session.execute(count_stmt)).scalar_one())
        stmt = (
            select(Contact)
            .where(*conditions)
            .options(
                selectinload(Contact.company),
                selectinload(Contact.industries),
            )
            .order_by(Contact.id.desc())
            .offset(offset)
            .limit(limit)
        )
        contacts = list((await self.session.scalars(stmt)).all())
        return contacts, total

    async def get_by_ids(self, contact_ids: list[int]) -> list[Contact]:
        if not contact_ids:
            return []
        stmt = (
            select(Contact)
            .where(Contact.id.in_(contact_ids))
            .options(
                selectinload(Contact.company),
                selectinload(Contact.industries),
            )
        )
        return list((await self.session.scalars(stmt)).all())

    async def export_contacts(
        self,
        *,
        run_id: int | None = None,
        company_id: int | None = None,
        q: str | None = None,
        source_type: str | None = None,
        email_only: bool = False,
        industry_id: int | None = None,
    ) -> list[Contact]:
        conditions = await self._conditions(
            run_id=run_id,
            company_id=company_id,
            q=q,
            source_type=source_type,
            email_only=email_only,
            industry_id=industry_id,
        )
        stmt = (
            select(Contact)
            .where(*conditions)
            .options(
                selectinload(Contact.company),
                selectinload(Contact.industries),
            )
            .order_by(Contact.id)
        )
        return list((await self.session.scalars(stmt)).all())

    async def add_unique(self, contacts: list[Contact]) -> list[Contact]:
        unique: dict[tuple[Any, ...], Contact] = {}
        for contact in contacts:
            if not contact.email and not contact.phone:
                continue
            key = _contact_key(
                contact.run_id,
                contact.company_id,
                contact.source_type,
                contact.source_url,
                contact.email,
                contact.phone,
                contact.context_name,
            )
            unique.setdefault(key, contact)
        if not unique:
            return []

        run_ids = {item.run_id for item in unique.values() if item.run_id is not None}
        company_ids = {
            item.company_id for item in unique.values() if item.company_id is not None
        }
        scope_conditions: list[Any] = []
        if run_ids:
            scope_conditions.append(Contact.run_id.in_(run_ids))
        if company_ids:
            scope_conditions.append(Contact.company_id.in_(company_ids))
        existing_keys: set[tuple[Any, ...]] = set()
        if scope_conditions:
            stmt = select(
                Contact.run_id,
                Contact.company_id,
                Contact.source_type,
                Contact.source_url,
                Contact.email,
                Contact.phone,
                Contact.context_name,
            ).where(or_(*scope_conditions))
            rows = (await self.session.execute(stmt)).all()
            for row in rows:
                existing_keys.add(
                    _contact_key(
                        row.run_id,
                        row.company_id,
                        row.source_type,
                        row.source_url,
                        row.email,
                        row.phone,
                        row.context_name,
                    )
                )

        added: list[Contact] = []
        for key, contact in unique.items():
            if key in existing_keys:
                continue
            self.session.add(contact)
            existing_keys.add(key)
            added.append(contact)
        if added:
            await self.session.flush()
        return added

    async def list_contacts_for_classification(
        self,
        *,
        after_id: int = 0,
        limit: int = 500,
    ) -> list[tuple[int, str | None, str | None, int | None, str | None, str | None]]:
        stmt = (
            select(
                Contact.id,
                Contact.context_name,
                Company.name,
                Contact.run_id,
                Contact.source_url,
                Contact.source_type,
            )
            .outerjoin(Company, Contact.company_id == Company.id)
            .where(Contact.id > after_id)
            .order_by(Contact.id)
            .limit(limit)
        )
        rows = (await self.session.execute(stmt)).all()
        return [
            (
                int(row[0]),
                row[1],
                row[2],
                int(row[3]) if row[3] is not None else None,
                row[4],
                row[5],
            )
            for row in rows
        ]

    async def sync_auto_links(self, mapping: dict[int, list[int]]) -> None:
        if not mapping:
            return
        contact_ids = list(mapping.keys())
        await self.session.execute(
            delete(ContactIndustry).where(ContactIndustry.contact_id.in_(contact_ids))
        )
        for contact_id, industry_ids in mapping.items():
            for industry_id in dict.fromkeys(industry_ids):
                self.session.add(
                    ContactIndustry(contact_id=contact_id, industry_id=industry_id)
                )
        await self.session.commit()

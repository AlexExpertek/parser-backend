from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Company, RunCompany

ICU_COLLATION = "und-x-icu"


def _contains_text(column: Any, term: str) -> Any:
    pattern = f"%{term.strip().lower()}%"
    return func.lower(column.collate(ICU_COLLATION)).like(pattern)


class CompanyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, company_id: int) -> Company | None:
        return await self.session.get(Company, company_id)

    async def get_by_inn(self, inn: str) -> Company | None:
        result = await self.session.execute(select(Company).where(Company.inn == inn))
        return result.scalar_one_or_none()

    async def get_by_domain(self, domain: str) -> Company | None:
        result = await self.session.execute(
            select(Company).where(Company.website_domain == domain)
        )
        return result.scalar_one_or_none()

    async def find_by_name(self, name: str) -> Company | None:
        result = await self.session.execute(
            select(Company).where(
                func.lower(Company.name.collate(ICU_COLLATION)) == name.strip().lower()
            )
        )
        return result.scalars().first()

    async def list(
        self,
        *,
        q: str | None = None,
        region: str | None = None,
        has_website: bool | None = None,
        run_id: int | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Company], int]:
        conditions = []
        if q and q.strip():
            conditions.append(
                or_(
                    _contains_text(Company.name, q),
                    _contains_text(Company.full_name, q),
                    Company.inn.ilike(f"%{q.strip()}%"),
                    _contains_text(Company.website, q),
                )
            )
        if region and region.strip():
            conditions.append(
                or_(
                    _contains_text(Company.region, region),
                    Company.region_code == region.strip(),
                )
            )
        if has_website is True:
            conditions.append(Company.website.is_not(None))
            conditions.append(Company.website != "")
        elif has_website is False:
            conditions.append(or_(Company.website.is_(None), Company.website == ""))

        base = select(Company)
        count_stmt = select(func.count(func.distinct(Company.id))).select_from(Company)
        if run_id is not None:
            base = base.join(RunCompany, RunCompany.company_id == Company.id).where(
                RunCompany.run_id == run_id
            )
            count_stmt = count_stmt.join(
                RunCompany, RunCompany.company_id == Company.id
            ).where(RunCompany.run_id == run_id)
        if conditions:
            base = base.where(*conditions)
            count_stmt = count_stmt.where(*conditions)

        total = int((await self.session.execute(count_stmt)).scalar_one())
        stmt = (
            base.order_by(Company.name.asc(), Company.id.asc())
            .offset(offset)
            .limit(limit)
        )
        items = list((await self.session.scalars(stmt)).all())
        return items, total

    async def add(self, company: Company) -> Company:
        self.session.add(company)
        await self.session.flush()
        return company

    async def list_by_run_provider(self, run_id: int, provider: str) -> Sequence[Company]:
        stmt = (
            select(Company)
            .join(RunCompany, RunCompany.company_id == Company.id)
            .where(RunCompany.run_id == run_id, RunCompany.provider == provider)
            .order_by(Company.id)
        )
        return list((await self.session.scalars(stmt)).all())

    async def run_link_exists(self, run_id: int, company_id: int) -> bool:
        result = await self.session.execute(
            select(RunCompany.run_id).where(
                RunCompany.run_id == run_id,
                RunCompany.company_id == company_id,
            )
        )
        return result.scalar_one_or_none() is not None

    async def add_run_link(
        self,
        run_id: int,
        company_id: int,
        provider: str,
        matched_okved: str | None = None,
    ) -> RunCompany:
        link = RunCompany(
            run_id=run_id,
            company_id=company_id,
            provider=provider,
            matched_okved=matched_okved,
        )
        self.session.add(link)
        await self.session.flush()
        return link

    async def commit(self) -> None:
        await self.session.commit()

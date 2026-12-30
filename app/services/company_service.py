import re

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Company, Contact, Source
from app.repositories.companies import CompanyRepository
from app.repositories.contacts import ContactRepository
from app.repositories.sources import SourceRepository
from app.schemas.source import SourceCreateRequest
from app.services.checko import (
    CheckoClient,
    merge_origin,
    normalize_website,
    parse_checko_company_details,
    website_domain,
)
from app.services.contact_industries import classify_contacts
from app.services.source_service import SourceService


class CompanyNotFoundError(LookupError):
    pass


class CompanyWebsiteMissingError(ValueError):
    pass


class CompanyService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = CompanyRepository(session)
        self.sources = SourceRepository(session)

    async def get(self, company_id: int) -> Company:
        company = await self.repo.get_by_id(company_id)
        if company is None:
            raise CompanyNotFoundError("Компания не найдена")
        return company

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
        return await self.repo.list(
            q=q,
            region=region,
            has_website=has_website,
            run_id=run_id,
            limit=limit,
            offset=offset,
        )

    async def enrich_from_checko(
        self,
        company_id: int,
        checko: CheckoClient,
        *,
        run_id: int | None = None,
    ) -> Company:
        company = await self.get(company_id)
        details = await checko.get_company(inn=company.inn, ogrn=company.ogrn)
        parsed = parse_checko_company_details(details)
        if parsed["inn"] and not company.inn:
            company.inn = parsed["inn"]
        if parsed["ogrn"] and not company.ogrn:
            company.ogrn = parsed["ogrn"]
        if parsed["name"]:
            company.name = parsed["name"]
        if parsed["full_name"]:
            company.full_name = parsed["full_name"]
        if parsed["status"]:
            company.status = parsed["status"]
        if parsed["okved_main"]:
            company.okved_main = parsed["okved_main"]
        if parsed["okved_codes"]:
            company.okved_codes = parsed["okved_codes"]
        if parsed["region"]:
            company.region = parsed["region"]
        if parsed["region_code"]:
            company.region_code = parsed["region_code"]
        if parsed["city"]:
            company.city = parsed["city"]
        if parsed["address"]:
            company.address = parsed["address"]
        if parsed["website"]:
            company.website = parsed["website"]
            company.website_domain = parsed["website_domain"]
        if parsed["emails"]:
            company.emails = parsed["emails"]
        if parsed["phones"]:
            company.phones = parsed["phones"]
        company.origins = merge_origin(company.origins, parsed["origin"])
        contact_rows: list[Contact] = []
        for email in parsed["emails"]:
            contact_rows.append(
                Contact(
                    run_id=run_id,
                    company_id=company.id,
                    email=email,
                    phone=None,
                    source_type="checko",
                    source_url=company.website,
                    context_name=company.name,
                )
            )
        for phone in parsed["phones"]:
            contact_rows.append(
                Contact(
                    run_id=run_id,
                    company_id=company.id,
                    email=None,
                    phone=phone,
                    source_type="checko",
                    source_url=company.website,
                    context_name=company.name,
                )
            )
        if contact_rows:
            added_contacts = await ContactRepository(self.session).add_unique(contact_rows)
            await classify_contacts(self.session, added_contacts)
        await self.repo.commit()
        await self.session.refresh(company)
        return company

    async def create_source(self, company_id: int) -> Source:
        company = await self.get(company_id)
        if company.source_id is not None:
            existing = await self.sources.get(company.source_id)
            if existing is not None:
                return existing

        website = normalize_website(company.website)
        domain = website_domain(website)
        if not website or not domain:
            raise CompanyWebsiteMissingError(
                "У компании не указан сайт. Загрузите контакты из Checko "
                "или добавьте сайт вручную."
            )

        key = self._source_key(company, domain)
        source = await self.sources.get_by_key(key)
        if source is None:
            payload = SourceCreateRequest(
                key=key,
                name=company.name[:255],
                base_url=f"https://{domain}/",
                start_urls=[website],
                mode="auto",
                max_pages=25,
                max_depth=2,
                delay_seconds=0.7,
                obey_robots=True,
                include_patterns=[rf"https?://(www\.)?{re.escape(domain)}/"],
                exclude_patterns=[
                    "/(upload|bitrix|search|ajax|personal)/",
                    r"\.(pdf|zip|rar|docx?|xlsx?|jpe?g|png|gif|svg|webp)(\?|$)",
                ],
                product_link_patterns=[],
                selectors={},
                auth={},
                enabled=True,
            )
            source = await SourceService(self.session).create(payload)

        company.source_id = source.id
        await self.repo.commit()
        await self.session.refresh(company)
        return source

    @staticmethod
    def _source_key(company: Company, domain: str) -> str:
        if company.inn:
            return f"co-{company.inn}"[:100]
        slug = re.sub(r"[^a-z0-9]+", "-", domain.lower()).strip("-")
        return f"co-{slug or 'company'}"[:100]

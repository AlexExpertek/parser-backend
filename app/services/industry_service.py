from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Industry, Item
from app.repositories.contacts import ContactRepository
from app.repositories.industries import IndustryRepository
from app.schemas.industry import (
    IndustryCreateRequest,
    IndustryResponse,
    IndustryUpdateRequest,
)
from app.services.contact_industries import load_industry_classifier


class IndustryNotFoundError(LookupError):
    pass


class IndustryConflictError(ValueError):
    pass


class ItemNotFoundError(LookupError):
    pass


class UnknownIndustryError(ValueError):
    pass


class IndustryService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = IndustryRepository(session)

    async def list_tree(self) -> list[IndustryResponse]:
        industries = await self.repo.list_all()
        links = await self.repo.list_item_links()
        return self._build_tree(industries, links)

    async def get_tree_node(self, industry_id: int) -> IndustryResponse:
        tree = await self.list_tree()
        node = self._find_node(tree, industry_id)
        if node is None:
            raise IndustryNotFoundError("Сфера не найдена")
        return node

    async def create(self, payload: IndustryCreateRequest) -> IndustryResponse:
        if payload.parent_id is not None and await self.repo.get(payload.parent_id) is None:
            raise IndustryNotFoundError("Родительская сфера не найдена")
        if await self.repo.sibling_name_exists(payload.name, payload.parent_id):
            raise IndustryConflictError(
                f"Сфера «{payload.name}» уже существует на этом уровне"
            )
        industry = await self.repo.create(payload)
        if payload.keywords:
            await self.reclassify_items()
        return await self.get_tree_node(industry.id)

    async def update(self, industry_id: int, payload: IndustryUpdateRequest) -> IndustryResponse:
        industry = await self.repo.get(industry_id)
        if industry is None:
            raise IndustryNotFoundError("Сфера не найдена")
        old_keywords = list(industry.keywords or [])
        old_parent_id = industry.parent_id
        if payload.parent_id is not None:
            if await self.repo.get(payload.parent_id) is None:
                raise IndustryNotFoundError("Родительская сфера не найдена")
            if payload.parent_id in await self.repo.subtree_ids(industry_id):
                raise IndustryConflictError(
                    "Нельзя сделать родителем саму сферу или её подкатегорию"
                )
        if await self.repo.sibling_name_exists(
            payload.name, payload.parent_id, exclude_id=industry_id
        ):
            raise IndustryConflictError(
                f"Сфера «{payload.name}» уже существует на этом уровне"
            )
        await self.repo.update(industry, payload)
        if list(payload.keywords) != old_keywords or payload.parent_id != old_parent_id:
            await self.reclassify_items()
        return await self.get_tree_node(industry_id)

    async def delete(self, industry_id: int) -> None:
        industry = await self.repo.get(industry_id)
        if industry is None:
            raise IndustryNotFoundError("Сфера не найдена")
        if await self.repo.has_children(industry_id):
            raise IndustryConflictError(
                "Нельзя удалить сферу: у неё есть подкатегории. Сначала удалите их."
            )
        had_keywords = bool(industry.keywords)
        await self.repo.delete(industry)
        if had_keywords:
            await self.reclassify_items()

    async def reclassify_items(self) -> None:
        classifier = await load_industry_classifier(self.session)
        await self.repo.acquire_reclassify_lock()
        try:
            after_id = 0
            batch_size = 500
            while True:
                rows = await self.repo.list_items_for_classification(
                    after_id=after_id,
                    limit=batch_size,
                )
                if not rows:
                    break
                mapping = {
                    item_id: classifier.match(name, description, characteristics)
                    for item_id, name, description, characteristics in rows
                }
                await self.repo.sync_auto_links(mapping)
                after_id = rows[-1][0]
                if len(rows) < batch_size:
                    break
            contacts_repo = ContactRepository(self.session)
            after_contact_id = 0
            while True:
                contact_rows = await contacts_repo.list_contacts_for_classification(
                    after_id=after_contact_id,
                    limit=batch_size,
                )
                if not contact_rows:
                    break
                item_keys = [
                    (run_id, source_url, context_name)
                    for _, context_name, _, run_id, source_url, source_type in contact_rows
                    if (
                        source_type == "product"
                        and run_id is not None
                        and source_url
                        and context_name
                    )
                ]
                item_contexts = await self.repo.list_item_contexts_for_contacts(item_keys)
                contact_mapping: dict[int, list[int]] = {}
                for (
                    contact_id,
                    context_name,
                    company_name,
                    run_id,
                    source_url,
                    source_type,
                ) in contact_rows:
                    item_data = None
                    if (
                        source_type == "product"
                        and run_id is not None
                        and source_url
                        and context_name
                    ):
                        item_data = item_contexts.get((run_id, source_url, context_name))
                    if item_data is not None:
                        item_name, item_description, item_characteristics = item_data
                        contact_mapping[contact_id] = classifier.match(
                            item_name, item_description, item_characteristics
                        )
                    else:
                        contact_mapping[contact_id] = classifier.match(
                            context_name, company_name
                        )
                await contacts_repo.sync_auto_links(contact_mapping)
                after_contact_id = contact_rows[-1][0]
                if len(contact_rows) < batch_size:
                    break
        finally:
            await self.repo.release_reclassify_lock()

    async def set_item_industries(self, item_id: int, industry_ids: list[int]) -> Item:
        item = await self.repo.get_item(item_id)
        if item is None:
            raise ItemNotFoundError("Товар не найден")
        unique_ids = list(dict.fromkeys(industry_ids))
        existing = await self.repo.existing_ids(unique_ids)
        missing = [value for value in unique_ids if value not in existing]
        if missing:
            raise UnknownIndustryError(
                "Сферы не найдены: " + ", ".join(str(value) for value in missing)
            )
        await self.repo.acquire_reclassify_lock()
        try:
            await self.repo.set_item_industries(item_id, unique_ids)
        finally:
            await self.repo.release_reclassify_lock()
        updated = await self.repo.get_item(item_id)
        if updated is None:
            raise ItemNotFoundError("Товар не найден")
        return updated

    @staticmethod
    def _build_tree(
        industries: list[Industry],
        links: list[tuple[int, int]],
    ) -> list[IndustryResponse]:
        children_map: dict[int | None, list[Industry]] = {}
        for industry in industries:
            children_map.setdefault(industry.parent_id, []).append(industry)

        direct_items: dict[int, set[int]] = {}
        for industry_id, item_id in links:
            direct_items.setdefault(industry_id, set()).add(item_id)

        counts: dict[int, int] = {}

        def collect(node: Industry) -> set[int]:
            items = set(direct_items.get(node.id, set()))
            for child in children_map.get(node.id, []):
                items |= collect(child)
            counts[node.id] = len(items)
            return items

        for root in children_map.get(None, []):
            collect(root)

        def to_response(node: Industry) -> IndustryResponse:
            return IndustryResponse(
                id=node.id,
                parent_id=node.parent_id,
                name=node.name,
                description=node.description,
                keywords=list(node.keywords or []),
                items_count=counts.get(node.id, 0),
                children=[
                    to_response(child) for child in children_map.get(node.id, [])
                ],
                created_at=node.created_at,
                updated_at=node.updated_at,
            )

        return [to_response(root) for root in children_map.get(None, [])]

    @staticmethod
    def _find_node(
        nodes: list[IndustryResponse], industry_id: int
    ) -> IndustryResponse | None:
        for node in nodes:
            if node.id == industry_id:
                return node
            found = IndustryService._find_node(node.children, industry_id)
            if found is not None:
                return found
        return None

from fastapi import APIRouter

from app.api.routers import (
    auth,
    companies,
    contacts,
    exports,
    health,
    industries,
    items,
    mailings,
    monitoring,
    runs,
    search_settings,
    sources,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(runs.router)
api_router.include_router(items.router)
api_router.include_router(contacts.router)
api_router.include_router(sources.router)
api_router.include_router(companies.router)
api_router.include_router(industries.router)
api_router.include_router(mailings.router)
api_router.include_router(monitoring.router)
api_router.include_router(exports.router)
api_router.include_router(search_settings.router)

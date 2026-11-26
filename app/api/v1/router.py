from fastapi import APIRouter
from app.modules.auth.router import router as auth_router
from app.modules.talent.router import router as talent_router
from app.modules.organizations.router import router as org_router
from app.modules.listings.router import router as listings_router
from app.modules.search.router import router as search_router
from app.modules.messaging.router import router as messaging_router

api_router = APIRouter()
api_router.include_router(auth_router)
api_router.include_router(talent_router)
api_router.include_router(org_router)
api_router.include_router(listings_router)
api_router.include_router(search_router)
api_router.include_router(messaging_router)
from fastapi import APIRouter

from . import documents, health, workspace

router = APIRouter()
router.include_router(health.router)
router.include_router(documents.router)
router.include_router(workspace.router)

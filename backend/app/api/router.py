from fastapi import APIRouter, Depends

from app.api.routes import (
    approvals,
    evaluation,
    follow_ups,
    leads,
    products,
    quotations,
    rfqs,
    stats,
    system,
    workflows,
)
from app.core.security import require_api_key

# Everything under /api/v1 requires the API key; new routers are added here.
api_router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_api_key)])
api_router.include_router(system.router)
api_router.include_router(products.router)
api_router.include_router(rfqs.router)
api_router.include_router(quotations.router)
api_router.include_router(approvals.router)
api_router.include_router(leads.router)
api_router.include_router(follow_ups.router)
api_router.include_router(workflows.router)
api_router.include_router(evaluation.router)
api_router.include_router(stats.router)

import logging
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routers import analytics, auth, awards, companies, drafts, matches, tenders
from app.core.exceptions import DhruboBidError, dhrubobid_exception_handler
from app.core.logging import configure_logging
from app.core.observability import init_sentry
from app.core.rate_limit import RateLimitMiddleware, ensure_rate_limit_index
from app.core.settings import settings
from app.ingestion.scheduler import start_scheduler, stop_scheduler
from app.repositories.demo_usage import ensure_demo_indexes
from app.repositories.mongo import close_client, get_client
from app.repositories.tenders import ensure_tender_search_index
from app.repositories.users import ensure_user_indexes
from app.vectorstore.tender_docs import ensure_chunk_index

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    try:
        await ensure_user_indexes()
        await ensure_demo_indexes()
        await ensure_chunk_index()
        await ensure_tender_search_index()
        if settings.rate_limit_enabled:
            await ensure_rate_limit_index()
    except Exception:
        logger.warning("MongoDB index setup did not complete")
        # Required security indexes should be provisioned before serving production traffic.
        if settings.environment.lower() == "production":
            await close_client()
            raise
    if settings.scheduler_enabled:
        start_scheduler()
    try:
        yield
    finally:
        stop_scheduler()
        await close_client()


init_sentry()

app = FastAPI(
    title="DhruboBid AI",
    version="1.0.0",
    description=(
        "Supplier-side tender intelligence with tenant-scoped matching, eligibility, "
        "cited proposal drafts and award analytics. Bid submission is not supported."
    ),
    lifespan=lifespan,
)

app.add_exception_handler(DhruboBidError, dhrubobid_exception_handler)  # type: ignore[arg-type]


@app.exception_handler(RequestValidationError)
async def redact_validation_errors(request: Request, exc: RequestValidationError) -> JSONResponse:
    # FastAPI otherwise echoes raw submitted values, including invalid passwords/keys.
    errors = [
        {"loc": list(error["loc"]), "msg": str(error["msg"]), "type": error["type"]}
        for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": errors})


app.add_middleware(RateLimitMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    # Bearer tokens only, no cookies. Registration is operator-only, not a browser action.
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT"],
    allow_headers=["Authorization", "Content-Type"],
)

routes = APIRouter()
for component in (auth, companies, tenders, matches, drafts, awards, analytics):
    routes.include_router(component.router)


@routes.get("/health", tags=["health"])
async def health() -> dict:
    return {"status": "ok"}


@routes.get("/health/ready", tags=["health"])
async def health_ready() -> JSONResponse:
    try:
        await get_client().admin.command("ping")
    except Exception:
        logger.warning("readiness: MongoDB ping failed")
        return JSONResponse({"status": "unavailable", "mongo": "error"}, status_code=503)
    return JSONResponse({"status": "ok", "mongo": "ok"})


app.include_router(routes, prefix="/api/v1")
# Keep old clients functional without duplicating entries in the published OpenAPI contract.
app.include_router(routes, include_in_schema=False)

import logging
import sys
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import get_settings
from app.database import (
    AsyncSessionLocal,
    User,
    cleanup_expired_auth_records,
    create_tables,
    engine,
)
from app.mcp_server import mcp_router
from app.routes import router as main_router
from app.routes_admin import router as admin_router
from app.routes_auth import router as auth_router
from app.security import hash_password_async
from app.vector_store import migrate_legacy_chroma_if_needed

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
# Prevent outbound HTTP client logs from leaking URLs or headers at INFO level
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)


def validate_startup() -> None:
    s = get_settings()
    missing = []
    if not s.gemini_api_key:
        missing.append("GEMINI_API_KEY")
    if not s.jwt_secret:
        missing.append("JWT_SECRET")
    if missing:
        logger.error("Missing required environment variables: %s", ", ".join(missing))
        sys.exit(1)

    if s.is_production:
        if "secret_here" in s.jwt_secret or len(s.jwt_secret) < 32:
            logger.error(
                "In production, JWT_SECRET must be at least 32 characters and not a placeholder."
            )
            sys.exit(1)

    logger.info(
        "Configuration loaded. Environment=%s, SecureCookies=%s, SameSite=%s, AllowedOrigins=%s",
        s.environment,
        s.is_cookie_secure,
        s.effective_cookie_samesite,
        s.allowed_origins,
    )


async def seed_admin() -> None:
    s = get_settings()
    if not s.admin_email or not s.admin_password:
        return
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(User).where(User.role == "admin"))
        existing_admin = result.scalars().first()
        if existing_admin:
            return
        hashed_pw = await hash_password_async(s.admin_password)
        admin = User(
            id=str(uuid.uuid4()),
            email=s.admin_email.lower().strip(),
            hashed_password=hashed_pw,
            full_name="Admin",
            role="admin",
            is_active=True,
            is_verified=True,
        )
        session.add(admin)
        await session.commit()
        logger.info("Seed admin user created: %s", s.admin_email)


@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_startup()
    await create_tables(engine)
    await migrate_legacy_chroma_if_needed(AsyncSessionLocal)
    async with AsyncSessionLocal() as session:
        await cleanup_expired_auth_records(session)
    await seed_admin()
    yield
    await engine.dispose()


settings = get_settings()

app = FastAPI(title="Chat with PDF API", lifespan=lifespan)

# Strict CORS policy — only configured FRONTEND_ORIGIN domains are permitted
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept", "X-Requested-With"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers=getattr(exc, "headers", None),
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled server error: %s", exc)
    return JSONResponse(
        status_code=500,
        content={
            "detail": "An internal server error occurred. Please try again later."
        },
    )


app.include_router(auth_router)
app.include_router(admin_router)
app.include_router(main_router)
app.include_router(mcp_router)

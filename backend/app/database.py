from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    delete,
    event,
    inspect,
    text,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from app.config import get_settings

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


# ---------------------------------------------------------------------------
# ORM Models
# ---------------------------------------------------------------------------


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String, unique=True, index=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String, nullable=False)
    full_name: Mapped[str] = mapped_column(String, nullable=False, default="")
    role: Mapped[str] = mapped_column(String, nullable=False, default="user")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    failed_login_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_failed_login: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_now
    )

    refresh_tokens: Mapped[list["RefreshToken"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    verification_codes: Mapped[list["VerificationCode"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    documents: Mapped[list["Document"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    chat_messages: Mapped[list["ChatMessage"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    jti: Mapped[str] = mapped_column(String, unique=True, nullable=False, index=True)
    family_id: Mapped[str] = mapped_column(
        String, nullable=False, index=True, default=_uuid
    )
    user_id: Mapped[str] = mapped_column(
        String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(String, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )
    replaced_by_jti: Mapped[Optional[str]] = mapped_column(
        String, nullable=True, default=None
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_now
    )

    user: Mapped["User"] = relationship(back_populates="refresh_tokens")


class VerificationCode(Base):
    __tablename__ = "verification_codes"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code_hash: Mapped[str] = mapped_column(String, nullable=False)
    purpose: Mapped[str] = mapped_column(String, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_now
    )

    user: Mapped["User"] = relationship(back_populates="verification_codes")


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("user_id", "file_hash", name="uq_documents_user_file_hash"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    filename: Mapped[str] = mapped_column(String, nullable=False)
    file_hash: Mapped[str] = mapped_column(String, nullable=False)
    total_pages: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_now
    )

    user: Mapped["User"] = relationship(back_populates="documents")
    chunks: Mapped[list["DocumentChunk"]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )
    messages: Mapped[list["ChatMessage"]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    __table_args__ = (
        Index(
            "ix_doc_chunks_user_doc_page",
            "user_id",
            "document_id",
            "page",
            "chunk_index",
        ),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    document_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[str] = mapped_column(
        String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    page: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    embedding_blob: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    embedding_dim: Mapped[int] = mapped_column(Integer, nullable=False, default=3072)

    document: Mapped["Document"] = relationship(back_populates="chunks")


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    __table_args__ = (
        Index(
            "ix_chat_messages_user_doc_created",
            "user_id",
            "document_id",
            "created_at",
        ),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    document_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role: Mapped[str] = mapped_column(String, nullable=False)  # "user" | "assistant"
    content: Mapped[str] = mapped_column(Text, nullable=False)
    source_pages_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    tool_steps_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    mode: Mapped[str] = mapped_column(String, nullable=False, default="rag")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_now
    )

    user: Mapped["User"] = relationship(back_populates="chat_messages")
    document: Mapped["Document"] = relationship(back_populates="messages")


# ---------------------------------------------------------------------------
# URL Normalization & Engine Factory (SQLite + Neon/Supabase PostgreSQL)
# ---------------------------------------------------------------------------

_CLOUD_PG_HOSTS = (
    "neon.tech",
    "supabase.co",
    "supabase.com",
    "render.com",
    "railway.app",
    "aivencloud.com",
)


def normalize_database_url(raw_url: str) -> tuple[str, dict[str, Any]]:
    """
    Normalize DATABASE_URL for SQLAlchemy asyncio:
    - Upgrades sqlite:/// -> sqlite+aiosqlite:///
    - Upgrades postgres:// or postgresql:// -> postgresql+asyncpg://
    - Translates libpq query flags (sslmode, channel_binding, pgbouncer) into
      asyncpg connect_args and disables prepared statement cache for PgBouncer.
    """
    url = (raw_url or "").strip()
    if not url:
        return "sqlite+aiosqlite:///./chat_pdf.db", {}

    if url.startswith("sqlite:///"):
        return "sqlite+aiosqlite:///" + url[len("sqlite:///") :], {}
    if url.startswith("sqlite+aiosqlite://"):
        return url, {}

    pg_prefixes = (
        "postgres://",
        "postgresql://",
        "postgresql+psycopg2://",
        "postgresql+psycopg://",
        "postgresql+asyncpg://",
    )
    matched_prefix = next((p for p in pg_prefixes if url.startswith(p)), None)
    if not matched_prefix:
        return url, {}

    normalized = "postgresql+asyncpg://" + url[len(matched_prefix) :]
    parts = urlsplit(normalized)
    query_pairs = parse_qsl(parts.query, keep_blank_values=True)

    sslmode: Optional[str] = None
    filtered_pairs: list[tuple[str, str]] = []
    strip_keys = {"sslmode", "channel_binding", "pgbouncer", "options"}
    for k, v in query_pairs:
        lk = k.lower()
        if lk == "sslmode":
            sslmode = v.lower()
        if lk in strip_keys:
            continue
        filtered_pairs.append((k, v))

    clean_url = urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(filtered_pairs), parts.fragment)
    )

    connect_args: dict[str, Any] = {
        # Safe with Supabase PgBouncer Transaction Pooler (port 6543) & Neon Pooler
        "statement_cache_size": 0,
    }
    hostname = (parts.hostname or "").lower()
    is_cloud_host = any(h in hostname for h in _CLOUD_PG_HOSTS)
    if sslmode in ("require", "verify-ca", "verify-full") or (
        is_cloud_host and sslmode != "disable"
    ):
        connect_args["ssl"] = "require"
    elif sslmode == "disable":
        connect_args["ssl"] = False

    return clean_url, connect_args


def make_engine(raw_url: Optional[str] = None):
    target_raw = raw_url or get_settings().database_url
    db_url, connect_args = normalize_database_url(target_raw)
    is_sqlite = db_url.startswith("sqlite")

    engine_kwargs: dict[str, Any] = {
        "echo": False,
        "future": True,
        "connect_args": connect_args,
    }
    if not is_sqlite:
        # Serverless Postgres (Neon/Supabase) closes idle connections on suspend
        engine_kwargs["pool_pre_ping"] = True
        engine_kwargs["pool_recycle"] = 300

    eng = create_async_engine(db_url, **engine_kwargs)

    if is_sqlite:
        @event.listens_for(eng.sync_engine, "connect")
        def set_sqlite_pragma(dbapi_connection, connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.close()

    return eng


engine = make_engine()

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
    autocommit=False,
)


async def get_db():
    """FastAPI dependency — yields an async database session."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


def _upgrade_existing_schema(sync_conn) -> None:
    """Idempotently add new columns/indexes to pre-existing databases."""
    inspector = inspect(sync_conn)
    table_names = set(inspector.get_table_names())

    if "refresh_tokens" in table_names:
        rt_cols = {col["name"] for col in inspector.get_columns("refresh_tokens")}
        if "family_id" not in rt_cols:
            sync_conn.execute(
                text(
                    "ALTER TABLE refresh_tokens ADD COLUMN family_id VARCHAR DEFAULT '' NOT NULL"
                )
            )
            sync_conn.execute(
                text("UPDATE refresh_tokens SET family_id = id WHERE family_id = ''")
            )
        if "revoked_at" not in rt_cols:
            sync_conn.execute(
                text("ALTER TABLE refresh_tokens ADD COLUMN revoked_at TIMESTAMP NULL")
            )
        if "replaced_by_jti" not in rt_cols:
            sync_conn.execute(
                text("ALTER TABLE refresh_tokens ADD COLUMN replaced_by_jti VARCHAR NULL")
            )
        sync_conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_refresh_tokens_family_id ON refresh_tokens (family_id)"
            )
        )

    if "documents" in table_names:
        # Remove any historical duplicate (user_id, file_hash) rows before creating unique index
        sync_conn.execute(
            text(
                """
                DELETE FROM documents
                WHERE id NOT IN (
                    SELECT MIN(id) FROM documents GROUP BY user_id, file_hash
                )
                """
            )
        )
        sync_conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_documents_user_file_hash ON documents (user_id, file_hash)"
            )
        )


async def create_tables(eng=None) -> None:
    """Create all ORM tables and run lightweight idempotent schema upgrades."""
    target = eng or engine
    async with target.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_upgrade_existing_schema)


async def cleanup_expired_auth_records(session: AsyncSession) -> None:
    """Prune stale verification codes and long-expired refresh tokens."""
    cutoff = _now() - timedelta(days=1)
    try:
        await session.execute(
            delete(VerificationCode).where(
                (VerificationCode.used == True) | (VerificationCode.expires_at < cutoff)  # noqa: E712
            )
        )
        await session.execute(
            delete(RefreshToken).where(RefreshToken.expires_at < cutoff)
        )
        await session.commit()
    except Exception as exc:  # noqa: BLE001
        await session.rollback()
        logger.warning("Auth cleanup skipped: %s", exc)

import asyncio
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import uuid4

import bcrypt
import jwt
from fastapi import HTTPException, status

from app.config import get_settings


# ---------------------------------------------------------------------------
# Password helpers (sync + non-blocking async wrappers)
# ---------------------------------------------------------------------------


def _truncate(plain: str) -> bytes:
    """bcrypt silently truncates at 72 bytes; we do it explicitly."""
    return plain.encode("utf-8")[:72]


def hash_password(plain: str) -> str:
    """Return a bcrypt hash of *plain* (truncated to 72 bytes)."""
    return bcrypt.hashpw(_truncate(plain), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    """Check *plain* against a stored bcrypt *hashed* string."""
    return bcrypt.checkpw(_truncate(plain), hashed.encode("utf-8"))


async def hash_password_async(plain: str) -> str:
    """Hash password off the asyncio event loop."""
    return await asyncio.to_thread(hash_password, plain)


async def verify_password_async(plain: str, hashed: str) -> bool:
    """Verify password off the asyncio event loop."""
    return await asyncio.to_thread(verify_password, plain, hashed)


# Precomputed dummy bcrypt hash to equalize response timing on missing users
_DUMMY_BCRYPT_HASH = bcrypt.hashpw(b"dummy-timing-equalizer-password", bcrypt.gensalt()).decode(
    "utf-8"
)


async def verify_dummy_password_async(plain: str) -> None:
    """Run dummy bcrypt check to mitigate timing-based email enumeration."""
    await asyncio.to_thread(verify_password, plain, _DUMMY_BCRYPT_HASH)


def constant_time_equals(a: str, b: str) -> bool:
    """Constant-time string comparison for hashes and secrets."""
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


# ---------------------------------------------------------------------------
# Verification-code helpers
# ---------------------------------------------------------------------------


def generate_code() -> str:
    """Return a random 6-digit string (zero-padded)."""
    return f"{secrets.randbelow(1_000_000):06d}"


def hash_code(code: str) -> str:
    """Return the SHA-256 hex digest of *code*."""
    return hashlib.sha256(code.encode()).hexdigest()


# ---------------------------------------------------------------------------
# JWT helpers
# ---------------------------------------------------------------------------


def generate_token_id() -> str:
    return str(uuid4())


def _settings():
    return get_settings()


def create_access_token(user_id: str, role: str) -> str:
    s = _settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "role": role,
        "type": "access",
        "jti": str(uuid4()),
        "iat": now,
        "exp": now + timedelta(minutes=s.access_token_minutes),
    }
    return jwt.encode(payload, s.jwt_secret, algorithm="HS256")


def create_refresh_token(
    user_id: str,
    role: str,
    jti: Optional[str] = None,
    family_id: Optional[str] = None,
) -> str:
    s = _settings()
    now = datetime.now(timezone.utc)
    token_jti = jti or str(uuid4())
    payload = {
        "sub": user_id,
        "role": role,
        "type": "refresh",
        "jti": token_jti,
        "fam": family_id or token_jti,
        "iat": now,
        "exp": now + timedelta(days=s.refresh_token_days),
    }
    return jwt.encode(payload, s.jwt_secret, algorithm="HS256")


def decode_token(token: str, expected_type: str) -> dict:
    """
    Decode and validate *token*.

    Raises HTTP 401 if the token is invalid, expired, or of the wrong type.
    Returns the raw payload dict on success.
    """
    s = _settings()
    try:
        payload: dict = jwt.decode(token, s.jwt_secret, algorithms=["HS256"])
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has expired.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    except jwt.PyJWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if payload.get("type") != expected_type:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Expected token type '{expected_type}'.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return payload

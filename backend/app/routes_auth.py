"""
Authentication routes for Chat with PDF API.
Prefix: /api/auth
"""
from __future__ import annotations

import hashlib
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import RefreshToken, User, VerificationCode, get_db
from app.deps import get_current_user
from app.email import send_email
from app.email_validation import validate_email_address
from app.rate_limit import RateLimiter
from app.security import (
    constant_time_equals,
    create_access_token,
    create_refresh_token,
    decode_token,
    generate_code,
    generate_token_id,
    hash_code,
    hash_password_async,
    verify_dummy_password_async,
    verify_password_async,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])

_PASSWORD_REGEX = re.compile(r"^(?=.*[A-Za-z])(?=.*\d).+$")
_COOKIE_NAME = "refresh_token"
_COOKIE_PATH = "/api/auth"
_OTP_EXPIRE_MINUTES = 5
_OTP_RESEND_COOLDOWN_SECONDS = 60
_MAX_OTP_ATTEMPTS = 5
_LOCKOUT_ATTEMPTS = 5
_LOCKOUT_MINUTES = 15
_REFRESH_GRACE_SECONDS = 15


def _format_wait_time(seconds: int) -> str:
    sec = max(1, int(seconds))
    mins, rem = divmod(sec, 60)
    if mins > 0:
        return f"{mins}m {rem}s"
    return f"{rem}s"


def _validate_password_strength(v: str) -> str:
    if len(v) < 8:
        raise ValueError("Password must be at least 8 characters")
    if len(v.encode("utf-8")) > 72:
        raise ValueError("Password cannot exceed 72 bytes")
    if not _PASSWORD_REGEX.match(v):
        raise ValueError("Password must contain at least one letter and one digit")
    return v


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------


class RegisterBody(BaseModel):
    email: str = Field(..., max_length=254)
    password: str
    full_name: str = Field(..., min_length=1, max_length=120)

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Full name cannot be empty")
        return cleaned

    @field_validator("password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        return _validate_password_strength(v)


class VerifyEmailBody(BaseModel):
    email: EmailStr
    code: str = Field(..., min_length=6, max_length=10)


class ResendCodeBody(BaseModel):
    email: str = Field(..., max_length=254)
    purpose: Literal["verify_email", "reset_password"] = "verify_email"


class LoginBody(BaseModel):
    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=1, max_length=200)


class ForgotPasswordBody(BaseModel):
    email: str = Field(..., max_length=254)


class ResetPasswordBody(BaseModel):
    email: EmailStr
    code: str = Field(..., min_length=6, max_length=10)
    new_password: str

    @field_validator("new_password")
    @classmethod
    def validate_new_password(cls, v: str) -> str:
        return _validate_password_strength(v)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _verify_cookie_origin(request: Request) -> None:
    """
    Defense-in-depth CSRF check for cookie-bearing state transitions
    (/refresh, /logout). When a browser attaches an Origin header, ensure it
    matches configured allowed_origins.
    """
    origin = request.headers.get("origin")
    if not origin:
        return
    normalized_origin = origin.strip().rstrip("/")
    allowed = set(get_settings().allowed_origins)
    # Also permit same-host requests (e.g. single-container or Vercel proxy)
    host = request.headers.get("x-forwarded-host") or request.headers.get("host")
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    if host:
        allowed.add(f"{proto}://{host}".rstrip("/"))
    if normalized_origin not in allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-origin cookie request denied.",
        )


def _set_refresh_cookie(response: Response, token: str, max_age: int) -> None:
    s = get_settings()
    response.set_cookie(
        key=_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite=s.effective_cookie_samesite,
        secure=s.is_cookie_secure,
        path=_COOKIE_PATH,
        max_age=max_age,
    )


def _clear_refresh_cookie(response: Response) -> None:
    s = get_settings()
    response.delete_cookie(
        key=_COOKIE_NAME,
        path=_COOKIE_PATH,
        httponly=True,
        samesite=s.effective_cookie_samesite,
        secure=s.is_cookie_secure,
    )


async def _get_user_by_email(db: AsyncSession, email: str) -> Optional[User]:
    result = await db.execute(select(User).where(User.email == email))
    return result.scalar_one_or_none()


async def _get_latest_verification_code(
    db: AsyncSession, user_id: str, purpose: str, include_used: bool = False
) -> Optional[VerificationCode]:
    q = select(VerificationCode).where(
        VerificationCode.user_id == user_id,
        VerificationCode.purpose == purpose,
    )
    if not include_used:
        q = q.where(VerificationCode.used == False)  # noqa: E712
    q = q.order_by(VerificationCode.created_at.desc())
    result = await db.execute(q)
    return result.scalars().first()


async def _invalidate_unused_codes(
    db: AsyncSession, user_id: str, purpose: str
) -> None:
    await db.execute(
        update(VerificationCode)
        .where(
            VerificationCode.user_id == user_id,
            VerificationCode.purpose == purpose,
            VerificationCode.used == False,  # noqa: E712
        )
        .values(used=True)
    )


async def _revoke_all_refresh_tokens(db: AsyncSession, user_id: str) -> None:
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked == False)  # noqa: E712
        .values(revoked=True, revoked_at=_now())
    )


async def _revoke_token_family(db: AsyncSession, family_id: str) -> None:
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked == False)  # noqa: E712
        .values(revoked=True, revoked_at=_now())
    )


async def _consume_otp_code(
    db: AsyncSession,
    *,
    user_id: str,
    purpose: str,
    submitted_code: str,
    invalid_msg: str,
    expired_msg: str,
) -> VerificationCode:
    """
    Validate an OTP atomically against race-condition brute-forcing.
    """
    vc = await _get_latest_verification_code(db, user_id, purpose)
    if not vc:
        raise HTTPException(status_code=400, detail=invalid_msg)

    if _to_utc(vc.expires_at) <= _now():
        vc.used = True
        await db.commit()
        raise HTTPException(status_code=400, detail=expired_msg)

    # Atomic increment gated by `used == False` and `attempts < _MAX_OTP_ATTEMPTS`
    inc_res = await db.execute(
        update(VerificationCode)
        .where(
            VerificationCode.id == vc.id,
            VerificationCode.used == False,  # noqa: E712
            VerificationCode.attempts < _MAX_OTP_ATTEMPTS,
        )
        .values(attempts=VerificationCode.attempts + 1)
    )
    if not inc_res.rowcount:
        await db.execute(
            update(VerificationCode)
            .where(VerificationCode.id == vc.id)
            .values(used=True)
        )
        await db.commit()
        raise HTTPException(
            status_code=400,
            detail="Too many invalid attempts. Please request a new code.",
        )

    await db.refresh(vc)

    submitted_hash = hash_code(submitted_code.strip())
    if not constant_time_equals(vc.code_hash, submitted_hash):
        if vc.attempts >= _MAX_OTP_ATTEMPTS:
            vc.used = True
            await db.commit()
            raise HTTPException(
                status_code=400,
                detail="Too many invalid attempts. Please request a new code.",
            )
        await db.commit()
        raise HTTPException(status_code=400, detail=invalid_msg)

    vc.used = True
    return vc


# ---------------------------------------------------------------------------
# POST /register
# ---------------------------------------------------------------------------


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(RateLimiter("auth_register", max_requests=10, window_seconds=900))],
)
async def register(
    body: RegisterBody,
    db: AsyncSession = Depends(get_db),
):
    is_valid_email, email_or_err = await validate_email_address(body.email, check_mx=True)
    if not is_valid_email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=email_or_err,
        )
    email = email_or_err

    existing = await _get_user_by_email(db, email)
    if existing:
        if existing.is_verified:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A user with this email already exists. Please log in.",
            )
        # Existing unverified account: do NOT overwrite password from an
        # unauthenticated caller (prevents pre-verification password planting).
        # Enforce 60-second resend cooldown before sending a new verification OTP.
        active_code = await _get_latest_verification_code(db, existing.id, "verify_email")
        if active_code and _to_utc(active_code.created_at) > _now() - timedelta(
            seconds=_OTP_RESEND_COOLDOWN_SECONDS
        ):
            elapsed = (_now() - _to_utc(active_code.created_at)).total_seconds()
            remaining = max(1, int(_OTP_RESEND_COOLDOWN_SECONDS - elapsed))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=(
                    f"This email is already registered and awaiting verification. "
                    f"Please enter the code sent to your inbox or wait {_format_wait_time(remaining)} to resend."
                ),
            )
        user = existing
    else:
        hashed_pw = await hash_password_async(body.password)
        user = User(
            id=str(uuid.uuid4()),
            email=email,
            hashed_password=hashed_pw,
            full_name=body.full_name.strip(),
            is_verified=False,
        )
        db.add(user)

    await db.flush()

    await _invalidate_unused_codes(db, user.id, "verify_email")
    code = generate_code()
    verification = VerificationCode(
        id=str(uuid.uuid4()),
        user_id=user.id,
        code_hash=hash_code(code),
        purpose="verify_email",
        expires_at=_now() + timedelta(minutes=_OTP_EXPIRE_MINUTES),
    )
    db.add(verification)
    await db.commit()

    delivered = await send_email(
        to=email,
        subject="Your Chat with PDF verification code",
        body="Thank you for registering with Chat with PDF.",
        code=code,
        full_name=user.full_name,
    )
    if not delivered:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Failed to send verification email. Please check email configuration and try again.",
        )

    return {
        "message": f"A 6-digit verification code has been sent to {email}. It expires in {_OTP_EXPIRE_MINUTES} minutes.",
        "email": email,
        "expires_in_seconds": _OTP_EXPIRE_MINUTES * 60,
        "resend_cooldown_seconds": _OTP_RESEND_COOLDOWN_SECONDS,
    }


# ---------------------------------------------------------------------------
# POST /verify-email
# ---------------------------------------------------------------------------


@router.post(
    "/verify-email",
    dependencies=[Depends(RateLimiter("auth_verify", max_requests=15, window_seconds=300))],
)
async def verify_email(body: VerifyEmailBody, db: AsyncSession = Depends(get_db)):
    email = body.email.lower().strip()
    user = await _get_user_by_email(db, email)
    if not user:
        raise HTTPException(status_code=400, detail="Invalid verification code")

    if user.is_verified:
        return {"message": "Email verified"}

    await _consume_otp_code(
        db,
        user_id=user.id,
        purpose="verify_email",
        submitted_code=body.code,
        invalid_msg="Invalid verification code",
        expired_msg="Verification code has expired (valid for 5 minutes). Please request a new code.",
    )
    user.is_verified = True
    await db.commit()

    return {"message": "Email verified"}


# ---------------------------------------------------------------------------
# POST /resend-code
# ---------------------------------------------------------------------------


@router.post(
    "/resend-code",
    dependencies=[Depends(RateLimiter("auth_resend", max_requests=10, window_seconds=300))],
)
async def resend_code(
    body: ResendCodeBody,
    db: AsyncSession = Depends(get_db),
):
    is_valid_email, email_or_err = await validate_email_address(body.email, check_mx=False)
    if not is_valid_email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=email_or_err,
        )
    email = email_or_err

    uniform_response = {
        "message": f"If an eligible account exists for {email}, a 6-digit code has been sent.",
        "email": email,
        "expires_in_seconds": _OTP_EXPIRE_MINUTES * 60,
        "resend_cooldown_seconds": _OTP_RESEND_COOLDOWN_SECONDS,
    }

    user = await _get_user_by_email(db, email)
    if not user:
        return uniform_response

    if user.is_verified and body.purpose == "verify_email":
        return uniform_response

    last_code = await _get_latest_verification_code(
        db, user.id, body.purpose, include_used=True
    )
    if last_code and _to_utc(last_code.created_at) > _now() - timedelta(
        seconds=_OTP_RESEND_COOLDOWN_SECONDS
    ):
        remaining = max(
            1,
            _OTP_RESEND_COOLDOWN_SECONDS
            - int((_now() - _to_utc(last_code.created_at)).total_seconds()),
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Please wait {_format_wait_time(remaining)} before requesting a new code.",
        )

    await _invalidate_unused_codes(db, user.id, body.purpose)
    code = generate_code()
    vc = VerificationCode(
        id=str(uuid.uuid4()),
        user_id=user.id,
        code_hash=hash_code(code),
        purpose=body.purpose,
        expires_at=_now() + timedelta(minutes=_OTP_EXPIRE_MINUTES),
    )
    db.add(vc)
    await db.commit()

    subject_map = {
        "verify_email": "Your Chat with PDF verification code",
        "reset_password": "Your Chat with PDF password reset code",
    }
    body_map = {
        "verify_email": "Thank you for registering with Chat with PDF.",
        "reset_password": "We received a request to reset your Chat with PDF password.",
    }
    delivered = await send_email(
        to=email,
        subject=subject_map[body.purpose],
        body=body_map[body.purpose],
        code=code,
        full_name=user.full_name,
    )
    if not delivered:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Failed to send verification email. Please try again.",
        )

    return uniform_response


# ---------------------------------------------------------------------------
# POST /login
# ---------------------------------------------------------------------------


@router.post(
    "/login",
    dependencies=[Depends(RateLimiter("auth_login", max_requests=15, window_seconds=300))],
)
async def login(
    body: LoginBody,
    response: Response,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    s = get_settings()
    email = body.email.lower().strip()
    user = await _get_user_by_email(db, email)

    # Brute-force protection: 5 failed attempts locks for 15 minutes
    if user and (
        user.failed_login_attempts >= _LOCKOUT_ATTEMPTS
        and user.last_failed_login
        and _to_utc(user.last_failed_login) > _now() - timedelta(minutes=_LOCKOUT_MINUTES)
    ):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Please try again in 15 minutes.",
        )

    if not user:
        await verify_dummy_password_async(body.password)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    password_ok = await verify_password_async(body.password, user.hashed_password)
    if not password_ok:
        user.failed_login_attempts += 1
        user.last_failed_login = _now()
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    if user.failed_login_attempts > 0:
        user.failed_login_attempts = 0
        user.last_failed_login = None
        await db.commit()

    if not user.is_verified:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Please verify your email first",
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Account deactivated",
        )

    access_token = create_access_token(user.id, user.role)
    jti = generate_token_id()
    family_id = generate_token_id()
    refresh_token = create_refresh_token(
        user.id, user.role, jti=jti, family_id=family_id
    )

    expires_at = _now() + timedelta(days=s.refresh_token_days)
    rt = RefreshToken(
        id=str(uuid.uuid4()),
        jti=jti,
        family_id=family_id,
        user_id=user.id,
        token_hash=_sha256(refresh_token),
        expires_at=expires_at,
        revoked=False,
    )
    db.add(rt)
    await db.commit()

    max_age = s.refresh_token_days * 24 * 3600
    _set_refresh_cookie(response, refresh_token, max_age)

    if s.send_login_alert_email:
        login_time = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        user_name = user.full_name or "User"
        email_body = (
            f"A new sign-in to your Chat with PDF account was recorded.\n"
            f"Account: {user.email}\n"
            f"Time: {login_time}\n"
            f"If this was you, no action is needed. If you did not sign in, please reset your password."
        )
        background_tasks.add_task(
            send_email,
            to=user.email,
            subject="New sign-in to your Chat with PDF account",
            body=email_body,
            full_name=user_name,
        )

    return {"access_token": access_token, "token_type": "bearer"}


# ---------------------------------------------------------------------------
# POST /refresh
# ---------------------------------------------------------------------------


@router.post("/refresh")
async def refresh(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    _verify_cookie_origin(request)
    s = get_settings()

    raw_token = request.cookies.get(_COOKIE_NAME)
    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated"
        )

    try:
        payload = decode_token(raw_token, expected_type="refresh")
    except HTTPException:
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token"
        )

    jti = payload.get("jti")
    result = await db.execute(select(RefreshToken).where(RefreshToken.jti == jti))
    stored: Optional[RefreshToken] = result.scalar_one_or_none()

    if not stored:
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid session"
        )

    if not constant_time_equals(_sha256(raw_token), stored.token_hash):
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid session"
        )

    family_id = stored.family_id or stored.id

    # Handle revoked token: distinguish legitimate concurrent multi-tab refresh
    # (within _REFRESH_GRACE_SECONDS) from stolen refresh-token replay.
    if stored.revoked:
        in_grace = (
            stored.replaced_by_jti is not None
            and stored.revoked_at is not None
            and (_now() - _to_utc(stored.revoked_at))
            <= timedelta(seconds=_REFRESH_GRACE_SECONDS)
        )
        if in_grace:
            rep_res = await db.execute(
                select(RefreshToken).where(RefreshToken.jti == stored.replaced_by_jti)
            )
            replacement = rep_res.scalar_one_or_none()
            if (
                replacement
                and not replacement.revoked
                and _to_utc(replacement.expires_at) > _now()
            ):
                u_res = await db.execute(
                    select(User).where(User.id == stored.user_id)
                )
                grace_user = u_res.scalar_one_or_none()
                if grace_user and grace_user.is_active and grace_user.is_verified:
                    # Return a valid access token without clearing the newly rotated cookie
                    return {
                        "access_token": create_access_token(
                            grace_user.id, grace_user.role
                        ),
                        "token_type": "bearer",
                    }

        await _revoke_token_family(db, family_id)
        await db.commit()
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session invalidated",
        )

    if _to_utc(stored.expires_at) < _now():
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired"
        )

    user_res = await db.execute(select(User).where(User.id == stored.user_id))
    user: Optional[User] = user_res.scalar_one_or_none()
    if not user or not user.is_active or not user.is_verified:
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Account unavailable"
        )

    new_jti = generate_token_id()
    stored.revoked = True
    stored.revoked_at = _now()
    stored.replaced_by_jti = new_jti

    new_access_token = create_access_token(user.id, user.role)
    new_refresh_token = create_refresh_token(
        user.id, user.role, jti=new_jti, family_id=family_id
    )

    new_expires_at = _now() + timedelta(days=s.refresh_token_days)
    new_rt = RefreshToken(
        id=str(uuid.uuid4()),
        jti=new_jti,
        family_id=family_id,
        user_id=user.id,
        token_hash=_sha256(new_refresh_token),
        expires_at=new_expires_at,
        revoked=False,
    )
    db.add(new_rt)
    await db.commit()

    max_age = s.refresh_token_days * 24 * 3600
    _set_refresh_cookie(response, new_refresh_token, max_age)

    return {"access_token": new_access_token, "token_type": "bearer"}


# ---------------------------------------------------------------------------
# POST /logout
# ---------------------------------------------------------------------------


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    _verify_cookie_origin(request)
    raw_token = request.cookies.get(_COOKIE_NAME)
    if raw_token:
        try:
            payload = decode_token(raw_token, expected_type="refresh")
            jti = payload.get("jti")
            if jti:
                result = await db.execute(
                    select(RefreshToken).where(RefreshToken.jti == jti)
                )
                stored = result.scalar_one_or_none()
                if stored:
                    await _revoke_token_family(db, stored.family_id or stored.id)
                    await db.commit()
        except Exception:  # noqa: BLE001
            pass

    _clear_refresh_cookie(response)
    return {"message": "Logged out"}


# ---------------------------------------------------------------------------
# GET /me
# ---------------------------------------------------------------------------


@router.get("/me")
async def me(current_user: User = Depends(get_current_user)):
    return {
        "id": current_user.id,
        "email": current_user.email,
        "full_name": current_user.full_name,
        "role": current_user.role,
    }


# ---------------------------------------------------------------------------
# POST /forgot-password
# ---------------------------------------------------------------------------


@router.post(
    "/forgot-password",
    dependencies=[Depends(RateLimiter("auth_forgot", max_requests=10, window_seconds=300))],
)
async def forgot_password(
    body: ForgotPasswordBody,
    db: AsyncSession = Depends(get_db),
):
    is_valid_email, email_or_err = await validate_email_address(body.email, check_mx=False)
    if not is_valid_email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=email_or_err,
        )
    email = email_or_err

    uniform_msg = {
        "message": f"If an account exists for {email}, a 6-digit reset code was sent. It expires in {_OTP_EXPIRE_MINUTES} minutes.",
        "expires_in_seconds": _OTP_EXPIRE_MINUTES * 60,
        "resend_cooldown_seconds": _OTP_RESEND_COOLDOWN_SECONDS,
    }

    user = await _get_user_by_email(db, email)
    if not user:
        return uniform_msg

    last_code = await _get_latest_verification_code(
        db, user.id, "reset_password", include_used=True
    )
    if last_code and _to_utc(last_code.created_at) > _now() - timedelta(
        seconds=_OTP_RESEND_COOLDOWN_SECONDS
    ):
        remaining = max(
            1,
            _OTP_RESEND_COOLDOWN_SECONDS
            - int((_now() - _to_utc(last_code.created_at)).total_seconds()),
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"A reset code was recently sent. Please wait {_format_wait_time(remaining)} before requesting another.",
        )

    await _invalidate_unused_codes(db, user.id, "reset_password")
    code = generate_code()
    vc = VerificationCode(
        id=str(uuid.uuid4()),
        user_id=user.id,
        code_hash=hash_code(code),
        purpose="reset_password",
        expires_at=_now() + timedelta(minutes=_OTP_EXPIRE_MINUTES),
    )
    db.add(vc)
    await db.commit()

    delivered = await send_email(
        to=email,
        subject="Your Chat with PDF password reset code",
        body="We received a request to reset your Chat with PDF password.",
        code=code,
        full_name=user.full_name,
    )
    if not delivered:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Failed to send password reset email. Please try again.",
        )

    return uniform_msg


# ---------------------------------------------------------------------------
# POST /reset-password
# ---------------------------------------------------------------------------


@router.post(
    "/reset-password",
    dependencies=[Depends(RateLimiter("auth_reset", max_requests=10, window_seconds=300))],
)
async def reset_password(body: ResetPasswordBody, db: AsyncSession = Depends(get_db)):
    email = body.email.lower().strip()
    user = await _get_user_by_email(db, email)
    if not user:
        raise HTTPException(status_code=400, detail="Invalid reset code")

    await _consume_otp_code(
        db,
        user_id=user.id,
        purpose="reset_password",
        submitted_code=body.code,
        invalid_msg="Invalid reset code",
        expired_msg="Reset code has expired (valid for 5 minutes). Please request a new code.",
    )

    user.hashed_password = await hash_password_async(body.new_password)
    # Proving ownership of the email reset OTP also verifies the email address
    user.is_verified = True
    user.failed_login_attempts = 0
    user.last_failed_login = None

    await _revoke_all_refresh_tokens(db, user.id)
    await db.commit()

    return {"message": "Password reset successful"}

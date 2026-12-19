from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import (
    ChatMessage,
    Document,
    DocumentChunk,
    RefreshToken,
    User,
    VerificationCode,
    get_db,
)
from app.deps import require_admin
from app.email import send_email

router = APIRouter(prefix="/api/admin", tags=["admin"])


# ── Pydantic schemas ────────────────────────────────────────────────────────


class UserPatchBody(BaseModel):
    is_active: Optional[bool] = None
    role: Optional[Literal["user", "admin"]] = None


class AdminTestEmailBody(BaseModel):
    to: Optional[str] = None


# ── Helpers ─────────────────────────────────────────────────────────────────


async def _doc_count_for(user_id: str, db: AsyncSession) -> int:
    result = await db.execute(
        select(func.count()).select_from(Document).where(Document.user_id == user_id)
    )
    return result.scalar_one()


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _user_dict(user: User, document_count: int) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role,
        "is_active": user.is_active,
        "is_verified": user.is_verified,
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "document_count": int(document_count or 0),
    }


# ── Endpoints ────────────────────────────────────────────────────────────────


@router.get("/users")
async def list_users(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: str = Query("", max_length=120),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    filters = []
    cleaned_search = search.strip()
    if cleaned_search:
        pattern = f"%{_escape_like(cleaned_search)}%"
        filters.append(
            User.email.ilike(pattern, escape="\\")
            | User.full_name.ilike(pattern, escape="\\")
        )

    count_q = select(func.count()).select_from(User)
    if filters:
        count_q = count_q.where(*filters)
    total = (await db.execute(count_q)).scalar_one()

    offset = (page - 1) * page_size
    list_q = (
        select(User, func.count(Document.id).label("doc_count"))
        .outerjoin(Document, Document.user_id == User.id)
        .group_by(User.id)
        .order_by(User.created_at.desc())
        .offset(offset)
        .limit(page_size)
    )
    if filters:
        list_q = list_q.where(*filters)

    rows = (await db.execute(list_q)).all()
    users_out = [_user_dict(u, doc_count) for u, doc_count in rows]
    return {"total": total, "users": users_out}


@router.get("/users/{user_id}")
async def get_user(
    user_id: str,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    user = (
        await db.execute(select(User).where(User.id == user_id))
    ).scalar_one_or_none()
    if not user:
        raise HTTPException(404, "User not found")
    dc = await _doc_count_for(user_id, db)
    return _user_dict(user, dc)


@router.patch("/users/{user_id}")
async def patch_user(
    user_id: str,
    body: UserPatchBody,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    if user_id == admin.id:
        raise HTTPException(400, "Cannot modify your own account")

    user = (
        await db.execute(select(User).where(User.id == user_id))
    ).scalar_one_or_none()
    if not user:
        raise HTTPException(404, "User not found")

    if body.is_active is not None:
        user.is_active = body.is_active
        if not body.is_active:
            await db.execute(
                update(RefreshToken)
                .where(
                    RefreshToken.user_id == user_id,
                    RefreshToken.revoked == False,  # noqa: E712
                )
                .values(revoked=True)
            )

    if body.role is not None:
        user.role = body.role

    await db.commit()
    await db.refresh(user)
    dc = await _doc_count_for(user_id, db)
    return _user_dict(user, dc)


@router.delete("/users/{user_id}", status_code=204)
async def delete_user(
    user_id: str,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    if user_id == admin.id:
        raise HTTPException(400, "Cannot delete your own account")

    user = (
        await db.execute(select(User).where(User.id == user_id))
    ).scalar_one_or_none()
    if not user:
        raise HTTPException(404, "User not found")

    await db.execute(delete(ChatMessage).where(ChatMessage.user_id == user_id))
    await db.execute(delete(DocumentChunk).where(DocumentChunk.user_id == user_id))
    await db.execute(delete(Document).where(Document.user_id == user_id))
    await db.execute(delete(RefreshToken).where(RefreshToken.user_id == user_id))
    await db.execute(delete(VerificationCode).where(VerificationCode.user_id == user_id))
    await db.execute(delete(User).where(User.id == user_id))
    await db.commit()


@router.get("/stats")
async def get_stats(
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    total_users = (await db.execute(select(func.count()).select_from(User))).scalar_one()
    verified_users = (
        await db.execute(
            select(func.count()).select_from(User).where(User.is_verified == True)  # noqa: E712
        )
    ).scalar_one()
    active_users = (
        await db.execute(
            select(func.count()).select_from(User).where(User.is_active == True)  # noqa: E712
        )
    ).scalar_one()
    total_documents = (
        await db.execute(select(func.count()).select_from(Document))
    ).scalar_one()

    return {
        "total_users": total_users,
        "verified_users": verified_users,
        "active_users": active_users,
        "total_documents": total_documents,
    }


@router.post("/test-email")
async def admin_test_email(
    body: AdminTestEmailBody,
    admin: User = Depends(require_admin),
):
    """Admin-only email delivery diagnostic endpoint."""
    s = get_settings()
    target_email = (body.to or admin.email).strip()
    delivered = await send_email(
        to=target_email,
        subject="Chat with PDF — Email Configuration Test",
        body="This is an administrator diagnostic email verifying outbound email delivery.",
        full_name=admin.full_name or "Administrator",
    )
    return {
        "target": target_email,
        "gas_mail_configured": bool(s.gas_mail_url),
        "brevo_configured": bool(s.brevo_api_key),
        "smtp_configured": bool(s.smtp_user and s.smtp_password),
        "resend_configured": bool(s.resend_api_key),
        "delivered": delivered,
    }

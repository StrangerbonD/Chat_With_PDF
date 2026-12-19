from __future__ import annotations

import asyncio
import json
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import run_pdf_agent
from app.config import get_settings
from app.database import ChatMessage, Document, DocumentChunk, User, get_db
from app.deps import get_current_user
from app.pdf_processor import chunk_pages, compute_sha256, extract_text_from_pdf
from app.rag import (
    INSUFFICIENT_INFO,
    embed_chunks,
    embed_query,
    extract_cited_pages,
    generate_answer,
)
from app.rate_limit import RateLimiter
from app.vector_store import build_chunk_rows, delete_document_chunks, query_chunks

router = APIRouter(tags=["main"])

_MAX_QUESTION_CHARS = 4000
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


def _sanitize_filename(raw_name: str) -> str:
    base = os.path.basename(raw_name or "document.pdf")
    cleaned = _CONTROL_CHARS_RE.sub("", base).strip()
    if not cleaned:
        cleaned = "document.pdf"
    if len(cleaned) > 180:
        root, ext = os.path.splitext(cleaned)
        cleaned = root[:170] + (ext or ".pdf")
    return cleaned


# ── Health ───────────────────────────────────────────────────────────────────


@router.get("/api/health")
async def health():
    return {"status": "ok"}


# ── Documents ────────────────────────────────────────────────────────────────

doc_router = APIRouter(prefix="/api/documents", tags=["documents"])


@doc_router.post(
    "/upload",
    dependencies=[Depends(RateLimiter("doc_upload", max_requests=20, window_seconds=600))],
)
async def upload_pdf(
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    settings = get_settings()

    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(400, "Only PDF files are allowed")

    safe_filename = _sanitize_filename(file.filename)

    # Read file content safely in 1 MB chunks to prevent memory exhaustion
    max_bytes = settings.max_file_mb * 1024 * 1024
    content = bytearray()
    chunk_size = 1024 * 1024
    while chunk := await file.read(chunk_size):
        content.extend(chunk)
        if len(content) > max_bytes:
            raise HTTPException(
                413, f"File exceeds maximum size of {settings.max_file_mb} MB"
            )

    pdf_bytes = bytes(content)

    if not pdf_bytes.startswith(b"%PDF"):
        raise HTTPException(400, "File does not appear to be a valid PDF")

    file_hash = compute_sha256(pdf_bytes)
    existing = (
        await db.execute(
            select(Document).where(
                Document.file_hash == file_hash,
                Document.user_id == current_user.id,
            )
        )
    ).scalar_one_or_none()

    if existing:
        return {
            "id": existing.id,
            "document_id": existing.id,
            "filename": existing.filename,
            "total_pages": existing.total_pages,
            "processing_status": "ready",
        }

    # Parse PDF off the asyncio event loop
    pages = await asyncio.to_thread(extract_text_from_pdf, pdf_bytes)

    if len(pages) > settings.max_pages:
        raise HTTPException(
            400, f"PDF exceeds maximum of {settings.max_pages} pages"
        )

    chunks = chunk_pages(pages)
    embeddings = await embed_chunks(chunks)

    doc_id = str(uuid.uuid4())
    doc = Document(
        id=doc_id,
        user_id=current_user.id,
        filename=safe_filename,
        file_hash=file_hash,
        total_pages=len(pages),
        created_at=datetime.now(timezone.utc),
    )
    chunk_rows = build_chunk_rows(doc_id, current_user.id, chunks, embeddings)

    # Atomic persistence: Document + DocumentChunks commit together
    db.add(doc)
    db.add_all(chunk_rows)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        race_existing = (
            await db.execute(
                select(Document).where(
                    Document.file_hash == file_hash,
                    Document.user_id == current_user.id,
                )
            )
        ).scalar_one_or_none()
        if race_existing:
            return {
                "id": race_existing.id,
                "document_id": race_existing.id,
                "filename": race_existing.filename,
                "total_pages": race_existing.total_pages,
                "processing_status": "ready",
            }
        raise

    return {
        "id": doc_id,
        "document_id": doc_id,
        "filename": safe_filename,
        "total_pages": len(pages),
        "processing_status": "ready",
    }


@doc_router.get("")
@doc_router.get("/")
async def list_documents(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    docs = (
        await db.execute(
            select(Document)
            .where(Document.user_id == current_user.id)
            .order_by(Document.created_at.desc())
        )
    ).scalars().all()
    return [
        {
            "id": d.id,
            "filename": d.filename,
            "total_pages": d.total_pages,
            "created_at": d.created_at.isoformat() if d.created_at else None,
        }
        for d in docs
    ]


@doc_router.get("/{document_id}/messages")
async def list_document_messages(
    document_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    doc = (
        await db.execute(
            select(Document).where(
                Document.id == document_id, Document.user_id == current_user.id
            )
        )
    ).scalar_one_or_none()
    if not doc:
        raise HTTPException(404, "Document not found")

    rows = (
        await db.execute(
            select(ChatMessage)
            .where(
                ChatMessage.user_id == current_user.id,
                ChatMessage.document_id == document_id,
            )
            .order_by(ChatMessage.created_at.asc())
        )
    ).scalars().all()

    out = []
    for m in rows:
        try:
            source_pages = json.loads(m.source_pages_json or "[]")
        except json.JSONDecodeError:
            source_pages = []
        try:
            tool_steps = json.loads(m.tool_steps_json or "[]")
        except json.JSONDecodeError:
            tool_steps = []
        out.append(
            {
                "id": m.id,
                "role": m.role,
                "content": m.content,
                "source_pages": source_pages,
                "tool_steps": tool_steps,
                "mode": m.mode,
                "created_at": m.created_at.isoformat() if m.created_at else None,
            }
        )
    return out


@doc_router.delete("/{document_id}/messages", status_code=204)
async def clear_document_messages(
    document_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    doc = (
        await db.execute(
            select(Document).where(
                Document.id == document_id, Document.user_id == current_user.id
            )
        )
    ).scalar_one_or_none()
    if not doc:
        raise HTTPException(404, "Document not found")

    await db.execute(
        delete(ChatMessage).where(
            ChatMessage.document_id == document_id,
            ChatMessage.user_id == current_user.id,
        )
    )
    await db.commit()


@doc_router.delete("/{document_id}", status_code=204)
async def delete_document(
    document_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    doc = (
        await db.execute(
            select(Document).where(
                Document.id == document_id, Document.user_id == current_user.id
            )
        )
    ).scalar_one_or_none()

    if not doc:
        raise HTTPException(404, "Document not found")

    await db.execute(
        delete(ChatMessage).where(
            ChatMessage.document_id == document_id,
            ChatMessage.user_id == current_user.id,
        )
    )
    await delete_document_chunks(db, document_id, user_id=current_user.id)
    await db.execute(
        delete(Document).where(
            Document.id == document_id,
            Document.user_id == current_user.id,
        )
    )
    await db.commit()


# ── Chat ─────────────────────────────────────────────────────────────────────

chat_router = APIRouter(prefix="/api/chat", tags=["chat"])


class HistoryTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., max_length=4000)


class ChatRequest(BaseModel):
    document_id: str = Field(..., min_length=1, max_length=128)
    question: str = Field(..., min_length=1, max_length=_MAX_QUESTION_CHARS)
    history: Optional[list[HistoryTurn]] = None

    @field_validator("question")
    @classmethod
    def validate_question(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Question cannot be empty")
        return cleaned


class AgentChatRequest(BaseModel):
    document_id: Optional[str] = Field(default=None, max_length=128)
    question: str = Field(..., min_length=1, max_length=_MAX_QUESTION_CHARS)
    history: Optional[list[HistoryTurn]] = None

    @field_validator("question")
    @classmethod
    def validate_question(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Question cannot be empty")
        return cleaned


async def _load_recent_history(
    db: AsyncSession,
    user_id: str,
    document_id: Optional[str],
    fallback_history: Optional[list[HistoryTurn]],
) -> list[dict[str, str]]:
    if document_id:
        rows = (
            await db.execute(
                select(ChatMessage)
                .where(
                    ChatMessage.user_id == user_id,
                    ChatMessage.document_id == document_id,
                )
                .order_by(ChatMessage.created_at.desc())
                .limit(6)
            )
        ).scalars().all()
        if rows:
            return [
                {"role": m.role, "content": m.content} for m in reversed(list(rows))
            ]

    if fallback_history:
        return [
            {"role": t.role, "content": t.content}
            for t in fallback_history[-6:]
            if t.content.strip()
        ]
    return []


async def _save_chat_exchange(
    db: AsyncSession,
    *,
    user_id: str,
    document_id: Optional[str],
    question: str,
    answer: str,
    source_pages: list[int],
    tool_steps: list[dict[str, Any]],
    mode: str,
) -> None:
    if not document_id:
        return
    now = datetime.now(timezone.utc)
    user_msg = ChatMessage(
        id=str(uuid.uuid4()),
        user_id=user_id,
        document_id=document_id,
        role="user",
        content=question,
        source_pages_json="[]",
        tool_steps_json="[]",
        mode=mode,
        created_at=now,
    )
    assistant_msg = ChatMessage(
        id=str(uuid.uuid4()),
        user_id=user_id,
        document_id=document_id,
        role="assistant",
        content=answer,
        source_pages_json=json.dumps(source_pages),
        tool_steps_json=json.dumps(tool_steps),
        mode=mode,
        created_at=datetime.now(timezone.utc),
    )
    db.add(user_msg)
    db.add(assistant_msg)
    await db.commit()


@chat_router.post(
    "",
    dependencies=[Depends(RateLimiter("chat_query", max_requests=30, window_seconds=60))],
)
@chat_router.post(
    "/",
    dependencies=[Depends(RateLimiter("chat_query", max_requests=30, window_seconds=60))],
)
async def chat(
    body: ChatRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    doc = (
        await db.execute(
            select(Document).where(
                Document.id == body.document_id,
                Document.user_id == current_user.id,
            )
        )
    ).scalar_one_or_none()
    if not doc:
        raise HTTPException(404, "Document not found")

    recent_history = await _load_recent_history(
        db, current_user.id, body.document_id, body.history
    )

    query_emb = await embed_query(body.question)
    chunks = await query_chunks(
        db, body.document_id, current_user.id, query_emb, n_results=5
    )
    answer = await generate_answer(body.question, chunks, history=recent_history)

    candidate_pages = [int(c["page"]) for c in chunks]
    source_pages = extract_cited_pages(answer, candidate_pages)

    await _save_chat_exchange(
        db,
        user_id=current_user.id,
        document_id=body.document_id,
        question=body.question,
        answer=answer,
        source_pages=source_pages,
        tool_steps=[],
        mode="rag",
    )

    return {"answer": answer, "source_pages": source_pages, "mode": "rag"}


@chat_router.post(
    "/agent",
    dependencies=[Depends(RateLimiter("chat_query", max_requests=30, window_seconds=60))],
)
@chat_router.post(
    "/agent/",
    dependencies=[Depends(RateLimiter("chat_query", max_requests=30, window_seconds=60))],
)
async def chat_agent(
    body: AgentChatRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    target_doc_id = (body.document_id or "").strip() or None
    if target_doc_id:
        doc = (
            await db.execute(
                select(Document).where(
                    Document.id == target_doc_id,
                    Document.user_id == current_user.id,
                )
            )
        ).scalar_one_or_none()
        if not doc:
            raise HTTPException(404, "Document not found")

    recent_history = await _load_recent_history(
        db, current_user.id, target_doc_id, body.history
    )

    result = await run_pdf_agent(
        question=body.question,
        user=current_user,
        db=db,
        active_document_id=target_doc_id,
        history=recent_history,
    )

    await _save_chat_exchange(
        db,
        user_id=current_user.id,
        document_id=target_doc_id,
        question=body.question,
        answer=result.get("answer", INSUFFICIENT_INFO),
        source_pages=result.get("source_pages", []),
        tool_steps=result.get("tool_steps", []),
        mode="agent",
    )

    return result


# ── Register sub-routers on main router ──────────────────────────────────────

router.include_router(doc_router)
router.include_router(chat_router)

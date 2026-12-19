"""
Persistent SQL Vector Store (PostgreSQL / Neon / Supabase & SQLite compatible).

Stores L2-normalized IEEE-754 little-endian float32 embeddings directly inside
the `document_chunks` relational table:
- 100% atomic with `Document` creation and `ON DELETE CASCADE` cleanup.
- Persists permanently on Render Free when connected to Neon/Supabase Postgres.
- Eliminates ~450 MB of ChromaDB/ONNX runtime RAM overhead.
- Uses NumPy SIMD dot-product when installed, with a zero-dependency C `array('f')`
  fallback so production images remain fast and lightweight.
"""
from __future__ import annotations

import asyncio
import logging
import math
import os
from array import array
from typing import Any, Optional

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import Document, DocumentChunk

logger = logging.getLogger(__name__)

try:
    import numpy as _np  # Optional fast path
except ImportError:  # pragma: no cover
    _np = None


def _pack_normalized_f32(vec: list[float]) -> tuple[bytes, int]:
    """L2-normalize *vec* and pack into little-endian IEEE-754 float32 bytes."""
    dim = len(vec)
    if dim == 0:
        return b"", 0

    if _np is not None:
        arr = _np.asarray(vec, dtype=_np.float32)
        norm = float(_np.linalg.norm(arr))
        if norm > 0.0:
            arr = arr / norm
        if arr.dtype.byteorder == ">":
            arr = arr.byteswap().newbyteorder("<")
        return arr.tobytes(), dim

    norm_sq = sum(x * x for x in vec)
    norm = math.sqrt(norm_sq) if norm_sq > 0.0 else 1.0
    buf = array("f", (x / norm for x in vec))
    if buf.itemsize != 4:  # pragma: no cover
        raise RuntimeError("Platform float32 array itemsize is not 4 bytes")
    if os.sys.byteorder == "big":  # pragma: no cover
        buf.byteswap()
    return buf.tobytes(), dim


def _score_chunks_sync(
    rows: list[tuple[int, int, str, bytes, int]],
    query_embedding: list[float],
    n_results: int,
) -> list[dict[str, Any]]:
    """Compute exact cosine similarity against pre-normalized chunk vectors."""
    if not rows or not query_embedding:
        return []

    q_bytes, q_dim = _pack_normalized_f32(query_embedding)
    scored: list[tuple[float, int, int, str]] = []

    if _np is not None:
        q_vec = _np.frombuffer(q_bytes, dtype="<f4")
        for page, chunk_idx, text_val, blob, dim in rows:
            if not blob or dim != q_dim:
                continue
            c_vec = _np.frombuffer(blob, dtype="<f4")
            if c_vec.shape[0] != q_dim:
                continue
            score = float(_np.dot(q_vec, c_vec))
            scored.append((score, page, chunk_idx, text_val))
    else:
        q_arr = array("f")
        q_arr.frombytes(q_bytes)
        if os.sys.byteorder == "big":  # pragma: no cover
            q_arr.byteswap()
        for page, chunk_idx, text_val, blob, dim in rows:
            if not blob or dim != q_dim or len(blob) != q_dim * 4:
                continue
            c_arr = array("f")
            c_arr.frombytes(blob)
            if os.sys.byteorder == "big":  # pragma: no cover
                c_arr.byteswap()
            score = sum(a * b for a, b in zip(q_arr, c_arr))
            scored.append((score, page, chunk_idx, text_val))

    scored.sort(key=lambda item: item[0], reverse=True)
    top = scored[: max(1, n_results)]
    return [
        {"text": text_val, "page": int(page), "score": round(score, 4)}
        for score, page, _, text_val in top
    ]


def build_chunk_rows(
    document_id: str,
    user_id: str,
    chunks: list[dict[str, Any]],
    embeddings: list[list[float]],
) -> list[DocumentChunk]:
    """Build `DocumentChunk` ORM objects ready for atomic transaction commit."""
    if not chunks or not embeddings:
        return []
    if len(chunks) != len(embeddings):
        raise ValueError("Chunks and embeddings length mismatch")

    rows: list[DocumentChunk] = []
    for idx, (chunk, emb) in enumerate(zip(chunks, embeddings)):
        blob, dim = _pack_normalized_f32(emb)
        rows.append(
            DocumentChunk(
                id=f"{document_id}_{idx}",
                document_id=document_id,
                user_id=user_id,
                chunk_index=idx,
                page=int(chunk["page"]),
                text=str(chunk["text"]),
                embedding_blob=blob,
                embedding_dim=dim,
            )
        )
    return rows


async def add_chunks(
    db: AsyncSession,
    document_id: str,
    user_id: str,
    chunks: list[dict[str, Any]],
    embeddings: list[list[float]],
) -> None:
    """Persist chunks and embeddings into `document_chunks`."""
    rows = build_chunk_rows(document_id, user_id, chunks, embeddings)
    if not rows:
        return
    db.add_all(rows)
    await db.commit()


async def query_chunks(
    db: AsyncSession,
    document_id: str,
    user_id: str,
    query_embedding: list[float],
    n_results: int = 5,
) -> list[dict[str, Any]]:
    """Return top *n_results* `{text, page, score}` chunks for a user's document."""
    stmt = (
        select(
            DocumentChunk.page,
            DocumentChunk.chunk_index,
            DocumentChunk.text,
            DocumentChunk.embedding_blob,
            DocumentChunk.embedding_dim,
        )
        .where(
            DocumentChunk.user_id == user_id,
            DocumentChunk.document_id == document_id,
        )
        .order_by(DocumentChunk.page.asc(), DocumentChunk.chunk_index.asc())
    )
    rows = list((await db.execute(stmt)).all())
    if not rows:
        return []
    return await asyncio.to_thread(_score_chunks_sync, rows, query_embedding, n_results)


async def get_chunks_by_page_range(
    db: AsyncSession,
    document_id: str,
    user_id: str,
    start_page: int,
    end_page: int,
    max_chunks: int = 12,
) -> list[dict[str, Any]]:
    """Retrieve stored chunks for an inclusive page range (without loading blobs)."""
    start_p = max(1, int(start_page))
    end_p = max(start_p, int(end_page))
    stmt = (
        select(DocumentChunk.text, DocumentChunk.page)
        .where(
            DocumentChunk.user_id == user_id,
            DocumentChunk.document_id == document_id,
            DocumentChunk.page >= start_p,
            DocumentChunk.page <= end_p,
        )
        .order_by(DocumentChunk.page.asc(), DocumentChunk.chunk_index.asc())
        .limit(max(1, int(max_chunks)))
    )
    rows = (await db.execute(stmt)).all()
    return [{"text": r.text, "page": int(r.page)} for r in rows]


async def get_document_overview_chunks(
    db: AsyncSession,
    document_id: str,
    user_id: str,
    max_chunks: int = 8,
) -> list[dict[str, Any]]:
    """Retrieve evenly sampled chunks across a document for summaries or quizzes."""
    stmt = (
        select(DocumentChunk.text, DocumentChunk.page)
        .where(
            DocumentChunk.user_id == user_id,
            DocumentChunk.document_id == document_id,
        )
        .order_by(DocumentChunk.page.asc(), DocumentChunk.chunk_index.asc())
    )
    rows = list((await db.execute(stmt)).all())
    if not rows:
        return []

    cap = max(1, int(max_chunks))
    if len(rows) <= cap:
        selected = rows
    elif cap == 1:
        selected = [rows[0]]
    else:
        step = (len(rows) - 1) / (cap - 1)
        indices = sorted({round(i * step) for i in range(cap)})
        selected = [rows[i] for i in indices]

    return [{"text": r.text, "page": int(r.page)} for r in selected]


async def delete_document_chunks(
    db: AsyncSession,
    document_id: str,
    user_id: Optional[str] = None,
) -> None:
    """Delete stored chunks for a document (scoped by user_id when supplied)."""
    stmt = delete(DocumentChunk).where(DocumentChunk.document_id == document_id)
    if user_id:
        stmt = stmt.where(DocumentChunk.user_id == user_id)
    await db.execute(stmt)


async def migrate_legacy_chroma_if_needed(session_factory) -> None:
    """
    One-time non-destructive migration from legacy local `./chroma_data` into
    `document_chunks` so pre-existing local PDFs continue working seamlessly.
    """
    settings = get_settings()
    if not settings.chroma_path or not os.path.isdir(settings.chroma_path):
        return

    async with session_factory() as session:
        doc_count = (
            await session.execute(select(func.count()).select_from(Document))
        ).scalar_one()
        if doc_count == 0:
            return
        chunk_count = (
            await session.execute(select(func.count()).select_from(DocumentChunk))
        ).scalar_one()
        if chunk_count > 0:
            return

        docs = (await session.execute(select(Document))).scalars().all()
        valid_docs = {d.id: d.user_id for d in docs}

    try:
        import chromadb  # Optional legacy import only if installed locally
    except ImportError:
        return

    def _read_legacy() -> list[tuple[str, str, int, int, str, list[float]]]:
        client = chromadb.PersistentClient(path=settings.chroma_path)
        col = client.get_or_create_collection("documents")
        data = col.get(include=["documents", "metadatas", "embeddings"])
        ids = data.get("ids") or []
        texts = data.get("documents") or []
        metas = data.get("metadatas") or []
        embs = data.get("embeddings")
        if embs is None:
            return []
        extracted: list[tuple[str, str, int, int, str, list[float]]] = []
        for cid, txt, meta, emb in zip(ids, texts, metas, embs):
            if not meta or not txt or emb is None:
                continue
            doc_id = str(meta.get("document_id", ""))
            if doc_id not in valid_docs:
                continue
            uid = str(meta.get("user_id") or valid_docs[doc_id])
            page = int(meta.get("page", 1))
            if "chunk_index" in meta:
                cidx = int(meta["chunk_index"])
            else:
                try:
                    cidx = int(str(cid).rsplit("_", 1)[-1])
                except ValueError:
                    cidx = 0
            extracted.append((doc_id, uid, cidx, page, str(txt), list(emb)))
        return extracted

    try:
        legacy_items = await asyncio.to_thread(_read_legacy)
        if not legacy_items:
            return
        async with session_factory() as session:
            for doc_id, uid, cidx, page, txt, emb in legacy_items:
                blob, dim = _pack_normalized_f32(emb)
                session.add(
                    DocumentChunk(
                        id=f"{doc_id}_{cidx}",
                        document_id=doc_id,
                        user_id=uid,
                        chunk_index=cidx,
                        page=page,
                        text=txt,
                        embedding_blob=blob,
                        embedding_dim=dim,
                    )
                )
            await session.commit()
            logger.info(
                "Migrated %d legacy ChromaDB chunks into SQL document_chunks.",
                len(legacy_items),
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Legacy ChromaDB migration skipped: %s", exc)

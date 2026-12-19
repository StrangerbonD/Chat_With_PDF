from __future__ import annotations

import hashlib
import re
import fitz  # PyMuPDF
from fastapi import HTTPException

MAX_CHUNK_CHARS = 2800
OVERLAP_CHARS = 450
CROSS_PAGE_OVERLAP_CHARS = 300


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def extract_text_from_pdf(pdf_bytes: bytes) -> list[dict]:
    """
    Extract text page-by-page from *pdf_bytes* in memory using PyMuPDF.
    Safely rejects encrypted, password-protected, malformed, or scanned PDFs
    with clean HTTP 400 errors instead of unhandled server exceptions.
    """
    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception:  # noqa: BLE001
        raise HTTPException(
            status_code=400,
            detail="Invalid or corrupted PDF file.",
        )

    try:
        if doc.is_encrypted or doc.needs_pass:
            raise HTTPException(
                status_code=400,
                detail="Password-protected or encrypted PDFs are not supported.",
            )

        pages: list[dict] = []
        for i, page in enumerate(doc):
            text = page.get_text("text") or ""
            # Normalize excessive blank lines while keeping paragraph breaks
            cleaned = re.sub(r"\n{3,}", "\n\n", text).strip()
            pages.append({"page": i + 1, "text": cleaned})
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001
        raise HTTPException(
            status_code=400,
            detail="Unable to extract text from this PDF file.",
        )
    finally:
        doc.close()

    total_text = "".join(p["text"] for p in pages).strip()
    if not total_text:
        raise HTTPException(
            status_code=400,
            detail="PDF contains no extractable text. Scanned PDFs are not supported.",
        )
    return pages


# Backward-compatible alias
extract_text_with_temp_file = extract_text_from_pdf


def _find_clean_break(text: str, start: int, target_end: int) -> int:
    """Find a paragraph, sentence, or word boundary near *target_end*."""
    if target_end >= len(text):
        return len(text)

    min_break = start + max(400, (target_end - start) // 2)
    window = text[min_break:target_end]

    for sep in ("\n\n", ".\n", ". ", "? ", "! ", "\n", " "):
        pos = window.rfind(sep)
        if pos != -1:
            return min_break + pos + len(sep)

    return target_end


def _tail_at_word_boundary(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text.strip()
    tail = text[-max_chars:]
    space_idx = tail.find(" ")
    if 0 < space_idx < len(tail) // 2:
        tail = tail[space_idx + 1 :]
    return tail.strip()


def chunk_pages(pages: list[dict]) -> list[dict]:
    """
    Split extracted pages into overlapping semantic chunks:
    - Respects paragraph, sentence, and word boundaries (no mid-word slicing).
    - Carries a short cross-page tail so sentences spanning page breaks stay intact.
    - Preserves primary 1-based page number on every chunk.
    """
    chunks: list[dict] = []
    prev_page_tail = ""
    prev_page_num = 0

    for p in pages:
        raw_text = (p.get("text") or "").strip()
        page_num = int(p["page"])
        if not raw_text:
            continue

        if prev_page_tail and prev_page_num == page_num - 1:
            working_text = f"{prev_page_tail}\n{raw_text}"
        else:
            working_text = raw_text

        prev_page_tail = _tail_at_word_boundary(raw_text, CROSS_PAGE_OVERLAP_CHARS)
        prev_page_num = page_num

        if len(working_text) <= MAX_CHUNK_CHARS:
            chunks.append({"text": working_text, "page": page_num})
            continue

        start = 0
        text_len = len(working_text)
        while start < text_len:
            raw_end = min(start + MAX_CHUNK_CHARS, text_len)
            end = _find_clean_break(working_text, start, raw_end)
            if end <= start:
                end = raw_end

            piece = working_text[start:end].strip()
            if piece:
                chunks.append({"text": piece, "page": page_num})

            if end >= text_len:
                break

            next_start = max(start + 1, end - OVERLAP_CHARS)
            # Align overlap start to the next whitespace boundary when possible
            ws = working_text.find(" ", next_start, min(next_start + 80, end))
            start = (ws + 1) if ws != -1 else next_start

    return chunks

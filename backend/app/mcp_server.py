"""
Model Context Protocol (MCP) Server for Chat with PDF.

Supports two standard transports:
1. Streamable HTTP JSON-RPC 2.0 mounted on FastAPI:
   - GET  /mcp/info  (server metadata & tool catalog)
   - POST /mcp       (JSON-RPC 2.0 endpoint; Bearer JWT required for user data)
2. Local stdio JSON-RPC 2.0 for Claude Desktop / Cursor / VS Code / Antigravity:
   - python -m app.mcp_server --email user@example.com
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from typing import Any, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import run_pdf_agent
from app.database import (
    AsyncSessionLocal,
    Document,
    User,
    create_tables,
    engine,
    get_db,
)
from app.rag import embed_query, extract_cited_pages, generate_answer
from app.rate_limit import RateLimiter
from app.security import decode_token
from app.vector_store import (
    get_chunks_by_page_range,
    get_document_overview_chunks,
    query_chunks,
)

logger = logging.getLogger(__name__)

MCP_PROTOCOL_VERSION = "2025-03-26"
MAX_MCP_BATCH_SIZE = 10
SERVER_INFO = {
    "name": "chat-with-pdf-mcp",
    "version": "1.1.0",
}

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_documents",
        "description": "List all PDF documents uploaded by the authenticated user.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "search_pdf",
        "description": "Run semantic vector search inside one of the user's uploaded PDFs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "document_id": {
                    "type": "string",
                    "description": "ID of the uploaded PDF document.",
                },
                "query": {
                    "type": "string",
                    "description": "Search query in English.",
                },
                "n_results": {
                    "type": "integer",
                    "description": "Number of top chunks to return (1-8, default 5).",
                    "default": 5,
                },
            },
            "required": ["document_id", "query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "read_pdf_pages",
        "description": "Read extracted text from an inclusive page range (max 15 pages per call) of an uploaded PDF.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "document_id": {
                    "type": "string",
                    "description": "ID of the uploaded PDF document.",
                },
                "start_page": {
                    "type": "integer",
                    "description": "1-based start page number.",
                },
                "end_page": {
                    "type": "integer",
                    "description": "1-based end page number (inclusive).",
                },
            },
            "required": ["document_id", "start_page", "end_page"],
            "additionalProperties": False,
        },
    },
    {
        "name": "ask_pdf",
        "description": "Ask a grounded RAG question over a specific PDF and receive an English answer with page citations.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "document_id": {
                    "type": "string",
                    "description": "ID of the uploaded PDF document.",
                },
                "question": {
                    "type": "string",
                    "description": "Question to answer strictly from the PDF.",
                },
            },
            "required": ["document_id", "question"],
            "additionalProperties": False,
        },
    },
    {
        "name": "agent_ask_pdf",
        "description": "Run the multi-step Gemini PDF AI Agent (supports page ranges, summaries, quizzes, and multi-PDF comparison).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "question": {
                    "type": "string",
                    "description": "User instruction or question for the PDF agent.",
                },
                "document_id": {
                    "type": "string",
                    "description": "Optional active document_id to focus on.",
                },
            },
            "required": ["question"],
            "additionalProperties": False,
        },
    },
]

MCP_RESOURCE_TEMPLATES: list[dict[str, Any]] = [
    {
        "uriTemplate": "pdf://documents/{document_id}",
        "name": "PDF Document Overview",
        "description": "Metadata and sampled passages for a specific uploaded PDF document.",
        "mimeType": "application/json",
    }
]


def _safe_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(low, min(high, parsed))


def _jsonrpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": code, "message": message},
    }


def _tool_text(payload: Any, is_error: bool = False) -> dict[str, Any]:
    text = payload if isinstance(payload, str) else json.dumps(payload, indent=2)
    return {
        "content": [{"type": "text", "text": text}],
        "isError": is_error,
    }


async def _get_user_doc(
    db: AsyncSession, user_id: str, document_id: str
) -> Optional[Document]:
    res = await db.execute(
        select(Document).where(
            Document.id == document_id,
            Document.user_id == user_id,
        )
    )
    return res.scalar_one_or_none()


async def _call_mcp_tool(
    name: str,
    arguments: dict[str, Any],
    user: User,
    db: AsyncSession,
) -> dict[str, Any]:
    if name == "list_documents":
        res = await db.execute(
            select(Document)
            .where(Document.user_id == user.id)
            .order_by(Document.created_at.desc())
        )
        docs = res.scalars().all()
        return _tool_text(
            {
                "count": len(docs),
                "documents": [
                    {
                        "document_id": d.id,
                        "filename": d.filename,
                        "total_pages": d.total_pages,
                        "created_at": d.created_at.isoformat() if d.created_at else None,
                    }
                    for d in docs
                ],
            }
        )

    if name == "search_pdf":
        doc_id = str(arguments.get("document_id", "")).strip()
        query = str(arguments.get("query", "")).strip()[:2000]
        n_results = _safe_int(arguments.get("n_results", 5), 5, 1, 8)
        if not doc_id or not query:
            return _tool_text(
                "Both 'document_id' and 'query' are required.", is_error=True
            )

        doc = await _get_user_doc(db, user.id, doc_id)
        if not doc:
            return _tool_text(
                f"Document '{doc_id}' not found for user.", is_error=True
            )

        query_emb = await embed_query(query)
        chunks = await query_chunks(
            db, doc.id, user.id, query_emb, n_results=n_results
        )
        return _tool_text(
            {
                "document_id": doc.id,
                "filename": doc.filename,
                "query": query,
                "matches": chunks,
            }
        )

    if name == "read_pdf_pages":
        doc_id = str(arguments.get("document_id", "")).strip()
        if not doc_id:
            return _tool_text("'document_id' is required.", is_error=True)

        doc = await _get_user_doc(db, user.id, doc_id)
        if not doc:
            return _tool_text(
                f"Document '{doc_id}' not found for user.", is_error=True
            )

        max_page = max(1, doc.total_pages or 1000)
        start_page = _safe_int(arguments.get("start_page", 1), 1, 1, max_page)
        end_page = _safe_int(
            arguments.get("end_page", start_page),
            start_page,
            start_page,
            min(max_page, start_page + 14),
        )
        chunks = await get_chunks_by_page_range(
            db, doc.id, user.id, start_page, end_page, max_chunks=15
        )
        return _tool_text(
            {
                "document_id": doc.id,
                "filename": doc.filename,
                "start_page": start_page,
                "end_page": end_page,
                "passages": chunks,
            }
        )

    if name == "ask_pdf":
        doc_id = str(arguments.get("document_id", "")).strip()
        question = str(arguments.get("question", "")).strip()[:4000]
        if not doc_id or not question:
            return _tool_text(
                "Both 'document_id' and 'question' are required.", is_error=True
            )

        doc = await _get_user_doc(db, user.id, doc_id)
        if not doc:
            return _tool_text(
                f"Document '{doc_id}' not found for user.", is_error=True
            )

        query_emb = await embed_query(question)
        chunks = await query_chunks(db, doc.id, user.id, query_emb, n_results=5)
        answer = await generate_answer(question, chunks)
        pages = extract_cited_pages(answer, [int(c["page"]) for c in chunks])
        return _tool_text(
            {
                "document_id": doc.id,
                "filename": doc.filename,
                "answer": answer,
                "source_pages": pages,
            }
        )

    if name == "agent_ask_pdf":
        question = str(arguments.get("question", "")).strip()[:4000]
        doc_id = arguments.get("document_id")
        if not question:
            return _tool_text("'question' is required.", is_error=True)

        result = await run_pdf_agent(
            question=question,
            user=user,
            db=db,
            active_document_id=str(doc_id).strip() if doc_id else None,
        )
        return _tool_text(result)

    return _tool_text(f"Unknown MCP tool: {name}", is_error=True)


async def handle_mcp_request(
    payload: dict[str, Any],
    user: Optional[User],
    db: AsyncSession,
) -> Optional[dict[str, Any]]:
    """Process a single MCP JSON-RPC 2.0 request. Returns None for notifications."""
    if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
        return _jsonrpc_error(None, -32600, "Invalid JSON-RPC 2.0 request")

    req_id = payload.get("id")
    method = payload.get("method")
    params = payload.get("params") or {}

    if not isinstance(method, str):
        return _jsonrpc_error(req_id, -32600, "Missing or invalid method")

    if method == "notifications/initialized" or (
        req_id is None and method.startswith("notifications/")
    ):
        return None

    if method == "ping":
        return _jsonrpc_result(req_id, {})

    if method == "initialize":
        client_version = params.get("protocolVersion") or MCP_PROTOCOL_VERSION
        return _jsonrpc_result(
            req_id,
            {
                "protocolVersion": (
                    client_version
                    if isinstance(client_version, str)
                    else MCP_PROTOCOL_VERSION
                ),
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"subscribe": False, "listChanged": False},
                },
                "serverInfo": SERVER_INFO,
            },
        )

    if method == "tools/list":
        return _jsonrpc_result(req_id, {"tools": MCP_TOOLS})

    if method == "resources/templates/list":
        return _jsonrpc_result(req_id, {"resourceTemplates": MCP_RESOURCE_TEMPLATES})

    if user is None:
        return _jsonrpc_error(
            req_id,
            -32001,
            "Authentication required. Pass 'Authorization: Bearer <access_token>' header.",
        )

    if method == "tools/call":
        tool_name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(tool_name, str) or not isinstance(arguments, dict):
            return _jsonrpc_error(req_id, -32602, "Invalid params for tools/call")
        try:
            result = await _call_mcp_tool(tool_name, arguments, user=user, db=db)
            return _jsonrpc_result(req_id, result)
        except HTTPException as exc:
            return _jsonrpc_result(
                req_id, _tool_text(f"Tool error ({exc.status_code}): {exc.detail}", is_error=True)
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("MCP tool '%s' failed: %s", tool_name, exc)
            return _jsonrpc_result(
                req_id,
                _tool_text("Internal tool execution error.", is_error=True),
            )

    if method == "resources/list":
        res = await db.execute(
            select(Document)
            .where(Document.user_id == user.id)
            .order_by(Document.created_at.desc())
        )
        docs = res.scalars().all()
        resources = [
            {
                "uri": "pdf://documents",
                "name": "Uploaded PDF Catalog",
                "description": "JSON list of all PDF documents uploaded by the authenticated user.",
                "mimeType": "application/json",
            }
        ]
        for d in docs:
            resources.append(
                {
                    "uri": f"pdf://documents/{d.id}",
                    "name": d.filename,
                    "description": f"PDF document ({d.total_pages} pages)",
                    "mimeType": "application/json",
                }
            )
        return _jsonrpc_result(req_id, {"resources": resources})

    if method == "resources/read":
        uri = str(params.get("uri", "")).strip()
        if uri == "pdf://documents":
            res = await db.execute(
                select(Document)
                .where(Document.user_id == user.id)
                .order_by(Document.created_at.desc())
            )
            docs = res.scalars().all()
            data = [
                {
                    "document_id": d.id,
                    "filename": d.filename,
                    "total_pages": d.total_pages,
                    "created_at": d.created_at.isoformat() if d.created_at else None,
                }
                for d in docs
            ]
            return _jsonrpc_result(
                req_id,
                {
                    "contents": [
                        {
                            "uri": uri,
                            "mimeType": "application/json",
                            "text": json.dumps(data, indent=2),
                        }
                    ]
                },
            )

        if uri.startswith("pdf://documents/"):
            doc_id = uri[len("pdf://documents/") :].strip()
            doc = await _get_user_doc(db, user.id, doc_id)
            if not doc:
                return _jsonrpc_error(req_id, -32002, f"Resource not found: {uri}")
            chunks = await get_document_overview_chunks(
                db, doc.id, user.id, max_chunks=8
            )
            data = {
                "document_id": doc.id,
                "filename": doc.filename,
                "total_pages": doc.total_pages,
                "overview_passages": chunks,
            }
            return _jsonrpc_result(
                req_id,
                {
                    "contents": [
                        {
                            "uri": uri,
                            "mimeType": "application/json",
                            "text": json.dumps(data, indent=2),
                        }
                    ]
                },
            )

        return _jsonrpc_error(req_id, -32002, f"Unknown resource URI: {uri}")

    return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")


# ---------------------------------------------------------------------------
# FastAPI Streamable HTTP Router (/mcp and /mcp/info)
# ---------------------------------------------------------------------------

mcp_router = APIRouter(tags=["mcp"])


async def _resolve_optional_user(
    authorization: Optional[str], db: AsyncSession
) -> Optional[User]:
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    token = authorization[7:].strip()
    if not token:
        return None
    try:
        payload = decode_token(token, expected_type="access")
        user_id = payload.get("sub")
        if not user_id:
            return None
        res = await db.execute(select(User).where(User.id == user_id))
        user = res.scalar_one_or_none()
        if user and user.is_active and user.is_verified:
            return user
    except HTTPException:
        return None
    return None


@mcp_router.get("/mcp/info")
async def mcp_info():
    """Public metadata for discovering this MCP server."""
    return {
        "server": SERVER_INFO,
        "protocol_version": MCP_PROTOCOL_VERSION,
        "transport": "streamable-http",
        "endpoint": "/mcp",
        "auth": "Bearer JWT access token (obtained from POST /api/auth/login)",
        "tools": [t["name"] for t in MCP_TOOLS],
        "resource_templates": [rt["uriTemplate"] for rt in MCP_RESOURCE_TEMPLATES],
    }


@mcp_router.post(
    "/mcp",
    dependencies=[Depends(RateLimiter("mcp_http", max_requests=60, window_seconds=60))],
)
async def mcp_http_endpoint(
    request: Request,
    authorization: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    """Streamable HTTP JSON-RPC 2.0 endpoint for MCP clients."""
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return _jsonrpc_error(None, -32700, "Parse error: invalid JSON")

    user = await _resolve_optional_user(authorization, db)

    if isinstance(body, list):
        if not body:
            return _jsonrpc_error(None, -32600, "Empty JSON-RPC batch")
        if len(body) > MAX_MCP_BATCH_SIZE:
            return _jsonrpc_error(
                None,
                -32600,
                f"Batch exceeds maximum of {MAX_MCP_BATCH_SIZE} requests",
            )
        responses = []
        for item in body:
            res = await handle_mcp_request(item, user=user, db=db)
            if res is not None:
                responses.append(res)
        if not responses:
            return Response(status_code=202)
        return responses

    res = await handle_mcp_request(body, user=user, db=db)
    if res is None:
        return Response(status_code=202)
    return res


# ---------------------------------------------------------------------------
# Local stdio Transport: python -m app.mcp_server --email <user_email>
# ---------------------------------------------------------------------------


async def _resolve_stdio_user(email: Optional[str]) -> Optional[User]:
    async with AsyncSessionLocal() as session:
        if email:
            res = await session.execute(
                select(User).where(
                    User.email == email.strip().lower(),
                    User.is_active == True,  # noqa: E712
                    User.is_verified == True,  # noqa: E712
                )
            )
            return res.scalar_one_or_none()

        # Prefer a verified standard user before falling back to admin
        res = await session.execute(
            select(User)
            .where(
                User.is_active == True,  # noqa: E712
                User.is_verified == True,  # noqa: E712
            )
            .order_by((User.role == "admin").asc(), User.created_at.asc())
        )
        return res.scalars().first()


async def _run_stdio_loop(user_email: Optional[str]) -> None:
    logging.basicConfig(
        level=logging.WARNING,
        stream=sys.stderr,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    await create_tables(engine)
    user = await _resolve_stdio_user(user_email)
    if not user:
        sys.stderr.write("chat-with-pdf-mcp: no verified active user found in database.\n")
        sys.stderr.flush()

    loop = asyncio.get_running_loop()
    while True:
        line = await loop.run_in_executor(None, sys.stdin.readline)
        if not line:
            break
        raw = line.strip()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            resp = _jsonrpc_error(None, -32700, "Parse error")
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
            continue

        async with AsyncSessionLocal() as db:
            active_user = user or await _resolve_stdio_user(user_email)
            resp = await handle_mcp_request(payload, user=active_user, db=db)

        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Chat with PDF MCP stdio server")
    parser.add_argument(
        "--email",
        type=str,
        default=None,
        help="Verified user email to scope local stdio PDF access.",
    )
    args = parser.parse_args()
    asyncio.run(_run_stdio_loop(args.email))

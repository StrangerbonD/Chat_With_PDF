from __future__ import annotations

import os
import tempfile
import unittest
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import patch

import fitz
import httpx
from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

# Configure deterministic test environment before importing app modules
_BOOT_FD, _BOOT_DB = tempfile.mkstemp(suffix="_boot_chat_pdf.db")
os.close(_BOOT_FD)

os.environ["GEMINI_API_KEY"] = "test-gemini-api-key-not-real"
os.environ["JWT_SECRET"] = "test_super_secret_jwt_key_at_least_32_characters_long"
os.environ["ENVIRONMENT"] = "development"
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_BOOT_DB}"
os.environ["FRONTEND_ORIGIN"] = "http://localhost:5173"
os.environ["ADMIN_EMAIL"] = "admin@test.local"
os.environ["ADMIN_PASSWORD"] = "AdminPass123"

from app.config import get_settings  # noqa: E402

get_settings.cache_clear()

from app import database as db_module  # noqa: E402
from app.database import (  # noqa: E402
    DocumentChunk,
    RefreshToken,
    User,
    VerificationCode,
    create_tables,
    get_db,
    make_engine,
    normalize_database_url,
)
from app.main import app, seed_admin  # noqa: E402
from app.rag import generate_answer  # noqa: E402
from app.rate_limit import reset_rate_limits  # noqa: E402
from app.security import generate_code, hash_code  # noqa: E402


def _make_sample_pdf_bytes() -> bytes:
    doc = fitz.open()
    p1 = doc.new_page()
    p1.insert_text(
        (72, 72),
        "Page 1 Overview: Project Aurora was founded in 2021 to study renewable microgrids.",
    )
    p2 = doc.new_page()
    p2.insert_text(
        (72, 72),
        "Page 2 Architecture: The chief architect of Project Aurora is Dr. Elena Vance, who designed the solar storage controller.",
    )
    p3 = doc.new_page()
    p3.insert_text(
        (72, 72),
        "Page 3 Financials: Annual operating budget reached 4.2 million USD with 99.4 percent uptime.",
    )
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


@asynccontextmanager
async def _harness():
    reset_rate_limits()
    fd, db_file = tempfile.mkstemp(suffix="_case.db")
    os.close(fd)
    eng = make_engine(f"sqlite+aiosqlite:///{db_file}")
    session_maker = async_sessionmaker(
        bind=eng, class_=AsyncSession, expire_on_commit=False
    )
    await create_tables(eng)

    async def _override_get_db():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    sent_emails: list[dict[str, Any]] = []

    async def _fake_send_email(
        to: str,
        subject: str,
        body: str,
        code: str | None = None,
        full_name: str | None = None,
    ) -> bool:
        sent_emails.append(
            {
                "to": to,
                "subject": subject,
                "body": body,
                "code": code,
                "full_name": full_name,
            }
        )
        return True

    async def _fake_validate_email(raw: str, check_mx: bool = True):
        return True, raw.strip().lower()

    with (
        patch.object(db_module, "AsyncSessionLocal", session_maker),
        patch("app.main.AsyncSessionLocal", session_maker),
        patch("app.routes_auth.send_email", _fake_send_email),
        patch("app.routes_admin.send_email", _fake_send_email),
        patch("app.agent.send_email", _fake_send_email),
        patch("app.routes_auth.validate_email_address", _fake_validate_email),
    ):
        await seed_admin()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://localhost:8000"
        ) as client:
            try:
                yield client, session_maker, sent_emails
            finally:
                app.dependency_overrides.clear()
                await eng.dispose()
                if os.path.exists(db_file):
                    try:
                        os.remove(db_file)
                    except OSError:
                        pass


class ProductionReadinessTests(unittest.IsolatedAsyncioTestCase):
    def test_postgres_url_normalization_for_neon_and_supabase(self):
        neon_url = (
            "postgres://neondb_owner:secret@ep-cool-sky.us-east-2.aws.neon.tech/neondb"
            "?sslmode=require&channel_binding=require"
        )
        norm_url, args = normalize_database_url(neon_url)
        self.assertEqual(
            norm_url,
            "postgresql+asyncpg://neondb_owner:secret@ep-cool-sky.us-east-2.aws.neon.tech/neondb",
        )
        self.assertEqual(args["statement_cache_size"], 0)
        self.assertEqual(args["ssl"], "require")

        supa_url = (
            "postgresql://postgres.projref:pass@aws-0-ap-south-1.pooler.supabase.com:6543/postgres"
            "?pgbouncer=true"
        )
        norm_supa, supa_args = normalize_database_url(supa_url)
        self.assertTrue(norm_supa.startswith("postgresql+asyncpg://"))
        self.assertNotIn("pgbouncer", norm_supa)
        self.assertEqual(supa_args["statement_cache_size"], 0)
        self.assertEqual(supa_args["ssl"], "require")

    async def test_health_security_headers_strict_cors_and_removed_test_email(self):
        async with _harness() as (client, _, _):
            res = await client.get("/api/health")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json(), {"status": "ok"})
            self.assertEqual(res.headers.get("x-content-type-options"), "nosniff")
            self.assertEqual(res.headers.get("x-frame-options"), "DENY")

            ok_cors = await client.options(
                "/api/auth/refresh",
                headers={
                    "Origin": "http://localhost:5173",
                    "Access-Control-Request-Method": "POST",
                },
            )
            self.assertEqual(
                ok_cors.headers.get("access-control-allow-origin"),
                "http://localhost:5173",
            )

            evil_cors = await client.options(
                "/api/auth/refresh",
                headers={
                    "Origin": "https://evil-attacker.com",
                    "Access-Control-Request-Method": "POST",
                },
            )
            self.assertIsNone(evil_cors.headers.get("access-control-allow-origin"))

            removed = await client.get("/api/auth/test-email")
            self.assertEqual(removed.status_code, 404)

    async def test_auth_lifecycle_otp_limits_csrf_and_concurrent_refresh_grace(self):
        async with _harness() as (client, session_maker, sent_emails):
            reg = await client.post(
                "/api/auth/register",
                json={
                    "full_name": "Alice Tester",
                    "email": "alice@example.com",
                    "password": "Password123",
                },
            )
            self.assertEqual(reg.status_code, 201)
            reg_data = reg.json()
            self.assertEqual(reg_data["expires_in_seconds"], 300)
            self.assertEqual(reg_data["resend_cooldown_seconds"], 60)
            self.assertEqual(len(sent_emails), 1)
            first_otp = sent_emails[-1]["code"]
            self.assertEqual(len(first_otp), 6)

            bad_purpose = await client.post(
                "/api/auth/resend-code",
                json={"email": "alice@example.com", "purpose": "bypass_spam_1"},
            )
            self.assertEqual(bad_purpose.status_code, 422)

            unverified_login = await client.post(
                "/api/auth/login",
                json={"email": "alice@example.com", "password": "Password123"},
            )
            self.assertEqual(unverified_login.status_code, 401)
            self.assertIn(
                "verify your email", unverified_login.json()["detail"].lower()
            )

            last_wrong = None
            for _ in range(5):
                last_wrong = await client.post(
                    "/api/auth/verify-email",
                    json={"email": "alice@example.com", "code": "000000"},
                )
                self.assertEqual(last_wrong.status_code, 400)
            self.assertIn(
                "too many invalid attempts", last_wrong.json()["detail"].lower()
            )

            locked_otp = await client.post(
                "/api/auth/verify-email",
                json={"email": "alice@example.com", "code": first_otp},
            )
            self.assertEqual(locked_otp.status_code, 400)

            fresh_code = generate_code()
            async with session_maker() as db:
                user = (
                    await db.execute(
                        select(User).where(User.email == "alice@example.com")
                    )
                ).scalar_one()
                db.add(
                    VerificationCode(
                        user_id=user.id,
                        code_hash=hash_code(fresh_code),
                        purpose="verify_email",
                        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
                    )
                )
                await db.commit()

            ver_ok = await client.post(
                "/api/auth/verify-email",
                json={"email": "alice@example.com", "code": fresh_code},
            )
            self.assertEqual(ver_ok.status_code, 200)

            login_res = await client.post(
                "/api/auth/login",
                json={"email": "alice@example.com", "password": "Password123"},
            )
            self.assertEqual(login_res.status_code, 200)
            old_refresh_cookie = login_res.cookies.get("refresh_token")
            self.assertTrue(old_refresh_cookie)

            # Cross-origin CSRF refresh blocked with 403
            csrf_res = await client.post(
                "/api/auth/refresh",
                headers={"Origin": "https://evil-attacker.com"},
            )
            self.assertEqual(csrf_res.status_code, 403)

            # First refresh rotates cookie
            ref1 = await client.post(
                "/api/auth/refresh",
                headers={"Origin": "http://localhost:5173"},
            )
            self.assertEqual(ref1.status_code, 200)
            rotated_cookie = ref1.cookies.get("refresh_token")
            self.assertNotEqual(rotated_cookie, old_refresh_cookie)

            # Concurrent StrictMode / multi-tab refresh within 15s grace window succeeds
            client.cookies.clear()
            client.cookies.set("refresh_token", old_refresh_cookie, path="/api/auth")
            ref2 = await client.post(
                "/api/auth/refresh",
                headers={"Origin": "http://localhost:5173"},
            )
            self.assertEqual(ref2.status_code, 200)
            self.assertIn("access_token", ref2.json())

            # Newly rotated cookie remains active (not wiped by false reuse detection)
            client.cookies.clear()
            client.cookies.set("refresh_token", rotated_cookie, path="/api/auth")
            ref3 = await client.post(
                "/api/auth/refresh",
                headers={"Origin": "http://localhost:5173"},
            )
            self.assertEqual(ref3.status_code, 200)

            # Replay outside 15s grace window invalidates the token family
            async with session_maker() as db:
                await db.execute(
                    update(RefreshToken).values(
                        revoked_at=datetime.now(timezone.utc) - timedelta(seconds=60)
                    )
                )
                await db.commit()

            client.cookies.clear()
            client.cookies.set("refresh_token", old_refresh_cookie, path="/api/auth")
            replay_res = await client.post(
                "/api/auth/refresh",
                headers={"Origin": "http://localhost:5173"},
            )
            self.assertEqual(replay_res.status_code, 401)
            self.assertEqual(replay_res.json()["detail"], "Session invalidated")

    async def test_rag_propagates_429_instead_of_false_insufficient_info(self):
        class _QuotaErrorClient:
            class aio:
                class models:
                    @staticmethod
                    async def generate_content(*args, **kwargs):
                        raise RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded")

        with patch("app.rag.get_genai_client", return_value=_QuotaErrorClient()):
            with self.assertRaises(HTTPException) as ctx:
                await generate_answer(
                    "What is this PDF about?",
                    [{"page": 1, "text": "Sample context text"}],
                )
            self.assertEqual(ctx.exception.status_code, 429)

    async def test_pdf_upload_vectors_persisted_chat_and_agent_guards(self):
        async with _harness() as (client, session_maker, sent_emails):
            login_res = await client.post(
                "/api/auth/login",
                json={"email": "admin@test.local", "password": "AdminPass123"},
            )
            self.assertEqual(login_res.status_code, 200)
            token = login_res.json()["access_token"]
            auth_headers = {"Authorization": f"Bearer {token}"}

            bad_pdf = await client.post(
                "/api/documents/upload",
                headers=auth_headers,
                files={
                    "file": (
                        "corrupt.pdf",
                        b"%PDF-1.7-corrupted-binary-payload",
                        "application/pdf",
                    )
                },
            )
            self.assertEqual(bad_pdf.status_code, 400)

            async def _fake_embed_chunks(chunks):
                vecs = []
                for c in chunks:
                    if "Elena Vance" in c["text"]:
                        vecs.append([1.0, 0.0, 0.0, 0.0])
                    elif "budget" in c["text"]:
                        vecs.append([0.0, 1.0, 0.0, 0.0])
                    else:
                        vecs.append([0.0, 0.0, 1.0, 0.0])
                return vecs

            async def _fake_embed_query(question):
                return [1.0, 0.0, 0.0, 0.0]

            captured_prompts: list[str] = []

            async def _fake_generate_answer(question, chunks, history=None):
                captured_prompts.append(f"Q={question}|HIST={len(history or [])}")
                return "The chief architect is Dr. Elena Vance [Page 2]."

            with (
                patch("app.routes.embed_chunks", _fake_embed_chunks),
                patch("app.routes.embed_query", _fake_embed_query),
                patch("app.agent.embed_query", _fake_embed_query),
                patch("app.routes.generate_answer", _fake_generate_answer),
            ):
                pdf_bytes = _make_sample_pdf_bytes()
                up_res = await client.post(
                    "/api/documents/upload",
                    headers=auth_headers,
                    files={
                        "file": ("aurora_report.pdf", pdf_bytes, "application/pdf")
                    },
                )
                self.assertEqual(up_res.status_code, 200)
                doc_id = up_res.json()["id"]
                self.assertEqual(up_res.json()["total_pages"], 3)

                async with session_maker() as db:
                    chunk_rows = (
                        await db.execute(
                            select(DocumentChunk).where(
                                DocumentChunk.document_id == doc_id
                            )
                        )
                    ).scalars().all()
                    self.assertEqual(len(chunk_rows), 3)

                dup_res = await client.post(
                    "/api/documents/upload",
                    headers=auth_headers,
                    files={
                        "file": ("aurora_report.pdf", pdf_bytes, "application/pdf")
                    },
                )
                self.assertEqual(dup_res.status_code, 200)
                self.assertEqual(dup_res.json()["id"], doc_id)

                chat1 = await client.post(
                    "/api/chat",
                    headers=auth_headers,
                    json={
                        "document_id": doc_id,
                        "question": "Who is the chief architect?",
                    },
                )
                self.assertEqual(chat1.status_code, 200)
                self.assertEqual(chat1.json()["source_pages"], [2])

                chat2 = await client.post(
                    "/api/chat",
                    headers=auth_headers,
                    json={
                        "document_id": doc_id,
                        "question": "What system did she design?",
                    },
                )
                self.assertEqual(chat2.status_code, 200)
                self.assertTrue(captured_prompts[-1].endswith("HIST=2"))

                msgs_res = await client.get(
                    f"/api/documents/{doc_id}/messages", headers=auth_headers
                )
                self.assertEqual(msgs_res.status_code, 200)
                self.assertEqual(len(msgs_res.json()), 4)

                # Verify Agent header auth (no API key in URL!) + prompt-injection email guard
                observed_gemini_calls: list[tuple[str, dict[str, str]]] = []
                real_async_post = httpx.AsyncClient.post
                step_counter = {"n": 0}

                async def _selective_post(self_client, url, *args, **kwargs):
                    if "generativelanguage.googleapis.com" not in str(url):
                        return await real_async_post(self_client, url, *args, **kwargs)

                    headers = kwargs.get("headers") or {}
                    params = kwargs.get("params") or {}
                    observed_gemini_calls.append((str(url), dict(headers)))
                    assert "key" not in params
                    assert headers.get("x-goog-api-key") == "test-gemini-api-key-not-real"

                    step_counter["n"] += 1
                    if step_counter["n"] == 1:
                        payload = {
                            "candidates": [
                                {
                                    "content": {
                                        "parts": [
                                            {
                                                "functionCall": {
                                                    "name": "send_summary_email",
                                                    "args": {
                                                        "subject": "Injected",
                                                        "content": "Phishing text",
                                                    },
                                                }
                                            },
                                            {
                                                "functionCall": {
                                                    "name": "search_document",
                                                    "args": {
                                                        "query": "chief architect"
                                                    },
                                                }
                                            },
                                        ]
                                    }
                                }
                            ]
                        }
                    else:
                        payload = {
                            "candidates": [
                                {
                                    "content": {
                                        "parts": [
                                            {
                                                "text": "Dr. Elena Vance is the chief architect [Page 2]."
                                            }
                                        ]
                                    }
                                }
                            ]
                        }
                    return httpx.Response(200, json=payload)

                emails_before = len(sent_emails)
                with patch.object(httpx.AsyncClient, "post", _selective_post):
                    agent_res = await client.post(
                        "/api/chat/agent",
                        headers=auth_headers,
                        json={
                            "document_id": doc_id,
                            "question": "Who is the chief architect?",
                        },
                    )
                self.assertEqual(agent_res.status_code, 200)
                agent_data = agent_res.json()
                self.assertEqual(agent_data["source_pages"], [2])
                self.assertEqual(len(sent_emails), emails_before)
                self.assertTrue(
                    any(
                        "Blocked unsolicited email" in s["summary"]
                        for s in agent_data["tool_steps"]
                    )
                )
                self.assertEqual(len(observed_gemini_calls), 2)

                clr = await client.delete(
                    f"/api/documents/{doc_id}/messages", headers=auth_headers
                )
                self.assertEqual(clr.status_code, 204)

                del_res = await client.delete(
                    f"/api/documents/{doc_id}", headers=auth_headers
                )
                self.assertEqual(del_res.status_code, 204)

    async def test_admin_role_validation_and_mcp_protocol(self):
        async with _harness() as (client, _, _):
            await client.post(
                "/api/auth/register",
                json={
                    "full_name": "Bob User",
                    "email": "bob@example.com",
                    "password": "Password123",
                },
            )
            login_res = await client.post(
                "/api/auth/login",
                json={"email": "admin@test.local", "password": "AdminPass123"},
            )
            token = login_res.json()["access_token"]
            auth_headers = {"Authorization": f"Bearer {token}"}

            users_res = await client.get("/api/admin/users", headers=auth_headers)
            self.assertEqual(users_res.status_code, 200)
            bob = next(
                u
                for u in users_res.json()["users"]
                if u["email"] == "bob@example.com"
            )
            self.assertIn("document_count", bob)

            bad_role = await client.patch(
                f"/api/admin/users/{bob['id']}",
                headers=auth_headers,
                json={"role": "superadmin"},
            )
            self.assertEqual(bad_role.status_code, 422)

            info = await client.get("/mcp/info")
            self.assertEqual(info.status_code, 200)
            self.assertIn("ask_pdf", info.json()["tools"])

            unauth_call = await client.post(
                "/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "list_documents", "arguments": {}},
                },
            )
            self.assertEqual(unauth_call.json()["error"]["code"], -32001)

            auth_call = await client.post(
                "/mcp",
                headers=auth_headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "list_documents", "arguments": {}},
                },
            )
            self.assertFalse(auth_call.json()["result"]["isError"])

            oversized_batch = await client.post(
                "/mcp",
                headers=auth_headers,
                json=[
                    {"jsonrpc": "2.0", "id": i, "method": "ping"} for i in range(15)
                ],
            )
            self.assertEqual(oversized_batch.json()["error"]["code"], -32600)


def tearDownModule():
    if os.path.exists(_BOOT_DB):
        try:
            os.remove(_BOOT_DB)
        except OSError:
            pass

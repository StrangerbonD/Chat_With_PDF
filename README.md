# Chat with PDF

A production-grade Document Q&A and AI Research Agent application powered by Google Gemini RAG, FastAPI, PostgreSQL/SQLite vector storage, JWT authentication, Model Context Protocol (MCP), and an Admin management panel.

---

## Overview

Chat with PDF allows users to upload English PDF documents and ask multi-turn questions. Answers are grounded strictly in the uploaded document context using Google Gemini embeddings and LLM reasoning, returning verified source page citations and persisted conversation histories per document.

Key characteristics:
- **English-only grounded Q&A**: If requested information is absent from the uploaded document, the assistant explicitly states that the document contains insufficient information without hallucinating.
- **Multi-turn persisted conversations**: Conversations are stored per `(user_id, document_id)` in the database and passed as recent context for follow-up questions.
- **Multi-tenant isolation**: Documents, vector chunks, and chat histories are strictly isolated by `user_id` at the SQL query and foreign-key levels.
- **Cloud-persistent & lightweight**: Stores L2-normalized `float32` vector embeddings atomically inside the relational database (`PostgreSQL` on Neon/Supabase in production or `SQLite` in local development), eliminating ephemeral disk data loss and ~450 MB of ChromaDB RAM overhead on free cloud tiers.
- **Minimal UI design**: Clean dark/light typography interface with zero icon clutter and safe Markdown formatting.

---

## Tech Stack

### Frontend
- **Framework**: React 18 + Vite 6
- **Styling**: Tailwind CSS v4 (Pure Dark Black & Light mode toggle)
- **HTTP Client**: Axios with singleton refresh-token deduplication, Bearer injection, and optional direct large-file upload routing
- **Routing**: React Router DOM v7 (Public, Protected, and Admin routes)

### Backend
- **Framework**: FastAPI (Python 3.10+)
- **Database & Vector Store**: SQLAlchemy 2.0 (`asyncio`) supporting **PostgreSQL (`asyncpg`)** for Neon/Supabase cloud persistence and **SQLite (`aiosqlite`, WAL + FK cascade)** for local development
- **Authentication**: PyJWT (`HS256`) in-memory access tokens + HTTP-only rotating refresh tokens with token-family tracking, 15s concurrent-tab grace window, and CSRF `Origin` verification
- **Security**: Non-blocking `asyncio.to_thread` `bcrypt` hashing, constant-time timing equalization, atomic OTP attempt limits, and sliding-window IP rate limiting
- **Email / OTP**: Multi-provider HTTPS/SMTP delivery (Google Apps Script, Brevo API, STARTTLS SMTP, Resend API, plus local dev console simulator) with RFC 5321 MX/A/AAAA validation

### AI, Agent & MCP
- **PDF Processing**: PyMuPDF (`fitz`) in-memory stream parser with encrypted/corrupted PDF guards and paragraph/sentence/cross-page aware chunking
- **Embeddings**: Google Gemini `gemini-embedding-001` (batched with exponential backoff)
- **Generation & Agent**: Google Gemini `gemini-3.5-flash-lite` (fallback to `gemini-3.8-flash`) with multi-step function calling (`list_user_documents`, `search_document`, `read_page_range`, `get_document_overview`, `send_summary_email`)
- **MCP Server**: Streamable HTTP (`POST /mcp`, `GET /mcp/info`) and local `stdio` (`python -m app.mcp_server`)

---

## Local Development Setup

### 1. Backend

```bash
cd backend
python -m venv venv

# Windows:
.\venv\Scripts\activate
# macOS / Linux:
# source venv/bin/activate

pip install -r requirements.txt
cp .env.example .env
# Edit backend/.env and set GEMINI_API_KEY and a 32+ char JWT_SECRET

uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

### 2. Frontend

```bash
cd frontend
npm install
cp .env.example .env
npm run dev
```

Open `http://localhost:5173`.

### 3. Run Automated Tests

```bash
cd backend
python -m unittest discover -s tests -v
```

---

## Free (\$0) Production Deployment: Vercel + Render + Neon/Supabase

### Step 1 - Free Persistent PostgreSQL Database (Neon.tech or Supabase)
1. Create a free project on **Neon.tech** or **Supabase** (no credit card required).
2. Copy the PostgreSQL connection string (e.g. `postgresql://user:pass@ep-xyz.aws.neon.tech/neondb?sslmode=require`).
   - `database.py` automatically normalizes `postgres://` and `postgresql://` URLs to `postgresql+asyncpg://`, configures SSL, enables `pool_pre_ping`, and disables prepared-statement caching for Supabase/Neon connection poolers.

### Step 2 - Backend on Render Free
1. Create a **Free Web Service** on Render pointing to `chat-with-pdf/backend`.
   - **Build Command**: `pip install -r requirements.txt`
   - **Start Command**: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
2. Set Environment Variables on Render:
   - `ENVIRONMENT=production`
   - `GEMINI_API_KEY=<your-gemini-key>`
   - `JWT_SECRET=<random-64-char-secret>`
   - `DATABASE_URL=<your-neon-or-supabase-postgres-url>`
   - `FRONTEND_ORIGIN=https://<your-vercel-app>.vercel.app`
   - `BREVO_API_KEY` / `GAS_MAIL_URL` / `SMTP_*` (your preferred email provider)
   - `ADMIN_EMAIL` & `ADMIN_PASSWORD`

### Step 3 - Frontend on Vercel Free (First-Party Cookie Mode + 20 MB Uploads)
1. Import `chat-with-pdf/frontend` into Vercel.
2. To make auth cookies **first-party** on `*.vercel.app` (so Safari, iOS, Firefox, and Brave never block cross-site refresh cookies), add a proxy rule at the top of `frontend/vercel.json` `rewrites`:
   ```json
   {
     "rewrites": [
       {
         "source": "/api/:path*",
         "destination": "https://<your-render-service>.onrender.com/api/:path*"
       },
       {
         "source": "/((?!api/|mcp/).*)",
         "destination": "/index.html"
       }
     ]
   }
   ```
3. In Vercel Environment Variables, set:
   - `VITE_API_URL=` *(empty string - uses same-origin `/api/*` rewrite)*
   - `VITE_DIRECT_API_URL=https://<your-render-service>.onrender.com` *(sends PDF uploads directly to Render with Bearer auth, bypassing Vercel Free's 4.5 MB proxy body limit so full 20 MB PDFs work)*
   - *(Alternatively, if you skip the `vercel.json` `/api/*` rewrite, set `VITE_API_URL=https://<your-render-service>.onrender.com`.)*

---

## Docker Compose Deployment (VPS / Self-Hosted)

```bash
cp backend/.env.example backend/.env
# Edit backend/.env with GEMINI_API_KEY, 32+ char JWT_SECRET, and FRONTEND_ORIGIN=https://yourdomain.com
# (For local plain-HTTP testing on http://localhost, set ALLOW_INSECURE_COOKIES=true)

docker compose up -d --build
```

Nginx inside the `frontend` container serves the built SPA on port `80` and reverse-proxies `/api/` and `/mcp` internally to `backend:8000` with `client_max_body_size 25M`.

---

## API Overview

- **Auth (`/api/auth`)**: `POST /register`, `POST /verify-email`, `POST /resend-code` (60s cooldown), `POST /login`, `POST /refresh`, `POST /logout`, `GET /me`, `POST /forgot-password`, `POST /reset-password`
- **Documents (`/api/documents`)**: `POST /upload`, `GET /`, `DELETE /{document_id}`, `GET /{document_id}/messages`, `DELETE /{document_id}/messages`
- **Chat (`/api/chat`)**: `POST /` (multi-turn RAG), `POST /agent` (multi-step Gemini AI Agent with tool trace)
- **Admin (`/api/admin`)**: `GET /users`, `GET /users/{id}`, `PATCH /users/{id}`, `DELETE /users/{id}`, `GET /stats`, `POST /test-email`
- **MCP (`/mcp`)**: `GET /mcp/info`, `POST /mcp` (JSON-RPC 2.0)
- **Health**: `GET /api/health`

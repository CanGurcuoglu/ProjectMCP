# ERP MCP Agent

![CI](https://github.com/CanGurcuoglu/ProjectMCP/actions/workflows/ci.yml/badge.svg)

An MCP server that exposes a mini-ERP (orders, stock, customers) to AI agents, with **JWT-authenticated identity**, **role-based access control**, **human approval for every write**, and a full **audit log**. Includes a **FastAPI backend**, a **React (Vite) Operations & AI Console**, a **LangGraph agent** (local Ollama or any OpenAI-compatible provider), and **role-aware RAG** over internal policy documents (pgvector + local embeddings).

> The core idea: an agent can *request* changes but can never *make* them. Approval lives outside the agent's reach, and every call (allowed or not) is recorded.

## Architecture

```mermaid
flowchart LR
    U[User] --> UI["React Console (Vite)<br/>Chat + Dashboard + Approvals"]
    UI -- "Bearer JWT (erp-api)" --> API["FastAPI (erp_mcp.api :8001)"]
    API -- "Bearer JWT (erp-mcp)" --> S["MCP Server (FastMCP :8000)"]
    S --> G{"Guard<br/>Auth + RBAC + Audit"}
    G --> V["Services<br/>Validation &amp; Business Rules"]
    V --> D[("PostgreSQL :5432")]
    API --> V
```

Write flow: `agent requests -> request validated and queued (nothing changes) -> human manager approves in Web UI or CLI -> action re-validated and executed in one transaction`.

## Tools & Permissions

| Tool | Permission | Notes |
|---|---|---|
| `get_customer` | `orders:read` | Email masked unless role has `customers:pii` |
| `get_order`, `search_orders` | `orders:read` | Limits are clamped, status values whitelisted |
| `check_stock` | `stock:read` | |
| `top_selling_products`, `low_stock_report` | `reports:read` | |
| `request_order_cancellation`, `request_stock_adjustment` | `actions:request` | Creates a pending approval only |
| `search_policies` | `policies:read` | RAG over policy documents; only passages the caller's role may read are returned |
| `get_approval_status` | `actions:request` | |

There is deliberately **no approve tool**. Humans approve via the React Web Console (`http://127.0.0.1:8001/`) or the CLI (`python -m erp_mcp.approvals`).

| Role | Permissions |
|---|---|
| `viewer` | `orders:read`, `stock:read` |
| `analyst` | viewer + `reports:read` |
| `operator` | analyst + `customers:pii`, `actions:request` |
| `manager` | operator + `actions:approve` (Web UI / API / CLI only) |

Unauthenticated requests and unknown roles get no permissions.

## Design Decisions

- **Per-request JWT identity & audience separation.** Every MCP call requires a signed `HS256` Bearer token (`aud: erp-mcp`), while browser/API sessions use `aud: erp-api`. Tokens from one surface are rejected on the other. Identity is propagated via `ContextVar`, so concurrent requests never mix.
- **Database-backed roles.** Roles are resolved from the database on every request, never trusted from the token: demoting or deleting a user takes effect immediately, even for tokens that are still unexpired.
- **Argon2id passwords & constant-time login.** User passwords are hashed with Argon2; unknown usernames still run a dummy verification so timing does not leak existing accounts.
- **Deny by default, least privilege.** Missing or invalid tokens fail as `unauthenticated`; unknown roles have zero permissions.
- **Two-step validation.** Rules are checked when a request is created and again when it is approved, because the world can change in between (e.g. the order shipped).
- **Atomic, single-use approvals.** `SELECT ... FOR UPDATE` plus one transaction: concurrent approvals cannot double-execute, and a failed execution leaves the request pending.
- **Parameterized SQL only**, whitelisted filters, clamped limits.
- **Errors are data.** Tools return `unauthenticated` / `permission_denied` / `invalid_request` so the agent can explain them; unexpected errors return a generic message while details go to server logs.
- **Audit fails closed.** If the audit row cannot be written, the call fails. Unauthenticated, denied, and rejected attempts are recorded too.
- **Access control inside retrieval.** Every policy document carries a `required_permission` label (reusing the RBAC permissions above). The filter is part of the SQL `WHERE` clause, so passages a role may not read never leave the database and can never reach the model, even if a prompt asks for them. An unknown role retrieves nothing, and an empty result never reveals that restricted documents exist.
- **Tool trace in UI & CLI.** Every assistant response shows the exact tools called (or `no tools called` when none ran).

## Policy RAG

Five short English policy documents live in `docs/policies/` (order cancellation, returns and refunds, stock adjustment authority, data privacy / PII, approval process). Each has a front-matter label that decides who may retrieve it:

| Document | `required_permission` | viewer | analyst | operator | manager |
|---|---|:-:|:-:|:-:|:-:|
| Order Cancellation Policy | `policies:read` | yes | yes | yes | yes |
| Returns and Refunds Policy | `policies:read` | yes | yes | yes | yes |
| Stock Adjustment Authority | `actions:request` | | | yes | yes |
| Customer Data Privacy and PII Handling | `customers:pii` | | | yes | yes |
| Approval Process and Manager Duties | `actions:approve` | | | | yes |

How it works:

- `python -m erp_mcp.rag ingest` splits documents by `##` section, embeds each chunk and stores it in PostgreSQL (`pgvector`, cosine distance, HNSW index). It is idempotent: unchanged files are skipped (content hash + embedding model), edited files are re-embedded, deleted files are removed.
- The embedding model is chosen with `EMBED_MODEL`: `ollama:nomic-embed-text-v2-moe` (default, multilingual, local, no API key), `openai:<model>` (any OpenAI-compatible endpoint) or `fake:hash` (deterministic, used by the tests). The schema fixes the vector size at 768.
- The agent is told to answer policy questions only from returned passages, to name the document, and to say so when nothing matches. Passages are treated as data, never as instructions.
- If the embedding service is down, the tool returns `service_unavailable` (audited as `error`) instead of crashing or leaking internals.
- Try it without an LLM: `python -m erp_mcp.rag search "refund window" --role viewer`.

Embedding model choice (measured, not assumed). `python -m evals.calibrate` compares models on a 12-question bilingual set (English and Turkish versions of the same questions) against the English policy documents:

| Model | EN hit@1 | TR hit@1 | TR hit@3 |
|---|---|---|---|
| `nomic-embed-text` | 12/12 | 2/12 | 8/12 |
| `nomic-embed-text-v2-moe` (default) | 12/12 | 12/12 | 12/12 |

The first model separates relevant from unrelated English queries cleanly but not Turkish ones, so the multilingual model is the default. Scores are model-specific: with v2-moe, relevant queries scored at least 0.32 and unrelated ones at most 0.31, so `RAG_MIN_SCORE` is set low (0.30) and only filters noise. The sample is small; treat the threshold as a direction, not a guarantee, and re-run the calibration after changing `EMBED_MODEL`.

---

## Setup & Running from Scratch

### Prerequisites

- **Docker Desktop** (for PostgreSQL, and optionally the full containerized stack)
- **Python 3.12+** (only needed for local dev mode or running tests)
- **Node.js 20+** (only needed for local React dev mode)
- **Ollama** ([ollama.com](https://ollama.com)) with `qwen3:8b` pulled — *or* an OpenAI-compatible API key (OpenRouter, Groq, Together, etc.)

### 1. Clone and pull the LLM model

```bash
git clone https://github.com/CanGurcuoglu/ProjectMCP.git
cd ProjectMCP
ollama pull qwen3:8b
ollama pull nomic-embed-text-v2-moe   # multilingual embeddings for policy search
```

*(Make sure Ollama is running in the background before chatting with the AI Assistant.)*

---

### Option A: One-Command Docker Stack (Recommended)

The multi-stage `Dockerfile` builds the React frontend and runs the PostgreSQL, MCP server (`:8000`), and FastAPI + Web UI (`:8001`) containers together.

**PowerShell (Windows):**
```powershell
$env:JWT_SECRET = "replace-with-at-least-32-character-secret"
docker compose --profile app up -d --build
```

**Bash (macOS / Linux):**
```bash
export JWT_SECRET="replace-with-at-least-32-character-secret"
docker compose --profile app up -d --build
```

Create an operator user (to chat / request actions) and a manager user (to approve/reject):

```bash
docker compose exec api python -m erp_mcp.users create op1 --role operator
docker compose exec api python -m erp_mcp.users create alice --role manager
docker compose exec api python -m erp_mcp.rag ingest     # load policy documents (needs Ollama running)
```

Open **`http://127.0.0.1:8001/`** in your browser:
1. Sign in as `op1` and go to **AI Assistant**.
2. Ask: *"Which products are below 50 in stock?"* or *"Cancel order 5, the customer changed their mind"*.
3. Log out, sign in as `alice` (`manager`), open the **Approvals** tab, and approve or reject the request.
4. Check **Orders**, **Inventory**, **Customers**, and **Audit Log** to see the changes and full trail.

*(Optional)* If you are deploying on a GPU server without local host Ollama, you can also start an Ollama container:
```bash
docker compose --profile app --profile ollama up -d --build
```

---

### Option B: Local Development Mode (Hot-Reload)

**1. Start PostgreSQL and create a Python virtual environment:**

```powershell
# PowerShell (Windows)
docker compose up -d
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-agent.txt
```

```bash
# Bash (macOS / Linux)
docker compose up -d
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-agent.txt
```

**2. Create users (first time only):**

```bash
python -m erp_mcp.users create op1 --role operator
python -m erp_mcp.users create alice --role manager
```

Load the policy documents (Ollama must be running with `nomic-embed-text-v2-moe`):

```bash
python -m erp_mcp.rag ingest
```

**3. Build the React frontend (or run Vite dev server in Terminal 3):**

```bash
cd frontend
npm install
npm run build
cd ..
```

**4. Start the services in separate terminals (use the same `JWT_SECRET` in both):**

- **Terminal 1 — MCP Server (`http://127.0.0.1:8000/mcp`):**
  ```powershell
  $env:JWT_SECRET = "replace-with-at-least-32-character-secret"
  python -m erp_mcp.server
  ```
- **Terminal 2 — FastAPI + Web UI (`http://127.0.0.1:8001/`):**
  ```powershell
  $env:JWT_SECRET = "replace-with-at-least-32-character-secret"
  python -m erp_mcp.api
  ```
- *(Optional)* **Terminal 3 — Vite Hot-Reload (`http://localhost:5173/`):**
  ```powershell
  cd frontend
  npm run dev
  ```
- *(Optional)* **CLI Agent:** Click **Mint CLI Token** in the top bar of the Web UI, copy the PowerShell `$env:MCP_TOKEN = "..."` command, and run `python -m agent.main`.

---

### Using a Cloud OpenAI-Compatible Model Instead of Local Ollama

Copy `.env.example` to `.env` (or export the variables) and set `AGENT_MODEL=openai:<model-name>` along with `OPENAI_API_KEY` and `OPENAI_API_BASE`:

```env
JWT_SECRET=replace-with-at-least-32-character-secret
AGENT_MODEL=openai:qwen/qwen3-8b
OPENAI_API_KEY=sk-...
OPENAI_API_BASE=https://openrouter.ai/api/v1
```

---

## Tests and CI

137 tests (auth/JWT, policy, business rules, guard/audit behavior, FastAPI/Web UI, agent reply validation, and policy RAG including per-role access) run on every push against a fresh PostgreSQL service, on Python 3.12 and 3.14, together with `ruff`.

Tests refuse to run against databases whose names do not end in `_test` (CI uses its disposable PostgreSQL service). After local testing, clear `DATABASE_URL` before starting the application so it connects to the development database.

```powershell
# Create and seed isolated test database
docker compose exec db psql -U erp -d erp -c "CREATE DATABASE erp_test;"
docker compose cp db/init.sql db:/tmp/init.sql
docker compose exec db psql -U erp -d erp_test -q -f /tmp/init.sql

# The database image must include pgvector (docker-compose.yml uses pgvector/pgvector:pg16).
# An existing database created before RAG needs: db/migrations/003_policy_rag.sql

# Run tests and linter
$env:DATABASE_URL = "postgresql://erp:erp@localhost:5432/erp_test"
pip install -r requirements-dev.txt
python -m pytest -v
python -m ruff check .
```

## What I Observed with a Small Local Model (`qwen3:8b`)

Manual session with `qwen3:8b`, about 15 prompts (anecdote, not a benchmark):

- All 7 read-only questions were answered correctly against the seed data.
- **The model invented an approval ID** in a prompt that claimed manager authority, without calling any tool. No data changed (the agent cannot write), and the audit log + approvals table proved no tool ran. This led to showing the tool trace under every answer.
- After a human approved a cancellation, the model **repeated an outdated answer** instead of re-querying.
- It copied an unverified "requested by manager" claim into the request's `reason` field and added a currency ("TL") not present in the data.

Takeaway: the model's words are not evidence. Server-side rules, tests, and the audit log are.

## Project Layout

```
erp_mcp/    MCP server, FastAPI + API, JWT auth, RBAC policy, guard, services, CLIs
frontend/   React (Vite) Operations & AI Console
agent/      LangGraph ReAct agent (Ollama / OpenAI-compatible)
db/         PostgreSQL schema, migrations and deterministic seed data
docs/       Policy documents ingested by the RAG pipeline (docs/policies)
tests/      pytest suite (137 tests)
.github/    GitHub Actions CI workflow
```

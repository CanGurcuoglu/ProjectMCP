# ERP MCP Agent

![CI](https://github.com/CanGurcuoglu/ProjectMCP/actions/workflows/ci.yml/badge.svg)

An MCP server that exposes a mini-ERP (orders, stock, customers) to AI agents, with **JWT-authenticated identity**, **role-based access control**, **human approval for every write**, and a full **audit log**. Includes a **FastAPI backend**, a **React (Vite) Operations & AI Console**, and a **LangGraph agent** (local Ollama or any OpenAI-compatible provider).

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
- **Tool trace in UI & CLI.** Every assistant response shows the exact tools called (or `no tools called` when none ran).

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

102 tests (auth/JWT, policy, business rules, guard/audit behavior, FastAPI/Web UI, and agent reply validation) run on every push against a fresh PostgreSQL service, on Python 3.12 and 3.14, together with `ruff`.

```powershell
# Create and seed isolated test database
docker compose exec db psql -U erp -d erp -c "CREATE DATABASE erp_test;"
docker compose cp db/init.sql db:/tmp/init.sql
docker compose exec db psql -U erp -d erp_test -q -f /tmp/init.sql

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
db/         PostgreSQL schema and deterministic seed data
tests/      pytest suite (102 tests)
.github/    GitHub Actions CI workflow
```

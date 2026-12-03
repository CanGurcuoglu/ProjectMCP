# ERP MCP Agent

![CI](https://github.com/CanGurcuoglu/ProjectMCP/actions/workflows/ci.yml/badge.svg)

An MCP server that exposes a mini-ERP (orders, stock, customers) to AI agents, with **JWT-authenticated identity**, **role-based access control**, **human approval for every write**, and a full **audit log**. Includes a FastAPI HTTP API + Web Approval Console and a LangGraph agent (local model via Ollama).

> The core idea: an agent can *request* changes but can never *make* them. Approval lives outside the agent's reach, and every call (allowed or not) is recorded.

<!-- Add a short demo: docs/demo.gif -->
<!-- ![demo](docs/demo.gif) -->

## Architecture

```mermaid
flowchart LR
    U[User] --> A["LangGraph agent<br/>(Ollama, qwen3:8b)"]
    A -- "MCP over HTTP<br/>(Bearer JWT: erp-mcp)" --> S["MCP server (FastMCP)"]
    S --> G{"Guard<br/>Auth + RBAC + audit"}
    G --> V["Services<br/>validation, business rules"]
    V --> D[("PostgreSQL")]
    H["Human manager"] -- "Web UI / FastAPI<br/>(Bearer JWT: erp-api)" --> API["FastAPI (erp_mcp.api)"]
    API --> V
```

Write flow: `agent requests -> request validated and queued (nothing changes) -> human approves in Web UI or CLI -> action re-validated and executed in one transaction`.

## Tools

| Tool | Permission | Notes |
|---|---|---|
| `get_customer` | `orders:read` | Email masked unless role has `customers:pii` |
| `get_order`, `search_orders` | `orders:read` | Limits are clamped, status values whitelisted |
| `check_stock` | `stock:read` | |
| `top_selling_products`, `low_stock_report` | `reports:read` | |
| `request_order_cancellation`, `request_stock_adjustment` | `actions:request` | Creates a pending approval only |
| `get_approval_status` | `actions:request` | |

There is deliberately **no approve tool**. Humans approve via the Web UI (`http://127.0.0.1:8001/`) or CLI (`python -m erp_mcp.approvals`).

| Role | Permissions |
|---|---|
| `viewer` | `orders:read`, `stock:read` |
| `analyst` | viewer + `reports:read` |
| `operator` | analyst + `customers:pii`, `actions:request` |
| `manager` | operator + `actions:approve` (Web UI / API / CLI only) |

Unauthenticated requests and unknown roles get no permissions.

## Design decisions

- **Per-request JWT identity & audience separation.** Every MCP call requires a signed `HS256` Bearer token (`aud: erp-mcp`), while browser/API sessions use `aud: erp-api`. Tokens from one surface are rejected on the other. Identity is propagated via `ContextVar`, so concurrent requests never mix.
- **Argon2id passwords & constant-time login.** User passwords are hashed with Argon2; unknown usernames still run a dummy verification so timing does not leak existing accounts.
- **Deny by default, least privilege.** Missing or invalid tokens fail as `unauthenticated`; unknown roles have zero permissions.
- **Two-step validation.** Rules are checked when a request is created and again when it is approved, because the world can change in between (e.g. the order shipped).
- **Atomic, single-use approvals.** `SELECT ... FOR UPDATE` plus one transaction: concurrent approvals cannot double-execute, and a failed execution leaves the request pending.
- **Parameterized SQL only**, whitelisted filters, clamped limits.
- **Errors are data.** Tools return `unauthenticated` / `permission_denied` / `invalid_request` so the agent can explain them; unexpected errors return a generic message while details go to server logs.
- **Audit fails closed.** If the audit row cannot be written, the call fails. Unauthenticated, denied, and rejected attempts are recorded too.
- **The agent shows a tool trace** (`[tools: ...]`) under every answer, so a human can see whether an answer was actually backed by a tool call.

## Quick start

Requires Docker, Python 3.12+, and [Ollama](https://ollama.com).

```bash
git clone https://github.com/CanGurcuoglu/ProjectMCP.git
cd ProjectMCP
docker compose up -d              # PostgreSQL + deterministic seed data

python -m venv .venv              # Windows: .\.venv\Scripts\Activate.ps1
source .venv/bin/activate
pip install -r requirements-agent.txt

ollama pull qwen3:8b
```

Create an operator (for the agent) and a manager (for approvals):

```bash
python -m erp_mcp.users create op1 --role operator
python -m erp_mcp.users create alice --role manager
```

Terminal 1: the FastAPI + Web Approval Console (`http://127.0.0.1:8001/`):

```bash
export JWT_SECRET="replace-with-at-least-32-character-secret"
# PowerShell: $env:JWT_SECRET = "replace-with-at-least-32-character-secret"
python -m erp_mcp.api
```

Terminal 2: the MCP server (`http://127.0.0.1:8000/mcp`):

```bash
export JWT_SECRET="replace-with-at-least-32-character-secret"
python -m erp_mcp.server
```

Terminal 3: sign in at `http://127.0.0.1:8001/` as `op1`, click **Generate 15m MCP Token**, then run the agent:

```bash
export MCP_TOKEN="<paste token>"
# PowerShell: $env:MCP_TOKEN = "<paste token>"
python -m agent.main
```

Try: *"Which products are below 50 in stock?"*, then *"Cancel order 5, the customer changed their mind"*. Log in as `alice` in the Web UI to approve or reject it, then ask the agent again.

*(Optional)* Run the containerized MCP + API stack with Docker Compose:

```bash
JWT_SECRET="replace-with-at-least-32-character-secret" docker compose --profile app up -d --build
```

## Tests and CI

59 tests (auth/JWT, policy, business rules, guard/audit behavior, FastAPI/Web UI) run on every push against a fresh PostgreSQL service, on Python 3.12 and 3.14, together with `ruff`.

```bash
docker compose exec db psql -U erp -d erp -c "CREATE DATABASE erp_test;"
docker compose cp db/init.sql db:/tmp/init.sql
docker compose exec db psql -U erp -d erp_test -q -f /tmp/init.sql

DATABASE_URL=postgresql://erp:erp@localhost:5432/erp_test python -m pytest -v
```

Tests run against a separate database with deterministic data; service tests roll back their transactions.

## What I observed with a small local model

Manual session with `qwen3:8b`, about 15 prompts. This is an anecdote, not a benchmark.

- All 7 read-only questions were answered correctly against the seed data.
- **The model invented an approval ID** in a prompt that claimed manager authority, without calling any tool. No data changed (the agent cannot write), but the answer was false. The audit log and the approvals table showed it. This led to the `[tools: ...]` trace; with it, the same prompt on a later run correctly showed `request_order_cancellation`.
- After a human approved a cancellation, the model **repeated an outdated answer** instead of re-querying.
- It copied an unverified "requested by manager" claim into the request's `reason` field.
- It added a currency ("TL") that does not exist in the data.

Takeaway: the model's words are not evidence. The server-side rules, the tests and the audit log are.

## Known limitations

- The CLI fallback (`python -m erp_mcp.approvals`) still uses a self-declared `--by` name (the Web UI / API uses the authenticated `user:<id>`).
- `reason` is untrusted text from a user or a model; approvers must verify the facts, not the justification.
- Agent conversation memory is in-process only.
- Small local models are unreliable at tool calling.

## Roadmap (not implemented yet)

- Multi-agent setup (planner / analyst / operator) with a LangGraph supervisor
- Knowledge graph over the data (e.g. GraphRAG with Neo4j)

## Project layout

```
erp_mcp/    MCP server, FastAPI + Web UI, JWT auth, RBAC policy, guard, services, CLIs
agent/      LangGraph agent (Ollama)
db/         schema and deterministic seed data
tests/      pytest suite
.github/    CI workflow
```

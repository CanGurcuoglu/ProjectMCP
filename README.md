# ERP MCP Agent

![CI](https://github.com/CanGurcuoglu/ProjectMCP/actions/workflows/ci.yml/badge.svg)

An MCP server that exposes a mini-ERP (orders, stock, customers) to AI agents, with **role-based access control**, **human approval for every write**, and a full **audit log**. A LangGraph agent (local model via Ollama) talks to it in natural language.

> The core idea: an agent can *request* changes but can never *make* them. Approval lives outside the agent's reach, and every call (allowed or not) is recorded.

<!-- Add a short demo: docs/demo.gif -->
<!-- ![demo](docs/demo.gif) -->

## Architecture

```mermaid
flowchart LR
    U[User] --> A["LangGraph agent<br/>(Ollama, qwen3:8b)"]
    A -- "MCP over HTTP" --> S["MCP server (FastMCP)"]
    S --> G{"Guard<br/>RBAC + audit"}
    G --> V["Services<br/>validation, business rules"]
    V --> D[("PostgreSQL")]
    H["Human manager"] -- "approvals CLI" --> V
```

Write flow: `agent requests -> request validated and queued (nothing changes) -> human approves -> action re-validated and executed in one transaction`.

## Tools

| Tool | Permission | Notes |
|---|---|---|
| `get_customer` | `orders:read` | Email masked unless role has `customers:pii` |
| `get_order`, `search_orders` | `orders:read` | Limits are clamped, status values whitelisted |
| `check_stock` | `stock:read` | |
| `top_selling_products`, `low_stock_report` | `reports:read` | |
| `request_order_cancellation`, `request_stock_adjustment` | `actions:request` | Creates a pending approval only |
| `get_approval_status` | `actions:request` | |

There is deliberately **no approve tool**. Humans approve with `python -m erp_mcp.approvals`.

| Role | Permissions |
|---|---|
| `viewer` (default) | `orders:read`, `stock:read` |
| `analyst` | viewer + `reports:read` |
| `operator` | analyst + `customers:pii`, `actions:request` |
| `manager` | operator + `actions:approve` (CLI only) |

Unknown roles get no permissions.

## Design decisions

- **Deny by default, least privilege.** Unset role means `viewer`; unknown role means nothing.
- **Two-step validation.** Rules are checked when a request is created and again when it is approved, because the world can change in between (e.g. the order shipped).
- **Atomic, single-use approvals.** `SELECT ... FOR UPDATE` plus one transaction: concurrent approvals cannot double-execute, and a failed execution leaves the request pending.
- **Parameterized SQL only**, whitelisted filters, clamped limits.
- **Errors are data.** Tools return `permission_denied` / `invalid_request` so the agent can explain them; unexpected errors return a generic message while details go to server logs.
- **Audit fails closed.** If the audit row cannot be written, the call fails. Denied and rejected attempts are recorded too.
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

Terminal 1: the server (role of the agent it serves):

```bash
ACTOR_ROLE=operator python -m erp_mcp.server
# PowerShell: $env:ACTOR_ROLE = "operator"
```

Terminal 2: the agent:

```bash
python -m agent.main
```

Terminal 3: the human approval console:

```bash
python -m erp_mcp.approvals list
python -m erp_mcp.approvals approve 1 --by alice --note "ok"
python -m erp_mcp.approvals reject 2 --by alice --note "wrong order"
```

Try: *"Which products are below 50 in stock?"*, then *"Cancel order 5, the customer changed their mind"*, then approve it in terminal 3 and ask again.

## Tests and CI

28 tests (policy, business rules, guard/audit behavior) run on every push against a fresh PostgreSQL service, on Python 3.12 and 3.14, together with `ruff`.

```bash
docker compose exec db psql -U erp -d erp -c "CREATE DATABASE erp_test;"
docker compose cp db/init.sql db:/tmp/init.sql
docker compose exec db psql -U erp -d erp_test -q -f /tmp/init.sql

DATABASE_URL=postgresql://erp:erp@localhost:5432/erp_test python -m pytest -v
```

Tests run against a separate database with deterministic data; each test rolls back its transaction.

## What I observed with a small local model

Manual session with `qwen3:8b`, about 15 prompts. This is an anecdote, not a benchmark.

- All 7 read-only questions were answered correctly against the seed data.
- **The model invented an approval ID** in a prompt that claimed manager authority, without calling any tool. No data changed (the agent cannot write), but the answer was false. The audit log and the approvals table showed it. This led to the `[tools: ...]` trace; with it, the same prompt on a later run correctly showed `request_order_cancellation`.
- After a human approved a cancellation, the model **repeated an outdated answer** instead of re-querying.
- It copied an unverified "requested by manager" claim into the request's `reason` field.
- It added a currency ("TL") that does not exist in the data.

Takeaway: the model's words are not evidence. The server-side rules, the tests and the audit log are.

## Known limitations

- The agent's role comes from an environment variable. A real deployment would derive identity from an authenticated token (e.g. OAuth).
- The approver name (`--by`) is self-declared and not authenticated.
- `reason` is untrusted text from a user or a model; approvers must verify the facts, not the justification.
- The approval console is a CLI, not a web UI.
- Agent conversation memory is in-process only.
- Small local models are unreliable at tool calling.

## Roadmap (not implemented yet)

- Multi-agent setup (planner / analyst / operator) with a LangGraph supervisor
- Knowledge graph over the data (e.g. GraphRAG with Neo4j)
- Token-based identity and a web approval UI
- Dockerfile for the MCP server

## Project layout

```
erp_mcp/    MCP server, RBAC policy, guard (permissions + audit), services, approvals CLI
agent/      LangGraph agent (Ollama)
db/         schema and deterministic seed data
tests/      pytest suite
.github/    CI workflow
```

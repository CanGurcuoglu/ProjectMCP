"""HTTP API for user login, MCP tokens, ERP dashboard, approvals, and agent chat.

    python -m erp_mcp.api
"""
import os
import uuid
from pathlib import Path
from typing import Annotated

import jwt
import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import auth, db, policy, services, users
from .util import jsonable

app = FastAPI(title="ERP MCP API")
_cors_origins = [
    o.strip()
    for o in os.environ.get("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")
    if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_bearer = HTTPBearer(auto_error=False)
_STATIC_INDEX = Path(__file__).parent / "static" / "index.html"
_FRONTEND_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"


class LoginRequest(BaseModel):
    username: str
    password: str


class McpTokenRequest(BaseModel):
    ttl_seconds: int = 900


class DecideRequest(BaseModel):
    approve: bool
    note: str | None = None


class ChatRequest(BaseModel):
    message: str
    thread_id: str | None = None


def _current_user(
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> dict:
    if creds is None or creds.scheme.lower() != "bearer" or not creds.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token.",
        )
    try:
        claims = auth.decode_token(creds.credentials, auth.AUDIENCE_API)
        user_id = int(claims["sub"])
    except (jwt.InvalidTokenError, KeyError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token.",
        ) from exc
    with db.connect() as conn:
        role = users.current_role(conn, user_id)
    if role is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="User no longer exists."
        )
    return {"user_id": user_id, "role": role}


def _require_permission(permission: str):
    def _check(user: Annotated[dict, Depends(_current_user)]) -> dict:
        try:
            policy.require(user["role"], permission)
        except policy.PermissionDenied as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
        return user

    return _check


def _mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    return f"{local[:1]}***@{domain}"


async def _run_agent_chat(
    message: str, mcp_token: str, thread_id: str
) -> tuple[str, list[str], list[str], bool]:
    """Döner: (cevap, çağrılan tool'lar, uyarılar, cevap engellendi mi)."""
    try:
        from langchain_mcp_adapters.client import MultiServerMCPClient
        from langgraph.checkpoint.memory import MemorySaver
        from langgraph.prebuilt import create_react_agent

        from agent.main import (
            SYSTEM_PROMPT,
            _looked_up_approval_ids,
            _text,
            _tool_results,
            _tools_used,
            build_chat_model,
        )
        from agent.validate import check_reply
    except ImportError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Agent dependencies are not installed (pip install -r requirements-agent.txt).",
        ) from exc

    mcp_url = os.environ.get("MCP_URL", "http://127.0.0.1:8000/mcp")
    client = MultiServerMCPClient(
        {
            "erp": {
                "url": mcp_url,
                "transport": "streamable_http",
                "headers": {"Authorization": f"Bearer {mcp_token}"},
            }
        }
    )
    tools = await client.get_tools()
    model = build_chat_model()
    if not hasattr(app.state, "chat_memory"):
        app.state.chat_memory = MemorySaver()
    agent = create_react_agent(model, tools, prompt=SYSTEM_PROMPT, checkpointer=app.state.chat_memory)
    result = await agent.ainvoke(
        {"messages": [("user", message)]},
        {"configurable": {"thread_id": thread_id}},
    )
    used = _tools_used(result["messages"])
    verdict = check_reply(
        _text(result["messages"][-1].content),
        message,
        _tool_results(result["messages"]),
        used,
        _looked_up_approval_ids(result["messages"]),
    )
    return verdict.reply, used, list(verdict.warnings), verdict.blocked


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    dist_index = _FRONTEND_DIST / "index.html"
    if dist_index.is_file():
        return FileResponse(dist_index)
    return FileResponse(_STATIC_INDEX)


@app.post("/auth/login")
def login(body: LoginRequest) -> dict:
    with db.connect() as conn:
        user = users.authenticate(conn, body.username, body.password)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )
    token = auth.create_token(user["id"], user["role"], auth.AUDIENCE_API)
    return {"access_token": token, "token_type": "bearer", "user": user}


@app.post("/auth/mcp-token")
def mint_mcp_token(
    user: Annotated[dict, Depends(_current_user)],
    body: McpTokenRequest | None = None,
) -> dict:
    ttl = body.ttl_seconds if body is not None else 900
    ttl = max(60, min(ttl, 3600))
    token = auth.create_token(user["user_id"], user["role"], auth.AUDIENCE_MCP, ttl_seconds=ttl)
    return {"mcp_token": token, "token_type": "bearer", "expires_in": ttl}


@app.get("/orders")
def list_orders(
    user: Annotated[dict, Depends(_require_permission("orders:read"))],
    order_status: Annotated[str | None, Query(alias="status")] = None,
    customer_id: int | None = None,
    limit: int = 50,
) -> dict:
    try:
        with db.connect() as conn:
            return {
                "orders": jsonable(services.search_orders(conn, order_status, customer_id, limit))
            }
    except services.ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@app.get("/orders/{order_id}")
def get_order(
    order_id: int,
    user: Annotated[dict, Depends(_require_permission("orders:read"))],
) -> dict:
    with db.connect() as conn:
        order = services.get_order(conn, order_id)
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found.")
    return jsonable(order)


@app.get("/products")
def list_products(
    user: Annotated[dict, Depends(_require_permission("stock:read"))],
    limit: int = 100,
) -> dict:
    with db.connect() as conn:
        return {"products": jsonable(services.list_products(conn, limit))}


@app.get("/customers")
def list_customers(
    user: Annotated[dict, Depends(_require_permission("orders:read"))],
    limit: int = 100,
) -> dict:
    with db.connect() as conn:
        rows = services.list_customers(conn, limit)
    if not policy.is_allowed(user["role"], "customers:pii"):
        for r in rows:
            r["email"] = _mask_email(r["email"])
    return {"customers": jsonable(rows)}


@app.get("/reports/summary")
def reports_summary(
    user: Annotated[dict, Depends(_require_permission("reports:read"))],
    days: int = 30,
    threshold: int = 50,
) -> dict:
    with db.connect() as conn:
        return {
            "top_selling": jsonable(services.top_selling_products(conn, days=days, limit=5)),
            "low_stock": jsonable(services.low_stock_report(conn, threshold=threshold)),
        }


@app.get("/audit-log")
def get_audit_log(
    user: Annotated[dict, Depends(_require_permission("actions:approve"))],
    limit: int = 50,
) -> dict:
    with db.connect() as conn:
        return {"entries": jsonable(services.list_audit_log(conn, limit))}


@app.get("/approvals")
def list_approvals(
    user: Annotated[dict, Depends(_require_permission("actions:approve"))],
) -> dict:
    with db.connect() as conn:
        return {"approvals": jsonable(services.list_pending(conn))}


@app.post("/approvals/{approval_id}/decide")
def decide_approval(
    approval_id: int,
    body: DecideRequest,
    user: Annotated[dict, Depends(_require_permission("actions:approve"))],
) -> dict:
    actor = f"user:{user['user_id']}"
    action_name = f"decision:{'approve' if body.approve else 'reject'}"
    try:
        with db.connect() as conn:
            result = services.decide(conn, approval_id, body.approve, actor, body.note)
            services.audit(conn, actor, action_name, {"id": approval_id, "note": body.note}, "ok")
            return jsonable(result)
    except services.ValidationError as exc:
        with db.connect() as conn:
            services.audit(conn, actor, action_name, {"id": approval_id}, "rejected")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@app.post("/chat")
async def chat_with_agent(
    body: ChatRequest,
    user: Annotated[dict, Depends(_current_user)],
) -> dict:
    message = body.message.strip()
    if not message:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Message is required.")
    prefix = f"user:{user['user_id']}:"
    thread_id = body.thread_id or f"{prefix}{uuid.uuid4().hex}"
    if not thread_id.startswith(prefix) or len(thread_id) > 100:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="This conversation does not belong to you."
        )
    mcp_token = auth.create_token(user["user_id"], user["role"], auth.AUDIENCE_MCP, ttl_seconds=300)
    try:
        reply, used_tools, warnings, blocked = await _run_agent_chat(message, mcp_token, thread_id)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Agent/MCP connection failed: {exc}",
        ) from exc
    if blocked:
        with db.connect() as conn:
            services.audit(
                conn, f"user:{user['user_id']}", "chat:reply_blocked", {"warnings": warnings}, "blocked"
            )
    return {
        "reply": reply,
        "tools": used_tools,
        "thread_id": thread_id,
        "warnings": warnings,
        "blocked": blocked,
    }


if (_FRONTEND_DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=_FRONTEND_DIST / "assets"), name="assets")


if __name__ == "__main__":
    auth.jwt_secret()
    uvicorn.run(
        app,
        host=os.environ.get("API_HOST", "127.0.0.1"),
        port=int(os.environ.get("API_PORT", "8001")),
    )

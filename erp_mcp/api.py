"""HTTP API for user login, short-lived MCP token minting, and human approvals.

    python -m erp_mcp.api
"""
import os
from pathlib import Path
from typing import Annotated

import jwt
import uvicorn
from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from . import auth, db, policy, services, users
from .util import jsonable

app = FastAPI(title="ERP MCP API")
_bearer = HTTPBearer(auto_error=False)
_INDEX_HTML = Path(__file__).parent / "static" / "index.html"


class LoginRequest(BaseModel):
    username: str
    password: str


class McpTokenRequest(BaseModel):
    ttl_seconds: int = 900


class DecideRequest(BaseModel):
    approve: bool
    note: str | None = None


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
        return {"user_id": int(claims["sub"]), "role": str(claims["role"])}
    except (jwt.InvalidTokenError, KeyError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token.",
        ) from exc


def _require_approver(user: Annotated[dict, Depends(_current_user)]) -> dict:
    try:
        policy.require(user["role"], "actions:approve")
    except policy.PermissionDenied as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    return user


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(_INDEX_HTML)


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


@app.get("/approvals")
def list_approvals(user: Annotated[dict, Depends(_require_approver)]) -> dict:
    with db.connect() as conn:
        return {"approvals": jsonable(services.list_pending(conn))}


@app.post("/approvals/{approval_id}/decide")
def decide_approval(
    approval_id: int,
    body: DecideRequest,
    user: Annotated[dict, Depends(_require_approver)],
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


if __name__ == "__main__":
    auth.jwt_secret()
    uvicorn.run(
        app,
        host=os.environ.get("API_HOST", "127.0.0.1"),
        port=int(os.environ.get("API_PORT", "8001")),
    )

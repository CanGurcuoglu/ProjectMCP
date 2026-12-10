"""Kimlik: her MCP isteğindeki Bearer token'dan çıkarılır, ortam değişkeninden değil."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

import jwt

from . import auth, db, users


class Unauthenticated(Exception):
    pass


@dataclass(frozen=True)
class Identity:
    user_id: int
    role: str

    @property
    def actor(self) -> str:
        return f"user:{self.user_id}"


_current: ContextVar[Identity | None] = ContextVar("current_identity", default=None)


def current() -> Identity:
    """Çalışan tool'un kimliği. Sadece guard içinden çağrılan kodda kullanılabilir."""
    identity = _current.get()
    if identity is None:
        raise RuntimeError("No identity in context: tool was called outside the guard.")
    return identity


@contextmanager
def use(identity: Identity):
    token = _current.set(identity)
    try:
        yield
    finally:
        _current.reset(token)


def from_context(ctx) -> Identity:
    """MCP isteğinin Authorization başlığındaki token'ı doğrular."""
    try:
        request = ctx.request_context.request
    except (AttributeError, ValueError):
        request = None
    if request is None:
        raise Unauthenticated("No HTTP request context.")

    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise Unauthenticated("Missing bearer token.")
    try:
        claims = auth.decode_token(token, auth.AUDIENCE_MCP)
        user_id = int(claims["sub"])
    except (jwt.InvalidTokenError, KeyError, ValueError) as exc:
        raise Unauthenticated("Invalid or expired token.") from exc
    with db.connect() as conn:
        role = users.current_role(conn, user_id)
    if role is None:
        raise Unauthenticated("User no longer exists.")
    return Identity(user_id=user_id, role=role)

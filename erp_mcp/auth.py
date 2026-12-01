"""Şifre hash'leme ve imzalı token'lar (JWT). Veritabanına dokunmaz."""
import os
import time

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

ALGORITHM = "HS256"
AUDIENCE_API = "erp-api"  # tarayıcı oturumu için
AUDIENCE_MCP = "erp-mcp"  # ajanın MCP sunucusuna gösterdiği token için

_hasher = PasswordHasher()


def jwt_secret() -> str:
    secret = os.environ.get("JWT_SECRET", "")
    if len(secret) < 32:
        raise RuntimeError("JWT_SECRET must be set and at least 32 characters long.")
    return secret


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def create_token(user_id: int, role: str, audience: str, ttl_seconds: int = 900) -> str:
    now = int(time.time())
    claims = {
        "sub": str(user_id),
        "role": role,
        "aud": audience,
        "iat": now,
        "exp": now + ttl_seconds,
    }
    return jwt.encode(claims, jwt_secret(), algorithm=ALGORITHM)


def decode_token(token: str, audience: str) -> dict:
    """Geçersiz, süresi dolmuş ya da yanlış 'audience' için jwt.InvalidTokenError fırlatır."""
    return jwt.decode(token, jwt_secret(), algorithms=[ALGORITHM], audience=audience)

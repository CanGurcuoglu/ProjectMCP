import time

import jwt
import pytest

from erp_mcp import auth, users
from erp_mcp.services import ValidationError


@pytest.fixture(autouse=True)
def jwt_secret(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "t" * 40)


# --- Şifre ---------------------------------------------------------------
def test_password_roundtrip_and_wrong_password():
    h = auth.hash_password("correct horse")
    assert h != "correct horse"
    assert auth.verify_password(h, "correct horse")
    assert not auth.verify_password(h, "wrong")


def test_garbage_hash_is_rejected_not_crashing():
    assert not auth.verify_password("not-a-hash", "anything")


# --- Token ---------------------------------------------------------------
def test_token_roundtrip():
    token = auth.create_token(7, "manager", auth.AUDIENCE_API)
    claims = auth.decode_token(token, auth.AUDIENCE_API)
    assert claims["sub"] == "7" and claims["role"] == "manager"


def test_token_for_other_audience_is_rejected():
    token = auth.create_token(7, "manager", auth.AUDIENCE_API)
    with pytest.raises(jwt.InvalidTokenError):
        auth.decode_token(token, auth.AUDIENCE_MCP)


def test_expired_token_is_rejected():
    token = auth.create_token(7, "viewer", auth.AUDIENCE_API, ttl_seconds=-10)
    with pytest.raises(jwt.InvalidTokenError):
        auth.decode_token(token, auth.AUDIENCE_API)


def test_token_signed_with_other_secret_is_rejected(monkeypatch):
    token = auth.create_token(7, "manager", auth.AUDIENCE_API)
    monkeypatch.setenv("JWT_SECRET", "x" * 40)
    with pytest.raises(jwt.InvalidTokenError):
        auth.decode_token(token, auth.AUDIENCE_API)


def test_unsigned_alg_none_token_is_rejected():
    now = int(time.time())
    forged = jwt.encode(
        {"sub": "1", "role": "manager", "aud": auth.AUDIENCE_API, "exp": now + 600},
        key=None,
        algorithm="none",
    )
    with pytest.raises(jwt.InvalidTokenError):
        auth.decode_token(forged, auth.AUDIENCE_API)


def test_missing_secret_fails_loudly(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "short")
    with pytest.raises(RuntimeError):
        auth.create_token(1, "viewer", auth.AUDIENCE_API)


# --- Kullanıcılar (veritabanı) ---------------------------------------------
def test_create_and_authenticate_user(conn):
    created = users.create_user(conn, "  Alice ", "s3cretpass", "manager")
    assert created["username"] == "alice"
    assert users.authenticate(conn, "ALICE", "s3cretpass")["role"] == "manager"


def test_wrong_password_and_unknown_user_look_the_same(conn):
    users.create_user(conn, "bob", "s3cretpass", "viewer")
    assert users.authenticate(conn, "bob", "wrong-password") is None
    assert users.authenticate(conn, "nobody", "whatever-password") is None


def test_password_is_stored_hashed(conn):
    users.create_user(conn, "carol", "s3cretpass", "analyst")
    stored = conn.execute("SELECT password_hash FROM users WHERE username = 'carol'").fetchone()
    assert "s3cretpass" not in stored["password_hash"]


@pytest.mark.parametrize(
    "username,password,role",
    [
        ("dave", "short", "viewer"),
        ("dave", "s3cretpass", "superadmin"),
        ("  ", "s3cretpass", "viewer"),
    ],
)
def test_invalid_user_input_is_rejected(conn, username, password, role):
    with pytest.raises(ValidationError):
        users.create_user(conn, username, password, role)


def test_duplicate_username_is_rejected(conn):
    users.create_user(conn, "erin", "s3cretpass", "viewer")
    with pytest.raises(ValidationError):
        users.create_user(conn, "ERIN", "s3cretpass", "viewer")

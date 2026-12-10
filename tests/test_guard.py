"""Kimlik doğrulama, yetki, maskeleme ve audit. Bu testler audit satırı yazar (commit eder),
bu yüzden ayrı bir test veritabanında (erp_test) çalıştırılmalıdır."""
import asyncio
from types import SimpleNamespace

import pytest

from erp_mcp import auth, db
from erp_mcp import server as srv


@pytest.fixture(autouse=True)
def jwt_secret(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "t" * 40)


def ctx_with(token=None, header=None):
    """MCP'nin tool'lara verdiği bağlamın küçük bir taklidi."""
    headers = {}
    if header is not None:
        headers["authorization"] = header
    elif token is not None:
        headers["authorization"] = f"Bearer {token}"
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(headers=headers)))


def as_user(role, user_id=1, audience=auth.AUDIENCE_MCP, ttl=900):
    return ctx_with(auth.create_token(user_id, role, audience, ttl))


def last_audit(conn, tool):
    return conn.execute(
        "SELECT actor, outcome FROM audit_log WHERE tool = %s ORDER BY id DESC LIMIT 1", (tool,)
    ).fetchone()


# --- Kimlik doğrulama ------------------------------------------------------
def test_request_without_token_is_rejected_and_audited(conn):
    result = srv.check_stock(sku="SEAL-NBR-60", ctx=ctx_with())
    assert result["error"] == "unauthenticated"
    assert last_audit(conn, "check_stock") == {"actor": "anonymous", "outcome": "unauthenticated"}


@pytest.mark.parametrize("header", ["Bearer garbage", "Basic abc", "Bearer", ""])
def test_malformed_credentials_are_rejected(header, conn):
    result = srv.check_stock(sku="SEAL-NBR-60", ctx=ctx_with(header=header))
    assert result["error"] == "unauthenticated"


def test_browser_api_token_cannot_be_used_on_mcp(conn):
    ctx = as_user("manager", audience=auth.AUDIENCE_API)
    assert srv.check_stock(sku="SEAL-NBR-60", ctx=ctx)["error"] == "unauthenticated"


def test_expired_token_is_rejected(conn):
    result = srv.check_stock(sku="SEAL-NBR-60", ctx=as_user("viewer", ttl=-10))
    assert result["error"] == "unauthenticated"


def test_call_without_context_is_rejected(conn):
    assert srv.check_stock(sku="SEAL-NBR-60", ctx=None)["error"] == "unauthenticated"


# --- Yetki -----------------------------------------------------------------
def test_viewer_is_denied_write_tools(conn):
    result = srv.request_order_cancellation(
        order_id=5, reason="should be blocked", ctx=as_user("viewer", 7)
    )
    assert result["error"] == "permission_denied"
    assert last_audit(conn, "request_order_cancellation") == {
        "actor": "user:7",
        "outcome": "denied",
    }


def test_viewer_cannot_read_reports(conn):
    assert srv.top_selling_products(ctx=as_user("viewer"))["error"] == "permission_denied"


def test_unknown_role_in_token_is_denied_everything(conn):
    assert srv.check_stock(sku="SEAL-NBR-60", ctx=as_user("hacker"))["error"] == "permission_denied"


def test_analyst_can_read_reports(conn):
    assert "products" in srv.top_selling_products(ctx=as_user("analyst"))


def test_email_masked_for_viewer_but_not_operator(conn):
    assert srv.get_customer(customer_id=5, ctx=as_user("viewer"))["email"] == "e***@example.com"
    assert srv.get_customer(customer_id=5, ctx=as_user("operator"))["email"] == "elif@example.com"


# --- İş kuralları ve kimlik ilişkisi ------------------------------------------
def test_rejected_request_is_audited(conn):
    result = srv.request_order_cancellation(
        order_id=2, reason="shipped already", ctx=as_user("operator", 3)
    )
    assert result["error"] == "invalid_request"
    assert last_audit(conn, "request_order_cancellation") == {
        "actor": "user:3",
        "outcome": "rejected",
    }


def test_request_is_attributed_to_the_token_identity_not_to_the_agent(conn):
    result = srv.request_order_cancellation(
        order_id=5, reason="customer asked", ctx=as_user("operator", 42)
    )
    approval_id = result["approval_id"]
    try:
        row = conn.execute(
            "SELECT requested_by FROM approvals WHERE id = %s", (approval_id,)
        ).fetchone()
        assert row["requested_by"] == "user:42"
    finally:  # bu test commit eden bir yol kullanıyor, kaydı temizle
        with db.connect() as cleanup:
            cleanup.execute("DELETE FROM approvals WHERE id = %s", (approval_id,))


def test_ctx_is_not_exposed_in_the_tool_schema():
    tools = {t.name: t for t in asyncio.run(srv.mcp.list_tools())}
    props = tools["request_order_cancellation"].inputSchema["properties"]
    assert "ctx" not in props and {"order_id", "reason"} <= set(props)


# --- Talep durumu: sahiplik -------------------------------------------------
@pytest.fixture
def own_request():
    """user:42 adına gerçek (commit edilen) bir talep açar, test sonunda siler."""
    result = srv.request_order_cancellation(
        order_id=3, reason="customer asked", ctx=as_user("operator", 42)
    )
    yield result["approval_id"]
    with db.connect() as cleanup:
        cleanup.execute("DELETE FROM approvals WHERE id = %s", (result["approval_id"],))


def test_requester_can_see_own_approval_status(own_request, conn):
    res = srv.get_approval_status(approval_id=own_request, ctx=as_user("operator", 42))
    assert res["status"] == "pending"


def test_other_operator_cannot_see_someone_elses_approval(own_request, conn):
    res = srv.get_approval_status(approval_id=own_request, ctx=as_user("operator", 43))
    assert res["error"] == "not_found"


def test_manager_can_see_any_approval_status(own_request, conn):
    res = srv.get_approval_status(approval_id=own_request, ctx=as_user("manager", 99))
    assert res["status"] == "pending"

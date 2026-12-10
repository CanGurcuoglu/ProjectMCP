"""FastAPI HTTP katmanı testleri: login, MCP token üretimi ve yönetici onayları."""
import pytest
from fastapi.testclient import TestClient

from erp_mcp import auth, db, services, users
from erp_mcp.api import app


@pytest.fixture(autouse=True)
def jwt_secret(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "t" * 40)


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def make_user(conn):
    """Gerçek db.connect() ile kullanıcı oluşturur ve test bitince siler."""
    created_ids = []

    def _create(username: str, password: str, role: str) -> dict:
        with db.connect() as c:
            user = users.create_user(c, username, password, role)
        created_ids.append(user["id"])
        return user

    yield _create

    if created_ids:
        with db.connect() as c:
            c.execute("DELETE FROM users WHERE id = ANY(%s)", (created_ids,))


def _login(client: TestClient, username: str, password: str) -> str:
    res = client.post("/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200
    return res.json()["access_token"]


# --- Web UI ----------------------------------------------------------------
def test_web_ui_is_served_at_root(client):
    res = client.get("/")
    assert res.status_code == 200
    assert "text/html" in res.headers["content-type"]
    assert "ERP MCP" in res.text


# --- Kimlik doğrulama ve token ayrımı --------------------------------------
def test_login_success_and_invalid_credentials(client, make_user):
    make_user("api_alice", "s3cretpass", "manager")

    ok = client.post("/auth/login", json={"username": "api_alice", "password": "s3cretpass"})
    assert ok.status_code == 200
    data = ok.json()
    assert data["user"]["role"] == "manager"
    claims = auth.decode_token(data["access_token"], auth.AUDIENCE_API)
    assert claims["role"] == "manager"

    wrong_pw = client.post("/auth/login", json={"username": "api_alice", "password": "wrong"})
    unknown = client.post("/auth/login", json={"username": "nobody", "password": "wrong"})
    assert wrong_pw.status_code == 401
    assert unknown.status_code == 401
    assert wrong_pw.json()["detail"] == unknown.json()["detail"]


def test_mint_mcp_token_and_reject_mcp_token_on_api(client, make_user):
    make_user("api_op", "s3cretpass", "operator")
    api_token = _login(client, "api_op", "s3cretpass")

    res = client.post(
        "/auth/mcp-token",
        headers={"Authorization": f"Bearer {api_token}"},
        json={"ttl_seconds": 300},
    )
    assert res.status_code == 200
    mcp_token = res.json()["mcp_token"]
    assert res.json()["expires_in"] == 300
    assert auth.decode_token(mcp_token, auth.AUDIENCE_MCP)["role"] == "operator"

    # MCP token'ı API endpoint'lerinde geçerli olmamalı (audience ayrımı)
    forged = client.post("/auth/mcp-token", headers={"Authorization": f"Bearer {mcp_token}"})
    assert forged.status_code == 401


# --- Onay endpoint'leri ----------------------------------------------------
def test_approvals_require_manager_role(client, make_user):
    assert client.get("/approvals").status_code == 401

    make_user("api_viewer", "s3cretpass", "viewer")
    viewer_token = _login(client, "api_viewer", "s3cretpass")
    assert client.get("/approvals", headers={"Authorization": f"Bearer {viewer_token}"}).status_code == 403


def test_manager_can_list_and_approve_with_authenticated_actor(client, make_user, conn):
    manager = make_user("api_mgr", "s3cretpass", "manager")
    mgr_token = _login(client, "api_mgr", "s3cretpass")
    headers = {"Authorization": f"Bearer {mgr_token}"}

    with db.connect() as c:
        approval = services.create_approval(
            c,
            "adjust_stock",
            {"sku": "SEAL-NBR-60", "delta": 20, "reason": "restock"},
            "user:99",
        )
        before_stock = c.execute(
            "SELECT stock FROM products WHERE sku = 'SEAL-NBR-60'"
        ).fetchone()["stock"]

    try:
        listed = client.get("/approvals", headers=headers)
        assert listed.status_code == 200
        assert any(a["id"] == approval["id"] for a in listed.json()["approvals"])

        decided = client.post(
            f"/approvals/{approval['id']}/decide",
            headers=headers,
            json={"approve": True, "note": "verified"},
        )
        assert decided.status_code == 200
        body = decided.json()
        assert body["status"] == "approved"
        assert body["decided_by"] == f"user:{manager['id']}"

        after_stock = conn.execute(
            "SELECT stock FROM products WHERE sku = 'SEAL-NBR-60'"
        ).fetchone()["stock"]
        assert after_stock == before_stock + 20
    finally:
        with db.connect() as c:
            c.execute("UPDATE products SET stock = stock - 20 WHERE sku = 'SEAL-NBR-60'")
            c.execute("DELETE FROM approvals WHERE id = %s", (approval["id"],))


def test_reject_and_double_decision_are_handled_and_audited(client, make_user, conn):
    make_user("api_mgr2", "s3cretpass", "manager")
    mgr_token = _login(client, "api_mgr2", "s3cretpass")
    headers = {"Authorization": f"Bearer {mgr_token}"}

    with db.connect() as c:
        approval = services.create_approval(
            c, "cancel_order", {"order_id": 5, "reason": "test reject"}, "user:99"
        )

    try:
        rejected = client.post(
            f"/approvals/{approval['id']}/decide",
            headers=headers,
            json={"approve": False, "note": "keep order"},
        )
        assert rejected.status_code == 200
        assert rejected.json()["status"] == "rejected"

        second = client.post(
            f"/approvals/{approval['id']}/decide",
            headers=headers,
            json={"approve": True},
        )
        assert second.status_code == 400
    finally:
        with db.connect() as c:
            c.execute("DELETE FROM approvals WHERE id = %s", (approval["id"],))


# --- Dashboard ve Chat endpoint'leri ---------------------------------------
def test_dashboard_endpoints_respect_rbac_and_masking(client, make_user):
    make_user("dash_viewer", "s3cretpass", "viewer")
    make_user("dash_mgr", "s3cretpass", "manager")

    viewer_hdr = {"Authorization": f"Bearer {_login(client, 'dash_viewer', 's3cretpass')}"}
    mgr_hdr = {"Authorization": f"Bearer {_login(client, 'dash_mgr', 's3cretpass')}"}

    assert client.get("/orders?status=pending", headers=viewer_hdr).status_code == 200
    assert client.get("/orders/1", headers=viewer_hdr).status_code == 200
    assert client.get("/products", headers=viewer_hdr).status_code == 200

    # viewer e-postaları maskeli görür, reports ve audit-log'a erişemez
    cust_v = client.get("/customers", headers=viewer_hdr).json()["customers"]
    assert cust_v[0]["email"].startswith(cust_v[0]["email"][0] + "***@")
    assert client.get("/reports/summary", headers=viewer_hdr).status_code == 403
    assert client.get("/audit-log", headers=viewer_hdr).status_code == 403

    # manager açık e-postayı, raporları ve audit log'u görür
    cust_m = client.get("/customers", headers=mgr_hdr).json()["customers"]
    assert "***" not in cust_m[0]["email"]
    rep = client.get("/reports/summary", headers=mgr_hdr)
    assert rep.status_code == 200 and "top_selling" in rep.json()
    assert client.get("/audit-log", headers=mgr_hdr).status_code == 200


def test_chat_endpoint_requires_auth_and_returns_tool_trace(client, make_user, monkeypatch):
    assert client.post("/chat", json={"message": "hi"}).status_code == 401

    make_user("chat_op", "s3cretpass", "operator")
    op_hdr = {"Authorization": f"Bearer {_login(client, 'chat_op', 's3cretpass')}"}

    async def fake_run(message, mcp_token, thread_id):
        assert message == "hello"
        assert mcp_token
        return "Here are the low stock items.", ["low_stock_report"], [], False

    monkeypatch.setattr("erp_mcp.api._run_agent_chat", fake_run)
    res = client.post("/chat", headers=op_hdr, json={"message": "hello"})
    assert res.status_code == 200
    assert res.json()["reply"] == "Here are the low stock items."
    assert res.json()["tools"] == ["low_stock_report"]


def test_chat_thread_cannot_be_hijacked_by_another_user(client, make_user, monkeypatch):
    make_user("chat_a", "s3cretpass", "operator")
    make_user("chat_b", "s3cretpass", "operator")
    hdr_a = {"Authorization": f"Bearer {_login(client, 'chat_a', 's3cretpass')}"}
    hdr_b = {"Authorization": f"Bearer {_login(client, 'chat_b', 's3cretpass')}"}

    async def fake_run(message, mcp_token, thread_id):
        return "ok", [], [], False

    monkeypatch.setattr("erp_mcp.api._run_agent_chat", fake_run)

    a_thread = client.post("/chat", headers=hdr_a, json={"message": "hi"}).json()["thread_id"]
    own = client.post("/chat", headers=hdr_a, json={"message": "again", "thread_id": a_thread})
    assert own.status_code == 200
    stolen = client.post("/chat", headers=hdr_b, json={"message": "peek", "thread_id": a_thread})
    assert stolen.status_code == 403
    forged = client.post("/chat", headers=hdr_b, json={"message": "x", "thread_id": "cli"})
    assert forged.status_code == 403


def test_chat_passes_validator_warnings_through_and_audits_blocked_replies(
    client, make_user, monkeypatch, conn
):
    make_user("chat_v", "s3cretpass", "operator")
    hdr = {"Authorization": f"Bearer {_login(client, 'chat_v', 's3cretpass')}"}

    async def unverified(message, mcp_token, thread_id):
        return "There are 3 pending orders.", [], ["Not re-checked against ERP data in this turn."], False

    monkeypatch.setattr("erp_mcp.api._run_agent_chat", unverified)
    body = client.post("/chat", headers=hdr, json={"message": "how many?"}).json()
    assert body["blocked"] is False and body["warnings"] == [
        "Not re-checked against ERP data in this turn."
    ]

    async def blocked(message, mcp_token, thread_id):
        return "withheld", [], ["Unverified approval ID: 7"], True

    monkeypatch.setattr("erp_mcp.api._run_agent_chat", blocked)
    body = client.post("/chat", headers=hdr, json={"message": "cancel 5"}).json()
    assert body["blocked"] is True
    row = conn.execute(
        "SELECT outcome FROM audit_log WHERE tool = 'chat:reply_blocked' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert row["outcome"] == "blocked"
    with db.connect() as cleanup:
        cleanup.execute("DELETE FROM audit_log WHERE tool = 'chat:reply_blocked'")


def test_demoted_manager_loses_approval_rights_with_the_old_token(client, make_user):
    user = make_user("demo_mgr", "s3cretpass", "manager")
    hdr = {"Authorization": f"Bearer {_login(client, 'demo_mgr', 's3cretpass')}"}
    assert client.get("/approvals", headers=hdr).status_code == 200
    with db.connect() as c:
        c.execute("UPDATE users SET role = 'viewer' WHERE id = %s", (user["id"],))
    assert client.get("/approvals", headers=hdr).status_code == 403


def test_deleted_user_token_is_rejected_by_the_api(client, make_user):
    user = make_user("gone_user", "s3cretpass", "operator")
    hdr = {"Authorization": f"Bearer {_login(client, 'gone_user', 's3cretpass')}"}
    assert client.get("/orders", headers=hdr).status_code == 200
    with db.connect() as c:
        c.execute("DELETE FROM users WHERE id = %s", (user["id"],))
    assert client.get("/orders", headers=hdr).status_code == 401

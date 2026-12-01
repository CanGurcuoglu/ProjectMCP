"""Koruma katmanı: yetki, maskeleme ve audit. Bu testler audit satırı yazar (commit eder),
bu yüzden ayrı bir test veritabanında (erp_test) çalıştırılmalıdır."""
import pytest


@pytest.fixture
def server(monkeypatch):
    def use_role(role):
        monkeypatch.setenv("ACTOR_ROLE", role)
        from erp_mcp import server as srv

        return srv

    return use_role


def test_viewer_is_denied_write_tools(server, conn):
    result = server("viewer").request_order_cancellation(order_id=5, reason="should be blocked")
    assert result["error"] == "permission_denied"


def test_denied_calls_are_audited(server, conn):
    server("viewer").request_stock_adjustment(sku="SEAL-NBR-60", delta=1, reason="should be blocked")
    row = conn.execute(
        "SELECT outcome FROM audit_log WHERE tool = 'request_stock_adjustment' "
        "AND actor = 'agent:viewer' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert row["outcome"] == "denied"


def test_viewer_cannot_read_reports(server, conn):
    assert server("viewer").top_selling_products()["error"] == "permission_denied"


def test_unknown_role_is_denied_everything(server, conn):
    assert server("hacker").check_stock(sku="SEAL-NBR-60")["error"] == "permission_denied"


def test_email_masked_for_viewer_but_not_operator(server, conn):
    assert server("viewer").get_customer(customer_id=5)["email"] == "e***@example.com"
    assert server("operator").get_customer(customer_id=5)["email"] == "elif@example.com"


def test_rejected_request_is_audited(server, conn):
    result = server("operator").request_order_cancellation(order_id=2, reason="shipped already")
    assert result["error"] == "invalid_request"
    row = conn.execute(
        "SELECT outcome FROM audit_log WHERE tool = 'request_order_cancellation' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert row["outcome"] == "rejected"

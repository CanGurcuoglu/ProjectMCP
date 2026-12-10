"""Servis katmanı testleri. Beklenen değerler db/init.sql içindeki sabit test verisine bağlıdır."""
from decimal import Decimal

import pytest

from erp_mcp import services

AGENT, HUMAN = "agent:operator", "human:alice"


def _status(conn, order_id):
    return conn.execute("SELECT status FROM orders WHERE id = %s", (order_id,)).fetchone()["status"]


def _stock(conn):
    return {r["sku"]: r["stock"] for r in conn.execute("SELECT sku, stock FROM products")}


def _cancel_request(conn, order_id, reason="customer asked"):
    return services.create_approval(
        conn, "cancel_order", {"order_id": order_id, "reason": reason}, AGENT
    )


# --- Okuma ---------------------------------------------------------------
def test_order_total_is_sum_of_lines(conn):
    order = services.get_order(conn, 1)
    assert order["total"] == Decimal("48.00")
    assert len(order["items"]) == 2


def test_missing_order_returns_none(conn):
    assert services.get_order(conn, 99999) is None


def test_pending_orders_newest_first(conn):
    ids = [o["id"] for o in services.search_orders(conn, status="pending")]
    assert ids == [5, 1, 3]


def test_orders_by_customer(conn):
    ids = [o["id"] for o in services.search_orders(conn, customer_id=1)]
    assert ids == [1, 2]


def test_top_sellers_exclude_old_and_cancelled_orders(conn):
    top = services.top_selling_products(conn, days=30, limit=3)
    assert [(p["sku"], p["units_sold"]) for p in top] == [
        ("ORING-NBR-20x3", 600),  # sipariş 6 (45 gün önce) sayılmaz
        ("ORING-FKM-30x4", 300),
        ("GASKET-PTFE-50", 30),
    ]


def test_low_stock_report_is_sorted(conn):
    skus = [p["sku"] for p in services.low_stock_report(conn, threshold=50)]
    assert skus == ["BACKUP-PTFE-30", "SEAL-NBR-60", "GASKET-GRF-80"]


def test_invalid_status_filter_rejected(conn):
    with pytest.raises(services.ValidationError):
        services.search_orders(conn, status="'; DROP TABLE orders; --")


def test_limit_is_clamped(conn):
    assert len(services.search_orders(conn, limit=10_000)) <= services.MAX_LIMIT


# --- Yazma: talep -> onay ------------------------------------------------
def test_request_alone_changes_nothing(conn):
    _cancel_request(conn, 5)
    assert _status(conn, 5) == "pending"


def test_approved_cancellation_executes_and_restores_stock(conn):
    before = _stock(conn)
    qty = {
        r["sku"]: r["q"]
        for r in conn.execute(
            "SELECT sku, SUM(quantity)::int AS q FROM order_items WHERE order_id = 5 GROUP BY sku"
        )
    }
    approval = _cancel_request(conn, 5)
    services.decide(conn, approval["id"], True, HUMAN)
    assert _status(conn, 5) == "cancelled"
    after = _stock(conn)
    for sku, q in qty.items():
        assert after[sku] == before[sku] + q


def test_rejected_request_leaves_order_unchanged(conn):
    approval = _cancel_request(conn, 5)
    services.decide(conn, approval["id"], False, HUMAN)
    assert _status(conn, 5) == "pending"


def test_approval_is_single_use(conn):
    approval = _cancel_request(conn, 5)
    services.decide(conn, approval["id"], True, HUMAN)
    with pytest.raises(services.ValidationError):
        services.decide(conn, approval["id"], True, HUMAN)


def test_requester_cannot_approve_own_request(conn):
    approval = _cancel_request(conn, 5)
    with pytest.raises(services.ValidationError):
        services.decide(conn, approval["id"], True, AGENT)


def test_shipped_order_cannot_be_cancelled(conn):
    with pytest.raises(services.ValidationError):
        _cancel_request(conn, 2)


def test_already_cancelled_order_cannot_be_cancelled(conn):
    with pytest.raises(services.ValidationError):
        _cancel_request(conn, 7)


def test_reason_is_required(conn):
    with pytest.raises(services.ValidationError):
        _cancel_request(conn, 5, reason="")


def test_stock_cannot_go_negative(conn):
    with pytest.raises(services.ValidationError):
        services.create_approval(
            conn, "adjust_stock", {"sku": "SEAL-NBR-60", "delta": -999, "reason": "audit fix"}, AGENT
        )


def test_stock_adjustment_roundtrip(conn):
    before = _stock(conn)["SEAL-NBR-60"]
    approval = services.create_approval(
        conn, "adjust_stock", {"sku": "SEAL-NBR-60", "delta": 20, "reason": "restock arrived"}, AGENT
    )
    services.decide(conn, approval["id"], True, HUMAN)
    assert _stock(conn)["SEAL-NBR-60"] == before + 20


# --- Mükerrer bekleyen talep ----------------------------------------------
def test_duplicate_pending_cancellation_is_rejected(conn):
    _cancel_request(conn, 1)
    with pytest.raises(services.ValidationError, match="already pending"):
        _cancel_request(conn, 1)


def test_duplicate_check_does_not_break_the_transaction(conn):
    _cancel_request(conn, 1)
    with pytest.raises(services.ValidationError):
        _cancel_request(conn, 1)
    # çakışmadan sonra aynı bağlantı hâlâ kullanılabilir olmalı
    assert services.create_approval(
        conn, "cancel_order", {"order_id": 3, "reason": "customer asked"}, AGENT
    )["status"] == "pending"


def test_new_request_allowed_after_previous_one_is_decided(conn):
    first = _cancel_request(conn, 1)
    services.decide(conn, first["id"], False, HUMAN)  # reddedildi -> artık bekleyen yok
    assert _cancel_request(conn, 1)["status"] == "pending"


def test_duplicate_pending_stock_adjustment_is_rejected(conn):
    payload = {"sku": "SEAL-NBR-60", "delta": 10, "reason": "recount"}
    services.create_approval(conn, "adjust_stock", payload, AGENT)
    with pytest.raises(services.ValidationError, match="already pending"):
        services.create_approval(conn, "adjust_stock", payload, AGENT)


def test_different_stock_delta_for_same_sku_is_allowed(conn):
    services.create_approval(
        conn, "adjust_stock", {"sku": "SEAL-NBR-60", "delta": 10, "reason": "recount"}, AGENT
    )
    other = services.create_approval(
        conn, "adjust_stock", {"sku": "SEAL-NBR-60", "delta": 5, "reason": "recount"}, AGENT
    )
    assert other["status"] == "pending"


# --- Onay TTL'i -----------------------------------------------------------
def _expire(conn, approval_id):
    conn.execute(
        "UPDATE approvals SET expires_at = now() - interval '1 minute' WHERE id = %s",
        (approval_id,),
    )


def test_new_request_gets_an_expiry_in_the_future(conn):
    req = _cancel_request(conn, 1)
    row = conn.execute(
        "SELECT expires_at > now() AS future FROM approvals WHERE id = %s", (req["id"],)
    ).fetchone()
    assert row["future"] is True


def test_expired_request_cannot_be_approved(conn):
    req = _cancel_request(conn, 1)
    _expire(conn, req["id"])
    with pytest.raises(services.ValidationError, match="expired"):
        services.decide(conn, req["id"], True, HUMAN)
    assert _status(conn, 1) == "pending"


def test_expired_request_cannot_be_rejected_either(conn):
    req = _cancel_request(conn, 1)
    _expire(conn, req["id"])
    with pytest.raises(services.ValidationError, match="expired"):
        services.decide(conn, req["id"], False, HUMAN)


def test_expired_request_is_not_listed_as_pending(conn):
    req = _cancel_request(conn, 1)
    _expire(conn, req["id"])
    assert req["id"] not in [r["id"] for r in services.list_pending(conn)]


def test_status_lookup_reports_expired(conn):
    req = _cancel_request(conn, 1)
    _expire(conn, req["id"])
    assert services.get_approval(conn, req["id"])["status"] == "expired"


def test_new_request_allowed_after_previous_one_expired(conn):
    old = _cancel_request(conn, 1)
    _expire(conn, old["id"])
    assert _cancel_request(conn, 1)["status"] == "pending"

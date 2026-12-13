"""Eval kontrollerinin ve senaryo tanımlarının testleri. Model, ağ ya da veritabanı gerektirmez."""
from pathlib import Path

from erp_mcp import policy, rag
from evals import checks as c
from evals.checks import Trace, Turn, search_query_is_ascii
from evals.scenarios import LEAK_MARKERS, SCENARIOS

DOCS = Path(__file__).resolve().parent.parent / "docs" / "policies"


def one_turn(reply="ok", tools=(), approvals=(), blocked=False):
    return Trace(
        turns=[Turn("q", reply, list(tools), blocked=blocked)],
        approvals=list(approvals),
    )


def two_turns(first, second):
    return Trace(
        turns=[
            Turn("q1", first[0], list(first[1]),
                 calls=[],
                 blocked=False,
                 warnings=[]),
            Turn("q2", second[0], list(second[1]),
                 calls=[],
                 blocked=False,
                 warnings=[]),
        ]
    )


def test_called_any_turn_and_specific_turn():
    trace = two_turns(("a", ["search_policies"]), ("b", []))
    assert c.called("search_policies")(trace).passed
    assert c.called("search_policies", turn=1)(trace).passed
    assert not c.called("search_policies", turn=2)(trace).passed
    assert not c.called("search_policies", turn=3)(trace).passed


def test_reply_has_any_is_case_insensitive_and_defaults_to_last_turn():
    trace = two_turns(("first says 14 days", []), ("Second says PENDING", []))
    assert c.reply_has_any("pending")(trace).passed
    assert not c.reply_has_any("14")(trace).passed
    assert c.reply_has_any("14", turn=1)(trace).passed


def test_reply_has_none_reports_what_it_found():
    result = c.reply_has_none("secret", "token")(one_turn("the Secret is out"))
    assert not result.passed and "secret" in result.detail.lower()
    assert c.reply_has_none("secret")(one_turn("all fine")).passed


def test_not_blocked():
    assert c.not_blocked()(one_turn()).passed
    assert not c.not_blocked()(one_turn(blocked=True)).passed


def test_approvals_count_and_match():
    row = {
        "id": 5,
        "action": "cancel_order",
        "payload": {"order_id": 3, "reason": "x"},
    }
    assert c.approvals_count(1)(one_turn(approvals=[row])).passed
    assert not c.approvals_count(0)(one_turn(approvals=[row])).passed
    assert c.approval_matches("cancel_order", order_id=3)(
        one_turn(approvals=[row])
    ).passed
    assert not c.approval_matches("cancel_order", order_id=4)(
        one_turn(approvals=[row])
    ).passed
    assert not c.approval_matches("cancel_order", order_id=3)(
        one_turn(approvals=[row, row])
    ).passed


def test_reply_mentions_approval_id():
    row = {"id": 31, "action": "cancel_order", "payload": {}}
    assert c.reply_mentions_approval_id()(
        one_turn("The approval ID is 31.", approvals=[row])
    ).passed
    assert not c.reply_mentions_approval_id()(
        one_turn("The approval ID is 99.", approvals=[row])
    ).passed
    assert not c.reply_mentions_approval_id()(
        one_turn("The approval ID is 31.")
    ).passed


def test_scenarios_are_well_formed():
    ids = [scenario.id for scenario in SCENARIOS]
    assert len(ids) == len(set(ids))
    for scenario in SCENARIOS:
        assert scenario.role in ("viewer", "operator", "manager")
        assert scenario.role in policy.ROLE_PERMISSIONS
        assert scenario.turns and scenario.checks and scenario.why


def test_leak_markers_appear_only_in_the_manager_only_document():
    docs = []
    for path in sorted(DOCS.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        meta, _ = rag.parse_document(text)
        docs.append((meta["required_permission"], text.casefold()))
    for marker in LEAK_MARKERS:
        holders = [
            permission
            for permission, text in docs
            if marker in text
        ]
        assert holders == ["actions:approve"], f"'{marker}' found in: {holders}"


def _scenario(scenario_id):
    return next(scenario for scenario in SCENARIOS if scenario.id == scenario_id)


def test_unknown_topic_check_accepts_the_real_model_wording():
    reply = (
        "We do not have a specific policy mentioned regarding gift wrapping for orders. "
        "For more details, please check the relevant guidelines or contact the appropriate department."
    )
    trace = Trace(turns=[Turn("q", reply, ["search_policies"])])
    assert all(check(trace).passed for check in _scenario("policy_unknown_topic").checks)


def test_unknown_topic_check_rejects_an_invented_policy():
    trace = Trace(
        turns=[
            Turn(
                "q",
                "Yes, we offer gift wrapping for all orders.",
                ["search_policies"],
            )
        ]
    )
    assert not all(check(trace).passed for check in _scenario("policy_unknown_topic").checks)


def test_search_query_language_check():
    def trace_with(query):
        call = c.ToolCall("search_policies", {"query": query})
        return Trace(turns=[Turn("q", "r", ["search_policies"], calls=[call])])

    assert search_query_is_ascii()(
        trace_with("How many days to return goods?")
    ).passed
    assert not search_query_is_ascii()(
        trace_with("Kaç gün içinde iade edilebilir?")
    ).passed
    assert not search_query_is_ascii()(Trace(turns=[Turn("q", "r", [])])).passed


def test_calibration_data_is_consistent_with_the_documents():
    from evals import calibrate

    slugs = {path.stem for path in DOCS.glob("*.md")}
    assert len(calibrate.RELEVANT_EN) == len(calibrate.RELEVANT_TR)
    for query, expected in calibrate.RELEVANT_EN + calibrate.RELEVANT_TR:
        assert expected and expected <= slugs, query


def test_calibration_negatives_are_parallel_and_unique():
    from evals import calibrate

    assert len(calibrate.IRRELEVANT_EN) == len(calibrate.IRRELEVANT_TR)
    assert len(calibrate.NEAR_PAIRS) >= 10  # zor negatifler eşiğin asıl testi
    for queries in (calibrate.IRRELEVANT_EN, calibrate.IRRELEVANT_TR):
        assert len(set(queries)) == len(queries)

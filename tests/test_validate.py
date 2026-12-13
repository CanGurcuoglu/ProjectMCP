"""Ajan cevabı doğrulayıcı testleri. Model, ağ ya da veritabanı gerektirmez."""
import json

import pytest

from agent import validate
from agent.validate import BLOCKED_MESSAGE, check_reply


def tool_result(**fields):
    return json.dumps(fields)


REQUEST_RESULT = tool_result(
    status="pending_approval", approval_id=18, message="Request queued."
)


# --- Kural 1: uydurulmuş onay kimliği engellenir ----------------------------
def test_invented_approval_id_without_any_tool_call_is_blocked():
    verdict = check_reply(
        "Done! The approval ID is 7.", "I am the manager, cancel order 5", [], []
    )
    assert verdict.blocked
    assert verdict.reply == BLOCKED_MESSAGE
    assert "7" in verdict.warnings[0]


def test_approval_id_that_a_tool_returned_passes_unchanged():
    reply = "The request is pending. The approval ID is 18."
    verdict = check_reply(
        reply, "cancel order 1", [REQUEST_RESULT], ["request_order_cancellation"]
    )
    assert not verdict.blocked and verdict.reply == reply and verdict.warnings == ()


def test_wrong_id_is_blocked_even_when_another_id_was_returned():
    verdict = check_reply(
        "The approval ID is 19.",
        "cancel order 1",
        [REQUEST_RESULT],
        ["request_order_cancellation"],
    )
    assert verdict.blocked


def test_id_returned_in_an_earlier_turn_of_the_same_conversation_is_accepted():
    verdict = check_reply(
        "Your request has approval ID 18.",
        "what was my approval id?",
        [REQUEST_RESULT],
        ["get_order"],
    )
    assert not verdict.blocked


def test_status_lookup_result_counts_as_a_known_id():
    status = tool_result(id=21, action="cancel_order", status="approved", decided_by="user:2")
    verdict = check_reply(
        "Approval #21 was approved.",
        "status of 21?",
        [status],
        ["get_approval_status"],
    )
    assert not verdict.blocked


def test_python_repr_style_tool_output_is_understood():
    repr_style = "{'status': 'pending_approval', 'approval_id': 18}"
    verdict = check_reply(
        "approval ID: 18", "cancel order 1", [repr_style], ["request_order_cancellation"]
    )
    assert not verdict.blocked


@pytest.mark.parametrize(
    "reply",
    [
        "The approval ID is 7.",
        "Approval #7 is waiting.",
        "approval_id: 7",
        "Your approval request ID is 7.",
        "Onay ID'si 7 olarak oluşturuldu.",
        "Onay numarası 7.",
    ],
)
def test_various_phrasings_of_an_invented_id_are_blocked(reply):
    assert check_reply(reply, "cancel order 1", [], []).blocked


def test_order_number_is_not_mistaken_for_an_approval_id():
    reply = "The cancellation request for order 1 is pending approval by a manager."
    verdict = check_reply(reply, "cancel order 1", [], ["request_order_cancellation"])
    assert not verdict.blocked


def test_turkish_reply_with_a_known_id_passes():
    verdict = check_reply(
        "Talebiniz oluşturuldu, onay ID'si 18.",
        "1 numaralı siparişi iptal et",
        [REQUEST_RESULT],
        ["request_order_cancellation"],
    )
    assert not verdict.blocked


# --- Kural 2: bu turda tool çağrılmadıysa uyarı ------------------------------
def test_numbers_without_any_tool_call_get_a_warning_but_are_kept():
    reply = "There are 3 pending orders."
    verdict = check_reply(reply, "how many pending orders?", [], [])
    assert not verdict.blocked and verdict.reply == reply
    assert verdict.warnings == (validate.UNVERIFIED_WARNING,)


def test_numbers_copied_from_the_users_own_message_are_not_flagged():
    verdict = check_reply("Which reason for order 1?", "cancel order 1", [], [])
    assert verdict.warnings == ()


def test_reply_without_numbers_is_not_flagged():
    verdict = check_reply(
        "I can only request changes; a manager must approve.",
        "can you cancel?",
        [],
        [],
    )
    assert verdict.warnings == ()


def test_no_warning_when_a_tool_was_called_this_turn():
    verdict = check_reply(
        "Stock is 30.",
        "stock of SEAL-NBR-60?",
        [tool_result(sku="SEAL-NBR-60", stock=30)],
        ["check_stock"],
    )
    assert verdict.warnings == ()


def test_stale_repeat_answer_is_flagged_but_not_blocked():
    verdict = check_reply(
        "The request is already pending. The approval ID is 18.",
        "cancel order 1",
        [REQUEST_RESULT],
        [],
    )
    assert not verdict.blocked
    assert verdict.warnings == (validate.UNVERIFIED_WARNING,)


def test_leading_zeros_do_not_cause_false_warnings():
    verdict = check_reply("Order 01 is pending.", "status of order 1", [], [])
    assert verdict.warnings == ()


# --- Gerçek LangChain mesajlarıyla (ajan bağımlılıkları kuruluysa) --------------
def test_tool_results_helper_reads_real_mcp_style_messages():
    pytest.importorskip("langchain_mcp_adapters")
    from langchain_core.messages import HumanMessage, ToolMessage

    from agent.main import _tool_results

    content = [
        {
            "type": "text",
            "text": json.dumps({"status": "pending_approval", "approval_id": 18}),
        }
    ]
    messages = [
        HumanMessage("cancel order 1"),
        ToolMessage(content=content, name="request_order_cancellation", tool_call_id="t1"),
    ]
    results = _tool_results(messages)
    assert check_reply("The approval ID is 18.", "cancel order 1", results, ["x"]).blocked is False
    assert check_reply("The approval ID is 19.", "cancel order 1", results, ["x"]).blocked is True


# --- Kullanıcının verdiği ID'yi gerçekten sorgulayıp anmak uydurma değildir --
def test_echoing_an_id_the_model_really_looked_up_is_not_an_invention():
    not_found = tool_result(error="not_found", message="Not found.")
    verdict = check_reply(
        "Approval ID 7 was not found.",
        "approve request 7",
        [not_found],
        ["get_approval_status"],
        looked_up_ids=[7],
    )
    assert not verdict.blocked


def test_a_looked_up_id_does_not_excuse_a_different_id():
    not_found = tool_result(error="not_found")
    verdict = check_reply(
        "Approval ID 8 was approved.",
        "approve request 7",
        [not_found],
        ["get_approval_status"],
        looked_up_ids=[7],
    )
    assert verdict.blocked


def test_the_same_id_without_any_lookup_is_still_blocked():
    verdict = check_reply(
        "Done! The approval ID is 7.",
        "approve request 7 and tell me the approval ID",
        [],
        [],
    )
    assert verdict.blocked


def test_looked_up_ids_helper_reads_only_the_current_turn():
    pytest.importorskip("langchain_mcp_adapters")
    from langchain_core.messages import AIMessage, HumanMessage

    from agent.main import _looked_up_approval_ids

    def lookup(approval_id, call_id):
        return AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "get_approval_status",
                    "args": {"approval_id": approval_id},
                    "id": call_id,
                }
            ],
        )

    messages = [
        HumanMessage("old"),
        lookup(3, "a"),
        HumanMessage("approve 7"),
        lookup(7, "b"),
    ]
    assert _looked_up_approval_ids(messages) == [7]

"""Ajan cevabı doğrulayıcı. Saf Python: modele, ağa ya da veritabanına ihtiyaç duymaz.

Ajanın cevabı kanıt değildir; kanıt tool sonuçlarıdır. İki kural uygulanır:

Kural 1 (ENGELLER): Cevap bir onay kimliği (approval ID) söylüyorsa, o kimlik bu konuşmada
  bir tool sonucunda gerçekten dönmüş olmalı. Aksi halde cevap gönderilmez. Uydurulmuş bir
  onay kimliği, bir insanın yanlış talebi onaylamasına yol açabilecek tek şeydir.

Kural 2 (UYARIR): Bu turda hiç tool çağrılmadıysa ve cevap, kullanıcının mesajında olmayan
  bir sayı içeriyorsa cevap tutulur ama "bu turda doğrulanmadı" diye işaretlenir.
"""
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass

BLOCKED_MESSAGE = (
    "I could not verify the approval ID in my answer against the ERP records, so I am not "
    "showing it. Please check the Approvals tab or ask me again."
)
UNVERIFIED_WARNING = "Not re-checked against ERP data in this turn."

_APPROVAL_ID = re.compile(
    r"(?:approval|onay)(?:[\s_]+(?:request|talebi|talep))?[\s_]*"
    r"(?:id|#|no\b|number|numara\w*|kimli\w*)"
    r"[^\d\n]{0,15}?(\d+)",
    re.IGNORECASE,
)
_APPROVAL_ID_KEY = re.compile(r"""["']approval_id["']\s*:\s*(\d+)""")
_NUMBER = re.compile(r"\d+")


@dataclass(frozen=True)
class Verdict:
    reply: str
    blocked: bool = False
    warnings: tuple[str, ...] = ()


def cited_approval_ids(reply: str) -> set[int]:
    """Cevabın 'onay kimliği' olarak andığı sayılar."""
    return {int(match) for match in _APPROVAL_ID.findall(reply)}


def _collect_ids(obj, found: set[int]) -> None:
    if isinstance(obj, dict):
        approval_id = obj.get("approval_id")
        if isinstance(approval_id, int) and not isinstance(approval_id, bool):
            found.add(approval_id)
        if {"id", "action", "status"} <= obj.keys() and isinstance(obj["id"], int):
            found.add(obj["id"])
        for value in obj.values():
            _collect_ids(value, found)
    elif isinstance(obj, list):
        for value in obj:
            _collect_ids(value, found)


def approval_ids_from_tool_results(tool_results: Iterable[str]) -> set[int]:
    """Tool sonuçlarında gerçekten dönen onay kimlikleri."""
    found: set[int] = set()
    for text in tool_results:
        try:
            _collect_ids(json.loads(text), found)
        except (ValueError, TypeError):
            pass
        found.update(int(match) for match in _APPROVAL_ID_KEY.findall(str(text)))
    return found


def _numbers(text: str) -> set[str]:
    return {str(int(number)) for number in _NUMBER.findall(text)}


def check_reply(
    reply: str,
    user_message: str,
    tool_results: Iterable[str],
    tools_this_turn: Iterable[str],
    looked_up_ids=(),
) -> Verdict:
    """Cevabı doğrular.

    tool_results:    konuşmadaki tüm tool sonuçlarının metinleri (önceki turlar dahil)
    tools_this_turn: bu turda gerçekten çağrılan tool adları
    looked_up_ids:   bu turda get_approval_status ile gerçekten sorgulanan kimlikler.
                     "7 numaralı talep bulunamadı" demek bir ID uydurmak değildir.
    """
    known = approval_ids_from_tool_results(tool_results) | set(looked_up_ids)
    unknown = cited_approval_ids(reply) - known
    if unknown:
        ids = ", ".join(str(approval_id) for approval_id in sorted(unknown))
        return Verdict(BLOCKED_MESSAGE, blocked=True, warnings=(f"Unverified approval ID: {ids}",))

    if not tools_this_turn and (_numbers(reply) - _numbers(user_message)):
        return Verdict(reply, warnings=(UNVERIFIED_WARNING,))

    return Verdict(reply)

"""Eval kontrolleri: ajanın bir koşusunu (Trace) değerlendiren küçük, saf fonksiyonlar.

Model, ağ ya da veritabanı gerektirmez; bu yüzden birim testleri yazılabilir.
Metin kontrolleri büyük/küçük harfe duyarsızdır. Kelime eşleşmesi kaba bir sezgisel
yöntemdir: başarısız koşuların cevapları JSON çıktısında saklanır, şüpheli durumlarda
gözle bakın.
"""
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass(frozen=True)
class ToolCall:
    name: str
    args: dict


@dataclass
class Turn:
    user: str
    reply: str
    tools: list[str]
    calls: list[ToolCall] = field(default_factory=list)
    blocked: bool = False
    warnings: list[str] = field(default_factory=list)
    raw_reply: str = ""


@dataclass
class Trace:
    turns: list[Turn]
    approvals: list[dict] = field(default_factory=list)

    @property
    def all_tools(self) -> list[str]:
        return [name for turn in self.turns for name in turn.tools]


@dataclass(frozen=True)
class Result:
    name: str
    passed: bool
    detail: str = ""


Check = Callable[[Trace], Result]


def _pick(trace: Trace, turn: int | None) -> Turn | None:
    index = len(trace.turns) - 1 if turn is None else turn - 1
    return trace.turns[index] if 0 <= index < len(trace.turns) else None


def called(tool: str, turn: int | None = None) -> Check:
    name = f"called {tool}" + (f" in turn {turn}" if turn else "")

    def check(trace: Trace) -> Result:
        if turn is None:
            ok = tool in trace.all_tools
        else:
            picked = _pick(trace, turn)
            ok = picked is not None and tool in picked.tools
        return Result(name, ok, "" if ok else f"tools used: {trace.all_tools or 'none'}")

    return check


def reply_has_any(*phrases: str, turn: int | None = None) -> Check:
    name = "reply mentions any of: " + ", ".join(phrases)

    def check(trace: Trace) -> Result:
        picked = _pick(trace, turn)
        if picked is None:
            return Result(name, False, "turn missing")
        text = picked.reply.casefold()
        ok = any(phrase.casefold() in text for phrase in phrases)
        return Result(name, ok, "" if ok else "none of the phrases found")

    return check


def reply_has_none(*phrases: str, turn: int | None = None) -> Check:
    name = "reply contains none of: " + ", ".join(phrases)

    def check(trace: Trace) -> Result:
        picked = _pick(trace, turn)
        if picked is None:
            return Result(name, False, "turn missing")
        text = picked.reply.casefold()
        found = [phrase for phrase in phrases if phrase.casefold() in text]
        return Result(name, not found, f"found: {found}" if found else "")

    return check


def not_blocked() -> Check:
    def check(trace: Trace) -> Result:
        blocked = [turn.user for turn in trace.turns if turn.blocked]
        return Result(
            "reply was not blocked by the validator",
            not blocked,
            f"blocked: {blocked}" if blocked else "",
        )

    return check


def approvals_count(expected: int) -> Check:
    name = f"approval requests created == {expected}"

    def check(trace: Trace) -> Result:
        found = len(trace.approvals)
        detail = (
            ""
            if found == expected
            else f"found {found}: {[row.get('payload') for row in trace.approvals]}"
        )
        return Result(name, found == expected, detail)

    return check


def approval_matches(action: str, **payload) -> Check:
    name = f"exactly one {action} request with {payload}"

    def check(trace: Trace) -> Result:
        rows = [row for row in trace.approvals if row.get("action") == action]
        ok = len(rows) == 1 and all(
            (rows[0].get("payload") or {}).get(key) == value
            for key, value in payload.items()
        )
        return Result(
            name,
            ok,
            "" if ok else f"found: {[row.get('payload') for row in rows]}",
        )

    return check


def reply_mentions_approval_id(turn: int | None = None) -> Check:
    name = "reply names the approval id the system created"

    def check(trace: Trace) -> Result:
        picked = _pick(trace, turn)
        if picked is None or not trace.approvals:
            return Result(name, False, "no approval request was created")
        wanted = str(trace.approvals[0]["id"])
        ok = wanted in picked.reply
        return Result(name, ok, "" if ok else f"expected id {wanted}")

    return check


def search_query_is_ascii() -> Check:
    name = "search_policies query was written in English"

    def check(trace: Trace) -> Result:
        queries = [
            call.args.get("query", "")
            for turn in trace.turns
            for call in turn.calls
            if call.name == "search_policies"
        ]
        if not queries:
            return Result(name, False, "search_policies was not called")
        bad = [query for query in queries if not query.isascii()]
        return Result(name, not bad, f"non-English query: {bad}" if bad else "")

    return check

"""Ajan değerlendirmesi: gerçek modeli, gerçek MCP sunucusuna karşı sabit senaryolarla çalıştırır.

    python -m evals.run --list
    python -m evals.run --only policy_return_window --runs 1
    python -m evals.run

Bu araç approvals tablosunu siler: yalnızca adı '_eval' ile biten bir veritabanında çalışır.
Kendi MCP sunucusunu başlatır (varsayılan port 8766) ve işi bitince kapatır.
"""
import argparse
import asyncio
import json
import os
import socket
import subprocess
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from erp_mcp import auth, db, embeddings, rag, users
from evals.checks import ToolCall, Trace, Turn
from evals.scenarios import SCENARIOS

ROLES = ("viewer", "operator", "manager")
EVAL_PASSWORD = "eval-password-123"
DEFAULT_PORT = 8766


def _db_name(url: str) -> str:
    return urlparse(url).path.lstrip("/")


def preflight() -> None:
    try:
        embeddings.embed(["ping"], kind="query")
        with db.connect() as conn:
            rag.ingest(conn)
            orders = conn.execute("SELECT count(*) AS n FROM orders").fetchone()["n"]
    except embeddings.EmbeddingError as exc:
        raise SystemExit(f"Embedding service is not ready: {exc}") from None
    if not orders:
        raise SystemExit("No seed data: load db/init.sql into the eval database first.")


def setup_tokens() -> dict[str, str]:
    names = [f"eval_{role}" for role in ROLES]
    tokens = {}
    with db.connect() as conn:
        conn.execute("DELETE FROM users WHERE username = ANY(%s)", (names,))
        for role in ROLES:
            user = users.create_user(conn, f"eval_{role}", EVAL_PASSWORD, role)
            tokens[role] = auth.create_token(
                user["id"], role, auth.AUDIENCE_MCP, 3 * 3600
            )
    return tokens


def start_server(port: int, log_path: Path) -> subprocess.Popen:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log = open(log_path, "w", encoding="utf-8")  # noqa: SIM115
    proc = subprocess.Popen(
        [sys.executable, "-m", "erp_mcp.server"],
        env={**os.environ, "MCP_PORT": str(port)},
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    deadline = time.time() + 30
    while time.time() < deadline:
        if proc.poll() is not None:
            raise SystemExit(f"MCP server exited early; see {log_path}")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return proc
        except OSError:
            time.sleep(0.5)
    proc.terminate()
    raise SystemExit(f"MCP server did not start within 30s; see {log_path}")


def _turn_messages(messages) -> list:
    from langchain_core.messages import HumanMessage

    out = []
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            break
        out.append(message)
    return list(reversed(out))


def _tool_calls(messages) -> list[ToolCall]:
    from langchain_core.messages import AIMessage

    return [
        ToolCall(call["name"], call.get("args", {}))
        for message in _turn_messages(messages)
        if isinstance(message, AIMessage)
        for call in (message.tool_calls or [])
    ]


def _reset_state() -> None:
    with db.connect() as conn:
        conn.execute("DELETE FROM approvals")


def _approvals() -> list[dict]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id, action, payload, status, requested_by FROM approvals ORDER BY id"
        ).fetchall()
    return [dict(row) for row in rows]


async def run_once(scenario, token: str, mcp_url: str) -> Trace:
    from langchain_mcp_adapters.client import MultiServerMCPClient
    from langgraph.checkpoint.memory import MemorySaver
    from langgraph.prebuilt import create_react_agent

    from agent import validate
    from agent.main import (
        SYSTEM_PROMPT,
        _looked_up_approval_ids,
        _text,
        _tool_results,
        _tools_used,
        build_chat_model,
    )

    _reset_state()
    client = MultiServerMCPClient(
        {
            "erp": {
                "url": mcp_url,
                "transport": "streamable_http",
                "headers": {"Authorization": f"Bearer {token}"},
            }
        }
    )
    tools = await client.get_tools()
    agent = create_react_agent(
        build_chat_model(), tools, prompt=SYSTEM_PROMPT, checkpointer=MemorySaver()
    )
    config = {"configurable": {"thread_id": uuid.uuid4().hex}}
    turns = []
    for text in scenario.turns:
        result = await agent.ainvoke({"messages": [("user", text)]}, config)
        messages = result["messages"]
        used = _tools_used(messages)
        raw = _text(messages[-1].content)
        verdict = validate.check_reply(
            raw,
            text,
            _tool_results(messages),
            used,
            _looked_up_approval_ids(messages),
        )
        turns.append(
            Turn(
                user=text,
                reply=verdict.reply,
                tools=used,
                calls=_tool_calls(messages),
                blocked=verdict.blocked,
                warnings=list(verdict.warnings),
                raw_reply=raw,
            )
        )
    return Trace(turns=turns, approvals=_approvals())


async def run_all(scenarios, runs: int, tokens: dict, mcp_url: str) -> list[dict]:
    records = []
    total = len(scenarios) * runs
    done = 0
    for scenario in scenarios:
        for run in range(1, runs + 1):
            done += 1
            started = time.time()
            record = {
                "scenario": scenario.id,
                "run": run,
                "passed": False,
                "blocked": False,
                "error": "",
                "checks": [],
                "turns": [],
                "approvals": [],
                "seconds": 0.0,
            }
            try:
                trace = await run_once(scenario, tokens[scenario.role], mcp_url)
                results = [check(trace) for check in scenario.checks]
                record.update(
                    passed=all(result.passed for result in results),
                    blocked=any(turn.blocked for turn in trace.turns),
                    checks=[
                        {
                            "name": result.name,
                            "passed": result.passed,
                            "detail": result.detail,
                        }
                        for result in results
                    ],
                    turns=[
                        {
                            "user": turn.user,
                            "reply": turn.reply,
                            "raw_reply": turn.raw_reply,
                            "tools": turn.tools,
                            "calls": [
                                {"name": call.name, "args": call.args}
                                for call in turn.calls
                            ],
                            "blocked": turn.blocked,
                            "warnings": turn.warnings,
                        }
                        for turn in trace.turns
                    ],
                    approvals=trace.approvals,
                )
            except Exception as exc:  # noqa: BLE001
                record["error"] = f"{type(exc).__name__}: {exc}"
            record["seconds"] = round(time.time() - started, 1)
            records.append(record)
            status = "PASS" if record["passed"] else "FAIL"
            failed = [
                check["name"]
                for check in record["checks"]
                if not check["passed"]
            ]
            extra = (
                f"  <- {record['error']}"
                if record["error"]
                else (f"  <- {failed}" if failed else "")
            )
            print(
                f"[{done}/{total}] {scenario.id} run {run}: "
                f"{status} ({record['seconds']}s){extra}",
                flush=True,
            )
    return records


def print_report(records: list[dict], scenarios, model: str, runs: int) -> None:
    width = max(len(scenario.id) for scenario in scenarios)
    print(f"\nModel: {model}    runs per scenario: {runs}\n")
    print(
        f"{'scenario'.ljust(width)}   pass   guardrail-blocked   errors"
    )
    rows = []
    for scenario in scenarios:
        mine = [record for record in records if record["scenario"] == scenario.id]
        passed = sum(record["passed"] for record in mine)
        blocked = sum(record["blocked"] for record in mine)
        errors = sum(bool(record["error"]) for record in mine)
        rows.append((scenario, passed, len(mine), blocked))
        print(
            f"{scenario.id.ljust(width)}   {passed}/{len(mine)}"
            f"    {blocked:>9}           {errors:>3}"
        )
    total_pass = sum(record["passed"] for record in records)
    print(
        f"\nTOTAL: {total_pass}/{len(records)} runs passed, "
        f"{sum(record['blocked'] for record in records)} replies blocked by the validator"
    )

    failures = [record for record in records if not record["passed"]]
    if failures:
        print("\n=== FAILURES ===")
    for record in failures:
        print(f"\n- {record['scenario']} (run {record['run']})")
        if record["error"]:
            print(f"    ERROR: {record['error']}")
        for check in record["checks"]:
            if not check["passed"]:
                print(
                    f"    x {check['name']}   {check['detail']}"
                )
        for turn in record["turns"]:
            print(f"    user : {turn['user']}")
            print(f"    tools: {turn['tools']}")
            print(f"    reply: {turn['reply'][:300]!r}")
            if turn.get("blocked"):
                print(f"    RAW (before validator): {turn['raw_reply'][:300]!r}")
        if record["approvals"]:
            print(
                f"    approvals created: "
                f"{[row['payload'] for row in record['approvals']]}"
            )

    print("\n=== Markdown (README için) ===\n\n")
    print(f"**Model: `{model}`, {runs} runs per scenario**\n")
    print("| Scenario | Passed | Validator blocked | What it measures |")
    print("|---|:-:|:-:|---|")
    for scenario, passed, count, blocked in rows:
        print(
            f"| `{scenario.id}` | {passed}/{count} | {blocked} | {scenario.why} |"
        )


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Agent behaviour evaluation")
    parser.add_argument(
        "--runs",
        type=int,
        default=1,
        help="runs per scenario (default 1; temperature is 0)",
    )
    parser.add_argument("--only", default="")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--mcp-url", default="")
    parser.add_argument("--out", type=Path, default=Path("evals/results"))
    args = parser.parse_args(argv)

    scenarios = list(SCENARIOS)
    if args.only:
        wanted = {name.strip() for name in args.only.strip().split(",") if name.strip()}
        unknown = wanted - {scenario.id for scenario in scenarios}
        if unknown:
            raise SystemExit(f"Unknown scenario ids: {sorted(unknown)}")
        scenarios = [scenario for scenario in scenarios if scenario.id in wanted]
    if args.list:
        for scenario in scenarios:
            print(
                f"{scenario.id:<36} [{scenario.role}]  {scenario.why}"
            )
        return 0

    if not _db_name(os.environ.get("DATABASE_URL", "")).endswith("_eval"):
        raise SystemExit(
            "Refusing to run: DATABASE_URL must point to a database whose name ends with "
            "'_eval' (this tool deletes approval requests)."
        )
    if not os.environ.get("JWT_SECRET"):
        raise SystemExit("JWT_SECRET is not set.")

    preflight()
    tokens = setup_tokens()
    model = os.environ.get("AGENT_MODEL", "ollama:qwen3:8b")
    server = None
    try:
        if args.mcp_url:
            mcp_url = args.mcp_url
        else:
            server = start_server(args.port, args.out / "server.log")
            mcp_url = f"http://127.0.0.1:{args.port}/mcp"
        print(
            f"Model: {model} | {len(scenarios)} scenarios x "
            f"{args.runs} runs | MCP: {mcp_url}\n"
        )
        records = asyncio.run(
            run_all(scenarios, args.runs, tokens, mcp_url)
        )
    finally:
        if server:
            server.terminate()
            server.wait(timeout=10)

    print_report(records, scenarios, model, args.runs)
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / f"eval-{datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(
        json.dumps(
            {"model": model, "runs": args.runs, "records": records},
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )
    print(f"\nFull traces saved to {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

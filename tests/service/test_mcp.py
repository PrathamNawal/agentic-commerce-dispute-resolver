import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from service import audit, policies, refunds
from tests.service.test_audit import URL, conn  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]


def session_calls(*calls):
    """Start `python -m mcp_server` and run the calls through a real MCP client session."""
    async def run():
        params = StdioServerParameters(command=sys.executable, args=["-m", "mcp_server"], cwd=ROOT,
                                       env={"DATABASE_URL": URL})
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            tools = {t.name for t in (await session.list_tools()).tools}
            results = [await session.call_tool(name, args) for name, args in calls]
            return tools, [(r.isError, r.content[0].text if r.isError else
                            (r.structuredContent or json.loads(r.content[0].text))) for r in results]

    return asyncio.run(run())


def test_tools(conn):
    conn.execute("INSERT INTO cases (id, external_id, source, merchant, item, agent_mode, state, record) "
                 "VALUES ('c1', 'e1', 't', 'm', 'i', 'scripted', 'awaiting_review', %s)",
                 (json.dumps({"transaction": {"amount_usd": 50}, "gold_resolution": "deny"}),))
    policies.seed(conn)
    refunds.send_refund(conn, case_id="c2", amount_usd=9)

    tools, results = session_calls(
        ("get_case", {"case_id": "c1"}),
        ("search_policy", {"query": "bike rack weld snapped", "k": 1}),
        ("get_refund_status", {"case_id": "c1"}),
        ("get_refund_status", {"case_id": "c2"}),
        ("request_refund", {"case_id": "c1", "amount_usd": 20, "reason": "broken"}),
        ("request_refund", {"case_id": "c1", "amount_usd": 51, "reason": "too much"}),
        ("request_refund", {"case_id": "nope", "amount_usd": 1, "reason": "x"}),
    )
    case, search, none, paid, asked, too_much, unknown = results
    assert tools == {"get_case", "search_policy", "get_refund_status", "request_refund"}
    assert case[1]["state"] == "awaiting_review" and "gold_resolution" not in case[1]["record"]
    assert "Summit" in search[1]["result"][0]["title"]
    assert none[1] == {"status": "none"} and paid[1]["status"] == "succeeded"
    assert asked[1]["paid"] is False
    assert too_much[0] and "more than the purchase" in too_much[1]
    assert unknown[0] and "no case" in unknown[1]
    # Asking recorded one request and paid nothing.
    assert [(e["action"], e["case_id"]) for e in audit.entries(conn)] == [("refund_requested", "c1")]
    assert refunds.get_refund(conn, "c1") is None
    assert conn.execute("SELECT count(*) FROM sandbox_payments").fetchone()[0] == 1


def test_missing_cases_table(conn):
    conn.execute("DROP TABLE cases CASCADE")
    _, [(failed, message)] = session_calls(("get_case", {"case_id": "c1"}))
    assert failed and "run the migrations" in message

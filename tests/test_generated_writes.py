# Copyright 2026 MSPbots.ai
# SPDX-License-Identifier: Apache-2.0
"""Write, delete and restricted-read generated tools: each is checked against the rules every tool obeys.

The vendor is a httpx.MockTransport."""
import json

import httpx
import pytest
from mcp.server.fastmcp import FastMCP
from starlette.testclient import TestClient

from datto_rmm_mcp.__main__ import _build_http_app
from datto_rmm_mcp.api_client import DattoClient
from datto_rmm_mcp.config import Settings
from datto_rmm_mcp.server import create_mcp_server
from datto_rmm_mcp.tools import explicit, generated
from datto_rmm_mcp.tools.generated_notes import NEVER_SERVED, NOTES
from datto_rmm_mcp.tools.generated_ops import OPS

ALL = ("read", "restricted_read", "write", "high_risk")
WRITES = [o for o in OPS if o["cls"] in ("write", "high_risk") and o["name"] not in NEVER_SERVED]
DELETES = [o for o in WRITES if o["method"] == "DELETE"]
RESTRICTED = [o for o in OPS if o["cls"] == "restricted_read"]
BY = {o["name"]: o for o in OPS}


def _val(p):
    return {"string": "v1", "integer": 7, "number": 1.5, "boolean": True, "object": {"k": "v"}}.get(p["type"], "v1")


def _args(op):
    a = {p["py"]: _val(p) for p in op["params"] if p["req"]}
    if op["body"]:
        a["body"] = {"k": "v"}
    return a


def _harness(respond):
    """A server with every class registered, a client on a MockTransport, and the list of vendor calls (token calls excluded)."""
    sent = []

    def handler(request):
        if request.url.path.endswith("/auth/oauth/token"):
            return httpx.Response(200, json={"access_token": "T"})
        sent.append(request)
        return respond(request)

    client = DattoClient("k", "s", "https://x.example", transport=httpx.MockTransport(handler))
    mcp = FastMCP("t")
    generated.register(mcp, lambda: client, check_grant=lambda n: True, served=ALL)

    async def call(name, args):
        res = await mcp.call_tool(name, args)
        blocks = res[0] if isinstance(res, tuple) else res
        return blocks[0].text

    return call, sent, mcp


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    from datto_rmm_mcp import api_client

    async def fast(_):
        return None

    monkeypatch.setattr(api_client.asyncio, "sleep", fast)


def test_all_classes_served_and_reset_keys_registered():
    assert generated.SERVED == ALL
    assert not NEVER_SERVED
    _, _, mcp = _harness(lambda r: httpx.Response(200))
    assert "dattormm_reset_api_keys" in {t.name for t in mcp._tool_manager.list_tools()}


def test_counts():
    assert (len([o for o in WRITES if o["method"] != "DELETE"]), len(DELETES), len(RESTRICTED)) == (12, 3, 22)
    assert len(WRITES) == 15 and len(OPS) == 54


def test_no_confirm_and_descriptions_say_what_changes():
    _, _, mcp = _harness(lambda r: httpx.Response(200))
    tools = {t.name: t for t in mcp._tool_manager.list_tools()}
    for op in WRITES:
        t = tools[op["name"]]
        assert "confirm" not in t.parameters["properties"], op["name"]
        assert "confirm" not in t.description
        assert op["name"] in NOTES and NOTES[op["name"]] in t.description
        assert "[not yet tested with a live account]" in t.description
        assert t.annotations.readOnlyHint is False
        assert t.meta["requiresExplicitGrant"] is True
    for op in DELETES:
        d = tools[op["name"]].description.lower()
        assert "recoverable" in d, op["name"]
        assert tools[op["name"]].annotations.destructiveHint is True
    for op in RESTRICTED:
        assert tools[op["name"]].annotations.readOnlyHint is True


@pytest.mark.asyncio
@pytest.mark.parametrize("op", WRITES, ids=lambda o: o["name"])
async def test_runs_without_confirm_and_sends_once(op):
    body = {"id": 1, "uid": "S1"}  # a site create is only confirmed by the new site's uid
    call, sent, _ = _harness(lambda r: httpx.Response(200, json=body))
    out = json.loads(await call(op["name"], _args(op)))
    assert out == body and len(sent) == 1 and sent[0].method == op["method"]
    assert sent[0].url.path.startswith("/api/v")


@pytest.mark.asyncio
@pytest.mark.parametrize("op", WRITES, ids=lambda o: o["name"])
@pytest.mark.parametrize(
    "outcome",
    [302, 307, 308, 500, 502, 503, 504, 408, httpx.ReadTimeout, httpx.ReadError, httpx.RemoteProtocolError],
)
async def test_unclear_result_is_sent_once_and_says_so(op, outcome):
    def respond(request):
        if isinstance(outcome, type):
            raise outcome("boom", request=request)
        return httpx.Response(outcome, headers={"Location": "https://y.example/moved"}, json={"message": "text"})

    call, sent, _ = _harness(respond)
    err = json.loads(await call(op["name"], _args(op)))["error"]
    assert len(sent) == 1 and all(r.url.host == "x.example" for r in sent)
    assert err["retryable"] is False
    assert "may already have been carried out" in err["message"] and "Check in Datto RMM first" in err["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("op", WRITES, ids=lambda o: o["name"])
async def test_429_was_not_carried_out_and_is_retryable(op):
    call, sent, _ = _harness(lambda r: httpx.Response(429, headers={"Retry-After": "1"}, json={"message": "slow"}))
    err = json.loads(await call(op["name"], _args(op)))["error"]
    assert len(sent) == 1
    assert err["code"] == "rate_limited" and err["retryable"] is True and err["http_status"] == 429
    assert "not carried out" in err["message"] and "send it again" in err["message"] and "may already" not in err["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("op", WRITES, ids=lambda o: o["name"])
@pytest.mark.parametrize("status", [400, 404, 409, 422])
async def test_refusal_gives_the_vendor_reason(op, status):
    call, sent, _ = _harness(lambda r: httpx.Response(status, json={"message": "Variable name already exists"}))
    err = json.loads(await call(op["name"], _args(op)))["error"]
    assert len(sent) == 1 and err["retryable"] is False
    assert "Variable name already exists" in err["message"] and "may already" not in err["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", [httpx.ConnectError, httpx.ConnectTimeout])
async def test_connect_failure_says_not_sent(outcome):
    op = BY["dattormm_create_site_variable"]

    def respond(request):
        raise outcome("boom", request=request)

    call, _, _ = _harness(respond)
    err = json.loads(await call(op["name"], _args(op)))["error"]
    assert err["retryable"] is False and "not sent" in err["message"]


@pytest.mark.asyncio
async def test_empty_204_is_ok():
    op = BY["dattormm_delete_account_variable"]
    call, sent, _ = _harness(lambda r: httpx.Response(204))
    assert json.loads(await call(op["name"], _args(op))) == {"ok": True} and len(sent) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [200, 201, 202])
async def test_empty_200_201_202_is_unknown(status):
    op = BY["dattormm_delete_account_variable"]
    call, sent, _ = _harness(lambda r: httpx.Response(status))
    err = json.loads(await call(op["name"], _args(op)))["error"]
    assert "Result unknown" in err["message"] and err["retryable"] is False and len(sent) == 1


@pytest.mark.asyncio
async def test_secrets_in_responses_are_dropped():
    body = {
        "uid": "s1",
        "proxySettings": {"host": "p", "password": "PW", "username": "u"},
        "apiAccessKey": "AK",
        "apiSecretKey": "SK",
        "variables": [
            {"id": 1, "name": "a", "value": "HIDDEN", "masked": True},
            {"id": 2, "name": "b", "value": "shown", "masked": False},
        ],
    }
    call, _, _ = _harness(lambda r: httpx.Response(200, json=body))
    for name in ("dattormm_update", "dattormm_update_proxy", "dattormm_get_site", "dattormm_get_site_variables"):
        out = await call(name, _args(BY[name]))
        assert not any(s in out for s in ("PW", "AK", "SK", "HIDDEN")), name
        assert '"host":"p"' in out or name.endswith("variables")
    assert "shown" in out


@pytest.mark.asyncio
async def test_restricted_read_cut_list_says_how_to_continue():
    rows = [{"id": i} for i in range(120)]
    call, _, _ = _harness(lambda r: httpx.Response(200, json={"pageDetails": {"nextPageUrl": "u"}, "users": rows}))
    out = json.loads(await call("dattormm_get_users", {"max": 120}))
    assert len(out["users"]) == generated.MAX_ITEMS + 1
    assert "page" in out["users"][-1]["_truncated"] and "max=50" in out["users"][-1]["_truncated"]


@pytest.mark.asyncio
@pytest.mark.parametrize("op", RESTRICTED, ids=lambda o: o["name"])
async def test_restricted_reads_hold_back_remote_links_and_udfs(op):
    row = {"id": 1, "webRemoteUrl": "https://r", "udf": {"udf1": "S"}, "udfs": [{"valueString": "S"}], "createdBy": "p"}
    call, sent, _ = _harness(lambda r: httpx.Response(200, json={"items": [row]}))
    out = await call(op["name"], _args(op))
    assert json.loads(out) == {"items": [{"id": 1}]} and sent[0].method == "GET"


@pytest.fixture
def rpc(monkeypatch):
    sent = []

    async def send(client, request, **kw):
        sent.append(request)
        if request.url.path.endswith("/auth/oauth/token"):
            return httpx.Response(200, json={"access_token": "T"}, request=request)
        return httpx.Response(200, json={}, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    settings = Settings()
    app = _build_http_app(create_mcp_server(settings, check_grant=explicit.opened), settings)
    auth = {"X-Datto-Api-Key": "k", "X-Datto-Api-Secret": "s", "X-Datto-Api-Url": "https://x.example"}
    with TestClient(app) as client:

        def call(method, params=None, headers=None):
            r = client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
                headers={"Accept": "application/json, text/event-stream", **auth, **(headers or {})},
            )
            body = r.text
            if r.headers.get("content-type", "").startswith("text/event-stream"):
                body = next(l[5:] for l in r.text.splitlines() if l.startswith("data:"))
            return json.loads(body)["result"]

        call.sent = sent
        yield call


def test_off_by_default_even_if_served(rpc):
    names = {o["name"] for o in WRITES + RESTRICTED}
    plain = {t["name"] for t in rpc("tools/list")["tools"]}
    assert not names & plain
    for name in sorted(names)[:5]:
        res = rpc("tools/call", {"name": name, "arguments": {}})
        assert res["isError"] and "Unknown tool" in res["content"][0]["text"]
    assert not rpc.sent
    opened = {t["name"]: t for t in rpc("tools/list", headers={explicit.HEADER: "1"})["tools"]}
    assert names <= set(opened) and "dattormm_reset_api_keys" in opened
    assert all(opened[n]["_meta"][explicit.MARK] is True for n in names)

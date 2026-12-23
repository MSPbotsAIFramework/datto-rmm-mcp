# Copyright 2026 MSPbots.ai
# SPDX-License-Identifier: Apache-2.0
"""The one tool that returns a secret in plain text (dattormm_reset_api_keys) and everything that must not follow from it.

The vendor is a httpx.MockTransport or a patched httpx send; no real account is used."""
import json
import logging

import httpx
import pytest
from mcp.server.fastmcp import FastMCP
from starlette.testclient import TestClient

from datto_rmm_mcp.__main__ import _build_http_app
from datto_rmm_mcp.api_client import DattoClient
from datto_rmm_mcp.config import Settings
from datto_rmm_mcp.server import create_mcp_server
from datto_rmm_mcp.tools import explicit, generated
from datto_rmm_mcp.tools.generated_notes import PLAIN_SECRET_TOOLS
from datto_rmm_mcp.tools.generated_ops import OPS

NAME = "dattormm_reset_api_keys"
NEW_KEY, NEW_SECRET = "NEWKEY-4711", "NEWSECRET-4712"
KEYS = {"apiAccessKey": NEW_KEY, "apiSecretKey": NEW_SECRET}
LEAKS = (NEW_KEY, NEW_SECRET, "PW-9")
OTHERS = [o for o in OPS if o["name"] != NAME]
CHANGES = [o for o in OPS if o["cls"] in generated.CHANGING]
OPEN = {explicit.HEADER: "1"}
AUTH = {"X-Datto-Api-Key": "k", "X-Datto-Api-Secret": "s", "X-Datto-Api-Url": "https://x.example"}


def _args(op):
    a = {p["py"]: (7 if p["type"] == "integer" else "v1") for p in op["params"] if p["req"]}
    if op["body"]:
        a["body"] = {"k": "v"}
    return a


def _harness(respond):
    sent = []

    def handler(request):
        if request.url.path.endswith("/auth/oauth/token"):
            return httpx.Response(200, json={"access_token": "T"})
        sent.append(request)
        return respond(request)

    client = DattoClient("k", "s", "https://x.example", transport=httpx.MockTransport(handler))
    mcp = FastMCP("t")
    generated.register(mcp, lambda: client, check_grant=lambda n: True)

    async def call(n, args):
        res = await mcp.call_tool(n, args)
        blocks = res[0] if isinstance(res, tuple) else res
        return blocks[0].text

    return call, sent, mcp


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    from datto_rmm_mcp import api_client

    async def fast(_):
        return None

    monkeypatch.setattr(api_client.asyncio, "sleep", fast)


def test_only_reset_api_keys_is_plain_secret():
    assert PLAIN_SECRET_TOOLS == {NAME}


def test_description_starts_with_the_plain_text_warning():
    _, _, mcp = _harness(lambda r: httpx.Response(200))
    t = {t.name: t for t in mcp._tool_manager.list_tools()}[NAME]
    assert t.description.startswith("Returns a password / secret in plain text")
    assert "[not yet tested with a live account]" in t.description
    assert t.meta["requiresExplicitGrant"] is True
    assert "confirm" not in t.parameters["properties"]
    assert t.annotations.readOnlyHint is False and t.annotations.destructiveHint is True
    others = [x for x in mcp._tool_manager.list_tools() if x.name != NAME]
    assert not any("in plain text" in x.description for x in others)


@pytest.mark.asyncio
async def test_answer_has_the_new_key_and_secret():
    call, sent, _ = _harness(lambda r: httpx.Response(200, json=KEYS))
    out = json.loads(await call(NAME, {}))
    assert out == KEYS and len(sent) == 1 and sent[0].method == "POST" and sent[0].url.path.endswith("/user/resetApiKeys")


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", [429, 500, 503, 301, 307, 308, httpx.ReadTimeout, httpx.ReadError, httpx.ConnectError])
async def test_failures_leak_nothing_and_say_the_right_thing(outcome, caplog):
    def respond(request):
        if isinstance(outcome, type):
            raise outcome(f"boom {NEW_KEY} {NEW_SECRET}", request=request)
        return httpx.Response(outcome, headers={"Location": "https://y.example/m", "Retry-After": "1"},
                              json={"message": f"x {NEW_KEY} {NEW_SECRET}", **KEYS, "password": "PW-9"})

    call, sent, _ = _harness(respond)
    with caplog.at_level(logging.DEBUG):
        out = await call(NAME, {})
    err = json.loads(out)["error"]
    assert len(sent) == 1 and all(r.url.host == "x.example" for r in sent)
    assert not any(s in out for s in LEAKS)
    assert not any(s in caplog.text for s in LEAKS)
    if outcome == 429:
        assert err["retryable"] is True and "not carried out" in err["message"].lower()
    elif outcome is httpx.ConnectError:
        assert err["retryable"] is False and "not sent" in err["message"]
    else:
        assert err["retryable"] is False and "may already have been carried out" in err["message"]
        assert "Check in Datto RMM first" in err["message"]


@pytest.mark.asyncio
async def test_refusal_gives_the_reason_without_keys():
    call, _, _ = _harness(lambda r: httpx.Response(403, json={"message": "Not allowed", **KEYS}))
    out = await call(NAME, {})
    err = json.loads(out)["error"]
    assert "Not allowed" in err["message"] and err["retryable"] is False
    assert not any(s in out for s in LEAKS)


@pytest.mark.asyncio
@pytest.mark.parametrize("op", OTHERS, ids=lambda o: o["name"])
async def test_no_other_tool_shows_keys_or_passwords(op, caplog):
    row = {**KEYS, "password": "PW-9", "id": 1, "proxySettings": {"password": "PW-9"},
           "items": [{**KEYS, "password": "PW-9", "id": 2}], "APIACCESSKEY": NEW_KEY}
    call, _, _ = _harness(lambda r: httpx.Response(200, json=row))
    with caplog.at_level(logging.DEBUG):
        out = await call(op["name"], _args(op))
    assert not any(s in out for s in LEAKS), op["name"]
    assert not any(s in caplog.text for s in LEAKS)
    for n in ("apiaccesskey", "apisecretkey", "password"):
        assert n not in out.lower(), op["name"]


@pytest.mark.asyncio
@pytest.mark.parametrize("op", OTHERS, ids=lambda o: o["name"])
async def test_no_other_tool_shows_keys_in_errors(op):
    call, _, _ = _harness(lambda r: httpx.Response(400, json={"message": "bad", **KEYS, "password": "PW-9"}))
    out = await call(op["name"], _args(op))
    assert not any(s in out for s in LEAKS), op["name"]


@pytest.mark.parametrize("op", CHANGES, ids=lambda o: o["name"])
def test_every_non_read_tool_is_gated_and_annotated(op):
    _, _, mcp = _harness(lambda r: httpx.Response(200))
    t = {t.name: t for t in mcp._tool_manager.list_tools()}[op["name"]]
    assert t.meta["requiresExplicitGrant"] is True
    assert t.annotations.readOnlyHint is False
    assert "[not yet tested with a live account]" in t.description
    if op["method"] == "DELETE":
        assert t.annotations.destructiveHint is True
    if op["name"] in ("dattormm_create", "dattormm_create_site_variable", "dattormm_create_account_variable"):
        assert t.annotations.destructiveHint is False


def test_every_read_tool_is_gated_and_read_only():
    _, _, mcp = _harness(lambda r: httpx.Response(200))
    for t in mcp._tool_manager.list_tools():
        assert t.meta["requiresExplicitGrant"] is True
    for op in OPS:
        if op["cls"] in ("read", "restricted_read"):
            ann = {t.name: t for t in mcp._tool_manager.list_tools()}[op["name"]].annotations
            assert ann.readOnlyHint is True and ann.destructiveHint is False


@pytest.mark.asyncio
@pytest.mark.parametrize("op", CHANGES, ids=lambda o: o["name"])
@pytest.mark.parametrize("status", [301, 302, 307, 308])
async def test_writes_never_follow_a_redirect(op, status):
    call, sent, _ = _harness(lambda r: httpx.Response(status, headers={"Location": "https://y.example/moved"}))
    err = json.loads(await call(op["name"], _args(op)))["error"]
    assert len(sent) == 1 and sent[0].url.host == "x.example"
    assert err["retryable"] is False and "may already have been carried out" in err["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["dattormm_get_site_devices_1", "dattormm_get_users"])
async def test_cut_answers_say_how_to_get_the_next_page(name):
    op = next(o for o in OPS if o["name"] == name)
    rows = [{"id": i} for i in range(200)]
    call, _, _ = _harness(lambda r: httpx.Response(200, json={"pageDetails": {"nextPageUrl": "u"}, "devices": rows, "users": rows}))
    out = await call(name, {**_args(op), "max": 200})
    assert "page" in out and "max=50" in out


@pytest.fixture
def rpc(monkeypatch):
    sent = []

    async def send(client, request, **kw):
        sent.append(request)
        if request.url.path.endswith("/auth/oauth/token"):
            return httpx.Response(200, json={"access_token": "T"}, request=request)
        return httpx.Response(200, json=KEYS, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    settings = Settings()
    app = _build_http_app(create_mcp_server(settings, check_grant=explicit.opened), settings)
    with TestClient(app) as client:

        def call(method, params=None, headers=None):
            r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
                            headers={"Accept": "application/json, text/event-stream", **AUTH, **(headers or {})})
            body = r.text
            if r.headers.get("content-type", "").startswith("text/event-stream"):
                body = next(l[5:] for l in r.text.splitlines() if l.startswith("data:"))
            return json.loads(body)["result"]

        call.sent = sent
        yield call


def test_reset_api_keys_over_http_needs_the_header(rpc):
    assert NAME not in {t["name"] for t in rpc("tools/list")["tools"]}
    res = rpc("tools/call", {"name": NAME, "arguments": {}})
    assert res["isError"] and "Unknown tool" in res["content"][0]["text"]
    assert not [r for r in rpc.sent if "resetApiKeys" in r.url.path]
    listed = {t["name"]: t for t in rpc("tools/list", headers=OPEN)["tools"]}
    assert listed[NAME]["description"].startswith("Returns a password / secret in plain text")
    assert listed[NAME]["_meta"][explicit.MARK] is True
    res = rpc("tools/call", {"name": NAME, "arguments": {}}, headers=OPEN)
    assert not res.get("isError")
    assert json.loads(res["content"][0]["text"]) == KEYS
    assert len([r for r in rpc.sent if "resetApiKeys" in r.url.path]) == 1


def test_other_tools_over_http_never_show_keys(rpc):
    res = rpc("tools/call", {"name": "dattormm_get_user_account", "arguments": {}}, headers=OPEN)
    text = res["content"][0]["text"]
    assert not any(s in text for s in LEAKS)


@pytest.mark.asyncio
async def test_long_secret_kept_whole_but_other_tools_cut_at_600():
    long = "T" * 1500
    call, _, _ = _harness(lambda r: httpx.Response(200, json={"apiAccessKey": long, "apiSecretKey": "https://s.example/dl?sig=" + long}))
    out = json.loads(await call(NAME, {}))
    assert out["apiAccessKey"] == long and out["apiSecretKey"].endswith(long)
    assert not generated._FULL.get()
    call2, _, _ = _harness(lambda r: httpx.Response(200, json={"version": long}))
    normal = json.loads(await call2("dattormm_get_status", {}))
    assert normal["version"] == "T" * generated.MAX_STR + "…"
    assert json.loads(generated.render({"name": long}))["name"] == "T" * generated.MAX_STR + "…"
    assert json.loads(generated.render({"name": long}, full=True))["name"] == long


def test_total_cap_still_says_so_for_secret_tools():
    out = json.loads(generated.render({"a": "x" * 20000, "b": "y" * 20000}, full=True))
    assert out["truncated"] is True and str(generated.MAX_CHARS) in out["note"]

# Copyright 2026 MSPbots.ai
# SPDX-License-Identifier: Apache-2.0
"""Tools shipped switched off, over HTTP as a gateway or the Context Engine calls this server. All transport is mocked."""
import json

import httpx
import pytest
from starlette.testclient import TestClient

from datto_rmm_mcp.__main__ import _build_http_app
from datto_rmm_mcp.config import Settings
from datto_rmm_mcp.server import create_mcp_server
from datto_rmm_mcp.tools import explicit
from datto_rmm_mcp.tools.generated import SERVED
from datto_rmm_mcp.tools.generated_ops import OPS

OPEN = {explicit.HEADER: "1"}
AUTH = {"X-Datto-Api-Key": "k", "X-Datto-Api-Secret": "s", "X-Datto-Api-Url": "https://x.example"}
NEW_READ = {op["name"] for op in OPS if op["cls"] in SERVED}


def _before_names():
    """Tool names of the server as it was before the generated tools: no grant gate, nothing generated registered."""
    mcp = create_mcp_server(Settings())
    return {t["name"]: t for t in _list_in_process(mcp)}


def _list_in_process(mcp):
    import asyncio

    return [t.model_dump(by_alias=True) for t in asyncio.run(mcp.list_tools())]


@pytest.fixture
def rpc(monkeypatch):
    sent = []

    async def send(client, request, **kw):
        sent.append(request)
        if request.url.path.endswith("/auth/oauth/token"):
            return httpx.Response(200, json={"access_token": "T", "expires_in": 3600}, request=request)
        return httpx.Response(200, json={"ok": True}, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    settings = Settings()
    app = _build_http_app(create_mcp_server(settings, check_grant=explicit.opened), settings)
    with TestClient(app) as client:

        def call(method, params=None, headers=None):
            r = client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
                headers={"Accept": "application/json, text/event-stream", **AUTH, **(headers or {})},
            )
            assert r.status_code == 200, r.text
            body = r.text
            if r.headers.get("content-type", "").startswith("text/event-stream"):
                body = next(l[5:] for l in r.text.splitlines() if l.startswith("data:"))
            return json.loads(body)["result"]

        call.sent = sent
        yield call


def tools(result):
    return {t["name"]: t for t in result["tools"]}


def test_served_classes():
    assert SERVED == ("read", "restricted_read", "write", "high_risk")


def test_listing_without_the_header_is_unchanged(rpc):
    plain = tools(rpc("tools/list"))
    assert set(plain) == set(_before_names())
    assert not NEW_READ & set(plain)
    assert not any((t.get("_meta") or {}).get(explicit.MARK) is True for t in plain.values())


def test_new_tools_listed_only_with_the_header_and_marked(rpc):
    before = tools(rpc("tools/list"))
    after = tools(rpc("tools/list", headers=OPEN))
    new = set(after) - set(before)
    assert new == NEW_READ and new
    assert all(after[n]["_meta"][explicit.MARK] is True for n in new)
    assert {n: after[n] for n in before} == before
    assert set(tools(rpc("tools/list"))) == set(before)


def test_a_new_tool_is_refused_without_the_header(rpc):
    name = sorted(NEW_READ)[0]
    res = rpc("tools/call", {"name": name, "arguments": {}})
    assert res["isError"] and "Unknown tool" in res["content"][0]["text"]
    assert not rpc.sent


@pytest.mark.parametrize("cls", ["write", "high_risk", "restricted_read"])
def test_the_header_opens_writes_and_restricted_reads_and_nothing_else_does(rpc, cls):
    names = {op["name"] for op in OPS if op["cls"] == cls}
    assert names
    assert not names & set(tools(rpc("tools/list")))
    listed = tools(rpc("tools/list", headers=OPEN))
    assert names <= set(listed)
    for n in names:
        assert listed[n]["_meta"][explicit.MARK] is True
        assert "confirm" not in listed[n]["inputSchema"].get("properties", {})
    for name in names:  # without the header the answer is the same as for a tool that does not exist
        res = rpc("tools/call", {"name": name, "arguments": {}})
        unknown = rpc("tools/call", {"name": "dattormm_nonexistent", "arguments": {}})
        assert res["isError"] and res["content"][0]["text"].split(":")[0] == unknown["content"][0]["text"].split(":")[0]
    assert not [r for r in rpc.sent if "/api/" in r.url.path]

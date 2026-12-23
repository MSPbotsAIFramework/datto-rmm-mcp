"""Independent checks of the unregistered write/delete/restricted-read generated tools."""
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
from datto_rmm_mcp.tools.generated_notes import NEVER_SERVED, PLAIN_SECRET_TOOLS
from datto_rmm_mcp.tools.generated_ops import OPS

ALL = ("read", "restricted_read", "write", "high_risk")
BY = {o["name"]: o for o in OPS}
WRITES = [o for o in OPS if o["cls"] in ("write", "high_risk") and o["name"] not in NEVER_SERVED]
NEW = [o for o in OPS if o["cls"] != "read" and o["name"] not in NEVER_SERVED]


def _args(op):
    a = {p["py"]: (7 if p["type"] == "integer" else "v1") for p in op["params"] if p["req"]}
    if op["body"]:
        a["body"] = {"k": "v"}
    return a


def _harness(respond, token=None, served=ALL):
    sent = []

    def handler(request):
        if request.url.path.endswith("/auth/oauth/token"):
            if token is not None:
                return token(request)
            return httpx.Response(200, json={"access_token": "T"})
        sent.append(request)
        return respond(request)

    client = DattoClient("k", "s", "https://x.example", transport=httpx.MockTransport(handler))
    mcp = FastMCP("t")
    generated.register(mcp, lambda: client, check_grant=lambda n: True, served=served)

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


def test_old_tools_keep_confirm_and_new_have_none():
    from datto_rmm_mcp.config import Settings

    mcp = create_mcp_server(Settings(), check_grant=explicit.opened)
    tools = {t.name: t for t in mcp._tool_manager.list_tools()}
    for n in ("dattormm_run_component", "dattormm_resolve_alert"):
        assert "confirm" in tools[n].parameters["properties"] and "confirm" in tools[n].parameters["required"] or \
            tools[n].parameters["properties"]["confirm"]
    _, _, g = _harness(lambda r: httpx.Response(200))
    for t in g._tool_manager.list_tools():
        assert "confirm" not in t.parameters["properties"]


@pytest.mark.asyncio
@pytest.mark.parametrize("op", WRITES, ids=lambda o: o["name"])
@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
async def test_redirect_not_followed_even_with_target_ok(op, status):
    def respond(r):
        if r.url.host == "evil.example":
            return httpx.Response(200, json={"id": 1})
        return httpx.Response(status, headers={"Location": "https://evil.example/x"})

    call, sent, _ = _harness(respond)
    err = json.loads(await call(op["name"], _args(op)))["error"]
    assert len(sent) == 1 and err["retryable"] is False and "Check in Datto RMM first" in err["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("op", WRITES, ids=lambda o: o["name"])
async def test_total_requests_one_write_plus_token(op):
    seen = []

    def token(r):
        seen.append("tok")
        return httpx.Response(200, json={"access_token": "T"})

    call, sent, _ = _harness(lambda r: httpx.Response(503), token=token)
    await call(op["name"], _args(op))
    assert len(sent) == 1 and len(seen) == 1


@pytest.mark.asyncio
async def test_token_429_on_write_wording():
    op = BY["dattormm_move_device"]
    call, sent, _ = _harness(lambda r: httpx.Response(200), token=lambda r: httpx.Response(429))
    err = json.loads(await call(op["name"], _args(op)))["error"]
    assert not sent
    assert err["retryable"] is True
    assert "not carried out" in err["message"] and "send it again" in err["message"], err["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [500, 502])
async def test_token_5xx_on_write_says_not_sent(status):
    op = BY["dattormm_move_device"]
    call, sent, _ = _harness(lambda r: httpx.Response(200), token=lambda r: httpx.Response(status))
    err = json.loads(await call(op["name"], _args(op)))["error"]
    assert not sent and err["retryable"] is False
    assert "not sent" in err["message"] and "Could not confirm" not in err["message"], err["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["a/b", "..", ".", "", "x?y=1", "x#f", "%2e%2e"])
async def test_path_values_cannot_escape(bad):
    op = BY["dattormm_delete_site_variable"]
    call, sent, _ = _harness(lambda r: httpx.Response(204))
    await call(op["name"], {"site_uid": bad, "variable_id": 7})
    for r in sent:
        assert r.url.path.startswith("/api/v2/site/") and r.url.path.count("/") == 6 and not r.url.query
        assert r.method == "DELETE"


@pytest.mark.asyncio
async def test_truncation_hint_names_size_for_activities():
    """The note must point at paging parameters the tool actually has."""
    rows = [{"id": i} for i in range(120)]
    call, _, mcp = _harness(lambda r: httpx.Response(200, json={"activities": rows}))
    props = {t.name: t.parameters["properties"] for t in mcp._tool_manager.list_tools()}
    out = json.loads(await call("dattormm_get_activities", {"size": 120}))
    note = out["activities"][-1]["_truncated"]
    assert "max" not in props["dattormm_get_activities"] and "size=50" in note and "max" not in note, note


@pytest.mark.asyncio
async def test_nested_list_truncation_hint_does_not_name_missing_params():
    call, _, mcp = _harness(lambda r: httpx.Response(200, json={"disks": [{"i": i} for i in range(80)]}))
    props = mcp._tool_manager.get_tool("dattormm_get_device_audit").parameters["properties"]
    out = json.loads(await call("dattormm_get_device_audit", {"device_uid": "d"}))
    assert "page" not in props
    note = out["disks"][-1]["_truncated"]
    assert "narrow the query" in note and "page" not in note.replace("paging parameter", ""), note


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["dattormm_get_site_variables", "dattormm_get_account_variables", "dattormm_get_job_components"])
async def test_masked_values_never_returned(name):
    body = {"variables": [{"id": 1, "name": "a", "value": "SECRETV", "masked": True},
                          {"id": 2, "name": "b", "value": "SECRETW", "masked": True, "Value": "SECRETX"},
                          {"id": 3, "name": "c", "value": "pub", "masked": False}]}
    call, _, _ = _harness(lambda r: httpx.Response(200, json=body))
    out = await call(name, _args(BY[name]))
    assert "SECRET" not in out and "pub" in out


@pytest.mark.asyncio
async def test_secret_variants_in_restricted_reads():
    row = {"id": 1, "proxySettings": {"host": "h", "password": "P1", "Password": "P2"},
           "apiAccessKey": "A1", "APISECRETKEY": "A2", "webRemoteUrl": "https://R", "udf": {"udf1": "U1"},
           "udfs": [{"a": "U2"}], "billingEmail": "b@x", "createdBy": "who"}
    for name in ("dattormm_get_site", "dattormm_get_site_settings", "dattormm_get_device_audit", "dattormm_get_alert_b8afe3"):
        call, _, _ = _harness(lambda r: httpx.Response(200, json=row))
        out = await call(name, _args(BY[name]))
        assert not any(s in out for s in ("P1", "P2", "A1", "A2", "https://R", "U1", "U2", "b@x", "who")), (name, out)


@pytest.mark.asyncio
async def test_write_responses_do_not_echo_secrets():
    row = {"uid": "s", "proxySettings": {"password": "PW"}, "udf": {"udf1": "U1"}, "webRemoteUrl": "https://R",
           "apiSecretKey": "SK"}
    for op in WRITES:
        if op["name"] in PLAIN_SECRET_TOOLS:  # the one tool whose answer is the secret; see test_plain_secret.py
            continue
        call, _, _ = _harness(lambda r: httpx.Response(200, json=row))
        out = await call(op["name"], _args(op))
        assert not any(s in out for s in ("PW", "U1", "https://R", "SK")), op["name"]


def test_no_new_tool_has_a_parameter_that_can_select_withheld_data():
    bad = ("udf", "remote", "password", "secret", "include", "fields", "expand", "filter")
    for op in NEW:
        for p in op["params"]:
            if p["loc"] == "query" and any(b in p["py"] for b in bad):
                # filter_id selects a saved device filter; report, do not fail
                assert p["py"] == "filter_id", (op["name"], p["py"])


def test_new_tools_marked_untested_and_gated():
    _, _, mcp = _harness(lambda r: httpx.Response(200))
    tools = {t.name: t for t in mcp._tool_manager.list_tools()}
    for op in OPS:
        if op["name"] in NEVER_SERVED:
            assert op["name"] not in tools
            continue
        t = tools[op["name"]]
        assert "[not yet tested with a live account]" in t.description, op["name"]
        assert t.meta["requiresExplicitGrant"] is True


def test_overwriting_updates_not_marked_harmless():
    _, _, mcp = _harness(lambda r: httpx.Response(200))
    tools = {t.name: t for t in mcp._tool_manager.list_tools()}
    for n in ("dattormm_update", "dattormm_update_proxy", "dattormm_set_udf_fields_1", "dattormm_set_warranty_data",
              "dattormm_update_site_variable", "dattormm_update_account_variable"):
        assert tools[n].annotations.destructiveHint is True, n  # descriptions say old values are overwritten


@pytest.mark.asyncio
async def test_empty_200_on_post_is_unknown_outcome_and_204_is_ok():
    op = BY["dattormm_update"]
    call, _, _ = _harness(lambda r: httpx.Response(200))
    err = json.loads(await call(op["name"], _args(op)))["error"]
    assert err["retryable"] is False and "Check in Datto RMM first" in err["message"]
    call, _, _ = _harness(lambda r: httpx.Response(204))
    assert json.loads(await call(op["name"], _args(op))) == {"ok": True}


@pytest.fixture
def rpc(monkeypatch):
    monkeypatch.setattr(generated.register, "__kwdefaults__", {**generated.register.__kwdefaults__, "served": ALL})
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
            r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
                            headers={"Accept": "application/json, text/event-stream", **auth, **(headers or {})})
            body = r.text
            if r.headers.get("content-type", "").startswith("text/event-stream"):
                body = next(l[5:] for l in r.text.splitlines() if l.startswith("data:"))
            return json.loads(body)["result"]
        call.sent = sent
        yield call


@pytest.mark.parametrize("val", ["0", "true", "", "2", "yes"])
def test_only_header_value_1_opens(rpc, val):
    names = {o["name"] for o in NEW}
    listed = {t["name"] for t in rpc("tools/list", headers={explicit.HEADER: val})["tools"]}
    assert not names & listed
    res = rpc("tools/call", {"name": "dattormm_delete_proxy", "arguments": {"site_uid": "s"}},
              headers={explicit.HEADER: val})
    unknown = rpc("tools/call", {"name": "dattormm_nonexistent", "arguments": {}})
    assert res["isError"] and res["content"][0]["text"].split(":")[0] == unknown["content"][0]["text"].split(":")[0]
    assert not [r for r in rpc.sent if "/api/" in r.url.path]


def test_reset_keys_needs_the_header(rpc):
    h = {explicit.HEADER: "1"}
    assert "dattormm_reset_api_keys" not in {t["name"] for t in rpc("tools/list")["tools"]}
    assert "dattormm_reset_api_keys" in {t["name"] for t in rpc("tools/list", headers=h)["tools"]}
    res = rpc("tools/call", {"name": "dattormm_reset_api_keys", "arguments": {}})
    assert res["isError"] and "Unknown tool" in res["content"][0]["text"]
    assert not [r for r in rpc.sent if "resetApiKeys" in r.url.path]

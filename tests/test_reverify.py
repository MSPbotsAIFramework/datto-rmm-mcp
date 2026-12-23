"""Independent re-verification of the write/response changes in 863c5c4 against 632406d."""
import json
import subprocess
import sys

import httpx
import pytest
from mcp.server.fastmcp import FastMCP

from datto_rmm_mcp.api_client import DattoClient
from datto_rmm_mcp.config import Settings
from datto_rmm_mcp.server import create_mcp_server
from datto_rmm_mcp.tools import explicit, generated
from datto_rmm_mcp.tools.generated_notes import NEVER_SERVED
from datto_rmm_mcp.tools.generated_ops import OPS

ALL = ("read", "restricted_read", "write", "high_risk")
BY = {o["name"]: o for o in OPS}
WRITES = [o for o in OPS if o["cls"] in ("write", "high_risk") and o["name"] not in NEVER_SERVED]
POSTS = [o for o in WRITES if o["method"] == "POST"]
NOT_POST = [o for o in WRITES if o["method"] != "POST"]
OLD = "/tmp/rv_old"
NEW = "/work/repos/datto-rmm-mcp"


def _args(op):
    a = {p["py"]: (7 if p["type"] == "integer" else "v1") for p in op["params"] if p["req"]}
    if op["body"]:
        a["body"] = {"k": "v"}
    return a


def _harness(respond, token=None, served=ALL):
    sent, tok = [], []

    def handler(request):
        if request.url.path.endswith("/auth/oauth/token"):
            tok.append(request)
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

    call.tok = tok
    return call, sent, mcp


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    from datto_rmm_mcp import api_client

    async def fast(_):
        return None

    monkeypatch.setattr(api_client.asyncio, "sleep", fast)


# ---- token exchange failure on writes
@pytest.mark.asyncio
@pytest.mark.parametrize("op", WRITES, ids=lambda o: o["name"])
async def test_token_429_on_write_not_carried_out_retryable(op):
    call, sent, _ = _harness(lambda r: httpx.Response(200, json={}), token=lambda r: httpx.Response(429))
    err = json.loads(await call(op["name"], _args(op)))["error"]
    assert err["retryable"] is True and "not carried out" in err["message"] and "again" in err["message"]
    assert err["http_status"] == 429
    assert not sent and len(call.tok) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("op", WRITES, ids=lambda o: o["name"])
@pytest.mark.parametrize("status", [400, 401, 403, 404, 500, 502, 503])
async def test_token_other_failure_on_write_not_sent(op, status):
    body = {"error": "invalid_grant"} if status == 400 else {}
    call, sent, _ = _harness(lambda r: httpx.Response(200, json={}), token=lambda r: httpx.Response(status, json=body))
    err = json.loads(await call(op["name"], _args(op)))["error"]
    assert err["retryable"] is False and "not sent" in err["message"], err
    assert "not carried out" not in err["message"] and "may already" not in err["message"]
    assert not sent and len(call.tok) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("exc", [httpx.ConnectError, httpx.ReadTimeout, httpx.ConnectTimeout])
async def test_token_network_failure_on_write_not_sent(exc):
    op = POSTS[0]

    def tok(r):
        raise exc("x", request=r)

    call, sent, _ = _harness(lambda r: httpx.Response(200, json={}), token=tok)
    err = json.loads(await call(op["name"], _args(op)))["error"]
    assert err["retryable"] is False and "not sent" in err["message"] and not sent


@pytest.mark.asyncio
async def test_token_failure_on_read_unchanged():
    op = BY["dattormm_get_sites"]
    call, sent, _ = _harness(lambda r: httpx.Response(200, json={}), token=lambda r: httpx.Response(429))
    err = json.loads(await call(op["name"], _args(op)))["error"]
    assert "not sent" not in err["message"] and "not carried out" not in err["message"]
    assert err["retryable"] is True
    call, _, _ = _harness(lambda r: httpx.Response(200, json={}), token=lambda r: httpx.Response(500))
    err = json.loads(await call(op["name"], _args(op)))["error"]
    assert "not sent" not in err["message"]


@pytest.mark.asyncio
async def test_token_429_not_sent_to_vendor_on_old_write_tools():
    # old hand-written writes go through the same client path
    from datto_rmm_mcp.api_client import DattoError
    c = DattoClient("k", "s", "https://x.example",
                    transport=httpx.MockTransport(lambda r: httpx.Response(429)))
    for m in ("post", "put"):
        with pytest.raises(DattoError) as ei:
            await getattr(c, m)("/api/v2/x")
        assert json.loads(ei.value.to_envelope())["error"]["retryable"] is True


# ---- write 429 / unknown outcomes, single request
@pytest.mark.asyncio
@pytest.mark.parametrize("op", WRITES, ids=lambda o: o["name"])
async def test_write_429_retryable_once_and_5xx_not(op):
    call, sent, _ = _harness(lambda r: httpx.Response(429, headers={"Retry-After": "1"}, json={"message": "slow"}))
    err = json.loads(await call(op["name"], _args(op)))["error"]
    assert err["retryable"] is True and "not carried out" in err["message"] and len(sent) == 1
    for st in (500, 502, 503, 504, 408):
        call, sent, _ = _harness(lambda r, st=st: httpx.Response(st))
        err = json.loads(await call(op["name"], _args(op)))["error"]
        assert err["retryable"] is False and "may already" in err["message"] and len(sent) == 1, st
    call, sent, _ = _harness(lambda r: httpx.Response(409, json={"message": "VENDOR REASON"}))
    err = json.loads(await call(op["name"], _args(op)))["error"]
    assert "VENDOR REASON" in err["message"] and err["retryable"] is False and len(sent) == 1


# ---- truncation hints
def _rows(n):
    return [{"i": i} for i in range(n)]


def _all_reads():
    return [o for o in OPS if o["cls"] in ("read", "restricted_read")]


@pytest.mark.asyncio
@pytest.mark.parametrize("op", _all_reads(), ids=lambda o: o["name"])
async def test_truncation_hint_names_only_real_params(op):
    names = {p["py"] for p in op["params"]}
    body = {"items": _rows(80), "sites": _rows(80), "pageDetails": {}}
    call, _, _ = _harness(lambda r: httpx.Response(200, json=body))
    out = await call(op["name"], _args(op))
    assert "more items omitted" in out, out[:200]
    tail = out.split("more items omitted;", 1)[1].split('"', 1)[0]
    for word in ("max", "page", "size", "limit", "offset", "filter"):
        if f"{word}" in tail.replace("paging parameter", ""):
            assert word in names, (word, tail)
    if {"max", "page"} <= names:
        assert "max=50" in tail and "size" not in tail
    elif {"size", "page"} <= names:
        assert "size=50" in tail and "max" not in tail
    else:
        assert "no paging parameter" in tail and "page" not in tail.replace("paging parameter", "")


@pytest.mark.asyncio
@pytest.mark.parametrize("op", _all_reads(), ids=lambda o: o["name"])
async def test_size_limit_truncation_hint_names_only_real_params(op):
    names = {p["py"] for p in op["params"]}
    body = {"items": [{"s": "x" * 500, "i": i} for i in range(45)], "a": [{"s": "y" * 500} for _ in range(45)]}
    call, _, _ = _harness(lambda r: httpx.Response(200, json=body))
    out = json.loads(await call(op["name"], _args(op)))
    assert out.get("truncated") is True, list(out)[:3]
    note = out["note"]
    if "max" in note:
        assert {"max", "page"} <= names
    elif "size=" in note:
        assert {"size", "page"} <= names
    else:
        assert "no paging parameter" in note and "max" not in note.replace("paging", "")


def test_old_tools_hints_unchanged_in_source():
    for f in ("_json.py", "tools/_common.py", "tools/devices.py", "tools/alerts.py", "tools/details.py"):
        assert open(f"{OLD}/src/datto_rmm_mcp/{f}").read() == open(f"{NEW}/src/datto_rmm_mcp/{f}").read(), f


# ---- destructiveHint
def test_destructive_hints_for_all_posts_and_writes():
    _, _, mcp = _harness(lambda r: httpx.Response(200))
    tools = {t.name: t for t in mcp._tool_manager.list_tools()}
    over = {"dattormm_update", "dattormm_update_proxy", "dattormm_set_udf_fields_1", "dattormm_set_warranty_data",
            "dattormm_update_site_variable", "dattormm_update_account_variable"}
    for n in over:
        assert tools[n].annotations.destructiveHint is True, n
    for n in ("dattormm_create", "dattormm_create_site_variable", "dattormm_create_account_variable"):
        assert tools[n].annotations.destructiveHint is False and tools[n].annotations.idempotentHint is False, n
    for o in WRITES:
        a = tools[o["name"]].annotations
        assert a.readOnlyHint is False
        if o["method"] in ("PUT", "DELETE") and o["name"] not in generated_additive():
            assert a.destructiveHint is True, o["name"]
    for o in OPS:
        if o["cls"] in ("read", "restricted_read") and o["name"] in tools:
            assert tools[o["name"]].annotations.readOnlyHint is True


def generated_additive():
    from datto_rmm_mcp.tools.generated_notes import ADDITIVE
    return ADDITIVE


# ---- empty 200
@pytest.mark.asyncio
@pytest.mark.parametrize("op", POSTS, ids=lambda o: o["name"])
async def test_post_empty_200_unknown_204_ok(op):
    call, sent, _ = _harness(lambda r: httpx.Response(200))
    err = json.loads(await call(op["name"], _args(op)))["error"]
    assert err["retryable"] is False and "may already" in err["message"] and len(sent) == 1
    call, _, _ = _harness(lambda r: httpx.Response(204))
    assert json.loads(await call(op["name"], _args(op))) == {"ok": True}
    call, _, _ = _harness(lambda r: httpx.Response(200, json={"id": 1}))
    assert json.loads(await call(op["name"], _args(op))) == {"id": 1}


@pytest.mark.asyncio
@pytest.mark.parametrize("op", NOT_POST, ids=lambda o: o["name"])
async def test_put_delete_empty_200_unknown_204_ok(op):
    call, _, _ = _harness(lambda r: httpx.Response(200))
    out = json.loads(await call(op["name"], _args(op)))
    assert out["error"]["retryable"] is False and "may already" in out["error"]["message"]
    if op["name"] == "dattormm_create":  # no uid of the new site: a 204 is no confirmation either
        return
    call, _, _ = _harness(lambda r: httpx.Response(204))
    assert json.loads(await call(op["name"], _args(op))) == {"ok": True}


@pytest.mark.asyncio
async def test_empty_200_does_not_alter_reads():
    for name in ("dattormm_get_sites", "dattormm_get_site", "dattormm_get_device_audit"):
        call, _, _ = _harness(lambda r: httpx.Response(200))
        out = json.loads(await call(name, _args(BY[name])))
        assert out["empty"] is True and "error" not in out  # a read with no content is reported as empty, not as an error


@pytest.mark.asyncio
async def test_old_post_tool_resolve_alert_empty_200():
    """Old tool dattormm_resolve_alert POSTs; an empty 200 is no confirmation: result unknown, not retryable."""
    sent = []

    def handler(r):
        if r.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "T"})
        sent.append(r)
        return httpx.Response(200)

    c = DattoClient("k", "s", "https://x.example", transport=httpx.MockTransport(handler))
    mcp = create_mcp_server(Settings(), check_grant=explicit.opened, client_factory=lambda: c) if False else None
    from datto_rmm_mcp.tools import alerts
    m = FastMCP("t")
    alerts.register(m, lambda: c)
    res = await m.call_tool("dattormm_resolve_alert", {"alert_uid": "a", "confirm": True})
    blocks = res[0] if isinstance(res, tuple) else res
    out = blocks[0].text
    err = json.loads(out)["error"]
    assert err["retryable"] is False and "Result unknown" in err["message"]


# ---- tools/list vs 632406d
def _dump(root):
    r = subprocess.run([sys.executable, "/tmp/rv_scripts/dump.py", root], capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


def test_tools_list_identical_to_632406d():
    old, new = _dump(OLD), _dump(NEW)
    assert old and all(t in new for t in old)  # every old tool: same name, description, parameters, annotations, meta
    assert {t[0] for t in new} - {t[0] for t in old} >= {o["name"] for o in OPS if o["cls"] != "read"}


def test_all_classes_served_and_every_new_tool_gated():
    assert generated.SERVED == ALL
    _, _, mcp = _harness(lambda r: httpx.Response(200), served=generated.SERVED)
    names = {t.name for t in mcp._tool_manager.list_tools()}
    assert names == {o["name"] for o in OPS}
    for t in mcp._tool_manager.list_tools():
        assert t.meta["requiresExplicitGrant"] is True

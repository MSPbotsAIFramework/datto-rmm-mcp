# Copyright 2026 MSPbots.ai
# SPDX-License-Identifier: Apache-2.0
"""Changes are sent to Datto exactly once, whatever goes wrong; reads are still retried."""

import json

import httpx
import pytest
from mcp.server.fastmcp import FastMCP

from datto_rmm_mcp import api_client
from datto_rmm_mcp.api_client import DattoClient
from datto_rmm_mcp.tools import alerts, jobs

RUN = ("dattormm_run_component", {"device_uid": "d", "component_uid": "c", "confirm": True, "job_name": "J1"})
RESOLVE = ("dattormm_resolve_alert", {"alert_uid": "a", "confirm": True})
READ = ("dattormm_get_job_status", {"job_uid": "j"})


@pytest.fixture
def upstream(monkeypatch):
    sent = []

    async def no_sleep(_):
        return None

    monkeypatch.setattr(api_client.asyncio, "sleep", no_sleep)

    async def run(tool, outcome):
        def handler(request):
            if request.url.path.endswith("/auth/oauth/token"):
                return httpx.Response(200, json={"access_token": "T"})
            sent.append(request)
            if isinstance(outcome, type):
                raise outcome("boom", request=request)
            return httpx.Response(
                outcome, json={"message": "vendor text"}, headers={"Location": "https://y.example/moved"}
            )

        client = DattoClient("k", "s", "https://x.example", transport=httpx.MockTransport(handler))
        mcp = _server_with(client)
        content = await mcp.call_tool(tool[0], tool[1])
        blocks = content[0] if isinstance(content, tuple) else content
        return json.loads(blocks[0].text)["error"]

    run.sent = sent
    return run


def _server_with(client):
    mcp = FastMCP("t")
    jobs.register(mcp, lambda: client)
    alerts.register(mcp, lambda: client)
    return mcp


@pytest.mark.parametrize("tool", [RUN, RESOLVE], ids=["run", "resolve"])
@pytest.mark.parametrize(
    "outcome",
    [
        302,
        307,
        308,
        500,
        502,
        503,
        504,
        408,
        httpx.ReadTimeout,
        httpx.WriteTimeout,
        httpx.ReadError,
        httpx.RemoteProtocolError,
    ],
)
@pytest.mark.asyncio
async def test_unclear_result_is_sent_once_and_says_so(upstream, tool, outcome):
    err = await upstream(tool, outcome)
    assert len(upstream.sent) == 1
    assert err["retryable"] is False
    assert "may already have been carried out" in err["message"] and "Check in Datto RMM first" in err["message"]
    assert ('"J1"' in err["message"]) is (tool is RUN)


@pytest.mark.parametrize("tool", [RUN, RESOLVE], ids=["run", "resolve"])
@pytest.mark.parametrize("outcome", [httpx.ConnectError, httpx.ConnectTimeout, 400, 401, 404, 409])
@pytest.mark.asyncio
async def test_refused_or_never_sent_is_not_called_unclear(upstream, tool, outcome):
    err = await upstream(tool, outcome)
    assert len(upstream.sent) == 1
    assert err["retryable"] is False
    assert "may already" not in err["message"]


@pytest.mark.parametrize("outcome", [500, 503, 429, httpx.ReadTimeout])
@pytest.mark.asyncio
async def test_reads_are_still_retried(upstream, outcome):
    err = await upstream(READ, outcome)
    assert len(upstream.sent) == api_client._MAX_RETRIES + 1
    assert err["retryable"] is True


@pytest.mark.parametrize("tool", [RUN, RESOLVE], ids=["run", "resolve"])
@pytest.mark.asyncio
async def test_429_was_not_carried_out_and_may_be_sent_again(upstream, tool):
    err = await upstream(tool, 429)
    assert len(upstream.sent) == 1
    assert err["retryable"] is True and err["code"] == "rate_limited"
    assert "not carried out" in err["message"] and "send it again" in err["message"]

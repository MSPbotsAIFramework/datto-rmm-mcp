# Copyright 2026 MSPbots.ai
# SPDX-License-Identifier: Apache-2.0
"""A change answered 200/201/202 with an empty body is never reported done; only a real 204 is."""

import httpx
import pytest

from datto_rmm_mcp.api_client import DattoClient, DattoError


def _client(status, body=b""):
    def handler(request):
        if request.url.path.endswith("/auth/oauth/token"):
            return httpx.Response(200, json={"access_token": "T"})
        return httpx.Response(status, content=body)

    return DattoClient("k", "s", "https://x.example", transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize("status", [200, 201, 202])
async def test_empty_answer_is_unknown(method, status):
    with pytest.raises(DattoError) as ei:
        await _client(status).request(method, "/v2/thing", json_body={"a": 1})
    e = ei.value
    assert e.outcome_unknown and not e.retryable
    assert "Result unknown" in e.message and "Check in Datto RMM first" in e.message


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.asyncio
async def test_204_is_ok(method):
    assert await _client(204).request(method, "/v2/thing") is None


@pytest.mark.parametrize("method", ["POST", "PUT"])
@pytest.mark.asyncio
async def test_handwritten_helpers_empty_200_unknown(method):
    c = _client(200)
    with pytest.raises(DattoError) as ei:
        await (c.post if method == "POST" else c.put)("/api/v2/thing")
    assert ei.value.outcome_unknown and not ei.value.retryable


@pytest.mark.asyncio
async def test_body_200_ok_and_get_untouched():
    assert await _client(200, b'{"a": 1}').request("PUT", "/v2/x") == {"a": 1}
    assert await _client(200).get("/api/v2/x") is None

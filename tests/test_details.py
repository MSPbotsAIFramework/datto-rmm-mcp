import json
import httpx
import pytest
from mcp.server.fastmcp import FastMCP

from datto_rmm_mcp.api_client import DattoClient, DattoError
from datto_rmm_mcp.tools import details


@pytest.mark.asyncio
@pytest.mark.parametrize("version", ["v2", "v3"])
async def test_summary_routes(version):
    calls = []

    class Client:
        async def get(self, path, params=None):
            calls.append((path, params))
            row = {
                "uid": "d1",
                "alertUid": "a1",
                "diagnostics": "hidden",
                "hostname": {"private": "hidden"},
                "udf": "hidden",
            }
            return {"devices": [row, row], "pageDetails": {"totalCount": 7}} if path.endswith("/devices") else row

    mcp = FastMCP("test")
    details.register(mcp, Client)

    async def invoke(tool, **params):
        data = await mcp.call_tool("dattormm_get_" + tool, params)
        if isinstance(data, tuple):
            data = data[0]
        assert "hidden" not in data[0].text
        return json.loads(data[0].text)

    assert await invoke("device", device_uid="d1", version=version) == {"uid": "d1"}
    assert await invoke("device_by_id", device_id=1, version=version) == {"uid": "d1"}
    assert await invoke("alert", alert_uid="a1") == {"alertUid": "a1"}
    page = await invoke("site_devices", site_uid="s1", max_results=2, offset=3, filter_id=5, version=version)
    assert page["items"] == [{"uid": "d1"}] and page["next_offset"] == 4
    assert calls == [
        (f"/api/{version}/device/d1", None),
        (f"/api/{version}/device/id/1", None),
        ("/api/v2/alert/a1", None),
        (f"/api/{version}/site/s1/devices", {"page": 1, "max": 2, "filterId": 5}),
    ]
    for tool in await mcp.list_tools():
        assert tool.annotations.readOnlyHint is True and tool.annotations.destructiveHint is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error,code",
    [("invalid_grant", "unauthorized"), ("invalid_client", "unauthorized"), ("invalid_request", "invalid_argument")],
)
async def test_token_errors_are_sanitized(error, code):
    def deny(request):
        assert request.url.path == "/auth/oauth/token"
        return httpx.Response(400, json={"error": error, "error_description": "hidden"})

    client = DattoClient("fixture", "fixture", "https://fixture.invalid", transport=httpx.MockTransport(deny))
    with pytest.raises(DattoError) as caught:
        await client.get("/api/v2/account/devices")
    result = caught.value.to_envelope()
    assert "hidden" not in result and "token exchange" in result
    assert json.loads(result)["error"]["code"] == code

"""Fixed Datto routes, restricted to fields already present in device and alert lists."""

from typing import Annotated, Literal

from mcp.types import ToolAnnotations
from pydantic import Field

from .._json import dump_json_capped
from ..api_client import DattoError
from ._common import NO_TOKEN, fetch_page

Uid = Annotated[str, Field(pattern="^[a-zA-Z0-9_-]{1,128}$")]
Version = Literal["v2", "v3"]
DEVICE = (
    "uid",
    "id",
    "hostname",
    "siteName",
    "siteUid",
    "online",
    "suspended",
    "deleted",
    "rebootRequired",
    "lastSeen",
)
ALERT = ("alertUid", "priority", "resolved", "resolvedOn", "muted", "ticketNumber", "timestamp")


def project(data, fields):
    if not isinstance(data, dict):
        raise DattoError(502, "Unexpected response type")
    return {k: data[k] for k in fields if isinstance(data.get(k), (str, int, bool))}


def register(mcp, client_factory):
    def read(category):
        return mcp.tool(
            annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True),
            meta={"category": category, "tags": ["datto-rmm", category], "requiresExplicitGrant": False},
        )

    async def one(path, fields):
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            return dump_json_capped(project(await client.get(path), fields))
        except DattoError as exc:
            return DattoError(exc.status_code, "Datto lookup failed").to_envelope()

    @read("devices")
    async def dattormm_get_device(device_uid: Uid, version: Version = "v2") -> str:
        """Get one device summary by UID from the connected account."""
        return await one(f"/api/{version}/device/{device_uid}", DEVICE)

    @read("devices")
    async def dattormm_get_device_by_id(
        device_id: Annotated[int, Field(ge=1, le=2**63 - 1)], version: Version = "v2"
    ) -> str:
        """Get one device summary by numeric device ID."""
        return await one(f"/api/{version}/device/id/{device_id}", DEVICE)

    @read("alerts")
    async def dattormm_get_alert(alert_uid: Uid) -> str:
        """Get an alert summary by UID without diagnostics or response action details."""
        return await one(f"/api/v2/alert/{alert_uid}", ALERT)

    @read("devices")
    async def dattormm_get_site_devices(
        site_uid: Uid,
        filter_id: Annotated[int | None, Field(ge=1)] = None,
        offset: Annotated[int, Field(ge=0)] = 0,
        max_results: Annotated[int, Field(ge=1, le=250)] = 50,
        version: Version = "v2",
    ) -> str:
        """List device summaries for one site, continuing with next_offset."""
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            params = {} if filter_id is None else {"filterId": filter_id}
            result = await fetch_page(
                client, f"/api/{version}/site/{site_uid}/devices", "devices", params, max_results, offset
            )
            result["items"] = [project(row, DEVICE) for row in result["items"]]
            return dump_json_capped(result)
        except DattoError as exc:
            return DattoError(exc.status_code, "Datto site lookup failed").to_envelope()

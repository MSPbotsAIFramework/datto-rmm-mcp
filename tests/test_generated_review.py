# Copyright 2026 MSPbots.ai
# SPDX-License-Identifier: Apache-2.0
"""What the review of the generated reads decided: how many are served, which response keys never leave, what is marked untested."""
import json

from datto_rmm_mcp.tools import explicit, generated
from datto_rmm_mcp.tools.generated_ops import OPS

READS = [op for op in OPS if op["cls"] == "read"]


def test_number_of_served_reads():
    assert len(READS) == 17


def test_dropped_keys_never_leave_at_any_depth(monkeypatch):
    monkeypatch.setattr(generated, "DROP_FIELDS", generated.DROP_FIELDS | {"weblink"})
    for key in sorted(generated.DROP_FIELDS):
        for name in (key, key.upper()):
            out = generated.render({"rows": [{"id": 1, name: "SECRET", "in": {name: {"x": "SECRET"}}}], name: "SECRET"})
            assert json.loads(out) == {"rows": [{"id": 1}]}


def test_untested_tools_say_so():
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("t")
    generated.register(mcp, lambda: None, check_grant=explicit.opened)
    tools = mcp._tool_manager.list_tools()
    assert len(tools) == len(OPS)
    by = {op["name"]: op for op in OPS}
    for t in tools:
        said = "[not yet tested with a live account]" in t.description
        assert said is (by[t.name]["cls"] != "read" or bool(generated.UNTESTED)), t.name


def test_remote_session_link_and_user_defined_fields_are_dropped():
    assert {"webremoteurl", "udf", "udfs", "bilingemail", "createdby", "updatedby"} <= generated.DROP_FIELDS

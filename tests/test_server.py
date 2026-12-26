"""The MCP server's tools, called through a real MCP client session held in memory."""
import sys
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters
from starlette.testclient import TestClient

from crate_mcp.server import http_security

pytestmark = pytest.mark.anyio

READ_TOOLS = {"search_items", "get_item", "list_low_stock", "recent_movements"}


async def call(server, tool: str, **arguments):
    async with Client(server, raise_exceptions=True) as client:
        return await client.call_tool(tool, arguments)


async def test_without_writes_only_the_read_tools_exist(read_only_server):
    async with Client(read_only_server) as client:
        tools = (await client.list_tools()).tools

    assert {tool.name for tool in tools} == READ_TOOLS
    assert all(tool.annotations.read_only_hint for tool in tools)


async def test_with_writes_the_write_tool_is_added_and_not_marked_read_only(writing_server):
    async with Client(writing_server) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}

    assert set(tools) == READ_TOOLS | {"record_movement"}
    assert tools["record_movement"].annotations.read_only_hint is False


async def test_low_stock_lists_the_item_under_its_reorder_level(read_only_server):
    result = await call(read_only_server, "list_low_stock")

    assert result.structured_content == {
        "low": [{"id": 1, "sku": "MON-24", "name": "24 inch monitor", "quantity": 4, "reorder_level": 5,
                 "low_stock": True, "short_by": 1}],
        "stock_private": [],
    }


async def test_private_stock_is_reported_as_private_never_as_a_number(crate, read_only_server):
    crate.private_skus.add("MON-24")

    found = (await call(read_only_server, "search_items", query="mon")).structured_content
    low = (await call(read_only_server, "list_low_stock")).structured_content
    one = (await call(read_only_server, "get_item", item_id=1)).structured_content

    monitor = {"id": 1, "sku": "MON-24", "name": "24 inch monitor", "quantity": "private",
               "reorder_level": "private", "low_stock": "private"}
    assert found == {"items": [monitor], "matches": 1}
    assert low == {"low": [], "stock_private": [{"id": 1, "sku": "MON-24", "name": "24 inch monitor"}]}
    assert one == {**monitor, "description": "About the 24 inch monitor."}


async def test_search_matches_name_or_sku_and_respects_the_limit(read_only_server):
    by_sku = (await call(read_only_server, "search_items", query="kb-")).structured_content
    by_name = (await call(read_only_server, "search_items", query="CABLE")).structured_content
    limited = (await call(read_only_server, "search_items", limit=2)).structured_content

    assert [item["sku"] for item in by_sku["items"]] == ["KB-02"]
    assert [item["sku"] for item in by_name["items"]] == ["CBL-01"]
    assert len(limited["items"]) == 2 and limited["matches"] == 3


async def test_the_model_also_gets_the_result_as_text(read_only_server):
    result = await call(read_only_server, "get_item", item_id=2)

    assert '"sku":"KB-02"' in result.content[0].text


async def test_unknown_item_is_a_tool_error_with_crates_reason(read_only_server):
    result = await call(read_only_server, "get_item", item_id=99)

    assert result.is_error
    assert "No such item" in result.content[0].text


async def test_a_movement_is_recorded_and_shows_in_recent_movements(crate, writing_server):
    result = await call(writing_server, "record_movement", sku="MON-24", change=6, note="delivery")
    recent = (await call(writing_server, "recent_movements", limit=5)).structured_content

    assert result.structured_content["item"]["quantity"] == 10
    assert crate.items[0]["quantity"] == 10
    assert recent["movements"] == [{"id": 1, "item_id": 1, "item_name": "24 inch monitor", "change": 6,
                                    "note": "delivery", "username": "robot", "created_at": "2026-01-01T00:00:00"}]


@pytest.mark.parametrize(
    ("arguments", "reason"),
    [
        ({"sku": "KB-02", "change": 5}, "The stock of this item is private"),  # Crate's privacy rule
        ({"sku": "CBL-01", "change": -41}, "Not enough stock"),  # stock never goes below zero
        ({"sku": "CBL-01", "change": 0}, "change must not be zero"),  # Crate's validation
        ({"sku": "NOPE-1", "change": 1}, "No item has the SKU"),  # never guesses another item
    ],
)
async def test_a_refused_write_changes_nothing(crate, writing_server, arguments, reason):
    crate.private_skus.add("KB-02")
    before = [item["quantity"] for item in crate.items]

    result = await call(writing_server, "record_movement", **arguments)

    assert result.is_error
    assert reason in result.content[0].text
    assert [item["quantity"] for item in crate.items] == before
    assert crate.movements == []


async def test_stdio_entry_point_starts_with_writes_off_and_without_contacting_crate():
    # Port 9 has nothing listening: listing tools must not need Crate, because sign-in waits for the first tool call.
    env = {"CRATE_URL": "http://127.0.0.1:9", "CRATE_USERNAME": "u", "CRATE_PASSWORD": "p"}
    project = Path(__file__).parent.parent
    server = StdioServerParameters(command=sys.executable, args=["-B", "-m", "crate_mcp"], env=env, cwd=project)

    async with Client(server) as client:
        tools = (await client.list_tools()).tools
        result = await client.call_tool("list_low_stock", {})

    assert {tool.name for tool in tools} == READ_TOOLS
    assert result.is_error and "Could not reach Crate" in result.content[0].text


def test_http_beyond_this_machine_accepts_only_the_expected_host_names(read_only_server, monkeypatch):
    # The first message of every MCP session, sent as a browser or another machine would send it.
    hello = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}}
    headers = {"Accept": "application/json, text/event-stream"}
    monkeypatch.setenv("CRATE_MCP_ALLOWED_HOSTS", "crate-mcp:8000")
    app = read_only_server.streamable_http_app(host="0.0.0.0", transport_security=http_security("0.0.0.0"))

    with TestClient(app) as http:  # calls the app in memory: no port is opened
        answers = {host: http.post("/mcp", json=hello, headers={**headers, "Host": host}).status_code
                   for host in ("localhost:8000", "crate-mcp:8000", "evil.example")}

    assert answers == {"localhost:8000": 200, "crate-mcp:8000": 200, "evil.example": 421}
    assert http_security("127.0.0.1") is None  # there the SDK's own local-only check applies

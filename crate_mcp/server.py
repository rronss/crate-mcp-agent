"""An MCP server that exposes Crate's stock as tools.

Every tool is one or two calls to Crate's HTTP API. The server never touches Crate's database.

    python -m crate_mcp          # stdio, for a local MCP client
    python -m crate_mcp --http   # streamable HTTP on CRATE_MCP_HOST:CRATE_MCP_PORT
"""
import argparse
import os
import sys
from typing import Annotated, Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import Field

from .client import CrateClient, CrateError

PRIVATE = "private"
READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")

INSTRUCTIONS = (
    "Tools for the Crate stock app. A quantity, reorder level or low_stock value of "
    '"private" means Crate hides that item\'s stock from this account: the number is unknown.'
)


def _stock(value):
    # Crate sends null for stock this account may not see. Pass that on as a word: never guess a number.
    return PRIVATE if value is None else value


def _summary(item: dict) -> dict:
    """The few fields a model needs about an item. Keeping results small keeps the prompt small."""
    return {
        "id": item["id"],
        "sku": item["sku"],
        "name": item["name"],
        "quantity": _stock(item["quantity"]),
        "reorder_level": _stock(item["reorder_level"]),
        "low_stock": _stock(item["low_stock"]),
    }


def build_server(crate: CrateClient, allow_writes: bool = False) -> MCPServer:
    """Create the server around one Crate client. Tests call this with a client that talks to a fake Crate."""
    # log_level WARNING: an INFO line per request is noise, and on stdio it lands in the client's console.
    server = MCPServer("crate", instructions=INSTRUCTIONS, log_level="WARNING")

    async def ask(method: str, path: str, **kwargs):
        try:
            return await crate.request(method, path, **kwargs)
        except CrateError as error:
            # ToolError sends the reason back to the model as a failed tool result.
            raise ToolError(str(error)) from None

    @server.tool(annotations=READ_ONLY)
    async def search_items(
        query: Annotated[str, Field(description="Part of a name or SKU. Empty lists every item.")] = "",
        limit: Annotated[int, Field(ge=1, le=100)] = 25,
    ) -> dict[str, Any]:
        """Find items by name or SKU. Returns id, SKU, name, quantity, reorder level and low_stock."""
        items = await ask("GET", "/api/items")
        wanted = query.strip().lower()
        found = [item for item in items if wanted in item["name"].lower() or wanted in item["sku"].lower()]
        return {"items": [_summary(item) for item in found[:limit]], "matches": len(found)}

    @server.tool(annotations=READ_ONLY)
    async def get_item(item_id: int) -> dict[str, Any]:
        """One item by its id, with its description."""
        item = await ask("GET", f"/api/items/{item_id}")
        return {**_summary(item), "description": item["description"]}

    @server.tool(annotations=READ_ONLY)
    async def list_low_stock() -> dict[str, Any]:
        """Items at or under their reorder level, plus the items whose stock is private and could not be checked."""
        items = await ask("GET", "/api/items")
        # low_stock is worked out by Crate, so Crate's definition of "low" is the only one.
        low = [_summary(item) for item in items if item["low_stock"] is True]
        for item in low:
            item["short_by"] = item["reorder_level"] - item["quantity"]  # 0 means exactly at the level
        unknown = [{"id": item["id"], "sku": item["sku"], "name": item["name"]} for item in items
                   if item["low_stock"] is None]
        return {"low": low, "stock_private": unknown}

    @server.tool(annotations=READ_ONLY)
    async def recent_movements(limit: Annotated[int, Field(ge=1, le=100)] = 20) -> dict[str, Any]:
        """The latest stock movements across all items, newest first. Private items are left out by Crate."""
        movements = await ask("GET", "/api/movements", params={"limit": limit})
        keep = ("id", "item_id", "item_name", "change", "note", "username", "created_at")
        return {"movements": [{key: movement[key] for key in keep} for movement in movements]}

    async def record_movement(
        sku: Annotated[str, Field(description="The item's exact SKU, for example MON-24.")],
        change: Annotated[int, Field(description="Positive adds stock, negative removes it. Never 0.")],
        note: Annotated[str, Field(max_length=200)] = "",
    ) -> dict[str, Any]:
        """Record stock coming in or going out for one item. This changes Crate's data."""
        # The item is named by SKU, not id, so a person asked to approve the call can tell which item it is.
        items = await ask("GET", "/api/items")
        item_id = next((item["id"] for item in items if item["sku"] == sku.strip()), None)
        if item_id is None:
            raise ToolError(f"No item has the SKU {sku!r}")
        item = await ask("POST", f"/api/items/{item_id}/movements", json={"change": change, "note": note})
        return {"recorded": True, "item": _summary(item)}

    if allow_writes:
        # Off by default: without CRATE_ALLOW_WRITES=true the write tool does not exist at all.
        server.add_tool(
            record_movement,
            annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False),
        )
    return server


def _required(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        sys.exit(f"Set {name} first (see .env.example)")
    return value


def server_from_env() -> MCPServer:
    crate = CrateClient(
        base_url=_required("CRATE_URL"),
        username=_required("CRATE_USERNAME"),
        password=_required("CRATE_PASSWORD"),
        timeout=float(os.environ.get("CRATE_TIMEOUT_SECONDS", "10")),
    )
    return build_server(crate, allow_writes=os.environ.get("CRATE_ALLOW_WRITES", "").lower() == "true")


def http_security(host: str) -> TransportSecuritySettings | None:
    """Which Host headers the HTTP server accepts."""
    if host in LOCAL_HOSTS:
        return None  # on a local address the SDK accepts local Host names only, by itself
    # Listening on other addresses (in a container, say), the SDK checks nothing by default. Accept only
    # the names we expect, so a web page cannot reach this server through a made-up DNS name (DNS rebinding).
    extra = [name.strip() for name in os.environ.get("CRATE_MCP_ALLOWED_HOSTS", "").split(",") if name.strip()]
    return TransportSecuritySettings(allowed_hosts=["127.0.0.1:*", "localhost:*", *extra])


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m crate_mcp", description="MCP server for the Crate stock app")
    parser.add_argument("--http", action="store_true", help="serve streamable HTTP instead of stdio")
    args = parser.parse_args()
    server = server_from_env()
    if not args.http:
        server.run()  # stdio
        return
    host = os.environ.get("CRATE_MCP_HOST", "127.0.0.1")
    port = int(os.environ.get("CRATE_MCP_PORT", "8000"))
    server.run("streamable-http", host=host, port=port, transport_security=http_security(host))


if __name__ == "__main__":
    main()

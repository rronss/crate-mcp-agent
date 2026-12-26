"""The MCP tools against a real, running Crate. Skipped unless CRATE_TEST_URL is set.

    CRATE_TEST_URL=http://127.0.0.1:8100 CRATE_TEST_ADMIN_EMAIL=... CRATE_TEST_ADMIN_PASSWORD=... pytest

Needs Crate's sample data, freshly loaded. It registers one ordinary account and leaves it behind,
so point it at a throwaway Crate. The tests' offline rule (conftest.py) only allows addresses on
this machine, so it cannot reach a deployed Crate by mistake.
"""
import os
import uuid

import httpx
import pytest
from mcp import Client

from crate_mcp.client import CrateClient
from crate_mcp.server import build_server

URL = os.environ.get("CRATE_TEST_URL", "").rstrip("/")
pytestmark = [pytest.mark.anyio, pytest.mark.skipif(not URL, reason="set CRATE_TEST_URL to a running local Crate")]


def api(method: str, path: str, token: str | None = None, **kwargs):
    """A plain call to Crate's API, for setting the scene and checking afterwards. Not through MCP."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    response = httpx.request(method, f"{URL}/api{path}", headers=headers, timeout=10, **kwargs)
    response.raise_for_status()
    return response.json() if response.content else None


async def test_an_ordinary_account_sees_and_changes_only_what_crate_allows():
    admin_sign_in = {"login": os.environ["CRATE_TEST_ADMIN_EMAIL"], "password": os.environ["CRATE_TEST_ADMIN_PASSWORD"]}
    admin = api("POST", "/auth/login", json=admin_sign_in)["access_token"]
    sample = {item["sku"]: item for item in api("GET", "/items", admin)}
    keyboard_id = sample["KB-02"]["id"]

    # An ordinary account, as anyone gets by registering: staff, and limited to the items it adds.
    name, password = "mcp" + uuid.uuid4().hex[:8], uuid.uuid4().hex
    registration = {"email": f"{name}@example.com", "username": name, "password": password}
    user = api("POST", "/auth/register", json=registration)["access_token"]
    own_sku = f"TEST-{name}"
    own = api("POST", "/items", user, json={"sku": own_sku, "name": "Integration test item", "quantity": 3})

    api("PATCH", f"/items/{keyboard_id}", admin, json={"stock_private": True})
    try:
        server = build_server(CrateClient(URL, name, password), allow_writes=True)
        async with Client(server, raise_exceptions=True) as mcp:

            async def call(tool: str, **arguments):
                return await mcp.call_tool(tool, arguments)

            # Reading: public stock has numbers, private stock says "private".
            found = {item["sku"]: item for item in (await call("search_items")).structured_content["items"]}
            assert (found["MON-24"]["quantity"], found["MON-24"]["reorder_level"]) == (4, 5)
            assert {found["KB-02"][field] for field in ("quantity", "reorder_level", "low_stock")} == {"private"}

            low = (await call("list_low_stock")).structured_content
            assert [(item["sku"], item["short_by"]) for item in low["low"]] == [("MON-24", 1)]
            assert [item["sku"] for item in low["stock_private"]] == ["KB-02"]

            one = (await call("get_item", item_id=keyboard_id)).structured_content
            assert one["quantity"] == "private" and one["description"].startswith("Compact wired keyboard")

            # Writing to an item this account added works, and shows up in the movements.
            moved = (await call("record_movement", sku=own_sku, change=2, note="integration test")).structured_content
            assert moved["item"]["quantity"] == 5
            latest = (await call("recent_movements", limit=1)).structured_content["movements"][0]
            assert (latest["item_name"], latest["change"], latest["username"]) == ("Integration test item", 2, name)

            # Crate refuses: someone else's item, more than there is, and private stock.
            other = await call("record_movement", sku="MON-24", change=1)
            assert other.is_error and "You can change only the items you added" in other.content[0].text

            too_many = await call("record_movement", sku=own_sku, change=-100)
            assert too_many.is_error and "Not enough stock" in too_many.content[0].text

            api("PATCH", f"/items/{own['id']}", admin, json={"stock_private": True})
            hidden = await call("record_movement", sku=own_sku, change=1)
            assert hidden.is_error and "The stock of this item is private" in hidden.content[0].text
            movements = (await call("recent_movements")).structured_content["movements"]
            assert all(movement["item_id"] != own["id"] for movement in movements)  # its history is hidden too

        # The refused writes changed nothing: the admin still sees the quantities from before them.
        after = {item["sku"]: item["quantity"] for item in api("GET", "/items", admin)}
        assert (after[own_sku], after["MON-24"], after["KB-02"]) == (5, 4, 12)
    finally:
        api("PATCH", f"/items/{keyboard_id}", admin, json={"stock_private": False})
        api("DELETE", f"/items/{own['id']}", admin)

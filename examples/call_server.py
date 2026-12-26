"""Use the MCP server on its own, with the MCP SDK's client and no model.

    python examples/call_server.py

Starts `python -m crate_mcp` over stdio with your CRATE_ settings, lists the tools and calls two of them.
"""
import asyncio
import os
import sys
from pathlib import Path

from mcp import Client, StdioServerParameters

PROJECT_ROOT = Path(__file__).resolve().parent.parent


async def main() -> None:
    # A stdio server gets a clean environment, so pass on the settings it needs.
    env = {name: value for name, value in os.environ.items() if name.startswith("CRATE_")}
    server = StdioServerParameters(command=sys.executable, args=["-m", "crate_mcp"], env=env, cwd=PROJECT_ROOT)
    async with Client(server) as client:
        tools = await client.list_tools()
        print("tools:", [tool.name for tool in tools.tools])
        for name in ("search_items", "list_low_stock"):
            result = await client.call_tool(name, {})
            print(f"\n{name}:", result.content[0].text)


asyncio.run(main())

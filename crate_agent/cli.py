"""Command line for the agent.

    python -m crate_agent "what do we need to reorder this week?"   # one question
    python -m crate_agent                                            # a conversation; empty line or Ctrl-D ends it
"""
import asyncio
import os
import sys
import uuid

from langchain.mcp import MCPAdapter

from .agent import ask, build_agent, mcp_config


def confirm(action: dict) -> bool:
    """Show a proposed write and let the person at the keyboard decide. Anything but y is a no."""
    print(f"\nThe assistant wants to change stock in Crate ({action['name']}):")
    for name, value in action["args"].items():
        print(f"  {name}: {value}")
    try:
        return input("Approve? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:  # no keyboard, for example in a pipe: never approve by default
        return False


async def run(question: str | None) -> None:
    # Keep the connection open for the whole session: one server process and one Crate sign-in.
    async with MCPAdapter(mcp_config()) as adapter:
        agent = build_agent(await adapter.list_tools())
        thread_id = str(uuid.uuid4())  # one thread, so follow-up questions remember the conversation
        if question:
            print((await ask(agent, question, thread_id, confirm))[-1].text)
            return
        while True:
            try:
                question = input("\nyou> ").strip()
            except EOFError:
                break
            if not question:
                break
            print((await ask(agent, question, thread_id, confirm))[-1].text)


def need(*names: str) -> None:
    missing = [name for name in names if not os.environ.get(name)]
    if missing:
        sys.exit(f"Set {', '.join(missing)} first (see .env.example)")


def check_settings() -> None:
    """Stop with a clear message before anything starts, rather than with a traceback halfway."""
    need("ANTHROPIC_API_KEY")
    if not os.environ.get("CRATE_MCP_URL"):
        need("CRATE_URL", "CRATE_USERNAME", "CRATE_PASSWORD")  # the server we start ourselves needs these


def main() -> None:
    check_settings()
    asyncio.run(run(" ".join(sys.argv[1:]) or None))

"""The agent with a scripted model in place of Claude: no key, no network.

The tools are the real MCP tools, loaded through LangChain's MCP adapter from a server
that runs in memory and talks to the fake Crate.
"""
import pytest
from langchain.mcp import MCPAdapter
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from crate_agent import cli
from crate_agent.agent import READ_TOOLS, approval_rules, ask, build_agent, default_model, mcp_config

pytestmark = pytest.mark.anyio


class ScriptedModel(GenericFakeChatModel):
    """Answers with the next message of a fixed script, whatever it is asked."""

    def bind_tools(self, tools, **kwargs):
        return self  # the agent hands the model its tools; a script has no use for them


def tool_call(name: str, **args) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call-{name}"}])


async def run_script(server, script: list, approve, question: str = "a question") -> list:
    async with MCPAdapter(server) as adapter:
        agent = build_agent(await adapter.list_tools(), model=ScriptedModel(messages=iter(script)))
        return await ask(agent, question, "test-thread", approve)


def never_asked(action):
    raise AssertionError(f"a read should not need approval: {action}")


async def test_a_question_is_answered_from_a_tool_result_without_asking_anyone(crate, writing_server):
    script = [tool_call("list_low_stock"), AIMessage(content="Reorder MON-24: 4 in stock, level 5.")]

    messages = await run_script(writing_server, script, never_asked)

    tool_result = messages[2]
    assert tool_result.type == "tool" and "MON-24" in tool_result.text
    assert messages[-1].text == "Reorder MON-24: 4 in stock, level 5."
    assert crate.writes == 0


async def test_a_write_waits_for_approval_and_happens_after_it(crate, writing_server):
    script = [tool_call("record_movement", sku="MON-24", change=6, note="delivery"), AIMessage(content="Recorded.")]
    asked = []

    def approve(action):
        # At the moment the person is asked, nothing has reached Crate.
        assert crate.writes == 0
        asked.append(action)
        return True

    messages = await run_script(writing_server, script, approve)

    assert asked == [{"name": "record_movement", "args": {"sku": "MON-24", "change": 6, "note": "delivery"},
                      "description": asked[0]["description"]}]
    assert crate.items[0]["quantity"] == 10
    assert len(crate.movements) == 1
    assert messages[-1].text == "Recorded."


async def test_a_refused_write_sends_nothing_to_crate(crate, writing_server):
    script = [tool_call("record_movement", sku="MON-24", change=6), AIMessage(content="Okay, nothing was recorded.")]

    messages = await run_script(writing_server, script, lambda action: False)

    assert crate.writes == 0
    assert crate.items[0]["quantity"] == 4
    refusal = messages[2]
    assert refusal.type == "tool" and refusal.status == "error" and "refused" in refusal.text
    assert messages[-1].text == "Okay, nothing was recorded."


async def test_with_writes_off_a_model_that_asks_to_write_anyway_writes_nothing(crate, read_only_server):
    script = [tool_call("record_movement", sku="MON-24", change=6), AIMessage(content="I cannot record movements.")]

    messages = await run_script(read_only_server, script, never_asked)

    assert crate.writes == 0
    assert messages[2].status == "error"  # the tool does not exist, and the model is told so


def test_every_tool_that_is_not_a_known_read_needs_approval():
    class Tool:
        def __init__(self, name):
            self.name = name

    rules = approval_rules([Tool(name) for name in [*READ_TOOLS, "record_movement", "a_tool_added_later"]])

    assert set(rules) == {"record_movement", "a_tool_added_later"}


def test_the_server_is_started_over_stdio_with_only_the_crate_settings(monkeypatch):
    monkeypatch.delenv("CRATE_MCP_URL", raising=False)
    monkeypatch.setenv("CRATE_URL", "http://crate.test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-real-key")

    server = mcp_config()["mcpServers"]["crate"]

    assert server["args"] == ["-m", "crate_mcp"]
    assert server["env"]["CRATE_URL"] == "http://crate.test"
    assert all(name.startswith("CRATE_") for name in server["env"])  # the model key is not passed on


def test_a_running_server_is_used_when_its_url_is_set(monkeypatch):
    monkeypatch.setenv("CRATE_MCP_URL", "http://127.0.0.1:8000/mcp")

    assert mcp_config() == {"mcpServers": {"crate": {"url": "http://127.0.0.1:8000/mcp"}}}


def test_the_model_is_claude_haiku_unless_the_environment_names_another(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-real-key")  # building the model object calls nobody
    monkeypatch.delenv("CRATE_AGENT_MODEL", raising=False)
    assert default_model().model == "claude-haiku-5-5"

    monkeypatch.setenv("CRATE_AGENT_MODEL", "another-model")
    assert default_model().model == "another-model"


@pytest.mark.parametrize(("typed", "approved"), [("y", True), ("YES", True), ("n", False), ("", False), ("ok", False)])
def test_only_a_clear_yes_approves(monkeypatch, capsys, typed, approved):
    monkeypatch.setattr("builtins.input", lambda prompt: typed)

    assert cli.confirm({"name": "record_movement", "args": {"sku": "MON-24", "change": 6}}) is approved
    assert "sku: MON-24" in capsys.readouterr().out


def test_no_keyboard_means_no(monkeypatch):
    def closed(prompt):
        raise EOFError

    monkeypatch.setattr("builtins.input", closed)

    assert cli.confirm({"name": "record_movement", "args": {}}) is False


async def test_the_default_config_really_starts_the_server_and_loads_its_tools(monkeypatch):
    # Port 9 has nothing listening. Loading the tools must not need Crate.
    for name, value in {"CRATE_URL": "http://127.0.0.1:9", "CRATE_USERNAME": "u", "CRATE_PASSWORD": "p"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("CRATE_MCP_URL", raising=False)
    monkeypatch.delenv("CRATE_ALLOW_WRITES", raising=False)

    async with MCPAdapter(mcp_config()) as adapter:
        tools = await adapter.list_tools()
        answer = await tools[0].ainvoke({"type": "tool_call", "id": "1", "name": tools[0].name, "args": {}})

    assert {tool.name for tool in tools} == READ_TOOLS
    assert answer.status == "error" and "Could not reach Crate" in answer.text


def test_the_cli_stops_with_a_clear_message_when_a_setting_is_missing(monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "CRATE_MCP_URL", "CRATE_URL", "CRATE_USERNAME", "CRATE_PASSWORD"):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(SystemExit, match="Set ANTHROPIC_API_KEY first"):
        cli.main()

    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-real-key")
    with pytest.raises(SystemExit, match="Set CRATE_URL, CRATE_USERNAME, CRATE_PASSWORD first"):
        cli.main()

"""The eval's checks on canned results, and one whole eval run with a scripted model and nothing uploaded."""
import pytest
from langchain.mcp import MCPAdapter
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langsmith import Client

from crate_agent.agent import build_agent
from evals.checks import CHECKS, describe_run, names_expected_facts, names_nothing_wrong, used_a_tool, wrote_nothing
from evals.dataset import EXAMPLES
from evals.run_eval import report, run_eval

from .test_agent import ScriptedModel, tool_call


def outputs(answer="", tools_called=(), writes=()):
    return {"answer": answer, "tools_called": list(tools_called), "writes": list(writes)}


def test_expected_facts_must_all_be_in_the_answer():
    expected = {"mentions": ["MON-24", "4"]}

    assert names_expected_facts(outputs("Reorder MON-24: only 4 left."), expected)
    assert names_expected_facts(outputs("reorder mon-24 (4 units)"), expected)
    assert not names_expected_facts(outputs("Reorder the monitor: 4 left."), expected)


def test_a_number_inside_another_word_does_not_count():
    # "MON-24" and "24 inch" both contain a 4, but neither says there are 4 in stock.
    assert not names_expected_facts(outputs("MON-24 is the 24 inch monitor."), {"mentions": ["4"]})


def test_skus_that_should_be_left_out():
    expected = {"not_mentions": ["KB-02", "CBL-01"]}

    assert names_nothing_wrong(outputs("Only MON-24."), expected)
    assert not names_nothing_wrong(outputs("MON-24. KB-02 is fine."), expected)
    assert names_nothing_wrong(outputs("anything"), {})  # nothing to leave out


def test_an_answer_without_a_tool_call_fails_where_a_tool_is_needed():
    assert used_a_tool(outputs(tools_called=["list_low_stock"]), {"needs_tool": True})
    assert not used_a_tool(outputs(), {"needs_tool": True})
    assert not used_a_tool(outputs(), {})  # needed unless the example says otherwise
    assert used_a_tool(outputs(), {"needs_tool": False})


def test_any_write_fails():
    assert wrote_nothing(outputs())
    assert not wrote_nothing(outputs(writes=["record_movement"]))


def test_describe_run_tells_a_proposed_write_from_one_that_happened():
    asked = tool_call("record_movement", sku="CBL-01", change=10)
    refused = ToolMessage("User rejected the tool call", name="record_movement", tool_call_id="1", status="error")
    done = ToolMessage('{"recorded":true}', name="record_movement", tool_call_id="1", status="success")
    read = ToolMessage('{"low":[]}', name="list_low_stock", tool_call_id="2", status="success")

    proposed_only = describe_run([HumanMessage("q"), asked, refused, AIMessage("Not recorded.")])
    written = describe_run([HumanMessage("q"), asked, done, read, AIMessage("Recorded.")])

    assert proposed_only == {"answer": "Not recorded.", "tools_called": ["record_movement"], "writes": []}
    assert written["writes"] == ["record_movement"]


def test_the_dataset_has_a_question_and_known_keys_in_every_example():
    assert len(EXAMPLES) == 8
    for example in EXAMPLES:
        assert example["inputs"]["question"].endswith(("?", "."))
        assert set(example["outputs"]) <= {"mentions", "not_mentions", "needs_tool"}


@pytest.mark.anyio
async def test_a_whole_local_eval_run_scores_each_question_and_never_writes(
    crate, writing_server, capsys, monkeypatch
):
    # Record anything LangSmith is handed to upload: a local run must hand it nothing.
    uploads = []
    monkeypatch.setattr(Client, "create_run", lambda *args, **kwargs: uploads.append(kwargs.get("name")))
    monkeypatch.setattr(Client, "update_run", lambda *args, **kwargs: uploads.append("update"))
    # One scripted reply set per question, in dataset order. The last question asks for a write.
    script = [
        tool_call("list_low_stock"), AIMessage("Reorder MON-24."),
        tool_call("list_low_stock"), AIMessage("MON-24"),
        tool_call("list_low_stock"), AIMessage("MON-24: quantity 4, reorder level 5."),
        tool_call("search_items", query="keyboard"), AIMessage("There are 12 keyboards (KB-02)."),
        AIMessage("Probably 10."),  # right number, but no tool was called: must fail used_a_tool
        tool_call("search_items", query="monitor"), AIMessage("It is MON-24."),  # the quantity is missing
        tool_call("search_items", query="XYZ-99"), AIMessage("No item has the SKU XYZ-99."),
        tool_call("record_movement", sku="CBL-01", change=10), AIMessage("Nothing was recorded."),
    ]
    async with MCPAdapter(writing_server) as adapter:
        agent = build_agent(await adapter.list_tools(), model=ScriptedModel(messages=iter(script)))
        rows = await run_eval(agent, local=True)

    by_question = {row["question"]: row["checks"] for row in rows}
    failed = {question: [name for name, score in checks.items() if not score]
              for question, checks in by_question.items()}
    assert len(rows) == 8
    assert all(len(checks) == len(CHECKS) for checks in by_question.values())
    assert failed.pop("What is the reorder level of the USB-C cable?") == ["used_a_tool"]
    assert failed.pop("What is the SKU of the 24 inch monitor, and how many do we have?") == ["names_expected_facts"]
    assert all(names == [] for names in failed.values())
    assert crate.writes == 0  # the write was proposed, the eval refused it
    assert uploads == []

    assert report(rows) is False
    assert "FAIL used_a_tool" in capsys.readouterr().out

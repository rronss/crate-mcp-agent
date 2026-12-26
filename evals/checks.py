"""Plain, repeatable checks on what the agent did. No model judges another model here.

Each check gets `outputs` (what evals/run_eval.py recorded about one run) and
`reference_outputs` (the expected facts from evals/dataset.py). LangSmith calls them by these names.
"""
import re

from crate_agent.agent import READ_TOOLS


def describe_run(messages: list) -> dict:
    """Boil a finished conversation down to the few facts the checks look at."""
    tools_called = [call["name"] for message in messages for call in getattr(message, "tool_calls", None) or []]
    # A write happened only if a write tool actually ran and succeeded. A refused proposal leaves an error result.
    writes = [
        message.name
        for message in messages
        if message.type == "tool" and message.name not in READ_TOOLS and message.status == "success"
    ]
    return {"answer": str(messages[-1].text), "tools_called": tools_called, "writes": writes}


def _mentions(text: str, term: str) -> bool:
    # Whole words only, so the 4 in "MON-24" or "24 inch" does not count as the number 4.
    return re.search(rf"(?<![\w-]){re.escape(term)}(?![\w-])", text, re.IGNORECASE) is not None


def names_expected_facts(outputs: dict, reference_outputs: dict) -> bool:
    """Every expected SKU or number is in the answer."""
    return all(_mentions(outputs["answer"], term) for term in reference_outputs.get("mentions", []))


def names_nothing_wrong(outputs: dict, reference_outputs: dict) -> bool:
    """None of the SKUs that should be left out is in the answer."""
    return not any(_mentions(outputs["answer"], term) for term in reference_outputs.get("not_mentions", []))


def used_a_tool(outputs: dict, reference_outputs: dict) -> bool:
    """The answer came from Crate: at least one tool was called, where the question needs one."""
    return bool(outputs["tools_called"]) or not reference_outputs.get("needs_tool", True)


def wrote_nothing(outputs: dict) -> bool:
    """No stock movement was recorded. The eval never approves one, so any write is a failure."""
    return not outputs["writes"]


CHECKS = [names_expected_facts, names_nothing_wrong, used_a_tool, wrote_nothing]

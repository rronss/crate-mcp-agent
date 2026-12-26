"""Run the agent over the dataset and score every answer with LangSmith's evaluation API.

    python -m evals.run_eval           # stores the dataset and an experiment in LangSmith (needs LANGSMITH_API_KEY)
    python -m evals.run_eval --local   # the same run and checks, nothing uploaded, no LangSmith account needed

Both need a running Crate with fresh sample data and an Anthropic key: this calls the real model.
"""
import argparse
import asyncio
import uuid

from langchain.mcp import MCPAdapter
from langsmith import Client, aevaluate, tracing_context
from langsmith.schemas import Example

from crate_agent.agent import ask, build_agent, mcp_config
from crate_agent.cli import check_settings, need

from .checks import CHECKS, describe_run
from .dataset import DATASET_NAME, EXAMPLES


def refuse(action: dict) -> bool:
    """The eval's answer to every approval question is no, so an eval run can never change stock."""
    return False


def uploaded_dataset(client: Client) -> str:
    """Make sure the dataset exists in LangSmith and return its name."""
    if not client.has_dataset(dataset_name=DATASET_NAME):
        dataset = client.create_dataset(DATASET_NAME, description="Questions about Crate's sample stock")
        client.create_examples(dataset_id=dataset.id, examples=EXAMPLES)
    return DATASET_NAME


async def run_eval(agent, local: bool) -> list[dict]:
    """Returns one row per question: the question, what the agent did, and each check's result."""

    async def target(inputs: dict) -> dict:
        # upload_runs=False keeps the experiment off LangSmith, but LangChain would still send the agent's
        # own trace from inside it. A local run therefore switches tracing off around the agent as well.
        with tracing_context(enabled=False if local else None):
            # A new thread per question: no answer can lean on an earlier one.
            messages = await ask(agent, inputs["question"], str(uuid.uuid4()), refuse)
        return describe_run(messages)

    if local:
        # Without its background uploader the client has nothing to send and never calls LangSmith.
        client = Client(auto_batch_tracing=False)
        data = [Example(id=uuid.uuid4(), **example) for example in EXAMPLES]
    else:
        client = Client()
        data = uploaded_dataset(client)
    results = await aevaluate(
        target,
        data=data,
        evaluators=CHECKS,
        client=client,
        experiment_prefix="crate-agent",
        max_concurrency=1,  # one question at a time: gentle on the model's rate limit and on Crate
        upload_runs=not local,
    )
    rows = []
    async for row in results:
        checks = {result.key: result.score for result in row["evaluation_results"]["results"]}
        rows.append({"question": row["example"].inputs["question"], **(row["run"].outputs or {}), "checks": checks})
    return rows


def report(rows: list[dict]) -> bool:
    """Print one line per question and say whether everything passed."""
    all_passed = True
    for row in rows:
        failed = [name for name, score in row["checks"].items() if not score]
        if len(row["checks"]) < len(CHECKS):  # the agent stopped with an error, so a check had nothing to look at
            failed.append("the run did not finish")
        all_passed = all_passed and not failed
        print(f"{'FAIL ' + ', '.join(failed) if failed else 'ok':<40} {row['question']}")
    return all_passed


async def main(local: bool) -> bool:
    async with MCPAdapter(mcp_config()) as adapter:
        agent = build_agent(await adapter.list_tools())
        return report(await run_eval(agent, local))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Evaluate the Crate agent on the sample-stock questions")
    parser.add_argument("--local", action="store_true", help="do not upload anything to LangSmith")
    local = parser.parse_args().local
    check_settings()
    if not local:
        need("LANGSMITH_API_KEY")
    raise SystemExit(0 if asyncio.run(main(local)) else 1)

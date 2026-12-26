# crate-mcp-agent

An assistant for [Crate](https://github.com/rronss/inventory-app), a small stock-keeping web app. Ask it
"what do we need to reorder this week?" and it looks the answer up in Crate. It can also record a stock
movement, but only after a person has approved it.

It has three parts, and each uses one technology for a real job:

| Part | Folder | Built with | Job |
|---|---|---|---|
| MCP server | `crate_mcp/` | the official `mcp` Python SDK | Offers Crate's stock as tools, through Crate's HTTP API |
| Agent | `crate_agent/` | LangChain (`create_agent`), Claude | Answers questions with those tools; pauses before any write |
| Evaluation | `evals/` | LangSmith | Runs 8 questions through the agent and checks the answers |

```mermaid
flowchart LR
    P[Person at the CLI] -->|question, y/n approval| A[crate_agent<br>LangChain agent + Claude]
    A -->|MCP over stdio or HTTP| S[crate_mcp<br>MCP server: 4 read tools, 1 write tool]
    S -->|HTTP API, signed in as one ordinary account| C[Crate]
    E[evals<br>8 questions + checks] -->|runs| A
    A -.->|traces, only when switched on| L[LangSmith]
    E -->|experiment results| L
```

## Tools

| Tool | What it does | Crate API call |
|---|---|---|
| `search_items(query, limit)` | Items whose name or SKU contains `query` | `GET /api/items` |
| `get_item(item_id)` | One item, with its description | `GET /api/items/{id}` |
| `list_low_stock()` | Items at or under their reorder level, and the items that could not be checked | `GET /api/items` |
| `recent_movements(limit)` | The latest stock movements, newest first | `GET /api/movements` |
| `record_movement(sku, change, note)` | Records stock in or out. **Only with `CRATE_ALLOW_WRITES=true`** | `POST /api/items/{id}/movements` |

Results are small JSON objects. Stock that Crate hides from the account comes back as the word `"private"`.

## Safety rules

- **Crate stays in charge.** The server signs in as one ordinary Crate account and uses only the HTTP API. It never
  touches the database, so Crate's permissions and privacy rules apply to every call. A registered Crate account can
  change only the items it added, so most writes are refused by Crate until an admin changes that account's
  permissions.
- **Private stock is never guessed.** Crate sends `null` for stock the account may not see; the tools say `"private"`.
- **Writes are off by default.** Without `CRATE_ALLOW_WRITES=true` the write tool does not exist.
- **A person approves every write.** The agent pauses before any tool that is not on its short list of read tools
  (`READ_TOOLS` in `crate_agent/agent.py`), shows the proposed call and asks y/n. Only `y` approves. Item names and
  notes in Crate are written by its users and end up in the model's prompt, so the model is not trusted with this:
  the pause is.
- **Sign-in is careful.** The server signs in on the first tool call, keeps the token in memory, and signs in again
  once if Crate answers 401. If Crate refuses the sign-in it does not try again, because Crate locks an account after
  5 wrong passwords. Every request has a timeout.
- **The model key stays with the agent.** The server is started with the `CRATE_` settings only.
- **The HTTP transport has no sign-in of its own.** Whoever can reach the port can use the tools as the Crate
  account. It listens on 127.0.0.1 unless told otherwise, and checks the `Host` header.
- **The eval never writes.** It answers every approval question with no.

## Run it

Python 3.12. You need a running Crate and an ordinary account in it (register one in the app).

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # fill it in
set -a && . ./.env && set +a
```

### 1. The MCP server alone

No model and no keys: only the `CRATE_` settings.

```bash
python examples/call_server.py     # starts the server over stdio, lists the tools, calls two of them
python -m crate_mcp --http         # or serve streamable HTTP at http://127.0.0.1:8000/mcp
```

For an MCP client that takes the usual JSON settings (not tried with a desktop client yet):

```json
{
  "mcpServers": {
    "crate": {
      "command": "/path/to/crate-mcp-agent/.venv/bin/python",
      "args": ["-m", "crate_mcp"],
      "env": {
        "PYTHONPATH": "/path/to/crate-mcp-agent",
        "CRATE_URL": "http://localhost:8200",
        "CRATE_USERNAME": "your-account",
        "CRATE_PASSWORD": "its-password"
      }
    }
  }
}
```

### 2. The agent

Needs `ANTHROPIC_API_KEY` as well. The model is `claude-haiku-5-5` unless `CRATE_AGENT_MODEL` names another.

```bash
python -m crate_agent "What do we need to reorder this week?"
python -m crate_agent              # a conversation; an empty line ends it
```

The agent starts the MCP server itself over stdio. To use one that is already running, set
`CRATE_MCP_URL=http://127.0.0.1:8000/mcp`.

### 3. LangSmith tracing

Off by default, and the project works without a LangSmith account. To see every model call and tool call of a run in
LangSmith, set these and run the agent as usual. No code changes:

```bash
export LANGSMITH_TRACING=true LANGSMITH_API_KEY=... LANGSMITH_PROJECT=crate-mcp-agent
```

### 4. The evaluation

`evals/dataset.py` has 8 questions written against Crate's three sample items (`sample-data/load.py` in the Crate
repo), so load fresh sample data first. `evals/checks.py` has four plain checks, with no model judging a model: the
expected SKUs and numbers are in the answer, SKUs that should be left out are not, a tool was called, and nothing
was written.

```bash
python -m evals.run_eval           # stores the dataset and an experiment in LangSmith (needs LANGSMITH_API_KEY)
python -m evals.run_eval --local   # the same run and checks, nothing sent to LangSmith
```

Both call the real model: expect about 2 to 3 model calls per question, so roughly 16 to 25 per run.

### 5. Tests

```bash
pip install -r requirements-dev.txt
ruff check . && pytest
```

The tests need no keys and no network: `tests/conftest.py` makes any lookup of a host other than this machine fail.
The MCP server is tested through a real MCP client session against a fake Crate (`tests/fake_crate.py`); the agent is
tested with a scripted model in place of Claude. One more test runs the tools against a real Crate and is skipped
unless you point it at one on this machine (see `tests/test_integration.py`).

### 6. Docker (MCP server only)

```bash
docker compose -f compose.example.yml up --build
```

## Status

What has been run, on 2026-12-26:

- `ruff check .` and the offline tests pass.
- The integration test passes against a local Crate (commit `bdd17e9`, SQLite, fresh sample data), started without
  Docker: an ordinary account reads public stock, gets `"private"` for private stock, records a movement on its own
  item, and is refused by Crate on someone else's item, on private stock and on taking more than there is.
- By hand against the same Crate: the server over stdio and over streamable HTTP with the SDK's own client, and the
  agent's whole path (tools loaded over stdio and over HTTP, the approval question, an approved write, a refused
  write) with a scripted model in place of Claude.
- With Docker on one Mac: Crate from its `docker-compose.yml` (PostgreSQL) and this server from `compose.example.yml`.
  The integration test and the agent's whole path pass, with the same scripted model.
- On AWS: Crate's published images, this server and the agent in containers on one temporary ARM server, and the agent
  on a laptop using the server on AWS through an SSH tunnel. Same path, same results, same scripted model. The AWS
  resources were deleted afterwards; nothing is deployed.

What has **not** been run:

- **No real model.** The agent has never been run with Claude, so its answers and its system prompt are untested.
- **No LangSmith.** No trace, dataset or experiment has been sent. `evals/run_eval.py` has only been run with a
  scripted model and nothing uploaded, so there are no evaluation results yet.
- **No desktop MCP client.** The JSON settings above are the usual form, not a tested setup.

Two library notes: `langchain.mcp` (LangChain's MCP adapter) is marked beta, and so is the `upload_runs` option that
`--local` uses. Both are pinned by exact version in `requirements.txt`.

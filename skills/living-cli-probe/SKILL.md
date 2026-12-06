---
name: living-cli-probe
description: Turn any installed read-only CLI (gh, himalaya, gws, glab, linear, todoist, etc.) into a zero-LLM deterministic background probe for Living Hermes on user request.
---

# Living Hermes — Register Any CLI as a Deterministic Probe

Use this skill whenever the user asks Living Hermes to start monitoring a standalone CLI tool that is not an MCP server and not connected via Composio (for example: *"monitora meus PRs no gh"*, *"adiciona o himalaya no Living Hermes"*, *"vigia minhas tarefas do todoist"*).

## Rules
1. **Strictly read-only:** Only register commands that list/read items and return JSON. Never pass shells (`sh`, `bash`, `python`, `node`) or mutating subcommands (`create`, `delete`, `send`, `merge`, `push`).
2. **Always inspect live JSON first:** Before registering, run the read-only CLI command once via your terminal tool to confirm authentication works and inspect the exact JSON output keys.
3. **Always map rich fields:** Fill `field_map.id`, `field_map.title`, and whenever available `body`, `actor`, `timestamp`, and `url` so Jev (System 1) and the System 2 Investigator have full context.
4. **No restart required:** Once `living_register_cli_probe` returns `registered: true`, Living Hermes starts polling automatically on the next tick with 0 LLM tokens.

## Step-by-Step Procedure

1. **Verify binary & auth:** Check that the CLI exists and is authenticated (e.g. `gh auth status`, `himalaya folder list`).
2. **Test a read-only JSON command:** Run it once and inspect the returned JSON:
   - Example (GitHub PRs): `gh pr list --state open --limit 15 --json number,title,body,url,updatedAt,author`
     - `items_path`: `""` (root is already a JSON array)
     - `field_map`: `{"id": "number", "title": "title", "body": "body", "actor": "author.login", "timestamp": "updatedAt", "url": "url"}`
   - Example (Himalaya IMAP inbox): `himalaya envelope list --output json --page-size 15`
     - `items_path`: `""`
     - `field_map`: `{"id": "id", "title": "subject", "actor": "from.addr", "timestamp": "date"}`
3. **Register via `living_register_cli_probe`:**
   Call the `living_register_cli_probe` tool with:
   - `probe_id`: short lowercase slug (e.g. `"gh-open-prs"`)
   - `argv`: exact list of strings (never a single shell string)
   - `source_kind`: `"email"` | `"calendar"` | `"repo"` | `"tasks"` | `"feed"` | `"custom"`
   - `items_path`: dot-path to the array (or `""` if root is a list)
   - `field_map`: `{id, title, body, actor, timestamp, url}`
   - `poll_interval_seconds`: e.g. `300` (5 min) or `900` (15 min)
4. **Handle dry-run feedback:** If `living_register_cli_probe` returns `registered: false`, read `error` and `sample_keys`/`sample_output`, fix `items_path` or `field_map`, and call it again.
5. **Confirm to the user:** Report the registered `probe_id`, how many sample items matched, the polling interval, and that no gateway restart is needed.

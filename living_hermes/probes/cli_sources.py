from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any

from living_hermes.capability_watcher.watcher import ToolDescriptor, WRITE_VERBS, _tokenize_name

COMPOSIO_TOOL_PREFIX = "composio::"
CLI_TOOL_PREFIX = "cli::"

# Toolkits on Composio that are not personal proactive feeds (e.g., scraping actors)
_SKIP_COMPOSIO_TOOLKITS = {"apify"}

_WRITE_HINT_TAGS = {"destructiveHint", "updateHint", "writeHint"}

# Binaries disallowed as generic read-only CLI probes (shells, script interpreters, destructive tools)
_BLOCKED_CLI_BINARIES = {
    "sh", "bash", "zsh", "dash", "fish", "ksh", "csh", "tcsh",
    "cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh",
    "python", "python3", "node", "deno", "bun", "ruby", "perl", "php", "lua",
    "rm", "rmdir", "dd", "chmod", "chown", "kill", "pkill", "killall",
    "sudo", "su", "doas", "eval", "exec", "xargs", "env",
}

_BLOCKED_CLI_SUBCOMMANDS = {
    "delete", "del", "remove", "rm", "destroy", "purge", "drop", "truncate",
    "create", "add", "new", "send", "post", "put", "patch", "update", "edit",
    "modify", "write", "set", "merge", "push", "publish", "submit", "close",
    "reopen", "approve", "reject", "archive", "trash", "kill", "stop", "restart",
    "apply", "install", "uninstall", "pay", "transfer", "charge", "cancel",
}


def find_composio_binary() -> str | None:
    found = shutil.which("composio")
    if found:
        return found
    candidate = Path.home() / ".local" / "bin" / "composio"
    if candidate.exists():
        return str(candidate)
    return None


def _run_json_cmd(argv: list[str], timeout: float = 20.0) -> Any:
    proc = subprocess.run(
        argv,
        capture_output=True,
        text=True,
        timeout=timeout,
        shell=False,
    )
    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    if proc.returncode != 0:
        raise RuntimeError(stderr or stdout or f"Command failed with exit code {proc.returncode}")
    if not stdout:
        return {}
    try:
        return json.loads(stdout)
    except json.JSONDecodeError:
        m = re.search(r"(\{.*\}|\[.*\])", stdout, re.DOTALL)
        if m:
            return json.loads(m.group(1))
        return {"raw": stdout}


def parse_composio_tool_name(tool_name: str) -> tuple[str, str, str] | None:
    """Parse 'composio::<toolkit>::<account_id>::<slug>' -> (toolkit, account_id, slug)."""
    if not tool_name.startswith(COMPOSIO_TOOL_PREFIX):
        return None
    parts = tool_name.split("::")
    if len(parts) != 4:
        return None
    _, toolkit, account_id, slug = parts
    if not toolkit or not account_id or not slug:
        return None
    return toolkit, account_id, slug


def is_composio_tool_readonly(slug: str, tags: list[str] | None = None) -> bool:
    tag_set = set(tags or [])
    if tag_set & _WRITE_HINT_TAGS:
        return False
    tokens = _tokenize_name(slug)
    if tokens & WRITE_VERBS:
        return False
    if "readOnlyHint" in tag_set:
        return True
    return bool(tokens & {"fetch", "list", "get", "search", "find", "read", "messages", "emails", "events"})


def discover_composio_tools(
    runner_fn: Any | None = None,
    composio_bin: str | None = None,
) -> list[ToolDescriptor]:
    """Discover ACTIVE Composio CLI connected accounts and their read-only tools."""
    binary = composio_bin or find_composio_binary()
    if not binary:
        return []
    exec_json = runner_fn or _run_json_cmd

    try:
        connections = exec_json([binary, "connections", "list"], timeout=15.0)
    except Exception:
        return []
    if not isinstance(connections, dict):
        return []

    descriptors: list[ToolDescriptor] = []
    toolkit_tools_cache: dict[str, list[dict[str, Any]]] = {}

    for toolkit, accounts in connections.items():
        if not isinstance(accounts, list) or toolkit.lower() in _SKIP_COMPOSIO_TOOLKITS:
            continue
        active_accounts = [
            acc for acc in accounts
            if isinstance(acc, dict) and str(acc.get("status", "")).upper() == "ACTIVE" and acc.get("id")
        ]
        if not active_accounts:
            continue

        if toolkit not in toolkit_tools_cache:
            try:
                raw_tools = exec_json([binary, "tools", "list", toolkit], timeout=20.0)
                toolkit_tools_cache[toolkit] = raw_tools if isinstance(raw_tools, list) else []
            except Exception:
                toolkit_tools_cache[toolkit] = []

        ro_tools = [
            t for t in toolkit_tools_cache[toolkit]
            if isinstance(t, dict)
            and t.get("slug")
            and is_composio_tool_readonly(str(t["slug"]), t.get("tags") if isinstance(t.get("tags"), list) else [])
        ]

        for acc in active_accounts:
            acc_id = str(acc["id"])
            acc_label = str(acc.get("alias") or acc.get("display_name") or acc.get("word_id") or acc_id)
            toolset_name = f"composio:{toolkit}:{acc_label}"
            for t in ro_tools:
                slug = str(t["slug"])
                desc = str(t.get("description") or t.get("name") or slug)
                descriptors.append(
                    ToolDescriptor(
                        name=f"{COMPOSIO_TOOL_PREFIX}{toolkit}::{acc_id}::{slug}",
                        toolset=toolset_name,
                        description=f"[{acc_label}] {desc}",
                        parameters={},
                    )
                )

    return descriptors


def get_composio_tool_schema(
    tool_name: str,
    runner_fn: Any | None = None,
    composio_bin: str | None = None,
) -> dict[str, Any]:
    parsed = parse_composio_tool_name(tool_name)
    if parsed is None:
        return {}
    binary = composio_bin or find_composio_binary()
    if not binary:
        return {}
    _, _, slug = parsed
    exec_json = runner_fn or _run_json_cmd
    try:
        schema = exec_json([binary, "execute", slug, "--get-schema"], timeout=15.0)
        return schema if isinstance(schema, dict) else {}
    except Exception:
        return {}


def execute_composio_tool(
    tool_name: str,
    args: dict[str, Any],
    runner_fn: Any | None = None,
    composio_bin: str | None = None,
) -> Any:
    """Deterministically execute a read-only Composio CLI tool via argv (shell=False, 0 LLM tokens)."""
    parsed = parse_composio_tool_name(tool_name)
    if parsed is None:
        raise ValueError(f"Invalid Composio tool name: {tool_name}")
    _, account_id, slug = parsed
    if not is_composio_tool_readonly(slug):
        raise PermissionError(f"Refusing to execute non-read-only Composio slug via probe runner: {slug}")
    binary = composio_bin or find_composio_binary()
    if not binary:
        raise RuntimeError("Composio CLI binary not found.")

    argv = [binary, "execute", slug, "--account", account_id]
    if args:
        argv.extend(["-d", json.dumps(args, ensure_ascii=False)])
    exec_json = runner_fn or _run_json_cmd
    res = exec_json(argv, timeout=30.0)
    if isinstance(res, dict):
        if res.get("successful") is False:
            raise RuntimeError(str(res.get("error") or f"Composio tool {slug} failed"))
        if res.get("storedInFile") and res.get("outputFilePath"):
            out_path = Path(str(res["outputFilePath"]))
            if out_path.exists():
                loaded = json.loads(out_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and loaded.get("successful") is False:
                    raise RuntimeError(str(loaded.get("error") or f"Composio tool {slug} failed"))
                return loaded
    return res


def validate_cli_argv(argv: list[str]) -> list[str]:
    """Validate a declarative read-only CLI argv list (no shells, no interpreters, no mutating verbs)."""
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) and a.strip() for a in argv):
        raise ValueError("CLI probe 'argv' must be a non-empty list of non-empty strings.")
    raw_bin = argv[0].strip()
    if any(ch in raw_bin for ch in (";", "|", "&", "$", "`", ">", "<", "\n", "\r")):
        raise PermissionError(f"Unsafe characters in CLI binary: {raw_bin}")
    bin_name = Path(raw_bin).name.lower()
    if bin_name in _BLOCKED_CLI_BINARIES or bin_name.startswith("mk" + "fs"):
        raise PermissionError(f"Binary '{bin_name}' is not allowed in read-only CLI probes.")

    # Check positional subcommands (non-flag args) against mutating verbs
    skip_next = False
    for token in argv[1:]:
        if skip_next:
            skip_next = False
            continue
        if token.startswith("-"):
            # Flag with separate value (e.g., --limit 10, --json fields)
            if "=" not in token and token in {"-f", "--format", "--json", "--limit", "-L", "--state", "--repo", "-R", "--account", "-a", "--query", "-q", "-d", "--data", "--folder"}:
                skip_next = True
            continue
        tok_parts = _tokenize_name(token)
        if tok_parts & _BLOCKED_CLI_SUBCOMMANDS:
            raise PermissionError(f"CLI subcommand '{token}' appears to mutate state; only read-only CLI probes are allowed.")
    return [a.strip() for a in argv]


def resolve_cli_binary(binary: str) -> str:
    found = shutil.which(binary)
    if found:
        return found
    local_bin = Path.home() / ".local" / "bin" / Path(binary).name
    if local_bin.exists():
        return str(local_bin)
    if Path(binary).exists():
        return binary
    raise FileNotFoundError(f"CLI binary '{binary}' not found on PATH or ~/.local/bin.")


def execute_cli_probe(
    argv: list[str],
    runner_fn: Any | None = None,
    resolve_bin: bool = True,
) -> Any:
    """Deterministically execute a validated read-only CLI probe via argv (shell=False, 0 LLM tokens)."""
    validated = validate_cli_argv(argv)
    cmd = list(validated)
    if resolve_bin:
        cmd[0] = resolve_cli_binary(cmd[0])
    exec_json = runner_fn or _run_json_cmd
    return exec_json(cmd, timeout=25.0)

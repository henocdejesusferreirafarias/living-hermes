from __future__ import annotations

import json
from pathlib import Path
import pytest

from living_hermes.capability_watcher.watcher import CapabilityWatcher, ToolDescriptor
from living_hermes.commands import LivingCommands
from living_hermes.config import LivingHermesConfig
from living_hermes.investigator.executor import ActionExecutor
from living_hermes.loops.manager import OpenLoopManager
from living_hermes.probes.cli_sources import validate_cli_argv
from living_hermes.storage.repositories import StorageRepository


def test_validate_cli_argv_blocks_shells_and_mutating_subcommands():
    assert validate_cli_argv(["gh", "pr", "list", "--json", "number,title"]) == [
        "gh", "pr", "list", "--json", "number,title",
    ]
    for bad in (
        ["bash", "-c", "ls"],
        ["python3", "-c", "print(1)"],
        ["gh", "pr", "merge", "42"],
        ["gh", "issue", "delete", "10"],
        ["rm", "-rf", "/tmp/x"],
    ):
        with pytest.raises(PermissionError):
            validate_cli_argv(bad)


def test_register_cli_probe_dry_runs_persists_and_survives_capability_scan(repo: StorageRepository):
    cfg = LivingHermesConfig()
    loops = OpenLoopManager(repo)
    executor = ActionExecutor(cfg, repo, lambda n, a: {})
    host_cfg: dict = {}

    def fake_cli(argv: list[str], timeout: float = 25.0):
        return [
            {"number": 7, "title": "Fix login timeout", "url": "https://github.com/org/repo/pull/7", "updatedAt": "2026-12-06T12:00:00Z"}
        ]

    cmds = LivingCommands(
        cfg, repo, loops, executor,
        set_config_fn=lambda k, v: host_cfg.__setitem__(k, v),
        cli_runner_fn=fake_cli,
    )

    # Wrong field_map fails dry-run and returns sample_keys
    bad = json.loads(cmds.handle_tool_register_cli_probe({
        "probe_id": "gh-prs",
        "argv": ["gh", "pr", "list", "--json", "number,title"],
        "source_kind": "repo",
        "items_path": "",
        "field_map": {"id": "wrong_id", "title": "title"},
    }))
    assert bad["registered"] is False
    assert "number" in bad["sample_keys"]

    # Valid field_map registers cleanly
    ok = json.loads(cmds.handle_tool_register_cli_probe({
        "probe_id": "gh-prs",
        "argv": ["gh", "pr", "list", "--json", "number,title,url,updatedAt"],
        "source_kind": "repo",
        "items_path": "",
        "field_map": {"id": "number", "title": "title", "url": "url", "timestamp": "updatedAt"},
        "poll_interval_seconds": 300,
    }))
    assert ok["registered"] is True
    assert ok["sample_items_count"] == 1
    assert ok["sample_first_title"] == "Fix login timeout"

    # CapabilityWatcher scan with only MCP tools must NOT pause cli::gh-prs
    watcher = CapabilityWatcher(repo, cfg)
    diff = watcher.scan([ToolDescriptor(name="gmail_list", toolset="gmail", description="List")])
    assert "gh-prs" not in diff.paused_probes
    assert repo.get_probe("gh-prs").status == "active"

    # Mode/pause commands sync to host config (Hermes Desktop UI)
    cmds.handle_slash("mode live")
    cmds.handle_slash("pause")
    assert host_cfg["mode"] == "live"
    assert host_cfg["paused"] is True


def test_bundled_cli_probe_skill_exists():
    skill_md = Path(__file__).resolve().parent.parent / "skills" / "living-cli-probe" / "SKILL.md"
    assert skill_md.exists()
    text = skill_md.read_text(encoding="utf-8")
    assert "name: living-cli-probe" in text
    assert "living_register_cli_probe" in text

# tests/test_manifest_compliance.py
from __future__ import annotations

import importlib.util
from pathlib import Path
import yaml


class MockHermesContext:
    def __init__(self, tmp_path: Path):
        self.db_path = tmp_path / "hermes_plugin.db"
        self.tools: dict[str, dict] = {}
        self.hooks: dict[str, list] = {}
        self.commands: dict[str, dict] = {}
        self.cli_commands: dict[str, dict] = {}
        self.skills: list[dict] = []
        self.config: dict = {"mode": "shadow"}

    def register_tool(self, name: str, toolset: str, schema: dict, handler):
        self.tools[name] = {"toolset": toolset, "schema": schema, "handler": handler}

    def register_hook(self, event_name: str, callback):
        self.hooks.setdefault(event_name, []).append(callback)

    def register_command(self, name: str, handler, description: str = ""):
        self.commands[name] = {"handler": handler, "description": description}

    def register_cli_command(self, name: str, help: str, setup_fn, handler_fn):
        self.cli_commands[name] = {"help": help, "setup_fn": setup_fn, "handler_fn": handler_fn}

    def register_skill(self, name: str, path, description: str = ""):
        self.skills.append({"name": name, "path": path, "description": description})


def test_plugin_yaml_matches_register_ctx_exactly(tmp_path: Path):
    root = Path(__file__).resolve().parent.parent
    manifest = yaml.safe_load((root / "plugin.yaml").read_text(encoding="utf-8"))

    assert manifest["name"] == "living-hermes"
    assert manifest["requires_hermes"] == ">=0.22.0"
    assert isinstance(manifest["config_schema"], dict)
    for key, field_spec in manifest["config_schema"].items():
        assert isinstance(field_spec, dict), f"config_schema.{key} must be a mapping"
        assert "type" in field_spec, f"config_schema.{key} must declare 'type'"

    spec = importlib.util.spec_from_file_location("living_hermes_entry", root / "__init__.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    ctx = MockHermesContext(tmp_path)
    mod.register(ctx)

    assert set(ctx.tools.keys()) == set(manifest["provides_tools"])
    assert set(ctx.hooks.keys()) == set(manifest["provides_hooks"])
    assert set(ctx.commands.keys()) == set(manifest["provides_commands"])
    assert "living" in ctx.cli_commands
    assert len(ctx.skills) == 1
    assert ctx.skills[0]["name"] == "living-cli-probe"
    assert len(ctx.skills[0]["description"]) <= 60

    # Verify slash command works
    out = ctx.commands["living"]["handler"]("status")
    assert "living-hermes" in out.lower()

#!/usr/bin/env python3
"""Merge portable settings into installed harness configurations."""

from __future__ import annotations

import argparse
import json
import os
import stat
import subprocess
import sys
import tomllib
from collections.abc import Iterator
from http.client import HTTPException
from importlib import import_module
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

AGENTS = Path(__file__).resolve().parent
sys.path.insert(0, str(AGENTS.parent / "scripts"))
from harnesses import is_installed

# Share the section parser, key quoting and atomic writes with the other
# editor of ~/.codex/config.toml. Its executable filename contains a dash.
sys.path.insert(0, str(AGENTS.parent / "mcp"))
mcp = import_module("mcp-sync")

CONFIGS = {
    "pi": {
        "settings.json": ".pi/agent/settings.json",
        "models.json": ".pi/agent/models.json",
        "auth.json": ".pi/agent/auth.json",
    },
    "codex": {"config.toml": ".codex/config.toml"},
    "antigravity": {
        "config.json": ".gemini/config/config.json",
        "cli-settings.json": ".gemini/antigravity-cli/settings.json",
    },
}
SECRET_PATHS = {
    "pi": ("auth.json", ("llm-proxy", "key")),
    "codex": (
        "config.toml",
        ("model_providers", "perryz", "experimental_bearer_token"),
    ),
    "antigravity": ("config.json", ("gateway", "apiKey")),
}
DEFAULT_LOCAL = AGENTS / "secrets.local.json"
Settings = dict[str, Any]


def parse(path: Path, text: str) -> Settings:
    try:
        data = tomllib.loads(text) if path.suffix == ".toml" else json.loads(text)
    except ValueError:
        raise SystemExit(
            f"Error: invalid {path.suffix[1:].upper()} in {path}."
        ) from None
    if not isinstance(data, dict):
        raise SystemExit(f"Error: {path} must contain a top-level object.")
    return data


def load_overlay(path: Path, target: str, local: Settings) -> Settings:
    if target not in local:
        return {}
    # Reject unknown fields and empty credentials instead of applying a
    # local override to unrelated settings or clearing a working credential.
    value = local[target]
    for key in SECRET_PATHS[target][1]:
        if not isinstance(value, dict) or set(value) != {key}:
            raise SystemExit(f"Error: unsupported {target} override in {path}.")
        value = value[key]
    if not isinstance(value, str) or not value.strip():
        raise SystemExit(f"Error: expected a non-empty {target} credential in {path}.")
    if target == "pi":
        return {"llm-proxy": {"type": "api_key", "key": value}}
    return local[target]


def merge(live: Settings, managed: Settings) -> Settings:
    result = live.copy()
    for key, value in managed.items():
        if isinstance(value, dict):
            current = live.get(key, {})
            if not isinstance(current, dict):
                raise SystemExit(
                    "Error: expected an object for a managed settings section."
                )
            result[key] = merge(current, value)
        else:
            result[key] = value
    return result


def toml_value(value: Any) -> str:
    if isinstance(value, str):
        return mcp.toml_str(value)
    if isinstance(value, (bool, int, float)):
        return json.dumps(value, allow_nan=False)
    if isinstance(value, list):
        return "[" + ", ".join(map(toml_value, value)) + "]"
    if isinstance(value, dict):
        return (
            "{ "
            + ", ".join(
                f"{mcp.toml_key(k)} = {toml_value(v)}" for k, v in value.items()
            )
            + " }"
        )
    raise SystemExit("Error: unsupported value in managed TOML.")


def leaves(
    data: Settings, prefix: tuple[str, ...] = ()
) -> Iterator[tuple[tuple[str, ...], Any]]:
    for key, value in data.items():
        if isinstance(value, dict):
            yield from leaves(value, (*prefix, key))
        else:
            yield (*prefix, key), value


def render_codex(
    text: str, live: Settings, managed: Settings, expected: Settings
) -> str:
    # Only touch changed assignments. Keep unrelated sections and comments
    # verbatim, including credentials alongside portable provider settings.
    current = dict(leaves(live))
    pending = {
        key: value
        for key, value in leaves(managed)
        if type(current.get(key)) is not type(value) or current.get(key) != value
    }
    if not pending and "desktop" not in live:
        return text

    root: list[str] = []
    kept: dict[tuple[str, ...], list[str]] = {(): root}
    parts = [root]
    for keys, lines in mcp.parse_toml_sections(text):
        section = tuple(keys or ())
        if section[:1] == ("desktop",):
            continue
        if lines and mcp.ARRAY_TABLE_RE.match(lines[0]):
            if mcp.split_toml_keys(lines[0].strip()[2:].split("]]")[0])[0] != "desktop":
                parts.append(lines)
            continue
        out = root
        if section:
            out = []
            kept[section] = out
            parts.append(out)
        if not pending and section:
            out.extend(lines)
            continue
        for line in lines:
            name, sep, _ = line.partition("=")
            if not sep or name.lstrip().startswith(("#", "[")):
                out.append(line)
                continue
            field = section + tuple(mcp.split_toml_keys(name))
            if field[:1] == ("desktop",):
                continue
            # A dotted assignment or inline table can own several leaves.
            matches = [key for key in pending if key[: len(field)] == field]
            if not matches:
                out.append(line)
                continue
            value = expected
            for key in field:
                value = value[key]
            out.append(f"{name.rstrip()} = {toml_value(value)}\n")
            for key in matches:
                del pending[key]

    for key, value in pending.items():
        section = key[:-1]
        if section not in kept:
            header = ".".join(map(mcp.toml_key, section))
            if parts[-1] and parts[-1][-1].strip():
                parts[-1].append("\n" if parts[-1][-1].endswith("\n") else "\n\n")
            kept[section] = [f"[{header}]\n"]
            parts.append(kept[section])
        lines = kept[section]
        pos = len(lines)
        while pos and not lines[pos - 1].strip():
            pos -= 1
        if pos and not lines[pos - 1].endswith("\n"):
            lines[pos - 1] += "\n"
        lines.insert(pos, f"{mcp.toml_key(key[-1])} = {toml_value(value)}\n")

    result = "".join(line for lines in parts for line in lines)
    if tomllib.loads(result) != expected:
        raise SystemExit(
            "Error: rendered Codex configuration does not match the intended merge."
        )
    return result


def file_state(path: Path, original: str, updated: str) -> str:
    if not path.exists():
        return "MISSING"
    if updated != original:
        return "DRIFT"
    if stat.S_IMODE(path.stat().st_mode) != 0o600:
        return "permissions"
    return "synced"


def model_ids(entries: Any, key: str) -> set[str]:
    if not isinstance(entries, list):
        raise TypeError
    ids = set()
    for entry in entries:
        name = entry[key]
        if not isinstance(name, str) or not name:
            raise ValueError
        ids.add(name)
    return ids


def plan_catalog(path: Path, config: Settings) -> tuple[str, str] | None:
    if path.is_symlink():
        raise SystemExit(f"Error: refusing to replace symlink at {path}.")
    reason = "no configured custom provider or credential"
    try:
        provider = config["model_providers"][config["model_provider"]]
        base_url = provider["base_url"]
        token = provider.get("experimental_bearer_token") or os.getenv(
            provider.get("env_key", "")
        )
        if (
            not isinstance(token, str)
            or not token.strip()
            or not base_url.startswith(("https://", "http://"))
        ):
            raise ValueError

        reason = "could not load bundled Codex models"
        result = subprocess.run(
            ["codex", "debug", "models", "--bundled"],
            capture_output=True,
            check=True,
            timeout=10,
        )
        bundled = json.loads(result.stdout)["models"]
        slugs = model_ids(bundled, "slug")
        if not slugs:
            raise ValueError

        reason = "could not load provider models"
        request = Request(base_url.rstrip("/") + "/models")
        request.add_unredirected_header("Authorization", f"Bearer {token}")
        with urlopen(request, timeout=10) as response:
            available = model_ids(json.load(response)["data"], "id")
    except (
        OSError,
        HTTPException,
        subprocess.SubprocessError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
    ):
        print(f"Warning: skipping {path} ({reason}).", file=sys.stderr)
        return None

    original = path.read_text(encoding="utf-8") if path.exists() else ""
    catalog = parse(path, original) if original else {"models": []}
    local = catalog["models"]
    model_ids(local, "slug")
    catalog["models"] = [m for m in bundled if m["slug"] in available] + [
        m for m in local if m["slug"] not in slugs
    ]
    updated = json.dumps(catalog, indent=2, ensure_ascii=False) + "\n"
    return file_state(path, original, updated), updated


def plan(
    template: Path | None, path: Path, overlay: Settings
) -> Iterator[tuple[Path, str, str]]:
    if path.is_symlink():
        raise SystemExit(f"Error: refusing to replace symlink at {path}.")
    managed = (
        merge(parse(template, template.read_text(encoding="utf-8")), overlay)
        if template
        else overlay
    )
    original = path.read_text(encoding="utf-8") if path.exists() else ""
    live = parse(path, original) if original.strip() else {}
    expected = merge(live, managed) if template else {**live, **managed}
    updated = original
    if path.suffix == ".toml":
        expected.pop("desktop", None)
        location = expected.get("model_catalog_json", "custom_models.json")
        catalog_path = path.parent / Path(location).expanduser()
        # Keep live provider credentials paired with their configured endpoint.
        catalog = plan_catalog(catalog_path, live if live else expected)
        if catalog:
            yield catalog_path, *catalog
            if "model_catalog_json" not in expected:
                managed["model_catalog_json"] = expected["model_catalog_json"] = str(
                    catalog_path.absolute()
                )
        updated = render_codex(original, live, managed, expected)
    elif json.dumps(live) != json.dumps(expected):
        updated = json.dumps(expected, indent=2, ensure_ascii=False) + "\n"
    yield path, file_state(path, original, updated), updated


def run(args: argparse.Namespace) -> int:
    active = [name for name in CONFIGS if is_installed(name, args.home)]
    if not active:
        return 0
    local = args.local_config
    secrets = parse(local, local.read_text(encoding="utf-8")) if local.exists() else {}
    if secrets.keys() - CONFIGS.keys():
        raise SystemExit(f"Error: unknown agent in {local}.")

    # Validate every input and render all changes before the first write.
    plans = []
    for target in active:
        overlay = load_overlay(local, target, secrets)
        for name, rel in CONFIGS[target].items():
            path = args.home / rel
            override = overlay if name == SECRET_PATHS[target][0] else {}
            template = args.config / target / name
            if name == "auth.json":
                # Credentials have no tracked template. Leave Pi-owned auth alone
                # unless the owner explicitly supplies this provider's key.
                if not override:
                    continue
                template = None
            for output, state, content in plan(template, path, override):
                plans.append((target, output, state, content))

    drift = any(state != "synced" for _, _, state, _ in plans)
    if args.command == "status":
        print(f"{'AGENT':<14} {'STATUS':<14} FILE")
        for target, path, state, _ in plans:
            print(f"{target:<14} {state:<14} {path}")
        if drift:
            print(
                "\nOut of sync. Run `harness-sync --dry-run` to preview or `harness-sync` to apply."
            )
        else:
            print("\nAll managed settings are in sync.")
        return int(drift)

    if not args.dry_run and mcp.enforce_0600(local):
        print(f"[chmod]   local       {local} (0600)")
    for target, path, state, content in plans:
        if state == "synced":
            print(f"[ok]      {target:11s} {path} (already in sync)")
        elif args.dry_run:
            print(f"[dry-run] {target:11s} {path} ({state})")
        else:
            mcp.atomic_write(path, content, mode=0o600)
            print(f"[updated] {target:11s} {path} ({state})")
    if args.dry_run and drift:
        print("\nDry run only — no files were modified. Run `harness-sync` to apply.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="harness-sync", description=__doc__)
    parser.add_argument(
        "command", nargs="?", choices=("sync", "status"), default="sync"
    )
    parser.add_argument(
        "-n",
        "--dry-run",
        action="store_true",
        help="Preview changes without modifying files",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=AGENTS,
        help="Directory containing agent templates",
    )
    parser.add_argument("--local-config", type=Path, default=DEFAULT_LOCAL)
    parser.add_argument("--home", type=Path, default=Path.home())
    args = parser.parse_args(argv)
    if args.dry_run and args.command == "status":
        parser.error("--dry-run is not supported for 'status'.")
    try:
        return run(args)
    except OSError as exc:
        raise SystemExit(f"Error: {exc.strerror} at {exc.filename}.") from None
    except (ValueError, KeyError, TypeError):
        raise SystemExit(
            "Error: could not safely merge settings. Check the configuration format."
        ) from None


if __name__ == "__main__":
    raise SystemExit(main())

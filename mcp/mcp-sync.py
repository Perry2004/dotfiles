#!/usr/bin/env python3
"""Sync MCP server configs from dotfiles/mcp/servers.json to installed harnesses."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Any

REPO_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_DIR / "scripts"))
from harnesses import TARGETS, is_installed

BARE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")
TABLE_RE = re.compile(r"^\s*\[([^\[\]]+)\]\s*(?:#.*)?$")
ARRAY_TABLE_RE = re.compile(r"^\s*\[\[[^\[\]]+\]\]\s*(?:#.*)?$")

DEFAULT_CONFIG = REPO_DIR / "mcp" / "servers.json"
DEFAULT_LOCAL = REPO_DIR / "mcp" / "servers.local.json"
STATE_REL = Path(".local") / "state" / "mcp-sync" / "managed.json"

PI_SCHEMA = "https://pi.dev/schemas/mcp.schema.json"
CONFIG_PATHS = {
    "pi": Path(".pi/agent/mcp.json"),
    "codex": Path(".codex/config.toml"),
    "claude": Path(".claude.json"),
    "antigravity": Path(".gemini/config/mcp_config.json"),
}


def target_paths(home: Path) -> dict[str, Path]:
    return {t: home / CONFIG_PATHS[t] for t in TARGETS if is_installed(t, home)}


def resolve_pnpm() -> str:
    pnpm_home = os.environ.get("PNPM_HOME")
    candidates = [
        *(
            []
            if not pnpm_home
            else [Path(pnpm_home) / "bin" / "pnpm", Path(pnpm_home) / "pnpm"]
        ),
        Path.home() / "Library" / "pnpm" / "bin" / "pnpm",
        Path.home() / "Library" / "pnpm" / "pnpm",
    ]
    for path in candidates:
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    if found := shutil.which("pnpm"):
        return found
    raise SystemExit("Error: could not locate pnpm binary.")


def load_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"Error: invalid JSON in {path}: {exc}") from exc


def load_servers(
    config_path: Path, local_path: Path | None, paths: dict[str, Path]
) -> tuple[dict[str, dict[str, Any]], set[str]]:
    def read_map(path: Path) -> dict[str, Any]:
        data = load_json(path)
        if not isinstance(data, dict) or not isinstance(data.get("servers"), dict):
            raise SystemExit(
                f"Error: {path} must contain a top-level 'servers' object."
            )
        return data["servers"]

    merged: dict[str, dict[str, Any]] = {}
    for name, spec in read_map(config_path).items():
        if not isinstance(spec, dict):
            raise SystemExit(
                f"Error: server '{name}' in {config_path} must be an object."
            )
        merged[name] = dict(spec)

    local_names: set[str] = set()
    if local_path and local_path.exists():
        for name, spec in read_map(local_path).items():
            if spec is None:
                merged.pop(name, None)
            elif isinstance(spec, dict):
                merged[name] = {**merged.get(name, {}), **spec}
                local_names.add(name)
            else:
                raise SystemExit(
                    f"Error: server '{name}' in {local_path} must be an object or null."
                )

    # Filter before build_desired resolves pnpm, including for local overrides.
    active = {}
    for name, spec in merged.items():
        targets = spec.get("targets", list(TARGETS))
        if not isinstance(targets, list) or not all(t in TARGETS for t in targets):
            raise SystemExit(
                f"Error: server '{name}' field 'targets' must be a subset of {list(TARGETS)}."
            )
        selected = [t for t in paths if t in targets]
        if selected:
            active[name] = {**spec, "targets": selected}
    return active, local_names


def normalize(name: str, spec: dict[str, Any], pnpm_bin: str | None) -> dict[str, Any]:
    enabled = spec.get("enabled", True)
    targets = spec.get("targets", list(TARGETS))
    if not isinstance(enabled, bool):
        raise SystemExit(f"Error: server '{name}' field 'enabled' must be boolean.")

    kinds = [k for k in ("url", "pnpm", "command") if k in spec]
    if len(kinds) != 1:
        raise SystemExit(
            f"Error: server '{name}' must define exactly one of 'url', 'pnpm', or 'command'."
        )

    if kinds[0] == "url":
        url, headers = spec["url"], spec.get("headers", {})
        if not isinstance(url, str) or not url.strip():
            raise SystemExit(
                f"Error: server '{name}' 'url' must be a non-empty string."
            )
        if not isinstance(headers, dict):
            raise SystemExit(f"Error: server '{name}' 'headers' must be an object.")
        return {
            "kind": "http",
            "url": url,
            "headers": {str(k): str(v) for k, v in headers.items()},
            "targets": list(targets),
            "enabled": enabled,
        }

    extra_args = spec.get("args", [])
    env = spec.get("env", {})
    if not isinstance(extra_args, list) or not all(
        isinstance(x, str) for x in extra_args
    ):
        raise SystemExit(f"Error: server '{name}' 'args' must be a list of strings.")
    if not isinstance(env, dict):
        raise SystemExit(f"Error: server '{name}' 'env' must be an object.")

    if kinds[0] == "pnpm":
        raw = spec["pnpm"]
        pnpm_args = [raw] if isinstance(raw, str) else raw
        if (
            not isinstance(pnpm_args, list)
            or not pnpm_args
            or not all(isinstance(x, str) for x in pnpm_args)
        ):
            raise SystemExit(
                f"Error: server '{name}' 'pnpm' must be a string or non-empty string list."
            )
        command, args = pnpm_bin or resolve_pnpm(), ["dlx", *pnpm_args, *extra_args]
    else:
        command, args = spec["command"], list(extra_args)
        if not isinstance(command, str) or not command.strip():
            raise SystemExit(
                f"Error: server '{name}' 'command' must be a non-empty string."
            )

    return {
        "kind": "stdio",
        "command": command,
        "args": args,
        "env": {str(k): str(v) for k, v in env.items()},
        "targets": list(targets),
        "enabled": enabled,
    }


def format_entry(target: str, norm: dict[str, Any]) -> dict[str, Any]:
    if norm["kind"] == "http":
        if target == "codex":
            out: dict[str, Any] = {"url": norm["url"]}
            if norm["headers"]:
                out["http_headers"] = dict(norm["headers"])
            return out
        if target in ("claude", "pi"):
            out = {"type": "http", "url": norm["url"]}
            if norm["headers"]:
                out["headers"] = dict(norm["headers"])
            return out
        out = {"disabled": False, "serverUrl": norm["url"]}
        if norm["headers"]:
            out["headers"] = dict(norm["headers"])
        return out

    if target in ("claude", "pi"):
        return {
            "type": "stdio",
            "command": norm["command"],
            "args": list(norm["args"]),
            "env": dict(norm["env"]),
        }
    out = (
        {"command": norm["command"], "args": list(norm["args"])}
        if target == "codex"
        else {"args": list(norm["args"]), "command": norm["command"]}
    )
    if norm["env"]:
        out["env"] = dict(norm["env"])
    return out


def build_desired(
    raw_servers: dict[str, dict[str, Any]],
) -> dict[str, dict[str, dict[str, Any]]]:
    pnpm_bin = (
        resolve_pnpm() if any("pnpm" in s for s in raw_servers.values()) else None
    )
    desired: dict[str, dict[str, dict[str, Any]]] = {t: {} for t in TARGETS}
    for name, spec in raw_servers.items():
        norm = normalize(name, spec, pnpm_bin)
        if norm["enabled"]:
            for target in norm["targets"]:
                desired[target][name] = format_entry(target, norm)
    return desired


def entry_has_secrets(entry: Any) -> bool:
    return isinstance(entry, dict) and any(
        bool(entry.get(k)) for k in ("env", "headers", "http_headers")
    )


# ---------------------------------------------------------------------------
# Lossless TOML section updater for ~/.codex/config.toml
# ---------------------------------------------------------------------------


def toml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def toml_key(key: str) -> str:
    return key if BARE_KEY_RE.match(key) else toml_str(key)


def render_codex_block(name: str, entry: dict[str, Any]) -> str:
    key = toml_key(name)
    lines = [f"[mcp_servers.{key}]"]
    subtables: list[tuple[str, dict[str, str]]] = []
    for k, v in entry.items():
        if isinstance(v, dict):
            subtables.append((k, v))
        elif isinstance(v, list):
            lines.append(f"{toml_key(k)} = [{', '.join(toml_str(x) for x in v)}]")
        else:
            lines.append(f"{toml_key(k)} = {toml_str(str(v))}")
    for sub_name, sub_map in subtables:
        lines.extend(["", f"[mcp_servers.{key}.{toml_key(sub_name)}]"])
        lines.extend(f"{toml_key(sk)} = {toml_str(sv)}" for sk, sv in sub_map.items())
    return "\n".join(lines) + "\n"


def split_toml_keys(header: str) -> list[str]:
    keys, buf, quote, esc = [], [], None, False
    for ch in header.strip():
        if quote:
            if esc:
                buf.append(ch)
                esc = False
            elif ch == "\\" and quote == '"':
                esc = True
            elif ch == quote:
                quote = None
            else:
                buf.append(ch)
        elif ch in ('"', "'"):
            quote = ch
        elif ch == ".":
            keys.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if buf or keys:
        keys.append("".join(buf).strip())
    return [k for k in keys if k]


def parse_toml_sections(text: str) -> list[tuple[list[str] | None, list[str]]]:
    sections: list[tuple[list[str] | None, list[str]]] = []
    cur_keys: list[str] | None = None
    cur_lines: list[str] = []
    multiline: str | None = None

    for line in text.splitlines(keepends=True):
        if multiline is None:
            if ARRAY_TABLE_RE.match(line):
                if cur_lines or cur_keys is not None:
                    sections.append((cur_keys, cur_lines))
                cur_keys, cur_lines = None, [line]
                continue
            if m := TABLE_RE.match(line):
                if cur_lines or cur_keys is not None:
                    sections.append((cur_keys, cur_lines))
                cur_keys, cur_lines = split_toml_keys(m.group(1)), [line]
                continue
        cur_lines.append(line)
        for delim in ('"""', "'''"):
            if line.count(delim) % 2 == 1:
                multiline = (
                    None
                    if multiline == delim
                    else (delim if multiline is None else multiline)
                )

    if cur_lines or cur_keys is not None:
        sections.append((cur_keys, cur_lines))
    return sections


def render_codex_toml(
    existing: str, desired: dict[str, dict[str, Any]], prev_managed: set[str]
) -> str:
    orig_doc = tomllib.loads(existing) if existing.strip() else {}
    orig_mcps = orig_doc.get("mcp_servers", {})
    expected_mcps = dict(orig_mcps)
    for name in prev_managed - set(desired):
        expected_mcps.pop(name, None)
    expected_mcps.update(desired)
    if expected_mcps == orig_mcps and ("mcp_servers" in orig_doc or not expected_mcps):
        return existing

    replace_set = prev_managed | set(desired)
    kept: list[tuple[list[str] | None, list[str]]] = []
    insert_at: int | None = None

    for keys, lines in parse_toml_sections(existing):
        if keys and keys[0] == "mcp_servers" and len(keys) >= 2:
            if keys[1] in replace_set:
                if insert_at is None:
                    insert_at = len(kept)
                continue
            kept.append((keys, lines))
            insert_at = len(kept)
        else:
            kept.append((keys, lines))

    if insert_at is None:
        insert_at = len(kept)

    new_blocks = [
        (["mcp_servers", n], [render_codex_block(n, e)]) for n, e in desired.items()
    ]
    final_sections = kept[:insert_at] + new_blocks + kept[insert_at:]

    parts: list[str] = []
    for idx, (_keys, lines) in enumerate(final_sections):
        chunk = "".join(lines)
        if idx > 0 and parts:
            if not parts[-1].endswith("\n"):
                parts[-1] += "\n"
            if not parts[-1].endswith("\n\n") and chunk.lstrip().startswith("["):
                parts[-1] += "\n"
        parts.append(chunk)

    result = "".join(parts)
    if result and not result.endswith("\n"):
        result += "\n"

    expected_doc = dict(orig_doc)
    if expected_mcps:
        expected_doc["mcp_servers"] = expected_mcps
    else:
        expected_doc.pop("mcp_servers", None)
    parsed_doc = tomllib.loads(result) if result.strip() else {}
    if not expected_mcps and parsed_doc.get("mcp_servers") == {}:
        parsed_doc.pop("mcp_servers", None)
    if parsed_doc != expected_doc:
        raise RuntimeError(
            "TOML validation failed: rendered Codex config differs outside managed mcp_servers."
        )
    return result


def preserve_pi_overrides(
    desired: dict[str, dict[str, Any]], live: dict[str, Any]
) -> None:
    for name, entry in desired.items():
        server = live.get(name)
        if isinstance(server, dict):
            for field in ("enabled", "exposure", "toolExposure"):
                if field in server:
                    entry[field] = server[field]


def render_json_target(
    existing: str,
    desired: dict[str, dict[str, Any]],
    prev_managed: set[str],
    *,
    pi: bool = False,
) -> str:
    data = json.loads(existing) if existing.strip() else {}
    if not isinstance(data, dict):
        raise TypeError("Target JSON root must be an object.")
    current = data.get("mcpServers") or {}
    if not isinstance(current, dict):
        raise TypeError("Target 'mcpServers' must be an object.")

    updated = dict(current)
    for name in prev_managed - set(desired):
        updated.pop(name, None)
    updated.update(desired)
    if pi and data.get("$schema") != PI_SCHEMA:
        data["$schema"] = PI_SCHEMA
    elif updated == current and "mcpServers" in data:
        return existing

    data["mcpServers"] = updated
    trailing = "\n" if (not existing or existing.endswith("\n")) else ""
    result = json.dumps(data, indent=2, ensure_ascii=False) + trailing
    json.loads(result)
    return result


# ---------------------------------------------------------------------------
# IO, permissions, and commands
# ---------------------------------------------------------------------------


def atomic_write(path: Path, content: str, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    target_mode = (
        mode
        if mode is not None
        else (stat.S_IMODE(path.stat().st_mode) if path.exists() else None)
    )
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        if target_mode is not None:
            os.chmod(tmp_path, target_mode)
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def enforce_0600(path: Path) -> bool:
    if path.exists() and (stat.S_IMODE(path.stat().st_mode) & 0o077):
        os.chmod(path, 0o600)
        return True
    return False


def read_live(target: str, path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        return {}
    parsed = tomllib.loads(text) if target == "codex" else json.loads(text)
    key = "mcp_servers" if target == "codex" else "mcpServers"
    return parsed.get(key, {}) if isinstance(parsed, dict) else {}


def summarize_actions(
    live: dict[str, Any], desired: dict[str, dict[str, Any]], prev_managed: set[str]
) -> list[str]:
    actions = [f"- {n}" for n in sorted(prev_managed - set(desired)) if n in live]
    for name, entry in desired.items():
        if name not in live:
            actions.append(f"+ {name}")
        elif live[name] != entry:
            actions.append(f"~ {name}")
    return actions


def cmd_sync(
    config: Path, local: Path | None, state: Path, home: Path, dry_run: bool
) -> int:
    active_paths = target_paths(home)
    raw_servers, local_names = (
        load_servers(config, local, active_paths) if active_paths else ({}, set())
    )
    desired = build_desired(raw_servers)
    managed_raw = load_json(state, {})
    if not isinstance(managed_raw, dict):
        managed_raw = {}

    if (
        active_paths
        and not dry_run
        and local
        and local.exists()
        and enforce_0600(local)
    ):
        print(f"[chmod]   local       {local} (0600)")

    any_changed = False
    # Keep ownership only while an inactive harness still has its config.
    new_managed = {
        t: managed_raw[t]
        for t in TARGETS
        if t not in active_paths
        and t in managed_raw
        and (home / CONFIG_PATHS[t]).is_file()
    }

    for target, path in active_paths.items():
        existing = path.read_text(encoding="utf-8") if path.exists() else ""
        prev = set(managed_raw.get(target, []))
        want = desired[target]
        live = read_live(target, path)
        if target == "pi":
            preserve_pi_overrides(want, live)

        updated = (
            render_codex_toml(existing, want, prev)
            if target == "codex"
            else render_json_target(existing, want, prev, pi=target == "pi")
        )
        new_managed[target] = sorted(want)

        has_secrets = (
            target == "pi"
            or any(n in local_names or entry_has_secrets(e) for n, e in want.items())
            or any(entry_has_secrets(e) for n, e in live.items() if n not in prev)
        )
        actions = summarize_actions(live, want, prev)

        if updated == existing:
            if not dry_run and has_secrets and enforce_0600(path):
                print(f"[chmod]   {target:11s} {path} (0600)")
            else:
                print(f"[ok]      {target:11s} {path} (already in sync)")
            continue

        any_changed = True
        summary = ", ".join(actions) if actions else "format"
        if dry_run:
            print(f"[dry-run] {target:11s} {path} ({summary})")
        else:
            atomic_write(path, updated, mode=0o600 if has_secrets else None)
            print(f"[updated] {target:11s} {path} ({summary})")

    if not dry_run and new_managed != managed_raw:
        atomic_write(state, json.dumps(new_managed, indent=2) + "\n")
    elif dry_run and any_changed:
        print("\nDry run only — no files were modified. Run `mcp-sync` to apply.")
    return 0


def cmd_status(config: Path, local: Path | None, state: Path, home: Path) -> int:
    paths = target_paths(home)
    if not paths:
        return 0
    raw_servers, _ = load_servers(config, local, paths)
    desired = build_desired(raw_servers)
    managed_raw = load_json(state, {})
    managed = {
        t: set(managed_raw.get(t, [])) if isinstance(managed_raw, dict) else set()
        for t in paths
    }
    live = {t: read_live(t, path) for t, path in paths.items()}

    if "pi" in live:
        preserve_pi_overrides(desired["pi"], live["pi"])

    names = list(raw_servers) + [
        n for t in paths for n in live[t] if n not in raw_servers
    ]
    names = list(dict.fromkeys(names))
    w = max([len("SERVER"), *(len(n) for n in names)]) + 2
    header = f"{'SERVER':<{w}} " + " ".join(f"{t.upper():<14}" for t in paths)
    print(header)
    print("-" * len(header))

    drifted = False
    if "pi" in paths and paths["pi"].exists():
        path = paths["pi"]
        if (
            load_json(path, {}).get("$schema") != PI_SCHEMA
            or stat.S_IMODE(path.stat().st_mode) != 0o600
        ):
            print(f"DRIFT: {path} requires the Pi MCP schema and mode 0600.")
            drifted = True
    for name in names:
        cells = []
        for t in paths:
            want, actual = desired[t].get(name), live[t].get(name)
            if want is not None:
                state_str = (
                    "synced"
                    if actual == want
                    else ("MISSING" if actual is None else "DRIFT")
                )
            elif actual is None:
                state_str = "-"
            else:
                state_str = "STALE" if name in managed[t] else "unmanaged"
            drifted = drifted or state_str in ("MISSING", "DRIFT", "STALE")
            cells.append(state_str)
        print(f"{name:<{w}} " + " ".join(f"{cell:<14}" for cell in cells))

    print(
        "\nOut of sync. Run `mcp-sync --dry-run` to preview or `mcp-sync` to apply."
        if drifted
        else "\nAll managed MCP servers are in sync."
    )
    return 1 if drifted else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mcp-sync", description=__doc__)
    parser.add_argument(
        "command", nargs="?", choices=("sync", "status"), default="sync"
    )
    parser.add_argument(
        "-n",
        "--dry-run",
        action="store_true",
        help="Preview changes without modifying files",
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--local-config", type=Path, default=DEFAULT_LOCAL)
    parser.add_argument("--state", type=Path, default=None)
    parser.add_argument("--home", type=Path, default=None)
    args = parser.parse_args(argv)

    home = args.home or Path.home()
    state = args.state or (home / STATE_REL)
    if args.command == "status":
        return cmd_status(args.config, args.local_config, state, home)
    return cmd_sync(args.config, args.local_config, state, home, args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())

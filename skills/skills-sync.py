#!/usr/bin/env python3
"""Sync agent skills from dotfiles/skills/ to Codex, Claude Code, and Antigravity."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, TypeGuard

TARGETS = ("codex", "claude", "antigravity")
SKILL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

REPO_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SKILLS_DIR = REPO_DIR / "skills"
DEFAULT_CONFIG = DEFAULT_SKILLS_DIR / "skills.json"
DEFAULT_LOCAL = DEFAULT_SKILLS_DIR / "skills.local.json"
STATE_REL = Path(".local") / "state" / "skills-sync" / "managed.json"


def target_dirs(home: Path) -> dict[str, Path]:
    return {
        "codex": home / ".agents" / "skills",
        "claude": home / ".claude" / "skills",
        "antigravity": home / ".gemini" / "config" / "skills",
    }


def resolve_pnpm() -> str:
    pnpm_home = os.environ.get("PNPM_HOME")
    candidates = [
        *([] if not pnpm_home else [Path(pnpm_home) / "bin" / "pnpm", Path(pnpm_home) / "pnpm"]),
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


def atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def validate_name(name: str) -> None:
    if not SKILL_NAME_RE.match(name):
        raise SystemExit(f"Error: invalid skill name '{name}'.")


def load_desired(config: Path, local: Path | None, skills_dir: Path) -> dict[str, dict[str, Any]]:
    if not config.exists():
        raise SystemExit(f"Error: config file not found: {config}")

    def read_map(path: Path) -> dict[str, Any]:
        data = load_json(path)
        if not isinstance(data, dict) or not isinstance(data.get("skills"), dict):
            raise SystemExit(f"Error: {path} must contain a top-level 'skills' object.")
        return data["skills"]

    local_dirs: dict[str, Path] = {}
    if skills_dir.is_dir():
        for p in sorted(skills_dir.iterdir()):
            if p.is_dir() and not p.name.startswith(".") and (p / "SKILL.md").is_file():
                validate_name(p.name)
                local_dirs[p.name] = p.resolve()

    merged: dict[str, dict[str, Any]] = {}
    excluded: set[str] = set()
    for name, spec in read_map(config).items():
        validate_name(name)
        if not isinstance(spec, dict):
            raise SystemExit(f"Error: skill '{name}' in {config} must be an object.")
        merged[name] = dict(spec)

    if local and local.exists():
        for name, spec in read_map(local).items():
            validate_name(name)
            if spec is None:
                merged.pop(name, None)
                excluded.add(name)
            elif isinstance(spec, dict):
                merged[name] = {**merged.get(name, {}), **spec}
            else:
                raise SystemExit(f"Error: skill '{name}' in {local} must be an object or null.")

    for name in local_dirs:
        if name not in excluded:
            merged.setdefault(name, {})

    desired: dict[str, dict[str, Any]] = {}
    for name, spec in merged.items():
        enabled = spec.get("enabled", True)
        targets = spec.get("targets", list(TARGETS))
        if not isinstance(enabled, bool):
            raise SystemExit(f"Error: skill '{name}' field 'enabled' must be boolean.")
        if not isinstance(targets, list) or not all(t in TARGETS for t in targets):
            raise SystemExit(f"Error: skill '{name}' field 'targets' must be a subset of {list(TARGETS)}.")
        targets = list(dict.fromkeys(targets))

        source, local_src = spec.get("source"), local_dirs.get(name)
        if source is not None and local_src is not None:
            raise SystemExit(f"Error: skill '{name}' is defined both locally ({local_src}) and with 'source'.")
        if source is not None:
            if not isinstance(source, str) or not source.strip():
                raise SystemExit(f"Error: skill '{name}' 'source' must be a non-empty string.")
            if enabled and targets and "codex" not in targets:
                raise SystemExit(f"Error: remote skill '{name}' lives in ~/.agents/skills; include 'codex' in targets.")
            desired[name] = {"kind": "remote", "source": source.strip(), "targets": targets, "enabled": enabled}
        elif local_src is not None:
            desired[name] = {"kind": "local", "path": local_src, "targets": targets, "enabled": enabled}
        else:
            raise SystemExit(f"Error: skill '{name}' has no 'source' and no local {skills_dir / name}/SKILL.md.")
    return desired


def is_active(spec: dict[str, Any] | None) -> TypeGuard[dict[str, Any]]:
    return bool(spec and spec["enabled"] and spec["targets"])


def load_state(path: Path) -> dict[str, dict[str, Any]]:
    raw = load_json(path, {})
    entries = raw.get("entries") if isinstance(raw, dict) else None
    return {k: dict(v) for k, v in entries.items() if isinstance(v, dict)} if isinstance(entries, dict) else {}


def save_state(path: Path, entries: dict[str, dict[str, Any]]) -> None:
    cleaned = {k: v for k, v in sorted(entries.items()) if v.get("targets")}
    atomic_write(path, json.dumps({"entries": cleaned}, indent=2) + "\n")


def norm_direct(path: Path) -> Path:
    p = Path(os.path.normpath(str(path)))
    return p.parent.resolve(strict=False) / p.name


def link_matches(link: Path, expected: Path, *, strict: bool = True) -> bool:
    if not link.is_symlink():
        return False
    try:
        if strict and not expected.exists():
            return False
        raw = Path(os.readlink(link))
        actual = norm_direct(raw if raw.is_absolute() else (link.parent.resolve(strict=False) / raw))
        return actual == norm_direct(expected)
    except OSError:
        return False


def is_skill_dir(path: Path) -> bool:
    return path.is_dir() and not path.is_symlink() and (path / "SKILL.md").is_file()


def owned_matches(path: Path, target: str, entry: dict[str, Any] | None) -> bool:
    if entry is None:
        return False
    recorded = entry.get("targets", {}).get(target)
    if not recorded:
        return False
    if entry["kind"] == "remote" and target == "codex":
        inode = entry.get("inode")
        try:
            return path.is_dir() and not path.is_symlink() and isinstance(inode, int) and path.stat().st_ino == inode
        except OSError:
            return False
    return link_matches(path, Path(recorded), strict=False)


def record_and_save(
    state: Path, entries: dict[str, dict[str, Any]], name: str, spec: dict[str, Any], target: str, dest: Path
) -> None:
    entry = entries.setdefault(name, {"kind": spec["kind"], "targets": {}})
    entry["kind"] = spec["kind"]
    if spec["kind"] == "remote":
        entry["source"] = spec["source"]
        if target == "codex" and dest.is_dir() and not dest.is_symlink():
            entry["inode"] = dest.stat().st_ino
    else:
        entry.pop("source", None)
        entry.pop("inode", None)
    entry["targets"][target] = str(norm_direct(dest))
    save_state(state, entries)


def preflight(desired: dict[str, dict[str, Any]], dirs: dict[str, Path], entries: dict[str, dict[str, Any]]) -> None:
    for name, spec in desired.items():
        if not is_active(spec):
            continue
        for t in spec["targets"]:
            p = dirs[t] / name
            if (p.exists() or p.is_symlink()) and not owned_matches(p, t, entries.get(name)):
                raise SystemExit(f"Error: unmanaged or modified path at {p}; remove it before managing '{name}'.")

    for name, entry in entries.items():
        spec = desired.get(name)
        for t in list(entry.get("targets", {})):
            if is_active(spec) and t in spec["targets"]:
                continue
            p = dirs[t] / name
            if (p.exists() or p.is_symlink()) and not owned_matches(p, t, entry):
                raise SystemExit(f"Error: refusing to prune replaced path {p} for '{name}'.")


def stage_install(
    source: str,
    names: list[str],
    dirs: dict[str, Path],
    entries: dict[str, dict[str, Any]],
    state: Path,
    pnpm: str,
) -> None:
    with tempfile.TemporaryDirectory(prefix="skills-sync-") as stage_str:
        stage_home = Path(stage_str)
        cmd = [pnpm, "dlx", "skills", "add", source, "-g", "-a", "codex", "-y"]
        for n in names:
            cmd.extend(["--skill", n])
        res = subprocess.run(cmd, env={**os.environ, "HOME": str(stage_home)})
        if res.returncode != 0:
            raise SystemExit(f"Error: command failed ({res.returncode}): {' '.join(cmd)}")

        staged_root = stage_home / ".agents" / "skills"
        staged = {
            p.name: p
            for p in (staged_root.iterdir() if staged_root.is_dir() else [])
            if not p.name.startswith(".") and is_skill_dir(p)
        }
        if set(staged) != set(names):
            raise SystemExit(f"Error: '{source}' installed {sorted(staged)}, expected exactly {sorted(names)}.")

        dirs["codex"].mkdir(parents=True, exist_ok=True)
        for n in names:
            dest = dirs["codex"] / n
            if dest.is_symlink():
                dest.unlink()
            elif dest.is_dir():
                shutil.rmtree(dest)
            shutil.move(str(staged[n]), str(dest))
            record_and_save(state, entries, n, {"kind": "remote", "source": source}, "codex", dest)


def cmd_sync(
    config: Path,
    local: Path | None,
    skills_dir: Path,
    state: Path,
    home: Path,
    dry_run: bool,
    *,
    force_update: bool = False,
) -> int:
    desired = load_desired(config, local, skills_dir)
    entries = load_state(state)
    dirs = target_dirs(home)
    preflight(desired, dirs, entries)

    actions: dict[str, list[str]] = {t: [] for t in TARGETS}

    # 1. Prune stale entries (non-canonical targets first, then codex).
    for target in ("claude", "antigravity", "codex"):
        for name in sorted(list(entries)):
            entry = entries[name]
            if target not in entry.get("targets", {}):
                continue
            spec = desired.get(name)
            if is_active(spec) and target in spec["targets"]:
                continue
            p = dirs[target] / name
            if p.exists() or p.is_symlink():
                actions[target].append(f"- {name}")
                if not dry_run:
                    p.unlink() if p.is_symlink() else shutil.rmtree(p)
            if not dry_run:
                entry["targets"].pop(target, None)
                if target == "codex":
                    entry.pop("inode", None)
                    entry.pop("source", None)
                save_state(state, entries)

    # 2. Install/refresh remote skills via staged temp HOME.
    by_source: dict[str, list[str]] = {}
    for name, spec in desired.items():
        if not is_active(spec) or spec["kind"] != "remote":
            continue
        canon = dirs["codex"] / name
        entry = entries.get(name)
        exists = canon.exists() or canon.is_symlink()
        if force_update or not is_skill_dir(canon) or not entry or entry.get("source") != spec["source"]:
            actions["codex"].append(f"{'~' if exists else '+'} {name}")
            by_source.setdefault(spec["source"], []).append(name)

    if force_update and not by_source:
        print("No managed remote skills to update.")
        return 0

    if not dry_run and by_source:
        pnpm_bin = resolve_pnpm()
        for source, names in by_source.items():
            stage_install(source, names, dirs, entries, state, pnpm_bin)

    # 3. Reconcile symlinks for local (all targets) and remote (claude, antigravity).
    for name, spec in desired.items():
        if not is_active(spec):
            continue
        is_local = spec["kind"] == "local"
        dest = spec["path"] if is_local else (dirs["codex"] / name)
        link_targets = spec["targets"] if is_local else [t for t in ("claude", "antigravity") if t in spec["targets"]]
        for target in link_targets:
            link = dirs[target] / name
            if (is_local or is_skill_dir(dest)) and link_matches(link, dest):
                if not dry_run:
                    record_and_save(state, entries, name, spec, target, dest)
                continue
            actions[target].append(f"{'~' if (link.exists() or link.is_symlink()) else '+'} {name}")
            if not dry_run:
                link.parent.mkdir(parents=True, exist_ok=True)
                if link.is_symlink():
                    link.unlink()
                elif link.is_dir():
                    shutil.rmtree(link)
                link.symlink_to(dest if is_local else Path(os.path.relpath(dest, link.parent)))
                record_and_save(state, entries, name, spec, target, dest)

    any_changed = False
    for t in TARGETS:
        if not actions[t]:
            print(f"[ok]      {t:11s} {dirs[t]} (already in sync)")
        else:
            any_changed = True
            print(f"{'[dry-run]' if dry_run else '[updated]'} {t:11s} {dirs[t]} ({', '.join(actions[t])})")
    if dry_run and any_changed:
        print("\nDry run only — no files were modified. Run `skills-sync` to apply.")
    return 0


def eval_cell(
    name: str, spec: dict[str, Any] | None, t: str, dirs: dict[str, Path], entries: dict[str, dict[str, Any]]
) -> str:
    p = dirs[t] / name
    exists = p.exists() or p.is_symlink()
    entry = entries.get(name)
    managed = bool(entry and t in entry.get("targets", {}))
    if spec is None or not is_active(spec) or t not in spec["targets"]:
        if not exists:
            return "-"
        return ("STALE" if owned_matches(p, t, entry) else "CONFLICT") if managed else "unmanaged"
    if not exists:
        return "MISSING"
    if not owned_matches(p, t, entry):
        return "DRIFT"
    if spec["kind"] == "local":
        return "synced" if link_matches(p, spec["path"]) else "DRIFT"
    canon = dirs["codex"] / name
    ok_src = entry is not None and entry.get("source") == spec["source"] and is_skill_dir(canon)
    return "synced" if (ok_src and (t == "codex" or link_matches(p, canon))) else "DRIFT"


def cmd_status(config: Path, local: Path | None, skills_dir: Path, state: Path, home: Path) -> int:
    desired = load_desired(config, local, skills_dir)
    entries = load_state(state)
    dirs = target_dirs(home)
    live = {
        t: {p.name for p in dirs[t].iterdir() if not p.name.startswith(".") and (p.is_dir() or p.is_symlink())}
        if dirs[t].is_dir() else set()
        for t in TARGETS
    }
    names = list(dict.fromkeys([*desired, *sorted(entries), *(n for t in TARGETS for n in sorted(live[t]))]))
    w = max([len("SKILL"), *(len(n) for n in names)]) + 2
    header = f"{'SKILL':<{w}} {'CODEX':<14} {'CLAUDE':<14} {'ANTIGRAVITY':<14}"
    print(header + "\n" + "-" * len(header))

    drifted = False
    for name in names:
        cells = [eval_cell(name, desired.get(name), t, dirs, entries) for t in TARGETS]
        drifted = drifted or any(c in ("MISSING", "DRIFT", "STALE", "CONFLICT") for c in cells)
        print(f"{name:<{w}} {cells[0]:<14} {cells[1]:<14} {cells[2]:<14}")

    if drifted:
        print("\nOut of sync. Run `skills-sync --dry-run` to preview or `skills-sync` to apply.")
        return 1
    print("\nAll managed skills are in sync.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="skills-sync", description=__doc__)
    parser.add_argument("command", nargs="?", choices=("sync", "status", "update"), default="sync")
    parser.add_argument("-n", "--dry-run", action="store_true", help="Preview changes without modifying files")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--local-config", type=Path, default=DEFAULT_LOCAL)
    parser.add_argument("--skills-dir", type=Path, default=DEFAULT_SKILLS_DIR)
    parser.add_argument("--state", type=Path, default=None)
    parser.add_argument("--home", type=Path, default=None)
    args = parser.parse_args(argv)

    if args.dry_run and args.command == "status":
        parser.error("--dry-run is not supported for 'status'.")

    home = args.home or Path.home()
    state = args.state or (home / STATE_REL)
    if args.command == "status":
        return cmd_status(args.config, args.local_config, args.skills_dir, state, home)
    return cmd_sync(
        args.config, args.local_config, args.skills_dir, state, home, args.dry_run, force_update=(args.command == "update")
    )


if __name__ == "__main__":
    raise SystemExit(main())

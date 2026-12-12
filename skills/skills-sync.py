#!/usr/bin/env python3
"""Sync agent skills from dotfiles/skills/ to installed harnesses."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, TypeGuard

REPO_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_DIR / "scripts"))
from harnesses import TARGETS, is_installed

SKILL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

DEFAULT_SKILLS_DIR = REPO_DIR / "skills"
DEFAULT_CONFIG = DEFAULT_SKILLS_DIR / "skills.json"
DEFAULT_LOCAL = DEFAULT_SKILLS_DIR / "skills.local.json"
STATE_REL = Path(".local") / "state" / "skills-sync" / "managed.json"

REMOTE_STORE = Path(".agents/skills")
SKILL_DIRS = {
    "pi": Path(".pi/agent/skills"),
    "codex": REMOTE_STORE,
    "claude": Path(".claude/skills"),
    "antigravity": Path(".gemini/config/skills"),
}


def target_dirs(home: Path) -> dict[str, Path]:
    return {t: home / SKILL_DIRS[t] for t in TARGETS if is_installed(t, home)}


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


def atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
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


def load_desired(
    config: Path, local: Path | None, skills_dir: Path, dirs: dict[str, Path]
) -> dict[str, dict[str, Any]]:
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
                raise SystemExit(
                    f"Error: skill '{name}' in {local} must be an object or null."
                )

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
            raise SystemExit(
                f"Error: skill '{name}' field 'targets' must be a subset of {list(TARGETS)}."
            )
        targets = [t for t in dirs if t in targets]
        if not targets:
            continue

        source, local_src = spec.get("source"), local_dirs.get(name)
        if source is not None and local_src is not None:
            raise SystemExit(
                f"Error: skill '{name}' is defined both locally ({local_src}) and with 'source'."
            )
        if source is not None:
            if not isinstance(source, str) or not source.strip():
                raise SystemExit(
                    f"Error: skill '{name}' 'source' must be a non-empty string."
                )
            desired[name] = {
                "kind": "remote",
                "source": source.strip(),
                "targets": targets,
                "enabled": enabled,
            }
        elif local_src is not None:
            desired[name] = {
                "kind": "local",
                "path": local_src,
                "targets": targets,
                "enabled": enabled,
            }
        else:
            raise SystemExit(
                f"Error: skill '{name}' has no 'source' and no local {skills_dir / name}/SKILL.md."
            )
    return desired


def is_active(spec: dict[str, Any] | None) -> TypeGuard[dict[str, Any]]:
    return bool(spec and spec["enabled"] and spec["targets"])


def load_state(path: Path) -> dict[str, dict[str, Any]]:
    raw = load_json(path, {})
    entries = raw.get("entries") if isinstance(raw, dict) else None
    return (
        {k: dict(v) for k, v in entries.items() if isinstance(v, dict)}
        if isinstance(entries, dict)
        else {}
    )


def save_state(path: Path, entries: dict[str, dict[str, Any]]) -> None:
    # The store may outlive its last link, or a staged install may be interrupted.
    cleaned = {
        k: v for k, v in sorted(entries.items()) if v.get("targets") or v.get("inode")
    }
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
        actual = norm_direct(
            raw if raw.is_absolute() else (link.parent.resolve(strict=False) / raw)
        )
        return actual == norm_direct(expected)
    except OSError:
        return False


def is_skill_dir(path: Path) -> bool:
    return path.is_dir() and not path.is_symlink() and (path / "SKILL.md").is_file()


def owns_store(path: Path, entry: dict[str, Any] | None) -> bool:
    try:
        return bool(
            entry
            and path.is_dir()
            and not path.is_symlink()
            and path.stat().st_ino == entry.get("inode")
        )
    except OSError:
        return False


def owned_matches(path: Path, target: str, entry: dict[str, Any] | None) -> bool:
    if not entry:
        return False
    if SKILL_DIRS[target] == REMOTE_STORE and "inode" in entry:
        return owns_store(path, entry)
    recorded = entry.get("targets", {}).get(target)
    if not isinstance(recorded, str) or not recorded:
        return False
    return link_matches(path, Path(recorded), strict=False)


def record_and_save(
    state: Path,
    entries: dict[str, dict[str, Any]],
    name: str,
    spec: dict[str, Any],
    target: str | None,
    dest: Path,
) -> None:
    entry = entries.setdefault(name, {"kind": spec["kind"], "targets": {}})
    entry["kind"] = spec["kind"]
    if spec["kind"] == "remote":
        entry["source"] = spec["source"]
        if target is None:
            entry["inode"] = dest.stat().st_ino
    elif target is not None and SKILL_DIRS[target] == REMOTE_STORE:
        entry.pop("inode", None)
        entry.pop("source", None)
    if target is not None:
        entry["targets"][target] = str(norm_direct(dest))
    save_state(state, entries)


def preflight(
    desired: dict[str, dict[str, Any]],
    dirs: dict[str, Path],
    entries: dict[str, dict[str, Any]],
    store: Path,
) -> None:
    for name, spec in desired.items():
        if not is_active(spec):
            continue
        # A remote install also writes the shared store when no active target uses it directly.
        if spec["kind"] == "remote" and all(dirs[t] != store for t in spec["targets"]):
            p = store / name
            if (p.exists() or p.is_symlink()) and not owns_store(p, entries.get(name)):
                raise SystemExit(
                    f"Error: unmanaged or modified remote store path at {p}."
                )
        for t in spec["targets"]:
            p = dirs[t] / name
            if (p.exists() or p.is_symlink()) and not owned_matches(
                p, t, entries.get(name)
            ):
                raise SystemExit(
                    f"Error: unmanaged or modified path at {p}; remove it before managing '{name}'."
                )

    for name, entry in entries.items():
        spec = desired.get(name)
        for t in list(entry.get("targets", {})):
            if t not in dirs or (is_active(spec) and t in spec["targets"]):
                continue
            p = dirs[t] / name
            if (p.exists() or p.is_symlink()) and not owned_matches(p, t, entry):
                raise SystemExit(
                    f"Error: refusing to prune replaced path {p} for '{name}'."
                )


def stage_install(
    source: str,
    names: list[str],
    store: Path,
    entries: dict[str, dict[str, Any]],
    state: Path,
    pnpm: str,
) -> None:
    with tempfile.TemporaryDirectory(prefix="skills-sync-") as stage_str:
        stage_home = Path(stage_str)
        # This selects the installer's .agents/skills layout inside the temporary HOME.
        cmd = [pnpm, "dlx", "skills", "add", source, "-g", "-a", "codex", "-y"]
        for n in names:
            cmd.extend(["--skill", n])
        res = subprocess.run(
            cmd, check=False, env={**os.environ, "HOME": str(stage_home)}
        )
        if res.returncode != 0:
            raise SystemExit(
                f"Error: command failed ({res.returncode}): {' '.join(cmd)}"
            )

        staged_root = stage_home / REMOTE_STORE
        staged = {
            p.name: p
            for p in (staged_root.iterdir() if staged_root.is_dir() else [])
            if not p.name.startswith(".") and is_skill_dir(p)
        }
        if set(staged) != set(names):
            raise SystemExit(
                f"Error: '{source}' installed {sorted(staged)}, expected exactly {sorted(names)}."
            )

        store.mkdir(parents=True, exist_ok=True)
        for n in names:
            dest = store / n
            if dest.is_symlink():
                dest.unlink()
            elif dest.is_dir():
                shutil.rmtree(dest)
            shutil.move(str(staged[n]), str(dest))
            record_and_save(
                state, entries, n, {"kind": "remote", "source": source}, None, dest
            )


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
    dirs = target_dirs(home)
    store = home / REMOTE_STORE
    desired = load_desired(config, local, skills_dir, dirs) if dirs else {}
    entries = load_state(state)
    preflight(desired, dirs, entries, store)

    if not dry_run:
        missing = {
            t for t in TARGETS if t not in dirs and not (home / SKILL_DIRS[t]).is_dir()
        }
        changed = False
        for entry in entries.values():
            for t in missing.intersection(entry.get("targets", {})):
                del entry["targets"][t]
                changed = True
            if "inode" in entry and not store.is_dir():
                del entry["inode"]
                changed = True
        if changed:
            save_state(state, entries)
    if not dirs:
        return 0

    actions: dict[str, list[str]] = {t: [] for t in dirs}

    # 1. Prune links before the shared store.
    for target in sorted(dirs, key=lambda t: dirs[t] == store):
        for name in sorted(entries):
            entry = entries[name]
            if target not in entry.get("targets", {}):
                continue
            spec = desired.get(name)
            if is_active(spec) and target in spec["targets"]:
                continue
            p = dirs[target] / name
            shared = (
                dirs[target] == store and is_active(spec) and spec["kind"] == "remote"
            )
            if not shared and (p.exists() or p.is_symlink()):
                actions[target].append(f"- {name}")
                if not dry_run:
                    p.unlink() if p.is_symlink() else shutil.rmtree(p)
            if not dry_run:
                entry["targets"].pop(target, None)
                if dirs[target] == store and not shared:
                    entry.pop("inode", None)
                    entry.pop("source", None)
                save_state(state, entries)

    # A store created without a direct consumer has no target entry of its own.
    for name, entry in entries.items():
        spec = desired.get(name)
        if entry.get("targets") or (is_active(spec) and spec["kind"] == "remote"):
            continue
        if "inode" in entry and not dry_run:
            if owns_store(store / name, entry):
                shutil.rmtree(store / name)
            entry.pop("inode")
            save_state(state, entries)

    # 2. Install/refresh remote skills via staged temp HOME.
    by_source: dict[str, list[str]] = {}
    for name, spec in desired.items():
        if not is_active(spec) or spec["kind"] != "remote":
            continue
        canon = store / name
        entry = entries.get(name)
        exists = canon.exists() or canon.is_symlink()
        if (
            force_update
            or not is_skill_dir(canon)
            or not entry
            or entry.get("source") != spec["source"]
        ):
            for t in spec["targets"]:
                if dirs[t] == store or link_matches(
                    dirs[t] / name, canon, strict=False
                ):
                    actions[t].append(f"{'~' if exists else '+'} {name}")
            by_source.setdefault(spec["source"], []).append(name)

    if not dry_run and by_source:
        pnpm_bin = resolve_pnpm()
        for source, names in by_source.items():
            stage_install(source, names, store, entries, state, pnpm_bin)

    # 3. Reconcile symlinks. The shared store itself needs no link.
    for name, spec in desired.items():
        if not is_active(spec):
            continue
        is_local = spec["kind"] == "local"
        dest = spec["path"] if is_local else (store / name)
        for target in spec["targets"]:
            link = dirs[target] / name
            if link == dest or link_matches(link, dest, strict=is_local):
                if not dry_run:
                    record_and_save(state, entries, name, spec, target, dest)
                continue
            actions[target].append(
                f"{'~' if (link.exists() or link.is_symlink()) else '+'} {name}"
            )
            if not dry_run:
                link.parent.mkdir(parents=True, exist_ok=True)
                if link.is_symlink():
                    link.unlink()
                elif link.is_dir():
                    shutil.rmtree(link)
                link.symlink_to(
                    dest if is_local else Path(os.path.relpath(dest, link.parent))
                )
                record_and_save(state, entries, name, spec, target, dest)

    any_changed = False
    for t in dirs:
        if not actions[t]:
            print(f"[ok]      {t:11s} {dirs[t]} (already in sync)")
        else:
            any_changed = True
            print(
                f"{'[dry-run]' if dry_run else '[updated]'} {t:11s} {dirs[t]} ({', '.join(actions[t])})"
            )
    if dry_run and any_changed:
        print("\nDry run only — no files were modified. Run `skills-sync` to apply.")
    return 0


def eval_cell(
    name: str,
    spec: dict[str, Any] | None,
    t: str,
    dirs: dict[str, Path],
    entries: dict[str, dict[str, Any]],
    store: Path,
) -> str:
    p = dirs[t] / name
    exists = p.exists() or p.is_symlink()
    entry = entries.get(name)
    managed = bool(entry and t in entry.get("targets", {}))
    if spec is None or not is_active(spec) or t not in spec["targets"]:
        if not exists:
            return "-"
        return (
            ("STALE" if owned_matches(p, t, entry) else "CONFLICT")
            if managed
            else "unmanaged"
        )
    if not exists:
        return "MISSING"
    if not owned_matches(p, t, entry):
        return "DRIFT"
    if spec["kind"] == "local":
        return "synced" if link_matches(p, spec["path"]) else "DRIFT"
    canon = store / name
    ok_src = (
        entry is not None
        and entry.get("source") == spec["source"]
        and is_skill_dir(canon)
    )
    return (
        "synced"
        if ok_src
        and owns_store(canon, entry)
        and (p == canon or link_matches(p, canon))
        else "DRIFT"
    )


def cmd_status(
    config: Path, local: Path | None, skills_dir: Path, state: Path, home: Path
) -> int:
    dirs = target_dirs(home)
    if not dirs:
        return 0
    desired = load_desired(config, local, skills_dir, dirs)
    entries = load_state(state)
    live = {
        t: {
            p.name
            for p in dirs[t].iterdir()
            if not p.name.startswith(".") and (p.is_dir() or p.is_symlink())
        }
        if dirs[t].is_dir()
        else set()
        for t in dirs
    }
    managed = sorted(
        n for n, e in entries.items() if any(t in dirs for t in e.get("targets", {}))
    )
    names = list(
        dict.fromkeys([*desired, *managed, *(n for t in dirs for n in sorted(live[t]))])
    )
    w = max([len("SKILL"), *(len(n) for n in names)]) + 2
    header = f"{'SKILL':<{w}} " + " ".join(f"{t.upper():<14}" for t in dirs)
    print(header + "\n" + "-" * len(header))

    drifted = False
    for name in names:
        cells = [
            eval_cell(name, desired.get(name), t, dirs, entries, home / REMOTE_STORE)
            for t in dirs
        ]
        drifted = drifted or any(
            c in ("MISSING", "DRIFT", "STALE", "CONFLICT") for c in cells
        )
        print(f"{name:<{w}} " + " ".join(f"{cell:<14}" for cell in cells))

    if drifted:
        print(
            "\nOut of sync. Run `skills-sync --dry-run` to preview or `skills-sync` to apply."
        )
        return 1
    print("\nAll managed skills are in sync.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="skills-sync", description=__doc__)
    parser.add_argument(
        "command", nargs="?", choices=("sync", "status", "update"), default="sync"
    )
    parser.add_argument(
        "-n",
        "--dry-run",
        action="store_true",
        help="Preview changes without modifying files",
    )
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
        args.config,
        args.local_config,
        args.skills_dir,
        state,
        home,
        args.dry_run,
        force_update=(args.command == "update"),
    )


if __name__ == "__main__":
    raise SystemExit(main())

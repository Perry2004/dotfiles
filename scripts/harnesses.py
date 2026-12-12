"""Shared harness detection for dotfile links, MCP servers and skills."""

from __future__ import annotations

import os
import pwd
import shutil
from pathlib import Path
from typing import NamedTuple


class Harness(NamedTuple):
    commands: tuple[str, ...]
    standalone: str | None = None
    app: str | None = None


HARNESSES = {
    "codex": Harness(
        ("codex",), ".codex/packages/standalone/current/bin/codex", "Codex.app"
    ),
    "pi": Harness(("pi",), ".pi/agent/bin/pi"),
    "claude": Harness(("claude",), ".claude/local/claude"),
    "antigravity": Harness(("agy", "antigravity"), app="Antigravity.app"),
}
TARGETS = tuple(HARNESSES)
SYSTEM_BINS = (Path("/opt/homebrew/bin"), Path("/usr/local/bin"))


def is_installed(target: str, home: Path) -> bool:
    harness = HARNESSES[target]
    # An isolated HOME (including setup-symlinks.sh tests) must not inherit
    # the account's own installations or system-wide app bundles.
    account_home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    real_home = home == Path.home() == account_home
    search = os.get_exec_path()
    if not real_home:
        search = [
            p
            for p in search
            if Path(p) not in SYSTEM_BINS
            and (
                not Path(p).is_relative_to(account_home) or Path(p).is_relative_to(home)
            )
        ]
    if any(shutil.which(cmd, path=os.pathsep.join(search)) for cmd in harness.commands):
        return True

    bins = [home / ".local/bin"]
    if real_home:
        if harness.app and (Path("/Applications") / harness.app).is_dir():
            return True
        bins.extend(SYSTEM_BINS)
    candidates = [directory / cmd for directory in bins for cmd in harness.commands]
    if harness.standalone:
        candidates.append(home / harness.standalone)
    return any(path.is_file() and os.access(path, os.X_OK) for path in candidates)


if __name__ == "__main__":
    print(" ".join(t for t in TARGETS if is_installed(t, Path.home())))

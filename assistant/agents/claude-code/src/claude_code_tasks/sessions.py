"""Claude Code's sessions on disk. It keeps them in its configuration folder (~/.claude, or CLAUDE_CONFIG_DIR's), so one
started before its project had a folder of its own isn't in that one, and couldn't go on there."""

import os
import shutil
from pathlib import Path

CONFIG_ENV = "CLAUDE_CONFIG_DIR"


def bring(session: str, default: Path | None = None) -> None:
    """Copies the session from ~/.claude (`default`) to the configuration folder in use, when only that one has it:
    its messages, and beside them what its subagents and tools left."""
    given = os.environ.get(CONFIG_ENV)
    start, config = default or Path.home() / ".claude", Path(given) if given else None
    if config is None or _kept(config, session) or not (source := _kept(start, session)):
        return
    folder = config / "projects" / source.parent.name
    folder.mkdir(parents=True, exist_ok=True)
    if source.with_suffix("").is_dir():
        shutil.copytree(source.with_suffix(""), folder / session, dirs_exist_ok=True)
    shutil.copy2(source, folder / source.name)


def _kept(config: Path, session: str) -> Path | None:
    return next((config / "projects").glob(f"*/{session}.jsonl"), None)

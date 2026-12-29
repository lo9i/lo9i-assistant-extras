"""Plugins share no Python code, so each one carries its own copy of what its lo9i protocol needs (README.md). This
test tells when two copies of the same code differ: a fix made in one copy and not the others, or a protocol
change that reached only some plugins.

Each group lists the copies of one file. A top-level definition (a function, a class, a constant) that several
copies have must be the same in all of them, docstrings, comments and layout aside; one that only some copies
have counts as a difference too. A difference that's meant to be there goes in ACCEPTED, with why; an accepted
difference that's gone fails too, so the list stays true.

What their pages share, lo9i serves (its docs/page-assets.md), so the last tests fail on a page without it or a copy.

Run from the repository's root (the pre-commit hook does): uv run --no-project --with pytest pytest tests
"""

import ast
import difflib
import re
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# The copies of each shared file, by group.
SHARED = {
    "channel client": [
        "communications/chat/telegram/src/lo9i_telegram/daemon.py",
        "communications/chat/slack/src/lo9i_slack/daemon.py",
        "communications/chat/whatsapp/src/lo9i_whatsapp/daemon.py",
    ],
    "channel runner": [
        "communications/chat/telegram/src/lo9i_telegram/runner.py",
        "communications/chat/slack/src/lo9i_slack/runner.py",
        "communications/chat/whatsapp/src/lo9i_whatsapp/runner.py",
    ],
    "agent task folder": [
        "assistant/agents/claude-code/src/claude_code_tasks/task_folder.py",
        "assistant/agents/copilot/src/copilot_tasks/task_folder.py",
    ],
}

# Differences meant to be there: (group, definition) and why.
_NO_MESSAGES = (
    "Copilot's worker takes no messages while it works (lo9i's docs/agent-plugins.md: inbox/ is optional), "
    "so its task folder has no inbox."
)
_NO_USAGE = (
    "Only Claude Code's worker says what its model calls took (usage.json, lo9i's docs/agent-plugins.md: optional); "
    "Copilot's doesn't yet."
)
ACCEPTED = {
    ("agent task folder", "Kind"): _NO_MESSAGES,
    ("agent task folder", "Message"): _NO_MESSAGES,
    ("agent task folder", "Inbox"): _NO_MESSAGES,
    ("agent task folder", "_message"): _NO_MESSAGES,
    ("agent task folder", "Runner"): _NO_MESSAGES,
    ("agent task folder", "run"): _NO_MESSAGES,
    ("agent task folder", "Measured"): (
        "Copilot's CLI says how full its context is only once it's done (--usage-output-file, usage.py), so its "
        "worker has none to write while it works (lo9i's docs/agent-plugins.md: context.json then comes once)."
    ),
    ("agent task folder", "Usage"): _NO_USAGE,
    ("agent task folder", "Counted"): _NO_USAGE,
    ("agent task folder", "Outcome"): _NO_USAGE,
    ("agent task folder", "_write_outcome"): _NO_USAGE,
}


@dataclass(frozen=True)
class Definition:
    shape: str  # Its syntax tree without docstrings, so only what it does is compared.
    source: str


def definitions(path: Path) -> dict[str, Definition]:
    """The file's top-level functions, classes and constants, by name."""
    text = path.read_text()
    found: dict[str, Definition] = {}
    for node in ast.parse(text).body:
        name = _name(node)
        if name is not None:
            source = ast.get_source_segment(text, node) or ""
            found[name] = Definition(ast.dump(_without_docstrings(node)), source)
    return found


def differences(group: str, paths: list[Path]) -> dict[str, str]:
    """Each definition that isn't the same in every copy, with what tells the copies apart."""
    copies = {path: definitions(path) for path in paths}
    names = dict.fromkeys(name for found in copies.values() for name in found)
    found = {name: _difference(name, copies) for name in names}
    return {name: why for name, why in found.items() if why}


def _difference(name: str, copies: dict[Path, dict[str, Definition]]) -> str:
    missing = [_short(path) for path, found in copies.items() if name not in found]
    if missing:
        return f"{name} isn't in {', '.join(missing)}"
    first, *others = copies.items()
    changed = [(path, found[name]) for path, found in others if found[name].shape != first[1][name].shape]
    if not changed:
        return ""
    path, definition = changed[0]
    diff = difflib.unified_diff(
        first[1][name].source.splitlines(), definition.source.splitlines(), _short(first[0]), _short(path), lineterm=""
    )
    return f"{name} differs:\n" + "\n".join(diff)


def _name(node: ast.stmt) -> str | None:
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        return node.name
    target = node.targets[0] if isinstance(node, ast.Assign) else getattr(node, "target", None)
    return target.id if isinstance(target, ast.Name) else None


def _without_docstrings(node: ast.AST) -> ast.AST:
    for inner in ast.walk(node):
        body = getattr(inner, "body", None)
        if isinstance(inner, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) and body and _is_text(body[0]):
            inner.body = body[1:] or [ast.Pass()]
    return node


def _is_text(node: ast.stmt) -> bool:
    return isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)


def _short(path: Path) -> str:
    """The plugin and file, as in assistant/agents/copilot: task_folder.py."""
    relative = path.relative_to(ROOT)
    return f"{'/'.join(relative.parts[:3])}: {relative.name}"


@pytest.mark.parametrize("group", SHARED)
def test_the_copies_of_shared_code_are_the_same(group: str):
    paths = [ROOT / path for path in SHARED[group]]
    assert all(path.is_file() for path in paths), f"{group}: a copy listed in SHARED is gone"
    unexpected = {name: why for name, why in differences(group, paths).items() if (group, name) not in ACCEPTED}
    assert not unexpected, f"The copies of the {group} differ. Make them the same, or accept it in ACCEPTED:\n\n" + (
        "\n\n".join(unexpected.values())
    )


def test_every_accepted_difference_is_still_there():
    """So an accepted difference that was made the same again leaves the list."""
    found = {(group, name) for group, files in SHARED.items() for name in differences(group, [ROOT / f for f in files])}
    assert set(ACCEPTED) <= found, f"These no longer differ; take them out of ACCEPTED: {set(ACCEPTED) - found}"


# What lo9i serves every page (its docs/page-assets.md), by the name a copy of it in a plugin would have.
PAGE_ASSETS = {"theme.js", "page.css", "cards.js", "ask-card.js"}


def _pages() -> list[Path]:
    """Each plugin's page: its templates' base.html, or an index.html for one drawn by its script."""
    return [p for name in ("base.html", "index.html") for p in ROOT.glob(f"*/*/*/src/**/{name}")]


def test_every_page_has_lo9is_look_and_theme_before_its_own_styles():
    pages = _pages()
    assert len({p.relative_to(ROOT).parts[:3] for p in pages}) >= 10
    for page in pages:
        text = page.read_text()
        theme, look = (text.find(f"/_lo9i/{name}") for name in ("theme.js", "page.css"))
        own = re.search(r'href="[^"]*static/\w+\.css', text)
        assert -1 < theme < look, f"{_short(page)} doesn't load lo9i's theme.js and page.css, in that order"
        assert own is None or look < own.start(), f"{_short(page)} loads its own styles before lo9i's"


def test_no_plugin_carries_its_own_copy_of_what_lo9i_serves():
    copies = [p for p in ROOT.glob("*/*/*/src/**/*") if p.name in PAGE_ASSETS]
    assert not copies, f"lo9i serves these at /_lo9i/: {[_short(p) for p in copies]}"

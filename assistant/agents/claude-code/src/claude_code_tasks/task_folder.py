"""The task folder lo9i gives this worker (lo9i's docs/agent-plugins.md). lo9i writes task.json and
starts the worker with the folder as its last argument; the worker writes its pid, appends each step to
progress.log as a JSON line, and writes result.json last. Stopping the task signals the worker's process
group, so the worker leads its own and everything it starts goes with it. While it works, what the user
sends it comes through inbox/ (Inbox). How full the agent's context is goes in context.json, and the tokens its
model calls took in usage.json, each written whole as it works and once more just before result.json."""

import asyncio
import json
import os
import signal
import sys
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

Kind = Literal[
    "note", "text", "thinking", "tool", "result", "text_delta", "thinking_delta", "user", "taken", "withdrawn"
]


@dataclass(frozen=True)
class Task:
    id: str
    repository: str
    prompt: str
    # The agent's session: a follow-up continues its earlier task's session.
    session: str
    # The task this one follows up on; "" for a new session.
    follow_up_of: str
    started_at: str


@dataclass(frozen=True)
class Context:
    """How full the agent's context is: `tokens` in it, of the model's `window`; the `model` it runs on, "" when
    it can't say."""

    tokens: int
    window: int
    model: str = ""


@dataclass(frozen=True)
class Usage:
    """The tokens the agent's model calls took, and how many it made, counted as lo9i counts a conversation's:
    `input_tokens` with what the cache read and wrote, `cache_read_tokens` the part read from it."""

    input_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int = 0
    model_calls: int = 0

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(
            self.input_tokens + other.input_tokens,
            self.cache_read_tokens + other.cache_read_tokens,
            self.output_tokens + other.output_tokens,
            self.model_calls + other.model_calls,
        )


@dataclass(frozen=True)
class Outcome:
    ok: bool
    # The agent's final answer, or what went wrong.
    text: str
    finished_at: str = ""
    cost_usd: float | None = None
    # Once it answered; None when it can't say. Written to context.json: an older lo9i reads result.json
    # into its own fields and would fail on one it doesn't know.
    context: Context | None = None
    # What its model calls took, the whole task's; None when it can't say. Written to usage.json, as the context.
    usage: Usage | None = None


@dataclass(frozen=True)
class Step:
    """One thing the agent does: a note about the task, its text, its thinking, a tool call (`tool` its
    name, `detail` what it's about) or a tool call's result (`tool` the call it ends, `text` its output).
    `text_delta` and `thinking_delta` are the words of a text or thinking as they're written, before the
    whole of it comes as a `text` or `thinking` step. `user` is a message the user sent while it worked,
    passed on to the agent (`id` the message's, from the inbox), `waiting` until the agent gets to it, which
    a `taken` step with its `id` says: lo9i sends the ones it hadn't got to again when the user stops the
    task. `withdrawn` is one of those the user took back before the agent got to it, by its `id`. `id` is a
    tool call's id, `within` the id of the call whose subagent took the step. Each line says when it was
    written (`at`), which lo9i shows a tool call with."""

    kind: Kind
    text: str = ""
    tool: str = ""
    detail: str = ""
    id: str = ""
    within: str = ""
    waiting: bool = False

    def to_json(self, at: datetime) -> str:
        fields = {k: v for k, v in asdict(self).items() if v}
        return json.dumps(fields | {"at": at.isoformat(timespec="seconds")}, ensure_ascii=False)


def note(text: str) -> Step:
    return Step("note", text)


@dataclass(frozen=True)
class Message:
    """What the user sent while the task worked: a message (`text`), `interrupt` to stop the step in
    progress and wait for their next message, or `withdraw` to take back the message named `withdrawn`
    before the agent gets to it. `id` names it in the inbox."""

    id: str
    kind: Literal["message", "interrupt", "withdraw"]
    text: str = ""
    withdrawn: str = ""


class Inbox:
    """lo9i writes each message as a JSON file in inbox/, named so they sort in the order they were sent,
    and signals the worker with SIGUSR1. The worker makes the folder once it listens for the signal, which
    tells lo9i it takes messages: before that, the signal would end it. `withdraws` beside it tells lo9i it
    takes back a message the user withdraws (Session)."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder / "inbox"
        self._read: set[str] = set()
        self._arrived = asyncio.Event()

    def open(self) -> None:
        asyncio.get_running_loop().add_signal_handler(signal.SIGUSR1, self._arrived.set)
        self._folder.mkdir(exist_ok=True)
        (self._folder.parent / "withdraws").write_text("")

    def close(self) -> None:
        asyncio.get_running_loop().remove_signal_handler(signal.SIGUSR1)

    def take(self) -> list[Message]:
        """The messages not taken yet, oldest first."""
        names = sorted(p.name for p in self._folder.glob("*.json") if p.name not in self._read)
        self._read.update(names)
        return [_message(self._folder / name) for name in names]

    async def next(self) -> list[Message]:
        """Waits for messages and takes them."""
        while True:
            self._arrived.clear()
            if messages := self.take():
                return messages
            await self._arrived.wait()


def _message(path: Path) -> Message:
    data = json.loads(path.read_text())
    if data.get("kind") == "withdraw":
        return Message(path.stem, "withdraw", withdrawn=str(data.get("id", "")))
    kind = "interrupt" if data.get("kind") == "interrupt" else "message"
    return Message(path.stem, kind, str(data.get("text", "")))


# Records one step of what the agent is doing.
Progress = Callable[[Step], None]
# Records how full the agent's context is now, while it works. It never fails: the task goes on without it.
Measured = Callable[[Context], None]
# Records the tokens the agent's model calls took so far, the whole task's, while it works. It never fails either.
Counted = Callable[[Usage], None]
# Runs the task with the agent and says how it ended, taking what the user sends meanwhile from the inbox.
# Errors it raises end the task as failed.
Runner = Callable[[Task, Progress, Inbox, Measured, Counted], Awaitable[Outcome]]


def main(runner: Runner) -> None:
    folder = Path(sys.argv[-1])
    if os.getpgrp() != os.getpid():
        os.setsid()
    (folder / "pid").write_text(str(os.getpid()))
    if (folder / "stopped").exists():
        return  # stopped before it had a pid to be signalled with
    task = Task(**json.loads((folder / "task.json").read_text()))
    _write_outcome(folder, asyncio.run(run(folder, task, runner)))


async def run(folder: Path, task: Task, runner: Runner) -> Outcome:
    def progress(step: Step) -> None:
        with (folder / "progress.log").open("a", encoding="utf-8") as log:
            log.write(step.to_json(datetime.now(UTC)) + "\n")

    def measured(context: Context) -> None:
        try:
            _write_whole(folder / "context.json", asdict(context))
        except OSError as e:
            print(f"Couldn't write how full the context is: {e}", file=sys.stderr)

    def counted(usage: Usage) -> None:
        try:
            _write_whole(folder / "usage.json", asdict(usage))
        except OSError as e:
            print(f"Couldn't write the tokens it took: {e}", file=sys.stderr)

    inbox = Inbox(folder)
    inbox.open()
    try:
        outcome = await runner(task, progress, inbox, measured, counted)
    except Exception as e:
        outcome = Outcome(ok=False, text=f"{type(e).__name__}: {e}")
    finally:
        inbox.close()
    return replace(outcome, finished_at=datetime.now(UTC).isoformat(timespec="seconds"))


def _write_outcome(folder: Path, outcome: Outcome) -> None:
    """The context and usage first: lo9i reads them once the result tells it the task ended."""
    if outcome.context is not None:
        _write_whole(folder / "context.json", asdict(outcome.context))
    if outcome.usage is not None:
        _write_whole(folder / "usage.json", asdict(outcome.usage))
    result = asdict(outcome)
    del result["context"], result["usage"]
    _write_whole(folder / "result.json", result)


def _write_whole(path: Path, data: dict) -> None:
    """Written whole and then renamed, so lo9i never reads half of it."""
    partial = path.with_suffix(".partial")
    partial.write_text(json.dumps(data, indent=2))
    os.replace(partial, path)

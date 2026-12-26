"""Runs a task with Claude Code through the Claude Agent SDK: the user's installed CLI when there is one, else
the one the SDK ships, so nothing else needs installing (claude_cli.py)."""

import asyncio
import os
import sys
import time
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, replace
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ResultMessage,
    StreamEvent,
    TaskNotificationMessage,
    TaskStartedMessage,
    TaskUpdatedMessage,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)
from claude_agent_sdk.types import TERMINAL_TASK_STATUSES, ThinkingConfig

from claude_code_tasks import claude_cli, sessions
from claude_code_tasks.relay import Relay
from claude_code_tasks.task_folder import (
    Context,
    Counted,
    Inbox,
    Measured,
    Message,
    Outcome,
    Progress,
    Step,
    Task,
    Usage,
    note,
)

# The plugin's optional field: a Claude token (`claude setup-token`, from a Pro or Max plan) or an
# Anthropic API key.
TOKEN_ENV = "CLAUDE_TOKEN"
# lo9i's Copilot login when its model is GitHub Copilot (`model_login: copilot` in server.yaml): without
# a Claude token, Claude Code runs on the user's Copilot plan through a relay (relay.py).
COPILOT_ENV = "LO9I_COPILOT_GITHUB_TOKEN"
OAUTH_PREFIX = "sk-ant-oat"
# What a project's own variables may bring a login of their own with (lo9i's docs/task-environments.md): a
# configuration folder (a company's, on Bedrock say), a cloud provider or a key. None is in a worker's environment
# otherwise.
OWN_LOGIN = (
    sessions.CONFIG_ENV,
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
)
# Tool inputs that say what a step is about, in the order they're looked for.
_DETAILS = ("command", "file_path", "path", "pattern", "url", "query", "description")
# The whole command or path, up to a safety cap.
_LINE = 100_000
# A tool's whole output, up to a safety cap so a huge one can't freeze the page.
_OUTPUT = 100_000
# Opus 4.7 and later leave their thinking out unless asked for a summary of it.
_SHOWN_THINKING: ThinkingConfig = {"type": "adaptive", "display": "summarized"}
# Each message from Claude Code is one JSON line, and a file it reads comes whole in one: a screenshot
# the user sent is a few MB as base64, past the SDK's default of 1 MB.
_MESSAGE_BYTES = 64 * 1024 * 1024
# Claude Code runs under lo9i's daemon: a conversation handed to it (/claude) waits inside a daemon run for
# its reply, and stopping the daemon cancels that run, which stops this task with everything it started.
_UNDER_LO9I = (
    "lo9i, the user's assistant, started this session, and its daemon waits for your reply. Never stop or "
    "kill the daemon's process (`lo9i.daemon`, `stop_daemon` in lo9i's scripts): that ends this session "
    "before you reply, and any daemon you start from it. To restart it, for example so lo9i code changes "
    "take effect, run `curl -s -X POST --unix-socket ~/.lo9i/daemon.sock -H 'X-Lo9i-Client: claude-code' "
    "http://lo9i/system/restart`: it restarts once your reply is in, so tell the user the change applies "
    "from their next message. When your reply ends with a question the user answers by picking one of a "
    "few clear answers (yes or no, or two to four short options), end it with a line of its own listing "
    "them, which lo9i shows as buttons: `<!-- choices: Yes | No -->` or `<!-- choices: Push | Commit only "
    "| Cancel -->`. Each choice is what the user would type, in their language. Never write that marker "
    "anywhere else in a reply."
)
# Shown when the user interrupts it, and as the result of each call it stopped.
_INTERRUPTED = "Interrupted: waiting for your next message"
_INTERRUPTED_CALL = "Interrupted"
# How full its context is, told while it works at most this often: each time Claude Code counts it afresh.
_MEASURE_SECONDS = 15
# Once its last background task ended after its turn, how long the session waits for the turn Claude Code
# takes to report it before ending: a task that was stopped may end without one.
_SETTLE_SECONDS = 10.0


def _uncounted(usage: Usage) -> None:
    pass


async def run(
    task: Task, progress: Progress, inbox: Inbox, measured: Measured, counted: Counted = _uncounted
) -> Outcome:
    """With the login the task's project brings, else the Claude token when there is one, else on the user's Copilot
    plan."""
    token, github_token = _take(TOKEN_ENV), _take(COPILOT_ENV)
    tally = Tally(counted)
    if own := next((name for name in OWN_LOGIN if os.environ.get(name)), ""):
        # Claude Code inherits it from the worker.
        folder = os.environ.get(sessions.CONFIG_ENV)
        progress(note(f"Using Claude with this project's own setup ({folder or own})"))
        if task.follow_up_of:
            await asyncio.to_thread(sessions.bring, task.session)
        return await _run(task, progress, inbox, measured, tally, options(task, {}))
    if token:
        return await _run(task, progress, inbox, measured, tally, options(task, auth_env(token)))
    if not github_token:
        raise RuntimeError(NO_LOGIN)
    async with Relay(github_token).running() as relay:
        progress(note("Using Claude on your GitHub Copilot plan"))
        outcome = await _run(task, progress, inbox, measured, tally, options(task, relay.claude_env()))
    # Claude Code prices its calls at Anthropic's API rates, which isn't what Copilot charges.
    return replace(outcome, cost_usd=None)


async def _run(
    task: Task, progress: Progress, inbox: Inbox, measured: Measured, tally: "Tally", settings: ClaudeAgentOptions
) -> Outcome:
    async with ClaudeSDKClient(settings) as client:
        result = await Session(client, progress, inbox, Gauge(client, measured), tally).answer(task.prompt)
        context = await _context(client) if result is not None else None
    usage = tally.total if tally.total.model_calls else None
    if result is None:
        return Outcome(ok=False, text="Claude Code ended without a result.", usage=usage)
    text = result.result or f"Claude Code ended with {result.subtype}."
    return Outcome(ok=not result.is_error, text=text, cost_usd=result.total_cost_usd, context=context, usage=usage)


async def _context(client: ClaudeSDKClient) -> Context | None:
    """How full its context is, as /context says, against the model's whole window. None when Claude Code
    can't say: the answer stands without it, and worker.log says why."""
    try:
        usage = await client.get_context_usage()
    except Exception as e:
        print(f"Couldn't read Claude Code's context use: {type(e).__name__}: {e}", file=sys.stderr)
        return None
    return Context(tokens=usage["totalTokens"], window=usage["rawMaxTokens"], model=usage.get("model") or "")


class Gauge:
    """How full Claude Code's context is, told while it works: after each of its messages, at most every
    `every` seconds, since each time it counts it afresh. It's asked beside the session, so the steps keep
    flowing while it answers. When Claude Code can't say, it isn't asked again until the task ends."""

    def __init__(
        self,
        client: ClaudeSDKClient,
        measured: Measured,
        every: float = _MEASURE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client, self._measured, self._every, self._clock = client, measured, every, clock
        self._asked_at: float | None = None
        self._asking: asyncio.Task[None] | None = None
        self._unknown = False

    def stepped(self) -> None:
        if self._unknown or (self._asking is not None and not self._asking.done()):
            return
        if self._asked_at is not None and self._clock() - self._asked_at < self._every:
            return
        self._asked_at = self._clock()
        self._asking = asyncio.create_task(self._measure())

    async def _measure(self) -> None:
        context = await _context(self._client)
        if context is None:
            self._unknown = True
            return
        self._measured(context)

    def stop(self) -> None:
        if self._asking is not None:
            self._asking.cancel()


class Tally:
    """The tokens Claude Code's model calls take, told as they come. Each of its messages says what its call took
    so far, the same message again as it streams (the last one counts, by its id); each turn's result says what the
    turn's calls took in all (each result its own turn's, not the session's), which takes their place once it comes."""

    def __init__(self, counted: Counted) -> None:
        self._counted = counted
        self._settled = Usage()
        self._turn: dict[str, Usage] = {}

    @property
    def total(self) -> Usage:
        return sum(self._turn.values(), self._settled)

    def took(self, message: object) -> None:
        if isinstance(message, AssistantMessage) and message.usage:
            key = message.message_id or message.uuid or f"call {len(self._turn)}"
            self._turn[key] = _usage(message.usage, calls=1)
        elif isinstance(message, ResultMessage) and message.usage:
            calls = len(self._turn) or message.num_turns
            self._settled += _usage(message.usage, calls)
            self._turn = {}
        else:
            return
        self._counted(self.total)


def _usage(usage: dict[str, Any], calls: int) -> Usage:
    """Anthropic's usage as lo9i counts it: the input with what the cache read and wrote."""
    read = int(usage.get("cache_read_input_tokens") or 0)
    written = int(usage.get("cache_creation_input_tokens") or 0)
    fresh = int(usage.get("input_tokens") or 0)
    return Usage(fresh + written + read, read, int(usage.get("output_tokens") or 0), calls)


@dataclass(frozen=True)
class _Sent:
    """A message sent to Claude Code: its text, its id in the inbox ("" for the task's) and the uuid Claude Code
    keeps it under in its queue until it takes it."""

    text: str
    id: str
    uuid: str


class Session:
    """Claude Code's session for the task, kept open so the user can steer it while it works. A message
    from the inbox goes to it at once, and it takes it between its steps, echoing it back as it does
    (`replay-user-messages`); until then the user can withdraw it, which drops it from Claude Code's queue.
    An interrupt stops the step in progress, and the session waits for the user's next message. It ends
    once Claude Code has answered every message and its background tasks (agents, commands) have ended,
    with its last result: ending it stops Claude Code with everything it started."""

    def __init__(self, client: ClaudeSDKClient, progress: Progress, inbox: Inbox, gauge: Gauge, tally: Tally) -> None:
        self._client, self._progress, self._inbox, self._gauge, self._tally = client, progress, inbox, gauge, tally
        self._steps = Steps()
        # The messages sent that Claude Code hasn't taken yet.
        self._untaken: list[_Sent] = []
        # Interrupted: it waits for the user's next message.
        self._paused = False
        # A turn is in progress: there's something to interrupt.
        self._working = False
        # Its last result, and whether it took nothing since: what's left waiting then is all it has to answer.
        self._result: ResultMessage | None = None
        self._turn_over = False
        # Its background tasks that haven't ended, by id.
        self._tasks: set[str] = set()

    async def answer(self, prompt: str) -> ResultMessage | None:
        await self._say(prompt)
        listening = asyncio.create_task(self._listen())
        answering = asyncio.create_task(self._answers())
        try:
            done, _ = await asyncio.wait({listening, answering}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            listening.cancel()
            answering.cancel()
            self._gauge.stop()
        if listening in done:
            listening.result()
            return self._result
        return answering.result()

    async def _answers(self) -> ResultMessage | None:
        messages = aiter(self._client.receive_messages())
        while True:
            try:
                message = await asyncio.wait_for(anext(messages), self._settling())
            except StopAsyncIteration:
                return self._result
            except TimeoutError:
                # Its last task ended and no turn came of it: what it answered last stands.
                return self._result
            for step in self._steps.of(message):
                self._progress(self._shown(step))
            if isinstance(message, AssistantMessage | ResultMessage):
                self._gauge.stepped()
            if isinstance(message, AssistantMessage | StreamEvent):
                # A turn of its own, such as the one reporting a background task that ended.
                self._turn_over = False
            self._taken(message)
            self._track(message)
            self._tally.took(message)
            if isinstance(message, ResultMessage):
                self._result, self._turn_over = message, True
                self._working = bool(self._untaken)
                if await self._answered_all():
                    return message
                if self._tasks and self._nothing_left_but_tasks():
                    count = len(self._tasks)
                    self._progress(note(f"Waiting for {count} background task{'s' if count > 1 else ''} to finish"))

    def _settling(self) -> float | None:
        """How long to wait for its next message: without end, unless its turn is over and nothing is left."""
        return _SETTLE_SECONDS if self._turn_over and self._nothing_left() else None

    def _track(self, message: object) -> None:
        """The background tasks it starts, until each ends: a notification or a final status says so."""
        if isinstance(message, TaskStartedMessage):
            self._tasks.add(message.task_id)
        elif isinstance(message, TaskNotificationMessage) or (
            isinstance(message, TaskUpdatedMessage) and message.status in TERMINAL_TASK_STATUSES
        ):
            self._tasks.discard(message.task_id)

    async def _answered_all(self) -> bool:
        """It took every message, none waits in the inbox, and it isn't waiting for the user's next one."""
        await self._pass_on(self._inbox.take())
        return self._nothing_left()

    def _nothing_left(self) -> bool:
        return self._nothing_left_but_tasks() and not self._tasks

    def _nothing_left_but_tasks(self) -> bool:
        return not self._untaken and not self._paused

    async def _listen(self) -> None:
        """Ends with an error, or once the user withdrew the last message it had left to answer after its turn."""
        while True:
            await self._pass_on(await self._inbox.next())
            if self._turn_over and self._nothing_left():
                return

    async def _pass_on(self, messages: list[Message]) -> None:
        for message in messages:
            if message.kind == "interrupt":
                await self._interrupt()
            elif message.kind == "withdraw":
                await self._withdraw(message.withdrawn)
            else:
                # Claude Code takes it once it's done with the turn in progress: `_taken` says when.
                self._progress(Step("user", message.text, id=message.id, waiting=True))
                self._paused = False
                await self._say(message.text, message.id)

    async def _say(self, text: str, message_id: str = "") -> None:
        sent = _Sent(text.strip(), message_id, str(uuid.uuid4()))
        self._untaken.append(sent)
        self._working = True
        await self._client.query(_user_message(text, sent.uuid))

    async def _withdraw(self, message_id: str) -> None:
        """Drops the message from Claude Code's queue, unless it took it already: its `taken` step says so then."""
        sent = next((s for s in self._untaken if s.id == message_id), None)
        if sent is None or not await _cancel_queued(self._client, sent.uuid):
            return
        self._untaken.remove(sent)
        self._progress(Step("withdrawn", id=message_id))

    async def _interrupt(self) -> None:
        """Once is enough: interrupted, it does nothing until the user's next message."""
        if self._paused:
            return
        self._paused = True
        self._progress(note(_INTERRUPTED))
        if self._working:
            await self._client.interrupt()

    def _shown(self, step: Step) -> Step:
        """The calls an interrupt stopped end as interrupted, not with Claude Code's note to itself."""
        return replace(step, text=_INTERRUPTED_CALL) if self._paused and step.kind == "result" else step

    def _taken(self, message: object) -> None:
        """Claude Code echoes each message it takes; its subagents' prompts come with the call they're in."""
        if isinstance(message, UserMessage) and isinstance(message.content, str) and not message.parent_tool_use_id:
            text = message.content.strip()
            taken = next((sent for sent in self._untaken if sent.text == text), None)
            if taken is None:
                return
            self._untaken.remove(taken)
            self._turn_over = False
            if taken.id:
                self._progress(Step("taken", id=taken.id))


async def _user_message(text: str, message_uuid: str) -> AsyncIterator[dict[str, Any]]:
    """A user message for Claude Code's input, under `message_uuid`, which taking it back names."""
    yield {
        "type": "user",
        "message": {"role": "user", "content": text},
        "parent_tool_use_id": None,
        "uuid": message_uuid,
    }


async def _cancel_queued(client: ClaudeSDKClient, message_uuid: str) -> bool:
    """Whether Claude Code dropped the message from its queue: it answers False once it has taken it. The SDK has no
    method for Claude Code's `cancel_async_message` request yet, so it goes through the SDK's control channel."""
    query = client._query
    if query is None:
        return False
    answer = await query._send_control_request({"subtype": "cancel_async_message", "message_uuid": message_uuid})
    return answer.get("cancelled") is True


def options(task: Task, env: dict[str, str]) -> ClaudeAgentOptions:
    """Claude Code as the user runs it: its own system prompt and the user's and the project's settings
    and CLAUDE.md, with its thinking shown, on a Claude token as on Copilot. It works without asking: the
    user approved the task when it started."""
    follow_up = bool(task.follow_up_of)
    return ClaudeAgentOptions(
        cwd=task.repository,
        cli_path=claude_cli.installed(),
        permission_mode="bypassPermissions",
        system_prompt={"type": "preset", "preset": "claude_code", "append": _UNDER_LO9I},
        setting_sources=["user", "project", "local"],
        env=env,
        resume=task.session if follow_up else None,
        session_id=None if follow_up else task.session,
        max_buffer_size=_MESSAGE_BYTES,
        thinking=_SHOWN_THINKING,
        # Its words as they're written, so lo9i shows them as they come (Steps._words).
        include_partial_messages=True,
        # Each message it takes, echoed back, so the session knows it has answered them all (Session).
        extra_args={"replay-user-messages": None},
    )


def auth_env(token: str) -> dict[str, str]:
    key = "CLAUDE_CODE_OAUTH_TOKEN" if token.startswith(OAUTH_PREFIX) else "ANTHROPIC_API_KEY"
    return {key: token}


class Steps:
    """The steps in Claude Code's messages: its thinking, what it says, each tool call and its result. A
    result names only its call's id, so the calls' names are kept until their results come."""

    def __init__(self) -> None:
        self._tools: dict[str, str] = {}

    def of(self, message: object) -> list[Step]:
        if isinstance(message, StreamEvent):
            return _words(message)
        if isinstance(message, AssistantMessage):
            within = message.parent_tool_use_id or ""
            return [step for block in message.content if (step := self._said(block, within))]
        if isinstance(message, UserMessage) and isinstance(message.content, list):
            within = message.parent_tool_use_id or ""
            return [self._result(block, within) for block in message.content if isinstance(block, ToolResultBlock)]
        return []

    def _said(self, block: object, within: str) -> Step | None:
        if isinstance(block, ToolUseBlock):
            self._tools[block.id] = block.name
            return Step("tool", tool=block.name, detail=_detail(block.input), id=block.id, within=within)
        if isinstance(block, TextBlock) and block.text.strip():
            return Step("text", block.text.strip(), within=within)
        if isinstance(block, ThinkingBlock) and block.thinking.strip():
            return Step("thinking", block.thinking.strip(), within=within)
        return None

    def _result(self, block: ToolResultBlock, within: str) -> Step:
        text = _output(block.content)
        tool = self._tools.pop(block.tool_use_id, "")
        return Step("result", f"Error: {text}" if block.is_error else text, tool, id=block.tool_use_id, within=within)


def _words(event: StreamEvent) -> list[Step]:
    """The words of a text or a thinking as they stream; the whole block follows in an AssistantMessage."""
    data = event.event
    delta = data.get("delta", {}) if data.get("type") == "content_block_delta" else {}
    within = event.parent_tool_use_id or ""
    if delta.get("type") == "text_delta" and delta.get("text"):
        return [Step("text_delta", delta["text"], within=within)]
    if delta.get("type") == "thinking_delta" and delta.get("thinking"):
        return [Step("thinking_delta", delta["thinking"], within=within)]
    return []


def _output(content: str | list[dict[str, Any]] | None) -> str:
    if isinstance(content, list):
        content = "\n".join(str(part.get("text", "[image]")) for part in content)
    text = (content or "").strip()
    return text if len(text) <= _OUTPUT else text[:_OUTPUT] + "\n…"


def _detail(tool_input: dict[str, Any]) -> str:
    return next((_short(str(tool_input[key])) for key in _DETAILS if key in tool_input), "")


def _short(text: str) -> str:
    return text if len(text) <= _LINE else text[:_LINE] + "…"


NO_LOGIN = (
    "No login for Claude Code: set a Claude token in the plugin's fields in Plugins, or use GitHub Copilot "
    "as the assistant's model (Settings → Model) to run it on your Copilot plan."
)


def _take(name: str) -> str:
    """Out of the environment the agent's commands inherit: logins reach Claude Code only as its login."""
    return os.environ.pop(name, "").strip()

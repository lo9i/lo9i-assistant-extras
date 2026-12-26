import asyncio
import json
import os
import signal

import pytest
from claude_agent_sdk import (
    AssistantMessage,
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

from claude_code_tasks import runner
from claude_code_tasks.task_folder import Context, Inbox, Step, Task, Usage, note


@pytest.fixture(autouse=True)
def _no_login_of_the_shells(monkeypatch):
    """A worker's environment has none but its project's; the tests' may, run inside Claude Code."""
    for name in runner.OWN_LOGIN:
        monkeypatch.delenv(name, raising=False)


def _task(follow_up_of=""):
    return Task("t1", "/repo", "fix the tests", "6f1c8e2a-0000-4000-8000-000000000000", follow_up_of, "2026-10-04")


def _result(is_error=False, text="Fixed 2 tests."):
    return ResultMessage(
        subtype="error_during_execution" if is_error else "success",
        duration_ms=1,
        duration_api_ms=1,
        is_error=is_error,
        num_turns=3,
        session_id="s",
        total_cost_usd=0.42,
        result=text,
    )


class FakeClient:
    """Claude Code's side of the session. `replies(text)` is what it sends back for each message it's sent:
    it echoes the message first, as with replay-user-messages; an interrupt ends the turn with an error."""

    def __init__(self, replies, context=None):
        self._replies = replies
        self._context = context
        self._out: asyncio.Queue = asyncio.Queue()
        self.sent: list[str] = []
        self.interrupts = 0
        # The messages it holds in its queue until its turn ends, by uuid (Busy), which taking one back drops.
        self.held: dict[str, str] = {}
        # Its control channel, which the SDK has no method for taking a message back on.
        self._query = self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def query(self, prompt):
        text, _ = await _said(prompt)
        self.sent.append(text)
        self._answer(text)

    def _answer(self, text):
        for message in [UserMessage(text), *self._replies(text)]:
            self._out.put_nowait(message)

    async def _send_control_request(self, request):
        assert request["subtype"] == "cancel_async_message"
        return {"cancelled": self.held.pop(request["message_uuid"], None) is not None}

    async def interrupt(self):
        self.interrupts += 1
        stopped = ToolResultBlock("1", "The user doesn't want to proceed with this tool use.", is_error=True)
        self._out.put_nowait(UserMessage([stopped]))
        self._out.put_nowait(_result(is_error=True, text=""))

    async def receive_messages(self):
        while True:
            yield await self._out.get()

    async def get_context_usage(self):
        if self._context is None:
            raise Exception("Unknown control request: get_context_usage")
        return self._context


class Busy(FakeClient):
    """Holds every message after the task's in its queue: its first turn goes on, or ends without taking them."""

    async def query(self, prompt):
        text, message_uuid = await _said(prompt)
        self.sent.append(text)
        if len(self.sent) == 1:
            self._answer(text)
        else:
            self.held[message_uuid] = text


async def _said(prompt):
    """The text of what the session sent, and the uuid it sent it under."""
    if isinstance(prompt, str):
        return prompt, ""
    [message] = [m async for m in prompt]
    return message["message"]["content"], message["uuid"]


@pytest.fixture
async def inbox(tmp_path):
    opened = Inbox(tmp_path)
    opened.open()
    yield opened
    opened.close()


def _unmeasured(context):
    pass


def _send(folder, name, message):
    """As lo9i does: the message's file in inbox/, then SIGUSR1."""
    (folder / "inbox" / f"{name}.json").write_text(json.dumps(message))
    os.kill(os.getpid(), signal.SIGUSR1)


def _fake(monkeypatch, replies, context=None):
    seen = {}

    def client(options):
        seen["options"] = options
        seen["client"] = FakeClient(replies, context)
        return seen["client"]

    monkeypatch.setattr(runner, "ClaudeSDKClient", client)
    monkeypatch.setenv(runner.TOKEN_ENV, "sk-ant-api03-x")
    return seen


def test_a_new_task_starts_its_session_and_a_follow_up_resumes_it():
    env = runner.auth_env("sk-ant-api-x")
    new, follow = runner.options(_task(), env), runner.options(_task("t0"), env)
    assert new.session_id == _task().session and new.resume is None
    assert follow.resume == _task().session and follow.session_id is None
    assert new.cwd == "/repo" and new.permission_mode == "bypassPermissions"
    assert new.max_buffer_size == 64 * 1024 * 1024  # a screenshot read whole fits
    assert new.system_prompt == {"type": "preset", "preset": "claude_code", "append": runner._UNDER_LO9I}
    assert new.extra_args == {"replay-user-messages": None}  # each message it takes comes back


def test_a_plan_token_and_an_api_key_go_in_their_own_variables():
    assert runner.auth_env("sk-ant-oat01-x") == {"CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01-x"}
    assert runner.auth_env("sk-ant-api03-x") == {"ANTHROPIC_API_KEY": "sk-ant-api03-x"}


def test_steps_are_its_thinking_what_it_says_and_each_tool_with_its_result():
    steps = runner.Steps()
    said = AssistantMessage(
        content=[
            ThinkingBlock("The test expects a list.", "sig"),
            TextBlock("Let me look at the failing test.\nMore detail."),
            ToolUseBlock("1", "Bash", {"command": "pytest -q", "description": "Run tests"}),
            ToolUseBlock("2", "TodoWrite", {"todos": []}),
        ],
        model="claude",
    )
    results = UserMessage(
        content=[
            ToolResultBlock("1", "1 failed", is_error=True),
            ToolResultBlock("2", [{"type": "text", "text": "x" * 100_010}]),
        ]
    )
    assert steps.of(said) == [
        Step("thinking", "The test expects a list."),
        Step("text", "Let me look at the failing test.\nMore detail."),
        Step("tool", tool="Bash", detail="pytest -q", id="1"),
        Step("tool", tool="TodoWrite", id="2"),
    ]
    failed, long = steps.of(results)
    assert failed == Step("result", "Error: 1 failed", "Bash", id="1")
    assert long.tool == "TodoWrite" and long.text == "x" * 100_000 + "\n…"
    assert steps.of(_result()) == []


def test_words_stream_as_deltas_before_their_whole_block():
    def event(delta, parent=None):
        return StreamEvent("u", "s", {"type": "content_block_delta", "index": 0, "delta": delta}, parent)

    steps = runner.Steps()
    assert steps.of(event({"type": "text_delta", "text": "Run"})) == [Step("text_delta", "Run")]
    assert steps.of(event({"type": "thinking_delta", "thinking": "hm"}, "a1")) == [
        Step("thinking_delta", "hm", within="a1")
    ]
    assert steps.of(event({"type": "input_json_delta", "partial_json": "{"})) == []
    assert steps.of(StreamEvent("u", "s", {"type": "message_stop"})) == []
    assert runner.options(_task(), runner.auth_env("sk-ant-api-x")).include_partial_messages


def test_a_subagents_steps_name_the_call_that_started_it():
    message = AssistantMessage(
        content=[ToolUseBlock("9", "Read", {"file_path": "/repo/a.py"})], model="c", parent_tool_use_id="5"
    )
    assert runner.Steps().of(message) == [Step("tool", tool="Read", detail="/repo/a.py", id="9", within="5")]


def test_thinking_is_shown_as_a_summary():
    options = runner.options(_task(), runner.auth_env("sk-ant-api-x"))
    assert options.thinking == {"type": "adaptive", "display": "summarized"}


async def test_a_run_reports_the_result_and_keeps_the_token_out_of_the_environment(monkeypatch, inbox):
    seen = _fake(
        monkeypatch, lambda text: [AssistantMessage([ToolUseBlock("1", "Bash", {"command": "pytest"})], "c"), _result()]
    )
    steps = []
    outcome = await runner.run(_task(), steps.append, inbox, _unmeasured)
    assert outcome.ok and outcome.text == "Fixed 2 tests." and outcome.cost_usd == 0.42
    assert seen["client"].sent == ["fix the tests"]
    assert steps == [Step("tool", tool="Bash", detail="pytest", id="1")] and seen["options"].env == {
        "ANTHROPIC_API_KEY": "sk-ant-api03-x"
    }
    assert runner.TOKEN_ENV not in os.environ


def _took(fresh, written, read, output):
    return {
        "input_tokens": fresh,
        "cache_creation_input_tokens": written,
        "cache_read_input_tokens": read,
        "output_tokens": output,
    }


def test_the_tally_counts_each_call_once_as_it_streams_and_each_turn_by_its_result():
    told = []
    tally = runner.Tally(told.append)
    first = AssistantMessage([TextBlock("Looking")], "c", usage=_took(2, 100, 900, 5), message_id="m1")
    tally.took(first)
    tally.took(AssistantMessage([TextBlock("…")], "c", usage=_took(2, 100, 900, 40), message_id="m1"))  # it, again
    tally.took(AssistantMessage([TextBlock("Done")], "c", usage=_took(1, 0, 1_000, 8), message_id="m2"))
    assert told[-1] == Usage(2_003, 1_900, 48, 2)
    turn = ResultMessage("success", 1, 1, False, 2, "s", usage=_took(3, 100, 1_900, 60))  # the turn's whole calls
    tally.took(turn)
    assert told[-1] == tally.total == Usage(2_003, 1_900, 60, 2)
    tally.took(AssistantMessage([TextBlock("Next")], "c", usage=_took(1, 10, 2_000, 4), message_id="m3"))
    assert tally.total == Usage(4_014, 3_900, 64, 3)  # each result is its own turn's, not the session's
    tally.took(UserMessage("hi"))
    assert len(told) == 5  # nothing new to tell


async def test_the_outcome_says_what_its_calls_took(monkeypatch, inbox):
    replies = [AssistantMessage([TextBlock("Fixed")], "c", usage=_took(2, 0, 500, 9), message_id="m1"), _result()]
    _fake(monkeypatch, lambda text: replies)
    told = []
    outcome = await runner.run(_task(), lambda _: None, inbox, _unmeasured, told.append)
    assert outcome.usage == told[-1] == Usage(502, 500, 9, 1)


async def test_the_outcome_says_how_full_its_context_is_once_it_answered(monkeypatch, inbox):
    usage = {"totalTokens": 61_000, "maxTokens": 167_000, "rawMaxTokens": 200_000, "percentage": 30.5, "model": "opus"}
    _fake(monkeypatch, lambda text: [_result()], context=usage)
    outcome = await runner.run(_task(), lambda _: None, inbox, _unmeasured)
    assert outcome.ok and outcome.context == Context(tokens=61_000, window=200_000, model="opus")


async def test_it_says_how_full_its_context_is_while_it_works(monkeypatch, inbox):
    """Before its answer ends: after a message of Claude Code's, while it goes on working."""
    usage = {"totalTokens": 61_000, "maxTokens": 167_000, "rawMaxTokens": 200_000, "percentage": 30.5, "model": "opus"}
    seen = _fake(
        monkeypatch, lambda text: [AssistantMessage([ToolUseBlock("1", "Bash", {"command": "pytest"})], "c")], usage
    )
    told = []

    def measured(context):
        told.append(context)
        seen["client"]._out.put_nowait(_result())  # it answers only once it said

    outcome = await runner.run(_task(), lambda _: None, inbox, measured)
    assert told == [
        Context(tokens=61_000, window=200_000, model="opus")
    ]  # the result came under 15s later: not asked again
    assert outcome.ok and outcome.context == Context(tokens=61_000, window=200_000, model="opus")


async def test_its_context_is_asked_at_most_every_few_seconds_and_not_again_once_it_cant_say():
    class Counting(FakeClient):
        asked = 0

        async def get_context_usage(self):
            self.asked += 1
            return await super().get_context_usage()

    async def settled():
        for _ in range(3):
            await asyncio.sleep(0)

    now = [0.0]
    usage = {"totalTokens": 1_000, "rawMaxTokens": 200_000}
    says, told = Counting(lambda text: [], usage), []
    gauge = runner.Gauge(says, told.append, every=15, clock=lambda: now[0])
    for at in (0, 5, 14, 15, 20, 31):
        now[0] = at
        gauge.stepped()
        await settled()
    assert says.asked == 3 and told == [Context(1_000, 200_000)] * 3  # at 0, 15 and 31
    cant = Counting(lambda text: [])
    gauge = runner.Gauge(cant, told.append, every=15, clock=lambda: now[0])
    for at in (40, 60, 80):
        now[0] = at
        gauge.stepped()
        await settled()
    assert cant.asked == 1


async def test_an_answer_stands_when_claude_code_cant_say_how_full_its_context_is(monkeypatch, inbox, capsys):
    _fake(monkeypatch, lambda text: [_result()])
    outcome = await runner.run(_task(), lambda _: None, inbox, _unmeasured)
    assert outcome.ok and outcome.text == "Fixed 2 tests." and outcome.context is None
    assert "Couldn't read Claude Code's context use" in capsys.readouterr().err


@pytest.mark.parametrize(("name", "value"), [("CLAUDE_CONFIG_DIR", "/work"), ("CLAUDE_CODE_USE_BEDROCK", "1")])
async def test_a_projects_own_login_is_used_instead_of_the_plugins(monkeypatch, inbox, name, value):
    seen = _fake(monkeypatch, lambda text: [_result()])
    monkeypatch.setenv(runner.COPILOT_ENV, "ghu_x")
    monkeypatch.setenv(name, value)
    steps = []
    outcome = await runner.run(_task(), steps.append, inbox, _unmeasured)
    assert outcome.ok and seen["options"].env == {} and os.environ[name] == value
    assert "this project's own setup" in steps[0].text
    assert runner.TOKEN_ENV not in os.environ and runner.COPILOT_ENV not in os.environ


async def test_an_error_result_fails_the_task_and_no_token_is_refused(monkeypatch, inbox):
    _fake(monkeypatch, lambda text: [_result(is_error=True, text="")])
    outcome = await runner.run(_task(), lambda _: None, inbox, _unmeasured)
    assert not outcome.ok and outcome.text == "Claude Code ended with error_during_execution."
    with pytest.raises(RuntimeError, match="No login for Claude Code"):
        await runner.run(_task(), lambda _: None, inbox, _unmeasured)


async def test_a_message_sent_while_it_works_goes_to_it_and_it_ends_once_it_answered_it(monkeypatch, inbox, tmp_path):
    def replies(text):
        if text == "fix the tests":
            return [AssistantMessage([ToolUseBlock("1", "Bash", {"command": "pytest"})], "c"), _result()]
        return [AssistantMessage([TextBlock("Fixed, and the docs too.")], "c"), _result(text="Docs too.")]

    seen = _fake(monkeypatch, replies)
    steps = []

    def progress(step):
        steps.append(step)
        if step.kind == "tool":
            _send(tmp_path, "0001", {"kind": "message", "text": "and update the docs"})

    outcome = await runner.run(_task(), progress, inbox, _unmeasured)
    assert seen["client"].sent == ["fix the tests", "and update the docs"]
    assert steps == [
        Step("tool", tool="Bash", detail="pytest", id="1"),
        Step("user", "and update the docs", id="0001", waiting=True),
        Step("taken", id="0001"),  # Claude Code echoed it: it got to it
        Step("text", "Fixed, and the docs too."),
    ]
    assert outcome.ok and outcome.text == "Docs too."


async def test_a_message_claude_code_hasnt_got_to_stays_waiting(monkeypatch, inbox, tmp_path):
    """Claude Code takes a message once it's done with the turn in progress: until it echoes it, there's no `taken`
    step, so lo9i sends it again if the user stops the task."""

    def client(options):
        return Busy(lambda text: [AssistantMessage([ToolUseBlock("1", "Bash", {"command": "sleep 600"})], "c")])

    monkeypatch.setattr(runner, "ClaudeSDKClient", client)
    monkeypatch.setenv(runner.TOKEN_ENV, "sk-ant-api03-x")
    steps = []

    def progress(step):
        steps.append(step)
        if step.kind == "tool":
            _send(tmp_path, "0001", {"kind": "message", "text": "and update the docs"})

    with pytest.raises(TimeoutError):
        await asyncio.wait_for(runner.run(_task(), progress, inbox, _unmeasured), 0.3)
    assert steps == [
        Step("tool", tool="Bash", detail="sleep 600", id="1"),
        Step("user", "and update the docs", id="0001", waiting=True),
    ]


def _busy(monkeypatch, replies):
    seen = {}

    def client(options):
        seen["client"] = Busy(replies)
        return seen["client"]

    monkeypatch.setattr(runner, "ClaudeSDKClient", client)
    monkeypatch.setenv(runner.TOKEN_ENV, "sk-ant-api03-x")
    return seen


async def test_a_message_withdrawn_before_claude_code_got_to_it_is_dropped_from_its_queue(monkeypatch, inbox, tmp_path):
    seen = _busy(
        monkeypatch, lambda text: [AssistantMessage([ToolUseBlock("1", "Bash", {"command": "sleep 600"})], "c")]
    )
    steps = []

    def progress(step):
        steps.append(step)
        if step.kind == "tool":
            _send(tmp_path, "0001", {"kind": "message", "text": "and update the docs"})
        elif step.kind == "user":
            _send(tmp_path, "0002", {"kind": "withdraw", "id": "0001"})

    with pytest.raises(TimeoutError):  # its turn goes on
        await asyncio.wait_for(runner.run(_task(), progress, inbox, _unmeasured), 0.3)
    assert seen["client"].held == {}
    assert steps == [
        Step("tool", tool="Bash", detail="sleep 600", id="1"),
        Step("user", "and update the docs", id="0001", waiting=True),
        Step("withdrawn", id="0001"),
    ]
    assert (tmp_path / "withdraws").is_file()  # what tells lo9i it takes messages back


async def test_withdrawing_the_last_message_left_after_its_turn_ends_the_task(monkeypatch, inbox, tmp_path):
    _busy(
        monkeypatch, lambda text: [AssistantMessage([ToolUseBlock("1", "Bash", {"command": "pytest"})], "c"), _result()]
    )
    steps = []

    def progress(step):
        steps.append(step)
        if step.kind == "tool":
            _send(tmp_path, "0001", {"kind": "message", "text": "and update the docs"})
        elif step.kind == "user":
            # Once its turn's result is in, with the message still in its queue.
            asyncio.get_running_loop().call_later(0.05, _send, tmp_path, "0002", {"kind": "withdraw", "id": "0001"})

    outcome = await asyncio.wait_for(runner.run(_task(), progress, inbox, _unmeasured), 2)
    assert outcome.ok and outcome.text == "Fixed 2 tests."
    assert steps[-1] == Step("withdrawn", id="0001")


async def test_a_message_claude_code_took_already_isnt_withdrawn(monkeypatch, inbox, tmp_path):
    def replies(text):
        if text == "fix the tests":
            return [AssistantMessage([ToolUseBlock("1", "Bash", {"command": "pytest"})], "c")]
        return [AssistantMessage([TextBlock("Docs updated.")], "c"), _result(text="Docs too.")]

    _fake(monkeypatch, replies)
    steps = []

    def progress(step):
        steps.append(step)
        if step.kind == "tool":
            _send(tmp_path, "0001", {"kind": "message", "text": "and update the docs"})
        elif step.kind == "taken":
            _send(tmp_path, "0002", {"kind": "withdraw", "id": "0001"})

    outcome = await asyncio.wait_for(runner.run(_task(), progress, inbox, _unmeasured), 2)
    assert outcome.text == "Docs too." and Step("withdrawn", id="0001") not in steps


async def test_an_interrupt_stops_the_step_and_it_waits_for_the_next_message(monkeypatch, inbox, tmp_path):
    def replies(text):
        if text == "fix the tests":
            return [AssistantMessage([ToolUseBlock("1", "Bash", {"command": "sleep 600"})], "c")]  # still working
        return [AssistantMessage([TextBlock("Done another way.")], "c"), _result(text="Another way.")]

    seen = _fake(monkeypatch, replies)
    steps = []

    def progress(step):
        steps.append(step)
        if step.kind == "tool":
            _send(tmp_path, "0001", {"kind": "interrupt"})
        elif step == note(runner._INTERRUPTED):
            # It waits rather than ending with the interrupted turn.
            asyncio.get_running_loop().call_later(
                0.05, _send, tmp_path, "0002", {"kind": "message", "text": "do it so"}
            )

    outcome = await runner.run(_task(), progress, inbox, _unmeasured)
    assert seen["client"].interrupts == 1 and seen["client"].sent == ["fix the tests", "do it so"]
    assert steps == [
        Step("tool", tool="Bash", detail="sleep 600", id="1"),
        note(runner._INTERRUPTED),
        Step("result", "Interrupted", "Bash", id="1"),
        Step("user", "do it so", id="0002", waiting=True),
        Step("taken", id="0002"),
        Step("text", "Done another way."),
    ]
    assert outcome.ok and outcome.text == "Another way."


async def test_without_a_claude_token_it_runs_on_copilot_through_the_relay(monkeypatch, inbox):
    seen = {}

    class FakeRelay:
        def __init__(self, github_token):
            seen["github_token"] = github_token

        def running(self):
            relay = self

            class _Running:
                async def __aenter__(self):
                    return relay

                async def __aexit__(self, *exc):
                    return False

            return _Running()

        def claude_env(self):
            return {"ANTHROPIC_BASE_URL": "http://127.0.0.1:1"}

    def client(options):
        seen["env"] = options.env
        return FakeClient(lambda text: [_result()])

    monkeypatch.setattr(runner, "Relay", FakeRelay)
    monkeypatch.setattr(runner, "ClaudeSDKClient", client)
    monkeypatch.setenv(runner.COPILOT_ENV, "ghu_x")
    monkeypatch.delenv(runner.TOKEN_ENV, raising=False)
    steps = []
    outcome = await runner.run(_task(), steps.append, inbox, _unmeasured)
    assert outcome.ok and outcome.cost_usd is None  # Anthropic's prices aren't what Copilot charges
    assert seen == {"github_token": "ghu_x", "env": {"ANTHROPIC_BASE_URL": "http://127.0.0.1:1"}}
    assert steps == [note("Using Claude on your GitHub Copilot plan")] and runner.COPILOT_ENV not in os.environ


def _started(task_id):
    return TaskStartedMessage("task_started", {}, task_id, "Fix lint", "u", "s", task_type="local_agent")


def _notified(task_id, status="completed"):
    return TaskNotificationMessage("task_notification", {}, task_id, status, "/tmp/out", "done", "u", "s")


_WAITING = note("Waiting for 1 background task to finish")


async def test_it_waits_for_its_background_tasks_and_ends_with_the_turn_that_reports_them(monkeypatch, inbox):
    """Ending the session stops Claude Code with the agents it left running, so the task goes on until they end."""
    seen = _fake(monkeypatch, lambda text: [_started("a1"), _result(text="Launched the agent.")])
    steps = []

    def progress(step):
        steps.append(step)
        if step == _WAITING:  # the agent ends after the turn, and Claude Code takes a turn to report it
            seen["client"]._out.put_nowait(_notified("a1"))
            seen["client"]._out.put_nowait(AssistantMessage([TextBlock("The agent fixed the lint.")], "c"))
            seen["client"]._out.put_nowait(_result(text="The agent fixed the lint."))

    outcome = await runner.run(_task(), progress, inbox, _unmeasured)
    assert _WAITING in steps
    assert outcome.ok and outcome.text == "The agent fixed the lint."


async def test_a_subagent_that_ends_within_its_turn_doesnt_hold_the_task(monkeypatch, inbox):
    _fake(monkeypatch, lambda text: [_started("a1"), _notified("a1"), _result()])
    steps = []
    outcome = await runner.run(_task(), steps.append, inbox, _unmeasured)
    assert outcome.text == "Fixed 2 tests." and _WAITING not in steps


async def test_a_background_task_stopped_without_a_turn_ends_the_task_after_a_moment(monkeypatch, inbox):
    """A stopped task may report only its final status, with no notification and no turn of Claude Code's."""
    monkeypatch.setattr(runner, "_SETTLE_SECONDS", 0.01)
    seen = _fake(monkeypatch, lambda text: [_started("b1"), _result(text="Started the build.")])

    def progress(step):
        if step == _WAITING:
            killed = TaskUpdatedMessage("task_updated", {}, "b1", {"status": "killed"}, status="killed")
            seen["client"]._out.put_nowait(killed)

    outcome = await runner.run(_task(), progress, inbox, _unmeasured)
    assert outcome.ok and outcome.text == "Started the build."

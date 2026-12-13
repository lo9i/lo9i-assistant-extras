"""The runner with a fake `copilot`: a script that prints its arguments and what it would do."""

import json
import os
from pathlib import Path

import pytest

from copilot_tasks import cli, runner, usage
from copilot_tasks.task_folder import Context, Task

_FAKE = """#!/bin/sh
echo "args: $*"
echo "token in env: ${COPILOT_GITHUB_TOKEN:+yes} auto update: $COPILOT_AUTO_UPDATE"
echo "cwd: $(pwd)"
echo
echo "Done: fixed the tests."
exit "${FAKE_EXIT:-0}"
"""


@pytest.fixture
def fake_cli(tmp_path, monkeypatch):
    binary = tmp_path / "copilot"
    binary.write_text(_FAKE)
    binary.chmod(0o755)

    async def ensure(root, progress, version=cli.VERSION):
        return binary

    monkeypatch.setattr(cli, "ensure", ensure)
    monkeypatch.setenv(runner.CLI_DIR_ENV, str(tmp_path / "cli"))
    monkeypatch.setenv(runner.TOKEN_ENV, "github_pat_x")
    # lo9i sets it in the processes it starts, this test's too when it runs from lo9i.
    monkeypatch.delenv(runner.UPLOADS_ENV, raising=False)
    return binary


@pytest.fixture
def repo(tmp_path):
    folder = tmp_path / "repo"
    folder.mkdir()
    return folder


def _task(repo, follow_up_of=""):
    return Task("t1", str(repo), "fix the tests", "6f1c8e2a-0000-4000-8000-000000000000", follow_up_of, "2026-10-05")


async def test_a_task_runs_headless_in_its_session_and_repository(fake_cli, repo):
    notes = []
    outcome = await runner.run(_task(repo), notes.append)
    steps = [step.text for step in notes if step.kind == "note"]
    assert outcome.ok and outcome.text.endswith("Done: fixed the tests.") and len(steps) == len(notes)
    args = steps[0]
    assert "--prompt fix the tests --allow-all-tools" in args
    assert "--session-id 6f1c8e2a-0000-4000-8000-000000000000" in args
    assert "--secret-env-vars=COPILOT_GITHUB_TOKEN" in args and "--usage-output-file=" in args
    assert "token in env: yes auto update: false" in steps and f"cwd: {repo.resolve()}" in steps
    assert "" not in steps  # blank lines aren't steps
    assert "--add-dir" not in args


async def test_how_full_its_context_is_comes_from_the_usage_it_wrote(fake_cli, repo, monkeypatch):
    fake_cli.write_text(
        '#!/bin/sh\nfor a in "$@"; do case "$a" in --usage-output-file=*) file="${a#*=}";; esac; done\n'
        'echo \'{"currentModel": "m", "lastCallInputTokens": 1200}\' > "$file"\necho "Done."\n'
    )
    asked = []

    async def context(usage_file, token):
        asked.append((json.loads(usage_file.read_text()), token))
        return Context(1200, 200000)

    monkeypatch.setattr(usage, "context", context)
    outcome = await runner.run(_task(repo), lambda _: None)
    assert outcome.context == Context(1200, 200000)
    assert asked == [({"currentModel": "m", "lastCallInputTokens": 1200}, "github_pat_x")]


async def test_the_files_sent_to_it_can_be_opened(fake_cli, repo, monkeypatch, tmp_path):
    uploads = tmp_path / "uploads"
    monkeypatch.setenv(runner.UPLOADS_ENV, str(uploads))
    notes = []
    await runner.run(_task(repo), notes.append)
    assert f"--add-dir {uploads}" in notes[0].text


async def test_a_nonzero_exit_fails_the_task(fake_cli, repo, monkeypatch):
    monkeypatch.setenv("FAKE_EXIT", "1")
    outcome = await runner.run(_task(repo), lambda _: None)
    assert not outcome.ok and "Done: fixed the tests." in outcome.text


async def test_without_a_token_nothing_runs(fake_cli, repo, monkeypatch):
    monkeypatch.delenv(runner.TOKEN_ENV)
    with pytest.raises(RuntimeError, match="No GitHub token"):
        await runner.run(_task(repo), lambda _: None)


async def test_a_long_line_of_output_is_read_whole(fake_cli, repo):
    fake_cli.write_text('#!/bin/sh\nhead -c 200000 /dev/zero | tr "\\0" x\necho\necho "Done."\n')
    notes = []
    outcome = await runner.run(_task(repo), notes.append)
    assert outcome.ok and len(notes[0].text) == 200_000 and outcome.text.endswith("Done.")


async def test_copilot_is_stopped_when_following_it_fails(fake_cli, repo, tmp_path):
    pid_file = tmp_path / "pid"
    fake_cli.write_text(f'#!/bin/sh\necho $$ > {pid_file}\necho "Working"\nexec sleep 30\n')

    def progress(step):
        raise OSError("the task folder is gone")

    with pytest.raises(OSError):
        await runner.run(_task(repo), progress)
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)


def test_the_cli_gets_lo9is_instructions_from_the_plugins_folder():
    plugin = Path(__file__).parents[1]
    assert '\n  COPILOT_CUSTOM_INSTRUCTIONS_DIRS: "{dir}/instructions"\n' in (plugin / "server.yaml").read_text()
    instructions = (plugin / "instructions/lo9i.instructions.md").read_text()
    assert instructions.startswith('---\napplyTo: "**"\n---\n') and "/system/restart" in instructions

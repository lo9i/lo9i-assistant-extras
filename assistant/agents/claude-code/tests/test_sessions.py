from claude_code_tasks import sessions

ID = "6f1c8e2a-0000-4000-8000-000000000000"


def test_a_session_from_before_the_projects_folder_goes_on_in_it(tmp_path, monkeypatch):
    default, work = tmp_path / ".claude", tmp_path / ".claude-work"
    kept = default / "projects" / "-app"
    (kept / ID / "subagents").mkdir(parents=True)
    (kept / ID / "subagents" / "a.jsonl").write_text("sub")
    (kept / f"{ID}.jsonl").write_text("before")
    monkeypatch.delenv(sessions.CONFIG_ENV, raising=False)
    sessions.bring(ID, default)  # no folder of its own: nothing to do
    monkeypatch.setenv(sessions.CONFIG_ENV, str(work))
    sessions.bring(ID, default)
    there = work / "projects" / "-app"
    assert (there / f"{ID}.jsonl").read_text() == "before" and (there / ID / "subagents" / "a.jsonl").exists()
    # Gone on there, it isn't written over.
    (there / f"{ID}.jsonl").write_text("after")
    sessions.bring(ID, default)
    sessions.bring("unknown", default)
    assert (there / f"{ID}.jsonl").read_text() == "after"

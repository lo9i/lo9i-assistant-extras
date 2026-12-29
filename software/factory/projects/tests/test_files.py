"""The page's file tree and editor: only the project's own files, and never over a change made meanwhile."""

import os
import re
import stat

import pytest
from conftest import run
from fastapi.testclient import TestClient

from lo9i_projects import files, store
from lo9i_projects.web.app import create_app, vscode_link


def names(project, path=""):
    return [entry["name"] for entry in files.entries(str(project), path)]


def refused(call, *args):
    with pytest.raises(files.FileError) as raised:
        call(*args)
    return raised.value.key


@pytest.fixture
def project(repo):
    """A repository with a folder, what's hidden, what git ignores and a folder outside with a secret."""
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("print(1)\n")
    (repo / "node_modules" / "x").mkdir(parents=True)
    (repo / "node_modules" / "x" / "i.js").write_text("x")
    (repo / ".venv").mkdir()
    (repo / ".gitignore").write_text(".env\nbuild/\n")
    (repo / ".env").write_text("TOKEN=hush")
    (repo / "build").mkdir()
    (repo / "build" / "out.txt").write_text("out")
    outside = repo.parent / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("hush")
    return repo


@pytest.fixture
def client(project, tmp_path, monkeypatch):
    path = tmp_path / "projects.db"
    monkeypatch.setenv("PROJECTS_DB", str(path))
    conn = store.connect(str(path))
    store.add(conn, "App", str(project), None, None)
    conn.close()
    return TestClient(create_app())


def test_the_tree_shows_a_folder_at_a_time_without_what_is_hidden_or_ignored(project):
    assert files.entries(str(project)) == [
        {"name": "src", "path": "src", "folder": True},
        {"name": ".gitignore", "path": ".gitignore", "folder": False},
        {"name": "a.txt", "path": "a.txt", "folder": False},
    ]
    assert files.entries(str(project), "src") == [{"name": "app.py", "path": "src/app.py", "folder": False}]


def test_a_folder_that_is_no_repository_still_hides_what_is_never_shown(tmp_path):
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "a.txt").write_text("a")
    assert names(tmp_path) == ["a.txt"]


@pytest.mark.parametrize(
    "path",
    [
        "../outside/secret.txt",
        "src/../../outside/secret.txt",
        "src/../a.txt",
        "./a.txt",
        "src//app.py",
        "/etc/hosts",
        "a.txt\0",
        ".git/config",
        ".GIT/config",
        "node_modules/x/i.js",
        ".venv",
        ".env",
        "build/out.txt",
        "src",
    ],
)
def test_nothing_outside_hidden_or_ignored_is_read_or_written(project, path):
    before = (project / ".git" / "config").read_bytes()
    assert refused(files.read, str(project), path) == "file_refused"
    assert refused(files.write, str(project), path, "x", "0") == "file_refused"
    assert (project / ".git" / "config").read_bytes() == before


def test_an_absolute_path_is_refused_even_inside_the_project(project):
    assert refused(files.read, str(project), str(project / "a.txt")) == "file_refused"


def test_links_are_followed_only_to_what_the_project_shows(project):
    (project / "out").symlink_to(project.parent / "outside")
    (project / "secret").symlink_to(project.parent / "outside" / "secret.txt")
    (project / "config").symlink_to(project / ".git" / "config")
    (project / "env").symlink_to(project / ".env")
    (project / "loop").symlink_to(project / "loop")
    (project / "same.py").symlink_to("src/app.py")
    shown = names(project)
    assert "same.py" in shown and not {"out", "secret", "config", "loop"} & set(shown)
    for path in ("out/secret.txt", "secret", "config", "env", "loop"):
        assert refused(files.read, str(project), path) == "file_refused"
    assert refused(files.entries, str(project), "out") == "file_refused"
    # Saved through a link, the file it leads to changes and the link stays.
    files.write(str(project), "same.py", "print(2)\n", files.read(str(project), "same.py")["version"])
    assert (project / "same.py").is_symlink() and (project / "src" / "app.py").read_text() == "print(2)\n"


def test_a_repository_inside_an_ignored_folder_is_ignored_too(project):
    inner = project / "build" / "inner"
    inner.mkdir()
    run(inner, "init", "-q")
    (inner / "b.txt").write_text("b")
    assert refused(files.read, str(project), "build/inner/b.txt") == "file_refused"
    assert refused(files.entries, str(project), "build/inner") == "file_refused"


def test_names_git_could_read_as_patterns_are_names(project):
    (project / ":(top)*").write_text("x")
    (project / "*").write_text("y")
    assert {":(top)*", "*", "a.txt"} <= set(names(project))
    assert files.read(str(project), "*")["text"] == "y"


def test_binary_and_very_large_files_arent_opened(project, monkeypatch):
    (project / "nul.bin").write_bytes(b"a\0b")
    (project / "latin.txt").write_bytes("ñ".encode("latin-1"))
    assert refused(files.read, str(project), "nul.bin") == "file_binary"
    assert refused(files.read, str(project), "latin.txt") == "file_binary"
    version = files.read(str(project), "a.txt")["version"]
    monkeypatch.setattr(files, "MAX_BYTES", 5)
    assert files.read(str(project), "a.txt")["text"] == "first"
    assert refused(files.write, str(project), "a.txt", "longer", version) == "file_too_large"
    (project / "a.txt").write_text("longer")
    assert refused(files.read, str(project), "a.txt") == "file_too_large"


def test_a_pipe_isnt_waited_for(project):
    os.mkfifo(project / "pipe")
    assert "pipe" not in names(project)
    assert refused(files.read, str(project), "pipe") == "file_refused"


def test_saving_keeps_the_permissions_and_the_line_endings_and_leaves_nothing_beside(project):
    script = project / "src" / "run.sh"
    script.write_bytes(b"one\r\ntwo\r\n")
    script.chmod(0o755)
    read = files.read(str(project), "src/run.sh")
    assert read["text"] == "one\r\ntwo\r\n"
    version = files.write(str(project), "src/run.sh", "one\r\nñ\r\n", read["version"])
    assert script.read_bytes() == "one\r\nñ\r\n".encode() and stat.S_IMODE(script.stat().st_mode) == 0o755
    assert version == files.read(str(project), "src/run.sh")["version"]
    assert sorted(os.listdir(project / "src")) == ["app.py", "run.sh"]


def test_a_file_changed_since_it_was_read_isnt_saved_over(project):
    file = project / "a.txt"
    old = files.read(str(project), "a.txt")["version"]
    file.write_text("the agent's")
    assert refused(files.write, str(project), "a.txt", "mine", old) == "file_changed"
    assert file.read_text() == "the agent's"
    file.unlink()
    assert refused(files.write, str(project), "a.txt", "mine", old) == "file_gone"
    assert not file.exists()


def test_a_change_while_saving_isnt_saved_over(project, monkeypatch):
    file, fsync = project / "a.txt", os.fsync
    old = files.read(str(project), "a.txt")["version"]
    monkeypatch.setattr(os, "fsync", lambda fd: (fsync(fd), file.write_text("the agent's")))
    assert refused(files.write, str(project), "a.txt", "mine", old) == "file_changed"
    assert file.read_text() == "the agent's" and names(project) == ["src", ".gitignore", "a.txt"]


def test_a_read_only_file_and_one_that_cant_be_replaced_stay_as_they_are(project, monkeypatch):
    file = project / "a.txt"
    version = files.read(str(project), "a.txt")["version"]
    file.chmod(0o444)
    assert refused(files.write, str(project), "a.txt", "mine", version) == "file_read_only"
    file.chmod(0o644)

    def fail(*args):
        raise OSError

    monkeypatch.setattr(os, "replace", fail)
    assert refused(files.write, str(project), "a.txt", "mine", version) == "file_not_saved"
    assert file.read_text() == "first" and names(project) == ["src", ".gitignore", "a.txt"]


def test_the_page_lists_reads_and_saves(client, project):
    tree = client.get("/files", params={"p": "App"}).text
    assert re.search(r"<summary[^>]*>src</summary>", tree) and 'data-path="a.txt"' in tree and ".env" not in tree
    assert 'data-path="src/app.py"' in client.get("/files", params={"p": "App", "path": "src"}).text
    read = client.get("/file", params={"p": "App", "path": "a.txt"}).json()
    save = {"p": "App", "path": "a.txt", "text": "mine\r\n", "version": read["version"]}
    saved = client.post("/file", json=save)
    assert saved.status_code == 200 and (project / "a.txt").read_bytes() == b"mine\r\n"
    # With the version it was read as, again: it isn't that one any more.
    again = client.post("/file?lang=es", json=save | {"text": "other"})
    assert again.status_code == 409 and "cambió en el disco" in again.text
    assert client.post("/file", json=save | {"version": saved.json()["version"]}).status_code == 200


def test_the_page_says_why_a_file_isnt_shown(client, project):
    (project / "nul.bin").write_bytes(b"a\0b")
    asked = {"p": "App", "lang": "en"}
    binary = client.get("/file", params=asked | {"path": "nul.bin"})
    assert binary.status_code == 415 and "isn't text" in binary.text
    assert client.get("/file", params=asked | {"path": "../outside/secret.txt"}).status_code == 403
    assert client.get("/files", params=asked | {"path": ".git"}).status_code == 403
    assert client.get("/file", params=asked | {"path": "gone.txt"}).status_code == 404
    assert client.get("/file", params={"p": "Nope", "path": "a.txt"}).status_code == 404


def test_the_language_lasts_without_cookies_which_lo9i_doesnt_pass_on(client):
    client.get("/", params={"lang": "es"})
    client.cookies.clear()
    assert "ya no está ahí" in client.get("/file", params={"p": "App", "path": "gone.txt"}).text


def test_the_details_have_the_files_the_editor_and_vs_code(client, project):
    for place, params in (("/", {}), ("/details", {"p": "App"})):
        page = client.get(place, params=params).text
        assert f'href="{vscode_link(str(project.resolve()))}" target="vscode"' in page
        assert '<iframe name="vscode" hidden>' in page
        assert 'hx-get="files"' in page
        assert 'id="editor" hidden' in page and "static/codemirror.js?v=" in page and "static/editor.js?v=" in page
    assert vscode_link("/Users/me/my app#1") == "vscode://file/Users/me/my%20app%231"

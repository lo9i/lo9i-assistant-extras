"""Files on this Mac and on a host (files.py): the host side is OpenSSH's own sftp-server, run locally in a folder of
the test's in place of `ssh -s host sftp`, through the plugin's connection (connect.py) as for a real host."""

import os
import shlex
import stat
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError

from hosts import files, mcp_server
from hosts.files import ConflictError, FilesError, Local, Progress
from hosts.web.app import create_app

SFTP_SERVER = next(
    (
        p
        for p in ("/usr/libexec/sftp-server", "/usr/lib/openssh/sftp-server", "/usr/lib/ssh/sftp-server")
        if Path(p).exists()
    ),
    None,
)
pytestmark = pytest.mark.skipif(SFTP_SERVER is None, reason="no OpenSSH sftp-server here")

NAME = "Fotos de año nuevo ✨"


@pytest.fixture
def mac(tmp_path) -> Path:
    home = tmp_path / "mac"
    home.mkdir()
    return home


@pytest.fixture
def server_home(tmp_path) -> Path:
    home = tmp_path / "server"
    home.mkdir()
    return home


@pytest.fixture
def commands(monkeypatch, server_home) -> list[list[str]]:
    """sftp-server, started in the host's home folder, instead of ssh; records ssh's command line."""
    seen: list[list[str]] = []
    real = files._ssh_command

    def command(host, c):
        seen.append(real(host, c))
        return ["sh", "-c", f"cd {shlex.quote(str(server_home))} && exec {SFTP_SERVER}"]

    monkeypatch.setattr(files, "_ssh_command", command)
    return seen


def tree(root: Path) -> dict[str, bytes | None]:
    """Every file's bytes and every folder (None) under root, by relative path."""
    return {str(p.relative_to(root)): (None if p.is_dir() else p.read_bytes()) for p in sorted(root.rglob("*"))}


def make_folder(root: Path) -> Path:
    folder = root / NAME
    (folder / "sub dir" / "más").mkdir(parents=True)
    (folder / "a b.txt").write_text("hola")
    (folder / "sub dir" / "ñandú.bin").write_bytes(bytes(range(256)) * 4000)
    (folder / "sub dir" / "más" / "vacío").write_bytes(b"")
    (folder / "empty").mkdir()
    os.chmod(folder / "a b.txt", 0o640)
    os.utime(folder / "a b.txt", (1_600_000_000, 1_600_000_000))
    return folder


async def test_connects_with_the_hosts_own_ssh(commands, server_home):
    async with files.remote("pi") as host:
        assert host.home == str(server_home.resolve())
    command = commands[0]
    assert command[0] == "ssh" and "-F" in command and "BatchMode=yes" in command
    assert command[-4:] == ["-s", "--", "pi", "sftp"]


async def test_lists_folders_first_by_name(commands, server_home):
    (server_home / "b.txt").write_text("12345")
    (server_home / "A dir").mkdir()
    (server_home / "año").mkdir()
    (server_home / "link").symlink_to(server_home / "A dir")
    async with files.remote("pi") as host:
        path, entries = host.list_folder("")
    assert path == str(server_home.resolve())
    assert [(e.name, e.folder, e.size, e.link) for e in entries] == [
        ("A dir", True, None, False),
        ("año", True, None, False),
        ("link", True, None, True),
        ("b.txt", False, 5, False),
    ]


async def test_upload_and_download_a_folder_with_everything_in_it(commands, mac, server_home):
    folder = make_folder(mac)
    (mac / "solo.txt").write_text("uno")
    async with files.remote("pi") as host:
        host.make_folder("~/in")
        progress = files.copy(Local(str(mac)), host, [str(folder), "solo.txt"], "in")
        assert (progress.files, progress.folders) == (4, 4)
        assert progress.bytes == progress.total_bytes == 4 + 256 * 4000 + 3
        assert tree(server_home / "in" / NAME) == tree(folder)
        copied = server_home / "in" / NAME / "a b.txt"
        assert stat.S_IMODE(copied.stat().st_mode) == 0o640 and copied.stat().st_mtime == 1_600_000_000
        assert not [p for p in (server_home / "in").rglob("*") if p.name.endswith(".lo9i-part")]

        back = mac / "back"
        back.mkdir()
        files.copy(host, Local(str(mac)), [f"in/{NAME}"], str(back))
    assert tree(back / NAME) == tree(folder)


async def test_what_is_there_is_kept_unless_overwrite(commands, mac, server_home):
    (mac / "f.txt").write_text("new")
    (server_home / "f.txt").write_text("old")
    async with files.remote("pi") as host:
        with pytest.raises(ConflictError) as raised:
            files.copy(Local(str(mac)), host, ["f.txt"], "")
        assert raised.value.names == ["f.txt"]
        assert (server_home / "f.txt").read_text() == "old"
        files.copy(Local(str(mac)), host, ["f.txt"], "", overwrite=True)
    assert (server_home / "f.txt").read_text() == "new"


async def test_a_file_never_replaces_a_folder(commands, mac, server_home):
    (mac / "x").write_text("file")
    (server_home / "x").mkdir()
    async with files.remote("pi") as host:
        with pytest.raises(FilesError, match="is a folder there"):
            files.copy(Local(str(mac)), host, ["x"], "", overwrite=True)
    assert (server_home / "x").is_dir()


async def test_links_to_folders_inside_are_skipped(commands, mac, server_home):
    folder = mac / "f"
    folder.mkdir()
    (folder / "real.txt").write_text("r")
    (folder / "file-link").symlink_to(folder / "real.txt")
    (folder / "loop").symlink_to(mac)
    async with files.remote("pi") as host:
        progress = files.copy(Local(str(mac)), host, ["f"], "")
    assert sorted(p.name for p in (server_home / "f").iterdir()) == ["file-link", "real.txt"]
    assert (server_home / "f" / "file-link").read_text() == "r"
    assert any("a link to a folder" in s for s in progress.skipped)


async def test_cancelled_copy_leaves_no_part(commands, mac, server_home):
    (mac / "big").write_bytes(b"x" * (files._CHUNK * 3))
    progress = Progress()
    progress.cancel.set()
    async with files.remote("pi") as host:
        with pytest.raises(files.CopyCancelledError):
            files.copy(Local(str(mac)), host, ["big"], "", progress=progress)
    assert list(server_home.iterdir()) == []


async def test_make_rename_and_delete_on_the_host(commands, server_home):
    async with files.remote("pi") as host:
        path = host.make_folder("nueva carpeta")
        (server_home / "nueva carpeta" / "inner").mkdir()
        (server_home / "nueva carpeta" / "inner" / "f").write_text("x")
        with pytest.raises(FilesError, match="there already"):
            host.make_folder("nueva carpeta")
        renamed = host.rename(path, "renombrada ü")
        assert renamed.endswith("/renombrada ü")
        with pytest.raises(FilesError, match="can't be empty"):
            host.rename(renamed, "a/b")
        host.delete(renamed)
        with pytest.raises(FilesError, match="too important"):
            host.delete("~")
        with pytest.raises(FilesError, match="isn't there"):
            host.list_folder("missing")
    assert list(server_home.iterdir()) == []


async def test_delete_removes_a_link_not_what_it_points_to(commands, server_home, tmp_path):
    keep = tmp_path / "keep"
    keep.mkdir()
    (keep / "precious").write_text("p")
    (server_home / "d").mkdir()
    (server_home / "d" / "link").symlink_to(keep)
    async with files.remote("pi") as host:
        host.delete("d")
    assert (keep / "precious").exists() and not (server_home / "d").exists()


async def test_a_host_that_cant_be_reached_says_why(monkeypatch):
    monkeypatch.setattr(
        files,
        "_ssh_command",
        lambda host, c: ["sh", "-c", "echo 'ssh: connect to host x port 22: Connection refused' >&2"],
    )
    with pytest.raises(FilesError, match="refused the connection"):
        async with files.remote("pi"):
            pass


def test_local_paths(mac):
    local = Local(str(mac))
    assert local.resolve("") == str(mac)
    assert local.resolve("~/a/../b c") == f"{mac}/b c"
    assert local.resolve("x") == f"{mac}/x"
    assert local.resolve("//etc/") == "/etc"
    (mac / "d").mkdir()
    (mac / "d" / "f").write_text("x")
    local.delete("d")
    assert not (mac / "d").exists()


def test_sides():
    a, b = Local("/a"), Local("/b")
    assert files.sides("upload", a, b) == (a, b)
    assert files.sides("download", a, b) == (b, a)
    with pytest.raises(FilesError):
        files.sides("sideways", a, b)


# The Files panel's routes and the tools.


@pytest.fixture
def client(commands, mac, fake_herdr):
    with TestClient(create_app(fake_herdr, watch=False, local_files=lambda: Local(str(mac)))) as client:
        yield client


def finished(client, job: dict) -> dict:
    deadline = time.monotonic() + 5
    while job["state"] == "running" and time.monotonic() < deadline:
        time.sleep(0.02)
        job = client.get(f"/hosts/pi/files/copies/{job['id']}").json()
    return job


def test_panel_lists_both_sides(client, mac, server_home):
    (mac / "en el mac.txt").write_text("m")
    (server_home / "en el host").mkdir()
    local = client.get("/hosts/pi/files", params={"side": "local"}).json()
    assert local["path"] == str(mac) and [e["name"] for e in local["entries"]] == ["en el mac.txt"]
    remote = client.get("/hosts/pi/files", params={"side": "host", "path": "~"}).json()
    assert [e["name"] for e in remote["entries"]] == ["en el host"] and remote["entries"][0]["folder"]
    missing = client.get("/hosts/pi/files", params={"side": "host", "path": "nope"})
    assert missing.status_code == 400 and "isn't there" in missing.text


def test_panel_copies_and_says_how_it_went(client, mac, server_home):
    folder = make_folder(mac)
    job = client.post("/hosts/pi/files/copy", json={"direction": "upload", "paths": [str(folder)], "destination": ""})
    job = finished(client, job.json())
    assert job["state"] == "done" and job["files"] == job["total_files"] == 3 and job["error"] == ""
    assert tree(server_home / NAME) == tree(folder)

    again = client.post("/hosts/pi/files/copy", json={"direction": "upload", "paths": [str(folder)], "destination": ""})
    assert again.status_code == 409 and again.json()["names"] == [NAME]
    replaced = client.post(
        "/hosts/pi/files/copy",
        json={"direction": "upload", "paths": [str(folder)], "destination": "", "overwrite": True},
    )
    assert finished(client, replaced.json())["state"] == "done"

    (mac / "down").mkdir()
    job = client.post("/hosts/pi/files/copy", json={"direction": "download", "paths": [NAME], "destination": "down"})
    assert finished(client, job.json())["state"] == "done"
    assert tree(mac / "down" / NAME) == tree(folder)


def test_panel_makes_renames_and_deletes(client, server_home, mac):
    assert client.post("/hosts/pi/files/folder", json={"side": "host", "path": "~/a b"}).status_code == 200
    renamed = client.post("/hosts/pi/files/rename", json={"side": "host", "path": "~/a b", "name": "c d"}).json()
    assert renamed["path"].endswith("/c d") and (server_home / "c d").is_dir()
    (mac / "x").write_text("x")
    assert client.post("/hosts/pi/files/delete", json={"side": "local", "paths": ["x"]}).json() == {"deleted": 1}
    assert client.post("/hosts/pi/files/delete", json={"side": "host", "paths": ["c d"]}).status_code == 200
    assert list(server_home.iterdir()) == [] and not (mac / "x").exists()


def test_terminal_page_has_the_files_panel(client):
    page = client.get("/hosts/pi").text
    assert 'id="files-toggle"' in page and 'id="files"' in page and "files.js" in page


async def test_tools_list_and_copy(commands, server_home, monkeypatch, tmp_path):
    home = Path(os.environ["HOME"])
    (home / "notes").mkdir()
    (home / "notes" / "uno.txt").write_text("1")
    listed = await mcp_server.list_files("pi", "local", "~")
    assert "notes" in [e["name"] for e in listed["entries"]]
    done = await mcp_server.copy_files("pi", "upload", ["~/notes"], "")
    assert (done["files"], done["folders"]) == (1, 1) and (server_home / "notes" / "uno.txt").read_text() == "1"
    assert [e["name"] for e in (await mcp_server.list_files("pi", "host", "notes"))["entries"]] == ["uno.txt"]
    with pytest.raises(ToolError, match="Already there: notes"):
        await mcp_server.copy_files("pi", "upload", ["~/notes"], "")
    (home / "back").mkdir()
    await mcp_server.copy_files("pi", "download", ["notes/uno.txt"], "~/back")
    assert (home / "back" / "uno.txt").read_text() == "1"

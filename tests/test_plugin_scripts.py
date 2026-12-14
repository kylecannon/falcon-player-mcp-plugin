"""The plugin's install, start, stop and uninstall scripts, run in a temporary copy of a player.

FPP's scripts/common, chown, setpriv and python3 are stubs, so nothing outside tmp_path changes: pip is
only recorded, and the server is this project's own, on a free port."""

import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from serving import free_port, rpc, wait_for

ROOT = Path(__file__).parent.parent

COMMON = """
MEDIADIR="{media}"; LOGDIR="$MEDIADIR/logs"; CFGDIR="$MEDIADIR/config"; FPPUSER=fpp; FPPGROUP=fpp
"""
# Runs what follows setpriv's own options, after noting who it was to run as.
SETPRIV = """#!/bin/bash
echo "$*" >> "{calls}/setpriv"
while [ "$1" != --init-groups ]; do shift; done
shift
exec "$@"
"""
# Runs what follows systemd-run's own options, as --scope does; fails where systemd is not running.
SYSTEMD_RUN = """#!/bin/bash
[ -e "{calls}/no-systemd" ] && exit 1
echo "$*" >> "{calls}/systemd-run"
while [ "${{1#--}}" != "$1" ]; do shift; done
exec "$@"
"""
PYTHON = """#!/bin/bash
if [ "$1" = --version ]; then echo "Python 3.13.5"; exit; fi
if [ "$2" = pip ]; then
    echo "$*" >> "{calls}/pip"
    [ -e "{calls}/pip-fails" ] && exit 1
    mkdir -p "$5/mcp"
    exit
fi
env | sort > "{calls}/server-env"
exec "{python}" "${{@/8765/{port}}}"
"""


# util-linux's flock, which macOS lacks: flock -w <seconds> <fd of the calling script>.
FLOCK = """#!{python}
import fcntl, sys, time
end = time.monotonic() + float(sys.argv[2])
while True:
    try:
        sys.exit(fcntl.flock(int(sys.argv[3]), fcntl.LOCK_EX | fcntl.LOCK_NB))
    except BlockingIOError:
        if time.monotonic() > end:
            sys.exit(1)
        time.sleep(0.02)
"""


class Player:
    def __init__(self, tmp: Path):
        self.media = tmp / "media"
        self.plugin = self.media / "plugins" / "fpp-mcp"
        self.calls = tmp / "calls"
        self.log = self.media / "logs" / "plugin-fpp-mcp.log"
        self.config = self.media / "config" / "plugin.fpp-mcp"
        self.pid_file = self.plugin / "server.pid"
        self.port = free_port()
        bin_dir = tmp / "bin"
        fpp_scripts = tmp / "fpp" / "scripts"
        for d in (self.plugin, self.calls, bin_dir, fpp_scripts, self.log.parent, self.config.parent):
            d.mkdir(parents=True)
        shutil.copytree(ROOT / "scripts", self.plugin / "scripts")
        shutil.copytree(ROOT / "src", self.plugin / "src", ignore=shutil.ignore_patterns("__pycache__"))
        (fpp_scripts / "common").write_text(COMMON.format(media=self.media))
        stubs = {"setpriv": SETPRIV, "systemd-run": SYSTEMD_RUN, "python3": PYTHON, "flock": FLOCK,
                 "chown": '#!/bin/bash\necho "$*" >> "{calls}/chown"\n'}
        for name, text in stubs.items():
            (bin_dir / name).write_text(text.format(calls=self.calls, python=sys.executable, port=self.port))
            (bin_dir / name).chmod(0o755)
        self.env = {"PATH": f"{bin_dir}:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(tmp), "FPPDIR": str(tmp / "fpp"),
                    "FPP_SHOW_DIR": str(tmp / "no show folder")}

    def run(self, script: str, ok: bool = True, **env: str) -> str:
        done = subprocess.run([str(self.plugin / "scripts" / script)], env={**self.env, **env}, timeout=30,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True)
        assert (done.returncode == 0) is ok, done.stdout + done.stderr
        return done.stdout

    def called(self, name: str) -> list[str]:
        file = self.calls / name
        return file.read_text().splitlines() if file.exists() else []

    def pid(self) -> int:
        return int(self.pid_file.read_text())

    def listening(self) -> bool:
        with socket.socket() as s:
            return s.connect_ex(("127.0.0.1", self.port)) == 0


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.fixture
def player(tmp_path):
    player = Player(tmp_path)
    yield player
    if player.pid_file.exists():  # whatever a failed test left running
        args = subprocess.run(["ps", "-ww", "-p", player.pid_file.read_text().strip(), "-o", "args="],
                              capture_output=True, text=True).stdout
        if f"--port {player.port}" in args:
            os.kill(player.pid(), signal.SIGKILL)


def test_install_puts_packages_in_the_plugin_and_starts_the_server_as_fpp(player):
    player.run("fpp_install.sh")
    [pip] = player.called("pip")
    assert f"--target {player.plugin}/lib.new " in pip and pip.endswith("mcp==2.3.0 httpx==0.29.0")
    assert "break-system-packages" not in pip
    assert (player.plugin / "lib" / "mcp").is_dir() and not (player.plugin / "lib.new").exists()
    assert player.config.stat().st_mode & 0o777 == 0o600
    assert player.config.read_text() == 'McpToken = ""\n'
    assert f"-R fpp:fpp {player.plugin}" in player.called("chown")
    wait_for(player.port)
    assert player.called("setpriv")[0].startswith("--reuid fpp --regid fpp --init-groups ")
    env = dict(line.split("=", 1) for line in player.called("server-env") if "=" in line)
    assert env["PYTHONPATH"] == f"{player.plugin}/src:{player.plugin}/lib"
    assert env["FPP_HOST"] == "localhost" and env["FPP_MCP_KEYCHAIN"] == "off"
    assert env["FPP_MCP_DATA_DIR"] == str(player.media / "plugindata" / "fpp-mcp")
    assert rpc(f"http://127.0.0.1:{player.port}/mcp", "tools/list")["tools"]
    assert alive(player.pid())
    assert "StreamableHTTP" in player.log.read_text()


def test_the_server_runs_apart_from_the_service_that_started_it(player):
    """FPP's web page installs from inside PHP's service, whose restart ends all it started."""
    player.run("fpp_install.sh")
    wait_for(player.port)
    assert player.called("systemd-run")[-1].startswith('--scope --quiet --description=FPP MCP server setpriv --reuid fpp ')
    player.run("preStop.sh")  # the recorded process id is the server's own
    assert not player.listening()


def test_the_server_starts_without_systemd(player):
    (player.calls / "no-systemd").touch()
    player.run("fpp_install.sh")
    wait_for(player.port)
    assert player.called("systemd-run") == [] and alive(player.pid())


def test_installing_again_downloads_nothing_and_runs_the_new_code(player):
    player.config.write_text('McpToken = "kept-kept-kept-kept"\n')
    player.run("fpp_install.sh")
    first = player.pid()
    wait_for(player.port)
    player.run("fpp_install.sh")
    assert len(player.called("pip")) == 1
    assert not alive(first)
    wait_for(player.port)
    assert player.pid() != first
    assert "kept" in player.config.read_text()


def test_new_package_versions_replace_the_old_under_a_running_server(player):
    player.run("fpp_install.sh")
    first = player.pid()
    wait_for(player.port)
    (player.plugin / "lib" / ".installed").write_text("other versions")
    (player.plugin / "lib" / "old").touch()
    player.run("fpp_install.sh")
    assert len(player.called("pip")) == 2
    assert not (player.plugin / "lib" / "old").exists() and (player.plugin / "lib" / "mcp").is_dir()
    assert not alive(first)
    wait_for(player.port)


def test_a_failed_download_leaves_the_working_plugin(player):
    player.run("fpp_install.sh")
    wait_for(player.port)
    (player.plugin / "lib" / ".installed").write_text("other versions")
    (player.calls / "pip-fails").touch()
    player.run("fpp_install.sh", ok=False)
    assert (player.plugin / "lib" / "mcp").is_dir()
    assert alive(player.pid()) and player.listening()


def test_stop_ends_the_server_and_can_run_again(player):
    player.run("fpp_install.sh")
    wait_for(player.port)
    pid = player.pid()
    start = time.monotonic()
    player.run("preStop.sh")
    assert time.monotonic() - start < 5
    assert not alive(pid) and not player.listening() and not player.pid_file.exists()
    player.run("preStop.sh")


def test_a_pid_file_that_names_another_program_stops_nothing(player):
    other = subprocess.Popen(["/bin/sleep", "60"])
    try:
        player.pid_file.write_text(f"{other.pid}\n")
        player.run("preStop.sh")
        assert other.poll() is None and not player.pid_file.exists()
    finally:
        other.kill()
        other.wait()


def test_start_without_packages_says_so_in_the_log(player):
    player.run("postStart.sh")
    assert "install the plugin again" in player.log.read_text()
    assert not player.pid_file.exists()


def test_uninstall_stops_the_server_and_removes_everything_it_made(player):
    player.run("fpp_install.sh")
    wait_for(player.port)
    pid = player.pid()
    rotated = [player.log.with_name(player.log.name + end) for end in (".1", ".2.gz")]
    others = [player.log.with_name("plugin-other.log"), player.config.with_name("plugin.other")]
    for file in rotated + others:
        file.write_text("x")
    backup = player.media / "plugindata" / "fpp-mcp" / "FPP backups" / "Test Show.json"
    backup.parent.mkdir(parents=True)
    backup.write_text("{}")
    out = player.run("fpp_uninstall.sh")
    assert not alive(pid) and not player.listening()
    for gone in (player.pid_file, player.log, *rotated, player.config, player.plugin / "lib"):
        assert not gone.exists(), gone
    assert all(file.exists() for file in others)
    assert backup.exists() and str(backup.parent.parent) in out  # the owner's data, and said so
    player.run("fpp_uninstall.sh")


def test_a_reinstall_keeps_the_token(player):
    player.config.write_text('McpToken = "a token of sixteen"\n')
    player.run("fpp_uninstall.sh", FPP_PLUGIN_REINSTALL="1")
    assert player.config.exists()
    player.run("fpp_uninstall.sh", FPP_PLUGIN_REINSTALL="0")
    assert not player.config.exists()


def test_two_starts_at_once_leave_one_server_that_stop_finds(player):
    player.run("fpp_install.sh")
    start = [str(player.plugin / "scripts" / "postStart.sh")]
    for _ in range(6):
        both = [subprocess.Popen(start, env=player.env, stdin=subprocess.DEVNULL) for _ in range(2)]
        assert [p.wait(timeout=30) for p in both] == [0, 0]
        wait_for(player.port)
        player.run("preStop.sh")
        left = subprocess.run(["pgrep", "-f", f"fpp_mcp serve-http .*--port {player.port}"], capture_output=True, text=True).stdout.split()
        for pid in left:
            os.kill(int(pid), signal.SIGKILL)
        assert left == []

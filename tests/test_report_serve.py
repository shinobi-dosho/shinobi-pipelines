"""`report.serve` -- the program that runs on the remote host.

It never runs under pytest in production (it is base64'd into an ssh command
and exec'd by the *remote's* python3), which is exactly why it is tested
here. The flags that matter most are CARTA's `--host 127.0.0.1`,
`--read_only_mode` and `--top_level_folder`, and the modes of the socket
(0600) and its directory (0700) -- between them they are the whole
access-control story.

Sockets go under `short_tmp` rather than `tmp_path`: `sun_path` holds 107
bytes.
"""

from __future__ import annotations

import ast
import json
import os
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from shinobi_pipelines.report import serve


@pytest.fixture
def served(tree: Path, short_tmp: Path, unix_http):
    from functools import partial

    previous = os.umask(0o022)  # the usual one, so mode assertions mean something
    sock = str(short_tmp / "s.sock")
    server = serve.UnixHTTPServer(sock, partial(serve.ReportHandler, directory=str(tree)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield unix_http(sock), sock
    finally:
        os.umask(previous)
        serve.ReportHandler.button = ""
        server.shutdown()
        server.server_close()


# -- the socket is the access control ---------------------------------------


def test_the_socket_is_owner_only(served):
    # Asserted under a deliberately loose umask: with 0177 inherited, a
    # socket created with no chmod at all comes out 0600 and this passes
    # while guarding nothing.
    _client, sock = served
    mode = stat.S_IMODE(os.stat(sock).st_mode)
    assert mode == 0o600, f"{mode:o} -- group/other access defeats the whole point"
    assert stat.S_ISSOCK(os.stat(sock).st_mode)


def test_a_killed_sessions_socket_is_reaped_by_the_next_one(short_tmp):
    """Every session picks its own random path, so nothing ever collides with
    a leftover -- which is also why nothing would ever remove one. A helper
    that is SIGKILLed leaves its socket behind permanently unless the next
    session sweeps."""
    dead = short_tmp / "report-deadbeef.sock"
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(dead))
    listener.close()  # bound, then abandoned: exactly what a SIGKILL leaves
    unrelated = short_tmp / "keep-me.txt"
    unrelated.write_text("not ours")

    removed = serve.reap_stale_sockets(str(short_tmp))

    assert str(dead) in removed
    assert not dead.exists()
    assert unrelated.exists(), "only report-*.sock is ours to remove"


def test_a_live_sessions_socket_is_left_alone(short_tmp):
    live = short_tmp / "report-live.sock"
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(live))
    listener.listen(1)
    try:
        assert serve.reap_stale_sockets(str(short_tmp)) == []
        assert live.exists()
    finally:
        listener.close()


def test_a_leftover_that_is_not_a_socket_is_replaced_on_bind(tree, short_tmp):
    from functools import partial

    sock = short_tmp / "s.sock"
    sock.write_text("")  # a plain file squatting on this session's own path
    server = serve.UnixHTTPServer(str(sock), partial(serve.ReportHandler, directory=str(tree)))
    try:
        assert stat.S_ISSOCK(os.stat(sock).st_mode)
    finally:
        server.server_close()


# -- serving and injection --------------------------------------------------


def test_pages_are_served_untouched_when_there_is_no_button(served):
    client, _sock = served
    response, body = client.request("GET", "/")
    assert response.status == 200
    assert b"CARTA" not in body


def test_the_button_lands_on_the_index_and_on_section_pages(served):
    client, _sock = served
    serve.ReportHandler.button = "<a>CARTA</a>"
    for url in ("/", "/sec/sec-report.html"):
        _response, body = client.request("GET", url)
        assert b"<a>CARTA</a></body>" in body, url


def test_a_button_appearing_later_needs_no_restart(served):
    """CARTA is started after the report is already being served, so the
    button has to be picked up per request."""
    client, _sock = served
    _response, before = client.request("GET", "/")
    assert b"CARTA" not in before
    serve.ReportHandler.button = "<a>CARTA</a>"
    _response, after = client.request("GET", "/")
    assert b"CARTA" in after


def test_head_reports_the_length_get_will_send(served):
    client, _sock = served
    serve.ReportHandler.button = "<a>CARTA</a>"
    head, _empty = client.request("HEAD", "/")
    _get, body = client.request("GET", "/")
    assert int(head.getheader("Content-Length")) == len(body)


def test_a_query_string_does_not_lose_the_button(served):
    client, _sock = served
    serve.ReportHandler.button = "<a>CARTA</a>"
    _response, body = client.request("GET", "/?from=somewhere")
    assert b"CARTA" in body


def test_non_html_is_left_alone(served):
    client, _sock = served
    serve.ReportHandler.button = "<a>CARTA</a>"
    response, body = client.request("GET", "/plot.png")
    assert body.startswith(b"\x89PNG")
    assert int(response.getheader("Content-Length")) == len(body)


def test_parent_traversal_is_refused(served, tmp_path):
    (tmp_path.parent / "secret.html").write_text("<html><body>no</body></html>")
    client, _sock = served
    response, _body = client.request("GET", "/../secret.html")
    assert response.status in (400, 403, 404)


# -- injection itself -------------------------------------------------------


def test_the_button_goes_before_the_closing_body_tag():
    out = serve._inject(b"<html><body><h1>x</h1></body></html>", "<a>C</a>")
    assert out == b"<html><body><h1>x</h1><a>C</a></body></html>"


def test_a_page_without_a_body_tag_still_gets_the_button():
    assert serve._inject(b"<h1>x</h1>", "<a>C</a>") == b"<h1>x</h1><a>C</a>"


def test_an_uppercase_body_tag_is_found_too():
    assert (
        serve._inject(b"<HTML><BODY>x</BODY></HTML>", "<a>C</a>")
        == b"<HTML><BODY>x<a>C</a></BODY></HTML>"
    )


# -- CARTA: the flags, the token, the teardown ------------------------------


def test_carta_is_started_bound_to_loopback_and_read_only(monkeypatch, tmp_path):
    """These three flags are the confinement. Nothing else asserts them."""
    seen: dict = {}

    class _Proc:
        stdout = None

        def poll(self):
            return None

    monkeypatch.setattr(
        serve.subprocess,
        "Popen",
        lambda argv, **kw: seen.setdefault("argv", argv) is None or _Proc(),
    )
    serve.start_carta("carta_backend", 3002, str(tmp_path), "app")
    argv = seen["argv"]
    assert argv[0] == "carta_backend"
    assert "--no_browser" in argv
    assert argv[argv.index("--host") + 1] == "127.0.0.1"
    assert argv[argv.index("--port") + 1] == "3002"
    assert "--read_only_mode" in argv
    assert argv[argv.index("--top_level_folder") + 1] == str(tmp_path)


def test_a_carta_command_with_arguments_is_split_not_shelled(monkeypatch, tmp_path):
    seen: dict = {}
    monkeypatch.setattr(
        serve.subprocess,
        "Popen",
        lambda argv, **kw: seen.setdefault("argv", argv) is None or object(),
    )
    serve.start_carta("apptainer exec img carta_backend", 3002, str(tmp_path), "app")
    assert seen["argv"][:4] == ["apptainer", "exec", "img", "carta_backend"]


def test_a_missing_carta_binary_is_reported_not_raised(tmp_path, capsys):
    assert serve.start_carta("definitely-not-a-real-binary", 3002, str(tmp_path), "app") is None
    assert "could not start CARTA" in capsys.readouterr().err


def test_the_token_is_read_out_of_cartas_banner():
    banner = "[CARTA] [info] CARTA is accessible at http://127.0.0.1:3002/?token=35efde6e-0ad0-4734-8c96-417495809e1b"
    assert serve._CARTA_URL.search(banner).group(1) == "35efde6e-0ad0-4734-8c96-417495809e1b"


def test_a_token_that_is_not_a_uuid_is_still_read():
    """A shape the regex does not know costs the button AND leaves a backend
    running to the timeout, so it is matched loosely on purpose."""
    banner = "CARTA is accessible at http://127.0.0.1:3002/?token=Zk9qP2-_abc"
    assert serve._CARTA_URL.search(banner).group(1) == "Zk9qP2-_abc"


def _sleeper(script: str) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-c", script], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )


def test_await_token_gives_up_without_killing_the_process():
    """The caller owns the process either way -- terminating it here and
    returning None is what left a SIGTERM-ignoring CARTA running."""
    proc = _sleeper("import time; print('no url here', flush=True); time.sleep(30)")
    try:
        assert serve.await_token(proc, timeout=1.5) is None
        # Deliberately not `poll() is None` on its own: a terminated child is
        # not reaped instantly, so that alone passes against the very bug this
        # guards. Give a kill time to land, then insist it did not happen.
        time.sleep(0.5)
        assert proc.poll() is None, "await_token must not kill the process it gives up on"
    finally:
        serve._terminate(proc, timeout=0.5)


def test_terminate_escalates_to_sigkill_for_a_process_that_ignores_sigterm():
    proc = _sleeper(
        "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
        "print('x', flush=True); time.sleep(60)"
    )
    time.sleep(0.5)
    serve._terminate(proc, timeout=0.5)
    assert proc.poll() is not None


def test_terminate_is_a_no_op_on_a_process_that_is_already_gone():
    proc = _sleeper("pass")
    proc.wait(timeout=10)
    serve._terminate(proc)  # must not raise


# -- teardown, end to end ---------------------------------------------------
#
# The helper is run as its own process here, the way ssh runs it, because the
# thing under test is what happens when it is *killed* -- which no in-process
# call can exercise. The stand-in CARTA prints a banner, records its pid and
# sleeps; it is not reparented or killed by its parent's death on Linux, so a
# helper that skipped its teardown would leave it running and fail these.
# That it respects SIGTERM is only for speed -- the escalation to SIGKILL is
# `test_terminate_escalates_to_sigkill_for_a_process_that_ignores_sigterm`.

_FAKE_CARTA = """
import os, sys, time
open(sys.argv[1], "w").write(str(os.getpid()))
print("CARTA is accessible at http://127.0.0.1:3002/?token=deadbeef-0000", flush=True)
time.sleep(120)
"""


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _run_helper(
    tree: Path,
    scratch: Path,
    *,
    script: str = _FAKE_CARTA,
    expect_token: bool = True,
    app_name: str = "app",
):
    fake = scratch / "fake_carta.py"
    fake.write_text(script)
    pidfile = scratch / "carta.pid"
    sock = scratch / "s.sock"
    source = (Path(serve.__file__)).read_text()
    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            source,
            str(tree),
            str(sock),
            "3002",
            "http://127.0.0.1:9112",
            f"{sys.executable} {fake} {pidfile}",
            app_name,
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        # Without this the give-up path takes the full 60s ceiling.
        env={**os.environ, "SHINOBI_PIPELINES_CARTA_TIMEOUT": "2" if not expect_token else "60"},
    )
    for _ in range(100):
        if pidfile.exists() and pidfile.read_text().strip():
            break
        if proc.poll() is not None:
            pytest.fail(f"helper exited early: {proc.communicate()[0]}")
        time.sleep(0.1)
    else:
        proc.kill()
        pytest.fail("stand-in CARTA never started")
    return proc, int(pidfile.read_text().strip()), sock


#: Announces nothing and refuses to go quietly: the combination that walked
#: past the earlier version of this code. No banner means `await_token` gives
#: up (finding 2's path), and SIG_IGN means only a real SIGKILL escalation
#: ends it.
_MUTE_STUBBORN_CARTA = """
import os, signal, sys, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
open(sys.argv[1], "w").write(str(os.getpid()))
time.sleep(120)
"""


@pytest.mark.parametrize("how", ["stdin-eof", "sigterm", "sighup", "sigterm-twice"])
def test_carta_does_not_outlive_the_session(tree, short_tmp, how):
    proc, carta_pid, sock = _run_helper(tree, short_tmp)
    try:
        assert _alive(carta_pid)
        if how == "stdin-eof":
            proc.stdin.close()
        elif how == "sigterm":
            proc.send_signal(signal.SIGTERM)
        elif how == "sigterm-twice":
            # The second one lands while teardown is inside `_terminate`'s
            # wait, which used to raise straight back out of the `finally`.
            proc.send_signal(signal.SIGTERM)
            time.sleep(0.3)
            proc.send_signal(signal.SIGTERM)
        else:
            proc.send_signal(signal.SIGHUP)
        proc.wait(timeout=30)
        for _ in range(50):
            if not _alive(carta_pid):
                break
            time.sleep(0.2)
        assert not _alive(carta_pid), f"CARTA orphaned after {how}"
    finally:
        if proc.poll() is None:
            proc.kill()
        if _alive(carta_pid):
            os.kill(carta_pid, signal.SIGKILL)


def test_a_carta_that_never_announces_itself_is_still_killed(tree, short_tmp):
    """Finding 2's regression, end to end.

    The bug was `await_token` terminating the process and returning None, so
    `main`'s teardown had nothing left to escalate against. A stand-in that
    prints no banner takes that path, and one that ignores SIGTERM makes a
    non-escalating teardown visible instead of merely slow.
    """
    proc, carta_pid, sock = _run_helper(
        tree, short_tmp, script=_MUTE_STUBBORN_CARTA, expect_token=False
    )
    try:
        assert _alive(carta_pid)
        proc.stdin.close()
        proc.wait(timeout=60)
        for _ in range(100):
            if not _alive(carta_pid):
                break
            time.sleep(0.2)
        assert not _alive(carta_pid), "a CARTA that never reported a token was orphaned"
    finally:
        if proc.poll() is None:
            proc.kill()
        if _alive(carta_pid):
            os.kill(carta_pid, signal.SIGKILL)


def test_a_session_sweeps_leftovers_from_dead_ones(tree, short_tmp):
    """The reaping has to be wired into `main`, not merely available."""
    dead = short_tmp / "report-deadbeef.sock"
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(dead))
    listener.close()
    assert dead.exists()

    proc, carta_pid, _sock = _run_helper(tree, short_tmp)
    try:
        assert not dead.exists(), "a previous session's socket survived a new one starting"
    finally:
        proc.stdin.close()
        proc.wait(timeout=30)
        if _alive(carta_pid):
            os.kill(carta_pid, signal.SIGKILL)


def test_the_socket_is_removed_on_the_way_out(tree, short_tmp):
    proc, carta_pid, sock = _run_helper(tree, short_tmp)
    try:
        assert sock.exists()
        proc.stdin.close()
        proc.wait(timeout=30)
        assert not sock.exists(), "a leftover socket blocks nothing, but it is litter in $HOME"
    finally:
        if proc.poll() is None:
            proc.kill()
        if _alive(carta_pid):
            os.kill(carta_pid, signal.SIGKILL)


def test_the_report_is_served_before_carta_is_ready(tree, short_tmp, unix_http):
    """The report must not wait on CARTA's banner: ssh's forward accepts
    connections immediately, so a browser hitting a server that has not bound
    yet gets a reset rather than anything it would retry."""
    slow = short_tmp / "slow_carta.py"
    slow.write_text("import sys, time\ntime.sleep(20)\n")
    sock = short_tmp / "s.sock"
    source = Path(serve.__file__).read_text()
    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            source,
            str(tree),
            str(sock),
            "3002",
            "http://127.0.0.1:9112",
            f"{sys.executable} {slow}",
            "app",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        for _ in range(50):
            if sock.exists():
                break
            time.sleep(0.1)
        assert sock.exists(), "the report socket did not appear while CARTA was still starting"
        _response, body = unix_http(str(sock)).request("GET", "/")
        assert b"report" in body
        assert b"CARTA" not in body  # no button yet, but the report is up
    finally:
        # SIGTERM, not SIGKILL: the helper's teardown is what stops the
        # stand-in CARTA, which would otherwise sleep on after the test.
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)


# -- the probe --------------------------------------------------------------


@pytest.fixture
def usual_umask():
    previous = os.umask(0o022)  # so a directory left at its creation mode shows
    try:
        yield
    finally:
        os.umask(previous)


def _mode(path: Path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


def test_probe_makes_the_socket_directory_owner_only(tree, tmp_path, usual_umask):
    sockets = tmp_path / "home" / ".app" / "sockets"
    answer = serve.probe(str(tree), 0, "", str(sockets), "index.html")
    assert answer["sock_dir"] == str(sockets)
    assert answer["sock_dir_error"] == ""
    assert _mode(sockets) == 0o700


def test_probe_repairs_a_looser_socket_directory(tree, tmp_path, usual_umask):
    sockets = tmp_path / "sockets"
    sockets.mkdir(mode=0o755)
    assert _mode(sockets) == 0o755
    serve.probe(str(tree), 0, "", str(sockets), "index.html")
    assert _mode(sockets) == 0o700


def test_probe_expands_the_socket_directory_on_this_host(tree, tmp_path, monkeypatch):
    """The client sends `~/...` quoted, so it is this process, on the remote,
    that expands it -- against the remote account's home."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    answer = serve.probe(str(tree), 0, "", "~/.app/sockets", "index.html")
    assert answer["sock_dir"] == str(home / ".app" / "sockets")
    assert (home / ".app" / "sockets").is_dir()


def test_probe_of_a_missing_directory_touches_nothing(tmp_path):
    sockets = tmp_path / "sockets"
    answer = serve.probe(str(tmp_path / "nope"), 1, "sh", str(sockets), "index.html")
    assert answer == {
        "directory": False,
        "index": False,
        "sock_dir": "",
        "sock_dir_error": "",
        "ports": [],
        "carta": False,
    }
    assert not sockets.exists()


def test_probe_reports_whether_the_index_it_is_given_exists(tree, tmp_path):
    """The client names the index, relative to the directory: the layout's
    `report/index.html`. The server knows no layout of its own."""
    sockets = str(tmp_path / "sockets")
    assert serve.probe(str(tree), 0, "", sockets, "report/index.html")["index"] is False
    (tree / "report").mkdir()
    (tree / "report" / "index.html").write_text("<html></html>")
    assert serve.probe(str(tree), 0, "", sockets, "report/index.html")["index"] is True
    assert serve.probe(str(tree / "sec"), 0, "", sockets, "report/index.html")["index"] is False
    assert serve.probe(str(tree), 0, "", sockets, "report")["index"] is False


def test_probe_reports_an_unusable_socket_directory(tree, tmp_path):
    blocker = tmp_path / "a-file"
    blocker.write_text("")
    answer = serve.probe(str(tree), 0, "", str(blocker / "sockets"), "index.html")
    assert answer["directory"] is True
    assert answer["sock_dir"] == ""
    assert answer["sock_dir_error"]


def test_probe_picks_distinct_free_ports(tree, tmp_path):
    sockets = str(tmp_path / "sockets")
    ports = serve.probe(str(tree), 3, "", sockets, "index.html")["ports"]
    assert len(set(ports)) == 3
    assert all(isinstance(port, int) and port > 0 for port in ports)
    assert serve.probe(str(tree), 0, "", sockets, "index.html")["ports"] == []


def test_probe_finds_carta_on_the_path(tree, tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    backend = bin_dir / "fake_carta_backend"
    backend.write_text("#!/bin/sh\n")
    backend.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    sockets = str(tmp_path / "sockets")
    assert serve.probe(str(tree), 0, "fake_carta_backend", sockets, "index.html")["carta"] is True
    assert (
        serve.probe(str(tree), 0, "definitely-not-a-real-binary", sockets, "index.html")["carta"]
        is False
    )
    assert serve.probe(str(tree), 0, "", sockets, "index.html")["carta"] is False


def test_probe_mode_prints_one_json_line(tree, tmp_path):
    """The way the client runs it: the source as `-c`, settings as argv."""
    sockets = tmp_path / "sockets"
    out = subprocess.run(
        [
            sys.executable,
            "-c",
            Path(serve.__file__).read_text(),
            "--probe",
            str(tree),
            "1",
            "",
            str(sockets),
            "index.html",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    lines = out.splitlines()
    assert len(lines) == 1
    answer = json.loads(lines[0])
    assert answer["directory"] is True
    assert answer["index"] is True
    assert answer["sock_dir"] == str(sockets)
    assert len(answer["ports"]) == 1
    assert answer["carta"] is False


# -- the application name and the standard library ---------------------------


_MUTE_CARTA = """
import os, sys, time
open(sys.argv[1], "w").write(str(os.getpid()))
time.sleep(120)
"""


def test_messages_carry_the_application_name(tree, tmp_path, short_tmp, capsys):
    assert serve.start_carta("definitely-not-a-real-binary", 3002, str(tmp_path), "myapp") is None
    assert capsys.readouterr().err.startswith(
        "myapp: could not start CARTA (definitely-not-a-real-binary): "
    )

    proc, carta_pid, _sock = _run_helper(
        tree, short_tmp, script=_MUTE_CARTA, expect_token=False, app_name="myapp"
    )
    try:
        # `communicate` closes stdin itself -- the EOF that ends the session.
        # Closing it first makes 3.11's `communicate` raise on the flush.
        output = proc.communicate(timeout=60)[0]
    finally:
        if proc.poll() is None:
            proc.kill()
        if _alive(carta_pid):
            os.kill(carta_pid, signal.SIGKILL)
    assert "myapp: CARTA did not report a token; serving the report without a button\n" in output


def test_the_server_imports_only_the_standard_library():
    """It runs on the remote's system python3, where nothing else is
    installed -- this package included. Function-level imports count too."""
    tree_ = ast.parse(Path(serve.__file__).read_text())
    imported = set()
    for node in ast.walk(tree_):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "a relative import would be of this package"
            imported.add(node.module.split(".")[0])
    assert imported, "the walk found no imports at all"
    assert imported <= sys.stdlib_module_names, imported - sys.stdlib_module_names

"""`report.client.serve_report` -- the local half of serving a report.

ssh is stubbed for most of these: the probe (`subprocess.run`) and the
session (`subprocess.call`). What is asserted is what a user sees and what
ssh is handed -- the argv, the arguments the server gets, the exact text of
every message -- and that nothing is launched after a refusal. The last few
run what the client sends through a real shell, with stand-ins for `ssh`
and `python3`.
"""

from __future__ import annotations

import base64
import json
import os
import shlex
import signal
import stat
import subprocess
import sys
import threading
import time
from functools import partial
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path

import click
import pytest

from shinobi_pipelines.report import client

_SOCKETS = "/home/u/.app/sockets"

_HINTS = {
    "directory_hint": " -- check the path",
    "index_hint": " -- the run may not have rendered it",
    "carta_hint": " (--carta-command names the backend)",
    "port_hint": " -- give the two ports different values",
}


def _probe_json(*, directory=True, index=True, sock_dir=_SOCKETS, ports=(), carta=False):
    """A `serve.probe` answer, the shape `_probe_remote` parses."""
    return json.dumps(
        {
            "directory": directory,
            "index": index,
            "sock_dir": sock_dir,
            "sock_dir_error": "" if sock_dir else "Read-only file system",
            "ports": list(ports),
            "carta": carta,
        }
    )


def _stub_serve(monkeypatch, captured: dict, *, probe_out=None, rc=0):
    """Stub both ssh round trips: the probe (`subprocess.run`) and the
    forwarding session (`subprocess.call`)."""

    class _Answer:
        returncode = 0
        stdout = probe_out if probe_out is not None else _probe_json()
        stderr = ""

    def fake_run(argv, **kwargs):
        captured["probe"] = argv
        return _Answer()

    def fake_call(argv):
        captured["argv"] = argv
        return rc

    monkeypatch.setattr(client.subprocess, "run", fake_run)
    monkeypatch.setattr(client.subprocess, "call", fake_call)
    monkeypatch.setattr(client.webbrowser, "open", lambda url: captured.setdefault("url", url))


def _serve(**kwargs):
    # No browser unless a test asks: `_open_when_ready` polls the local port
    # from a daemon thread that can outlive the test and its patches.
    kwargs = {
        "socket_dir": "~/.app/sockets",
        "app_name": "app",
        "port": 9111,
        "open_browser": False,
        **kwargs,
    }
    return client.serve_report("kudu", "/data/w/output", **kwargs)


def _helper_args(argv: list[str]) -> list[str]:
    """The positional arguments the remote helper was given: `python3 -c
    <program>` and then these."""
    return shlex.split(argv[-1])[3:]


def _forwarded(argv: list[str]) -> list[str]:
    return [argv[i + 1] for i, a in enumerate(argv) if a == "-L"]


# -- what ssh is handed ------------------------------------------------------


def test_report_tunnel_forwards_a_port_and_serves_the_directory(monkeypatch):
    captured: dict = {}
    _stub_serve(monkeypatch, captured)

    assert _serve() == 0

    argv = captured["argv"]
    args = _helper_args(argv)
    sock = args[1]
    assert sock.startswith(f"{_SOCKETS}/report-") and sock.endswith(".sock")
    assert len(sock) == len(f"{_SOCKETS}/report-") + 12 + len(".sock")
    assert argv[:-1] == [
        "ssh",
        "-o",
        "ExitOnForwardFailure=yes",
        "-o",
        "ControlPath=none",
        "-L",
        f"9111:{sock}",
        "--",
        "kudu",
    ]
    # directory, socket, CARTA port, CARTA base, CARTA command, app name
    assert args == ["/data/w/output", sock, "0", "", "", "app"]


def test_the_probe_is_sent_the_socket_directory_unexpanded(monkeypatch):
    captured: dict = {}
    _stub_serve(monkeypatch, captured)
    _serve()
    probe = captured["probe"]
    assert probe[:3] == ["ssh", "--", "kudu"]
    assert _helper_args(probe) == [
        "--probe",
        "/data/w/output",
        "0",
        "",
        "~/.app/sockets",
        "report/index.html",
    ]
    # quoted, so the remote shell leaves `~` for the server to expand
    assert probe[-1].endswith(" '~/.app/sockets' report/index.html")


def test_the_host_cannot_be_read_as_an_ssh_option(monkeypatch):
    """`--` ends ssh's option parsing in both calls, so a host such as
    `-oProxyCommand=...` is a destination ssh cannot resolve, not a command
    it runs."""
    captured: dict = {}
    _stub_serve(monkeypatch, captured)
    host = "-oProxyCommand=touch /tmp/owned"
    client.serve_report(host, "/data/w/output", socket_dir="~/.app/sockets", app_name="app")
    assert captured["probe"][:3] == ["ssh", "--", host]
    assert captured["argv"][-3:-1] == ["--", host]
    assert captured["argv"].index("--") == len(captured["argv"]) - 3


def test_the_forward_failure_is_fatal_rather_than_a_silent_dead_tunnel(monkeypatch):
    captured: dict = {}
    _stub_serve(monkeypatch, captured)
    _serve()
    assert "ExitOnForwardFailure=yes" in captured["argv"]


def test_the_tunnel_never_joins_a_shared_connection(monkeypatch):
    """With `ControlMaster` in the user's ssh config, forwards made through a
    shared connection belong to its master and outlive the session: the next
    run finds its local port taken. The serving session opts out; the probe,
    which forwards nothing, may share."""
    captured: dict = {}
    _stub_serve(monkeypatch, captured)
    _serve()
    argv = captured["argv"]
    i = argv.index("ControlPath=none")
    assert argv[i - 1] == "-o"
    assert i < argv.index("-L")


def test_what_a_user_sees_while_serving(monkeypatch, capsys):
    captured: dict = {}
    _stub_serve(monkeypatch, captured, probe_out=_probe_json(ports=(34568,), carta=True))
    _serve(carta=True, carta_port=9112)
    assert capsys.readouterr().out == (
        "serving kudu:/data/w/output\n"
        "  http://127.0.0.1:9111/report/index.html\n"
        "  CARTA button on every page -> 127.0.0.1:9112 (token added at launch)\n"
        "  Ctrl-C to stop (the remote server stops with the tunnel)\n"
    )


def test_ssh_s_exit_code_is_returned(monkeypatch):
    _stub_serve(monkeypatch, {}, rc=255)
    assert _serve() == 255


# -- refusals and warnings ---------------------------------------------------


@pytest.mark.parametrize("hint", ["", _HINTS["directory_hint"]])
def test_a_missing_directory_is_refused_before_the_tunnel(monkeypatch, hint):
    captured: dict = {}
    _stub_serve(monkeypatch, captured, probe_out=_probe_json(directory=False))
    with pytest.raises(click.ClickException) as raised:
        _serve(directory_hint=hint)
    assert raised.value.message == f"no such directory on kudu: /data/w/output{hint}"
    assert "argv" not in captured


def test_the_socket_directory_failure_names_the_directory(monkeypatch):
    captured: dict = {}
    _stub_serve(monkeypatch, captured, probe_out=_probe_json(sock_dir=""))
    with pytest.raises(click.ClickException) as raised:
        _serve(socket_dir="~/.caracal/sockets")
    assert raised.value.message == (
        "cannot make ~/.caracal/sockets on kudu: Read-only file system -- "
        "the report is served over a socket there, so a writable $HOME is required"
    )
    assert "argv" not in captured


@pytest.mark.parametrize("hint", ["", _HINTS["index_hint"]])
def test_a_report_that_has_not_been_rendered_warns_but_still_serves(monkeypatch, capsys, hint):
    captured: dict = {}
    _stub_serve(monkeypatch, captured, probe_out=_probe_json(index=False))
    _serve(index_hint=hint)
    assert capsys.readouterr().err == (
        f"warning: no report/index.html in /data/w/output{hint}; serving the directory anyway\n"
    )
    assert "argv" in captured


@pytest.mark.parametrize(
    ("index", "url"),
    [(True, "http://127.0.0.1:9111/report/index.html"), (False, "http://127.0.0.1:9111/")],
)
def test_the_browser_lands_on_the_report_index(monkeypatch, capsys, index, url):
    """The index is `report/index.html` in the output layout, not the served
    root; without one, the directory listing is the landing page."""
    captured: dict = {}
    _stub_serve(monkeypatch, captured, probe_out=_probe_json(index=index))
    monkeypatch.setattr(client, "_open_when_ready", lambda u: captured.setdefault("opened", u))
    _serve(open_browser=True)
    assert f"\n  {url}\n" in capsys.readouterr().out
    assert captured["opened"] == url


def test_an_overlong_socket_path_is_refused_before_the_tunnel(monkeypatch):
    """`sockaddr_un` holds ~107 bytes. Without this check the failure is an
    `OSError: AF_UNIX path too long` on the remote's stderr, after ssh has
    bound the local port and a browser tab is open on it."""
    captured: dict = {}
    deep = "/nfs/homes/institution/department/research-group/" + "x" * 60 + "/.app/sockets"
    _stub_serve(monkeypatch, captured, probe_out=_probe_json(sock_dir=deep))
    with pytest.raises(click.ClickException, match="unix socket allows"):
        _serve()
    assert "argv" not in captured, "must not have started ssh"


@pytest.mark.parametrize(
    ("command", "message"),
    [
        ("", "the CARTA command is empty; it must name the CARTA backend to run"),
        ("carta 'unclosed", "the CARTA command is not a valid command line: No closing quotation"),
    ],
)
def test_an_unusable_carta_command_is_refused_before_anything_runs(monkeypatch, command, message):
    captured: dict = {}
    _stub_serve(monkeypatch, captured)
    with pytest.raises(click.ClickException) as raised:
        _serve(carta=True, carta_command=command)
    assert raised.value.message == message
    assert captured == {}, "neither the probe nor the session may run"


# -- CARTA beside the report ------------------------------------------------


def _stub_carta(monkeypatch, captured: dict, *, probe_out=None):
    _stub_serve(
        monkeypatch,
        captured,
        probe_out=probe_out if probe_out is not None else _probe_json(ports=(34568,), carta=True),
    )


def test_carta_forwards_a_second_port_and_runs_the_helper(monkeypatch):
    captured: dict = {}
    _stub_carta(monkeypatch, captured)
    _serve(carta=True, carta_port=9112)
    argv = captured["argv"]
    forwarded = _forwarded(argv)
    assert forwarded[0].startswith(f"9111:{_SOCKETS}/report-")  # report
    assert forwarded[1] == "9112:127.0.0.1:34568"  # carta
    assert "base64.b64decode" in argv[-1]
    args = _helper_args(argv)
    assert args[2:] == ["34568", "http://127.0.0.1:9112", "carta_backend", "app"]
    assert _helper_args(captured["probe"])[2:4] == ["1", "carta_backend"]


def test_the_helper_carries_the_real_module_source(monkeypatch):
    """base64'd rather than inlined, so the program stays lintable in-repo."""
    captured: dict = {}
    _stub_carta(monkeypatch, captured)
    _serve(carta=True, carta_port=9112)
    serve_py = Path(client.__file__).with_name("serve.py").read_bytes()
    for command in (captured["probe"][-1], captured["argv"][-1]):
        blob = command.split('b64decode("')[1].split('")')[0]
        assert base64.b64decode(blob) == serve_py


@pytest.mark.parametrize("hint", ["", _HINTS["carta_hint"]])
def test_a_remote_without_carta_degrades_to_the_plain_report(monkeypatch, capsys, hint):
    captured: dict = {}
    _stub_carta(monkeypatch, captured, probe_out=_probe_json(ports=(34568,), carta=False))
    _serve(carta=True, carta_port=9112, carta_hint=hint)
    assert capsys.readouterr().err == (
        "warning: 'carta_backend' not found on kudu -- serving the report without a CARTA "
        f"button{hint}\n"
    )
    argv = captured["argv"]
    assert "9112:127.0.0.1:34568" not in argv
    assert _helper_args(argv)[2:] == ["0", "", "", "app"]  # no CARTA passed through


def test_without_carta_only_one_port_is_asked_for(monkeypatch):
    captured: dict = {}
    _stub_carta(monkeypatch, captured, probe_out=_probe_json())
    _serve()
    assert len(_forwarded(captured["argv"])) == 1
    assert _helper_args(captured["probe"])[2] == "0"


def test_free_ports_are_distinct():
    ports = client._free_local_ports(3)
    assert len(set(ports)) == 3


@pytest.mark.parametrize("hint", ["", _HINTS["port_hint"]])
def test_the_report_and_carta_cannot_share_a_local_port(monkeypatch, hint):
    captured: dict = {}
    _stub_carta(monkeypatch, captured)
    with pytest.raises(click.ClickException) as raised:
        _serve(carta=True, port=9111, carta_port=9111, port_hint=hint)
    assert raised.value.message == f"the report and CARTA cannot share local port 9111{hint}"
    assert "argv" not in captured, "must not have started ssh"


# -- opening the browser ----------------------------------------------------


def _open_and_join(monkeypatch, url: str, deadline: float) -> list[str]:
    """Run `_open_when_ready` and wait for its thread to finish; return the
    URLs it opened."""
    opened: list[str] = []
    monkeypatch.setattr(client.webbrowser, "open", opened.append)
    before = set(threading.enumerate())
    client._open_when_ready(url, deadline=deadline)
    (waiter,) = set(threading.enumerate()) - before
    waiter.join(timeout=deadline + 10)
    assert not waiter.is_alive(), "the waiting thread outlived its deadline"
    return opened


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass


def test_the_browser_opens_once_the_server_answers(tree, monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), partial(_QuietHandler, directory=str(tree)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/"
        assert _open_and_join(monkeypatch, url, deadline=10) == [url]
    finally:
        server.shutdown()
        server.server_close()


def test_the_browser_never_opens_when_nothing_answers(monkeypatch):
    (port,) = client._free_local_ports(1)
    assert _open_and_join(monkeypatch, f"http://127.0.0.1:{port}/", deadline=0.5) == []


# -- through a real shell ----------------------------------------------------


def _stand_ins(bin_dir: Path) -> None:
    """`ssh` that runs its command under `sh -c`, as a login shell would,
    and `python3` that is this interpreter."""
    bin_dir.mkdir()
    ssh = bin_dir / "ssh"
    ssh.write_text(
        "#!/bin/sh\n"
        "# drop ssh's options, then '--' and the host\n"
        'while [ "$1" != "--" ]; do shift; done\n'
        "shift 2\n"
        'exec sh -c "$1"\n'
    )
    python3 = bin_dir / "python3"
    python3.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n')
    for script in (ssh, python3):
        script.chmod(0o755)


def test_the_probe_round_trip_works_through_a_shell(tree, tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    _stand_ins(bin_dir)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(home))

    (tree / "report").mkdir()
    (tree / "report" / "index.html").write_text("<html></html>")
    probe = client._probe_remote(
        "somehost",
        str(tree),
        index="report/index.html",
        socket_dir="~/.app/sockets",
        ports=1,
        carta_name="python3",
    )

    sockets = home / ".app" / "sockets"
    assert probe.has_index is True
    assert probe.sock_dir == str(sockets)
    assert len(probe.ports) == 1
    assert probe.carta_available is True
    assert stat.S_IMODE(os.stat(sockets).st_mode) == 0o700


def test_what_the_client_sends_serves_the_report(tree, tmp_path, short_tmp, monkeypatch, unix_http):
    """The session command, run as the remote login shell would run it."""
    captured: dict = {}
    _stub_serve(monkeypatch, captured, probe_out=_probe_json(sock_dir=str(short_tmp)))
    client.serve_report(
        "kudu", str(tree), socket_dir=str(short_tmp), app_name="app", open_browser=False
    )
    monkeypatch.undo()  # the real subprocess again

    bin_dir = tmp_path / "bin"
    _stand_ins(bin_dir)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    sock = Path(_forwarded(captured["argv"])[0].split(":", 1)[1])
    proc = subprocess.Popen(
        ["sh", "-c", captured["argv"][-1]],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
    )
    try:
        for _ in range(100):
            if sock.exists() or proc.poll() is not None:
                break
            time.sleep(0.1)
        assert sock.exists(), "the server never made its socket"
        response, body = unix_http(str(sock)).request("GET", "/")
        assert response.status == 200
        assert body == (tree / "index.html").read_bytes()

        proc.stdin.close()
        assert proc.wait(timeout=30) == 0
        assert not sock.exists()
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            proc.wait(timeout=30)

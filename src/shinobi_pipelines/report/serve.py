"""The report server: the remote half of `client.serve_report`.

Serves a directory of generated HTML over a **Unix-domain socket**, and on
request also runs a CARTA backend over the same tree and injects a CARTA
button into every page. Started over ssh by `client.serve_report`, which
forwards a local TCP port to the socket (and a second one to CARTA).

**Why a socket and not a loopback port.** The report tree is a reduction in
progress, and on a shared cluster node it is typically group-restricted on
disk. A server on `127.0.0.1` hands it to *every account on that host* --
loopback restricts by machine, not by user -- which both bypasses that group
permission and, with CARTA, leaks CARTA's security token out of the page it
is injected into. A Unix socket at mode 0600 is access-controlled by the
kernel at `connect()`, which is the property actually wanted.
`ssh -L <port>:<socket path>` forwards to one (OpenSSH >= 6.7).

A token on a TCP port was the other candidate and is worse: it needs a cookie
to survive the report's relative links, and cookies on `127.0.0.1` are not
port-isolated, so any other local server the browser touches could read it.

**Why the CARTA button is injected here rather than written into the
report.** CARTA mints a fresh security token per launch and prints it in its
banner -- `CARTA is accessible at http://127.0.0.1:3002/?token=<uuid>` -- so
the URL does not exist when the report is rendered. A `/__carta` redirect
endpoint could carry a render-time href instead; what that would not give is
the property this has, that the button exists exactly when it works and never
as a dead link in a report opened off disk.

**Standard library only, and no import of this package.** This runs on the
remote's system `python3`, 3.7 or later (``python3 -c 'exec(...)'`` with this
file's source base64'd into the command), which is not the environment this
library is installed in and need not have anything installed.

**Teardown.** `ssh host <cmd>` allocates no PTY, so nothing signals the
command when the local end goes away: reading stdin to EOF is the liveness
signal. SIGTERM/SIGHUP/SIGINT are trapped as well, because a `finally` alone
does not run when the default disposition kills the interpreter -- which
would leave CARTA behind, the very orphan this design exists to avoid.

**Arguments.** Everything arrives as argv, in one of two modes. The probe,
run first, answers with one JSON line on stdout carrying `directory`,
`index`, `sock_dir`, `sock_dir_error`, `ports` and `carta`:

=====  ==============================================================
Pos    Value
=====  ==============================================================
0      ``--probe``
1      the directory to serve
2      how many free loopback ports to pick (1 with CARTA, else 0)
3      the first word of the CARTA command, or ``''``
4      the socket directory, absolute or starting with ``~``
5      the report's index, relative to the directory
=====  ==============================================================

The session serves until stdin reaches EOF, and prints
``report: serving <directory>`` and, once CARTA announces itself,
``carta: <url>``:

=====  ==============================================================
Pos    Value
=====  ==============================================================
0      the directory to serve
1      the socket path, ``<socket directory>/report-<12 hex>.sock``
2      the remote CARTA port from the probe, or ``0``
3      ``http://127.0.0.1:<local CARTA port>``, or ``''``
4      the CARTA command, or ``''`` for none
5      the application name that prefixes messages on stderr
=====  ==============================================================
"""

from __future__ import annotations

import html
import json
import os
import re
import shlex
import signal
import socket
import subprocess
import sys
import threading
import urllib.parse
from functools import partial
from http.server import HTTPServer, SimpleHTTPRequestHandler
from socketserver import ThreadingMixIn

#: CARTA's startup banner, whose token is the only way in to the frontend.
#: The value is a UUID in CARTA 6, but matched loosely: a token shape this
#: does not recognise costs the whole feature (no button, and a backend held
#: open until the timeout) for no reason.
_CARTA_URL = re.compile(r"""https?://[^\s"']*[?&]token=([^\s"'&]+)""")

#: Signals trapped so teardown runs -- see `main`.
_TRAPPED = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)

#: How long to wait for that banner. CARTA 6 prints it within a second; the
#: ceiling only matters when something is wrong, and the report is already
#: being served by then, so waiting costs nothing but the button.
_CARTA_TIMEOUT = 60.0

_BUTTON = (
    '<a href="{url}" target="_blank" rel="noopener" title="Open this run\'s '
    'output directory in CARTA" style="position:fixed;top:14px;right:14px;'
    "z-index:9999;display:inline-block;padding:.45rem .9rem;border-radius:6px;"
    "font:600 13px/1 -apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,"
    "Helvetica,Arial,sans-serif;text-decoration:none;color:#fff;"
    'background:#1f6feb;box-shadow:0 1px 3px rgba(0,0,0,.35)">CARTA</a>'
)


class UnixHTTPServer(ThreadingMixIn, HTTPServer):
    """`HTTPServer` on an `AF_UNIX` socket, at mode 0600.

    `HTTPServer.server_bind` is bypassed rather than extended: it resolves
    `socket.getfqdn()` and reads a port off the bound address, neither of
    which exists here.
    """

    address_family = socket.AF_UNIX
    daemon_threads = True
    allow_reuse_address = False

    def server_bind(self) -> None:
        path = self.server_address
        try:
            os.unlink(path)  # this session's own path, if anything holds it
        except FileNotFoundError:
            pass
        # umask, not a chmod afterwards: `bind` creates the socket at the
        # inherited mode, so under the usual 022 it is world-readable for the
        # window between the two calls. The chmod stays as the statement of
        # intent, and because a umask of 0 would not be honoured everywhere.
        previous = os.umask(0o077)
        try:
            socket.socket.bind(self.socket, path)
        finally:
            os.umask(previous)
        os.chmod(path, 0o600)
        self.server_name, self.server_port = "localhost", 0


def reap_stale_sockets(directory: str) -> list[str]:
    """Remove `report-*.sock` in `directory` that nothing is listening on,
    and return what went.

    Every session picks its own random path, so nothing else ever collides
    with one -- which also means a helper that is SIGKILLed leaves its socket
    behind with no one to clean it up, forever. A socket whose server is gone
    refuses `connect`, and that is the test used: a live session's socket
    accepts, and is left alone.
    """
    removed = []
    try:
        names = os.listdir(directory)
    except OSError:
        return removed
    for name in names:
        if not (name.startswith("report-") and name.endswith(".sock")):
            continue
        path = os.path.join(directory, name)
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.settimeout(0.5)
        try:
            probe.connect(path)
        except OSError:
            try:
                os.unlink(path)
                removed.append(path)
            except OSError:
                pass
        finally:
            probe.close()
    return removed


class ReportHandler(SimpleHTTPRequestHandler):
    """`SimpleHTTPRequestHandler` that injects `button` into HTML on the way
    out. Read at request time off the class, so a button that only becomes
    known once CARTA announces itself appears without restarting anything.
    """

    button = ""

    def do_GET(self) -> None:  # noqa: N802 -- BaseHTTPRequestHandler's spelling
        self._respond(write_body=True)

    def do_HEAD(self) -> None:  # noqa: N802
        # Overridden with GET: the base class would answer with the file's
        # own length, which is not the length GET sends once a button has
        # been injected.
        self._respond(write_body=False)

    def _respond(self, *, write_body: bool) -> None:
        body = self._injected_html()
        if body is None:
            super().do_GET() if write_body else super().do_HEAD()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if write_body:
            self.wfile.write(body)

    def _injected_html(self) -> bytes | None:
        """The page this request is for with the button in it, or None when
        the base class should handle the request unchanged."""
        if not self.button:
            return None
        # `self.path` carries the query string; `translate_path` drops it,
        # so the directory test has to as well or a link with `?...` on it
        # silently loses the button.
        url_path = urllib.parse.urlsplit(self.path).path
        path = self.translate_path(self.path)
        if url_path.endswith("/") and os.path.isdir(path):
            # Only when the URL already ends in '/': serving a directory's
            # index without one would resolve the page's relative links
            # against the parent, which is why the base class redirects.
            path = os.path.join(path, "index.html")
        if not (path.endswith(".html") and os.path.isfile(path)):
            return None
        try:
            with open(path, "rb") as handle:
                return _inject(handle.read(), self.button)
        except OSError:
            return None

    def log_message(self, fmt: str, *args: object) -> None:
        """Quiet: this process's stdout is an ssh channel the operator is
        reading, not a web server's access log."""


def _carta_timeout() -> float:
    """`_CARTA_TIMEOUT`, overridable by `SHINOBI_PIPELINES_CARTA_TIMEOUT` so a
    test can exercise the give-up path in seconds rather than a minute."""
    try:
        return float(os.environ.get("SHINOBI_PIPELINES_CARTA_TIMEOUT", "") or _CARTA_TIMEOUT)
    except ValueError:
        return _CARTA_TIMEOUT


def _inject(body: bytes, button: str) -> bytes:
    """Put `button` into an HTML document, before `</body>` when there is one
    and at the end when there is not."""
    marker = body.lower().rfind(b"</body>")
    blob = button.encode("utf-8")
    return body[:marker] + blob + body[marker:] if marker >= 0 else body + blob


def start_carta(command: str, port: int, directory: str, app_name: str) -> subprocess.Popen | None:
    """Launch a CARTA backend over `directory`, or None if it will not start.

    The caller owns the returned process either way -- including when the
    banner never arrives, which is why the failure path hands back a live
    process to be torn down rather than terminating it here and returning
    None. Doing the latter left a CARTA that ignores SIGTERM running for the
    life of the session.

    Bound to 127.0.0.1 and started `--read_only_mode` deliberately, though
    neither is the confinement: that is `--top_level_folder`, and the socket
    the report is served on is what keeps the token that opens this out of
    other accounts' reach.
    """
    argv = [
        *shlex.split(command),
        "--no_browser",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--read_only_mode",
        "--top_level_folder",
        directory,
        directory,
    ]
    try:
        return subprocess.Popen(  # noqa: S603 -- argv, and `command` is the operator's own
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            cwd=directory,
        )
    except OSError as exc:
        print(f"{app_name}: could not start CARTA ({command}): {exc}", file=sys.stderr, flush=True)
        return None


def await_token(proc: subprocess.Popen, timeout: float = _CARTA_TIMEOUT) -> str | None:
    """CARTA's security token, read off its banner. None on timeout or exit.

    Keeps draining stdout afterwards, in a daemon thread: a backend whose
    pipe fills up blocks, and CARTA logs steadily once a client connects.
    """
    found: list[str] = []
    seen = threading.Event()

    def drain() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            match = _CARTA_URL.search(line)
            if match and not found:
                found.append(match.group(1))
                seen.set()
        seen.set()  # EOF: CARTA exited, stop waiting

    threading.Thread(target=drain, daemon=True).start()
    seen.wait(timeout)
    return found[0] if found else None


def _terminate(proc: subprocess.Popen | None, timeout: float = 10.0) -> None:
    """SIGTERM, then SIGKILL if it is still there. Used by every exit path."""
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def probe(directory: str, ports: int, carta_name: str, socket_dir: str, index: str) -> dict:
    """Everything `client.serve_report` needs to know about this host,
    as one JSON-able dict. Run over ssh before the session proper.

    Python rather than the shell one-liner this replaced, for two reasons
    beyond taste. `ssh host <cmd>` hands the command to the account's *login*
    shell, and the old probe's `d=$HOME/...` and `|| {{ ... }}` are POSIX-sh
    syntax that a csh or fish account cannot run -- so serving a report
    failed there before reaching anything else. And the socket directory's
    0700 mode is load-bearing (it is what makes the socket unreachable during
    the window `bind` opens), which is not something to leave in an untestable
    string.
    """
    result = {
        "directory": os.path.isdir(directory),
        "index": os.path.isfile(os.path.join(directory, index)),
        "sock_dir": "",
        "sock_dir_error": "",
        "ports": [],
        "carta": False,
    }
    if not result["directory"]:
        return result

    sock_dir = os.path.expanduser(socket_dir)
    try:
        os.makedirs(sock_dir, exist_ok=True)
        # Unconditionally, not only on creation: an inherited directory with a
        # looser mode is exactly the case worth repairing.
        os.chmod(sock_dir, 0o700)
        result["sock_dir"] = sock_dir
    except OSError as exc:  # a read-only or full $HOME, an NFS mount refusing
        result["sock_dir_error"] = str(exc)

    if carta_name:
        from shutil import which

        result["carta"] = which(carta_name) is not None

    held = [socket.socket() for _ in range(ports)]
    try:
        for sock in held:
            sock.bind(("127.0.0.1", 0))
        result["ports"] = [sock.getsockname()[1] for sock in held]
    finally:
        for sock in held:
            sock.close()
    return result


def main(argv: list[str]) -> int:
    if argv and argv[0] == "--probe":
        directory, ports, carta_name, socket_dir, index = argv[1:6]
        print(json.dumps(probe(directory, int(ports), carta_name, socket_dir, index)), flush=True)
        return 0

    directory, sock_path, carta_port, carta_base, carta_command, app_name = argv
    server: UnixHTTPServer | None = None
    carta: subprocess.Popen | None = None

    def bail(signum: int, _frame: object) -> None:
        # Ignore the rest before unwinding. Teardown spends up to ten seconds
        # in `_terminate`'s wait, and a second signal landing in there --
        # systemd's TERM/wait/KILL, or a second Ctrl-C -- would raise straight
        # back out of the `finally` and orphan the backend it was killing.
        for other in _TRAPPED:
            signal.signal(other, signal.SIG_IGN)
        raise SystemExit(128 + signum)

    # Installed before anything is started, so a signal arriving while CARTA
    # is coming up still runs the teardown below. A `finally` alone does not:
    # the default disposition for SIGTERM/SIGHUP kills the interpreter without
    # unwinding, which is how the first version of this leaked a backend.
    for sig in _TRAPPED:
        signal.signal(sig, bail)

    try:
        reap_stale_sockets(os.path.dirname(sock_path) or ".")
        server = UnixHTTPServer(sock_path, partial(ReportHandler, directory=directory))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print(f"report: serving {directory}", flush=True)

        # Started only after the report is up. Blocking on CARTA first left
        # the report unreachable for as long as the banner took -- up to the
        # whole timeout -- while ssh's forward was already accepting
        # connections, so a browser got a reset rather than anything it would
        # retry. The button is picked up per request, so it simply appears.
        if carta_command:
            carta = start_carta(carta_command, int(carta_port), directory, app_name)
            if carta is not None:
                token = await_token(carta, _carta_timeout())
                if token:
                    url = f"{carta_base.rstrip('/')}/?token={token}"
                    ReportHandler.button = _BUTTON.format(url=html.escape(url, quote=True))
                    print(f"carta: {url}", flush=True)
                else:
                    print(
                        f"{app_name}: CARTA did not report a token; "
                        "serving the report without a button",
                        file=sys.stderr,
                        flush=True,
                    )

        sys.stdin.read()  # returns when ssh closes the channel
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        try:
            os.unlink(sock_path)
        except OSError:
            pass
        _terminate(carta)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

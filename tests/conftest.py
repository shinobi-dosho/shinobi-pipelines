"""Fixtures shared by the report tests."""

from __future__ import annotations

import http.client
import shutil
import socket
import struct
import tempfile
import zlib
from pathlib import Path

import pytest


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """A rendered report: an index, a section page and a plot."""
    (tmp_path / "index.html").write_text("<html><body><h1>report</h1></body></html>")
    (tmp_path / "sec").mkdir()
    (tmp_path / "sec" / "sec-report.html").write_text("<html><body>section</body></html>")
    (tmp_path / "plot.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    return tmp_path


@pytest.fixture
def png() -> bytes:
    """A real PNG: one grey pixel."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = struct.pack(">I", zlib.crc32(kind + data))
        return struct.pack(">I", len(data)) + kind + data + crc

    header = struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b"\x00\x80"))
        + chunk(b"IEND", b"")
    )


@pytest.fixture
def short_tmp() -> Path:
    """A fresh directory directly under `/tmp`, for Unix sockets.

    `sun_path` holds 107 bytes, and pytest's `tmp_path` (under `$TMPDIR`,
    named after the test) can run past that.
    """
    path = Path(tempfile.mkdtemp(prefix="sp-", dir="/tmp"))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


class _Client:
    """Minimal HTTP over a Unix socket -- `http.client` with the connect
    swapped, since nothing in the stdlib speaks AF_UNIX and HTTP together."""

    def __init__(self, path: str):
        self.path = path

    def request(self, method: str, url: str):
        conn = http.client.HTTPConnection("localhost")
        conn.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        conn.sock.connect(self.path)
        conn.request(method, url)
        response = conn.getresponse()
        body = response.read()
        conn.close()
        return response, body


@pytest.fixture
def unix_http():
    """`_Client`: `unix_http(path).request(method, url)` returns the response
    and its body."""
    return _Client

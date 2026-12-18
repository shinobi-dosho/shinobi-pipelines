"""`report.render` -- the report tree it writes, and links that work from
both places a page can be opened.

Trees are built from the literal paths in docs/layout.md.
"""

from __future__ import annotations

import json
import os
import re
import threading
import urllib.parse
from functools import partial
from html.parser import HTMLParser
from pathlib import Path

import pytest

from shinobi_pipelines.report import render, serve
from shinobi_pipelines.report.collect import Panel, Product

PLOT = "obs1-flag-ms_obs1_cal-a b#1.png"


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs):
        self.links.extend(value for name, value in attrs if name in ("href", "src"))


def _links(page: Path | bytes) -> list[str]:
    parser = _Links()
    parser.feed(page.decode() if isinstance(page, bytes) else page.read_text(encoding="utf-8"))
    return parser.links


@pytest.fixture
def out(tmp_path: Path, png: bytes) -> Path:
    """Three sections, one of them empty. A plot is named with a space and a
    `#`, which a link has to encode."""
    (tmp_path / "flag/plots").mkdir(parents=True)
    (tmp_path / "flag/plots" / PLOT).write_bytes(png)
    (tmp_path / "flag/plots/obs1-flag-ms_obs1_cal-waterfall.html").write_text("<p>w</p>")
    (tmp_path / "flag/obs1-flag-ms_obs1_cal-summary.json").write_text("{}")
    (tmp_path / "prep").mkdir()
    (tmp_path / "selfcal").mkdir()
    (tmp_path / "selfcal/obs1-selfcal-cycle_01-MFS-image.fits").write_text("f")
    (tmp_path / "selfcal/obs1-selfcal-callib.txt").write_text("caltable")
    return tmp_path


def test_the_report_tree(out):
    index = render.write_report(out, ["selfcal", "prep", "flag"], prefix="obs1", title="run")

    assert index == out / "report/index.html"
    assert sorted(path.name for path in (out / "report").iterdir()) == [
        "flag.html",
        "index.html",
        "selfcal.html",
    ]
    assert os.readlink(out / "flag/flag-report.html") == "../report/flag.html"
    assert not (out / "prep/prep-report.html").exists()
    text = index.read_text(encoding="utf-8")
    assert re.findall(r"<tr><td>(?:<a [^>]*>)?([^<]+)", text) == ["selfcal", "prep", "flag"]
    assert _links(index) == ["../report/selfcal.html", "../report/flag.html"]
    assert "2 of 3 sections produced output" in text


def test_every_link_resolves_the_same_from_both_places(out):
    render.write_report(out, ["flag", "selfcal"], prefix="obs1", title="run")

    for section in ("flag", "selfcal"):
        links = _links(out / "report" / f"{section}.html")
        assert links, section
        for link in links:
            assert link.startswith("../"), link
            target = urllib.parse.unquote(link)
            via_report = (out / "report" / target).resolve()
            via_link = (out / section / target).resolve()
            assert via_report == via_link, link
            assert via_report.is_file(), link
    assert "../flag/plots/obs1-flag-ms_obs1_cal-a%20b%231.png" in _links(out / "report/flag.html")


def test_names_are_escaped_in_text_and_encoded_in_links(tmp_path):
    (tmp_path / "flag/plots").mkdir(parents=True)
    (tmp_path / "flag/plots/obs1-flag-<hack>.png").write_bytes(b"x")

    render.write_report(tmp_path, ["flag"], prefix="obs1", title="run")

    page = (tmp_path / "report/flag.html").read_text(encoding="utf-8")
    assert "<hack>" not in page
    assert "&lt;hack&gt;" in page
    assert "src='../flag/plots/obs1-flag-%3Chack%3E.png'" in page


def test_no_sections_means_every_section_found(out):
    (out / "logs-20261215T180000Z").mkdir()

    index = render.write_report(out, [], prefix="obs1", title="run")

    text = index.read_text(encoding="utf-8")
    assert re.findall(r"<tr><td>(?:<a [^>]*>)?([^<]+)", text) == ["flag", "prep", "selfcal"]


def test_rendering_again_replaces_the_link(out):
    # A page left by a report that wrote it into the section directory.
    (out / "flag/flag-report.html").write_text("old page")

    render.write_report(out, ["flag"], prefix="obs1", title="run")
    render.write_report(out, ["flag"], prefix="obs1", title="run")

    link = out / "flag/flag-report.html"
    assert link.is_symlink()
    assert link.read_text(encoding="utf-8") == (out / "report/flag.html").read_text(
        encoding="utf-8"
    )


def test_the_link_resolves_when_the_section_directory_is_a_symlink(tmp_path, png):
    (tmp_path / "data/flag/plots").mkdir(parents=True)
    (tmp_path / "data/flag/plots/obs1-flag-summary.png").write_bytes(png)
    out = tmp_path / "out"
    out.mkdir()
    (out / "flag").symlink_to(tmp_path / "data/flag")

    render.write_report(out, ["flag"], prefix="obs1", title="run")

    link = tmp_path / "data/flag/flag-report.html"
    assert link.is_symlink()
    assert link.resolve() == (out / "report/flag.html").resolve()


@pytest.mark.parametrize("section", ["selfcal", "prep"])
def test_a_directory_at_the_link_path_is_refused_before_anything_is_written(out, section):
    # `selfcal` has a page to write, `prep` is empty and would be cleaned up.
    (out / section / f"{section}-report.html").mkdir()

    with pytest.raises(FileExistsError, match=f"{section}-report.html"):
        render.write_report(out, ["flag", section], prefix="obs1", title="run")

    assert not (out / "report").exists()
    assert not (out / "flag/flag-report.html").is_symlink()


def test_a_section_that_has_emptied_loses_its_page_and_link(out):
    render.write_report(out, ["flag", "selfcal"], prefix="obs1", title="run")
    for path in (out / "selfcal").iterdir():
        path.unlink()

    index = render.write_report(out, ["flag", "selfcal"], prefix="obs1", title="run")

    assert not (out / "report/selfcal.html").exists()
    assert not (out / "selfcal/selfcal-report.html").is_symlink()
    assert (out / "report/flag.html").is_file()
    assert _links(index) == ["../report/flag.html"]
    assert "1 of 2 sections produced output" in index.read_text(encoding="utf-8")


def test_readers_and_a_product_filter_reach_the_page(out):
    (out / "flag/obs1-flag-imagestats.json").write_text(
        json.dumps({"images": [{"name": "obs1-flag-MFS-image.fits", "peak": 0.25}]})
    )
    (out / "flag/obs1-flag-ms_obs1_cal-scratch.fits").write_text("x" * 7)

    def flag_summary(path):
        return Panel("Flag statistics", path.name, rows=[("Flagged", "16.09%")])

    def product_filter(paths):
        fits = [path for path in paths if path.suffix == ".fits"]
        keep = [path for path in paths if path not in fits]
        return keep, [Product(f"{len(fits)} scratch images", "fits", "7 B", None, "scratch")]

    render.write_report(
        out,
        ["flag"],
        prefix="obs1",
        title="run",
        readers=[("-summary.json", flag_summary)],
        product_filter=product_filter,
    )

    page = (out / "report/flag.html").read_text(encoding="utf-8")
    assert "<h4>Flag statistics</h4>" in page
    assert "<dt>Flagged</dt><dd>16.09%</dd>" in page
    assert "<h4>Image statistics</h4>" in page
    assert "<td>obs1-flag-MFS-image.fits</td><td>0.25</td>" in page
    assert "<h3>scratch (1)</h3>" in page
    assert "<td>1 scratch images</td><td>fits</td><td>7 B</td>" in page
    assert "obs1-flag-ms_obs1_cal-scratch.fits" not in page


def test_every_product_heading_has_a_count(tmp_path):
    (tmp_path / "flag").mkdir()
    (tmp_path / "flag/obs1-flag-a.json").write_text("{}")

    render.write_report(tmp_path, ["flag"], prefix="obs1", title="run")

    assert "<h3>products (1)</h3>" in (tmp_path / "report/flag.html").read_text(encoding="utf-8")


def test_the_report_server_serves_the_report(out, png, short_tmp, unix_http):
    """Served from `{output}`, as the server is run: every link on a page
    loads, whether the page was opened through `report/` or the symlink, and
    the CARTA button reaches a page served through the symlink."""
    render.write_report(out, ["flag", "prep"], prefix="obs1", title="run")
    sock = str(short_tmp / "s.sock")
    server = serve.UnixHTTPServer(sock, partial(serve.ReportHandler, directory=str(out)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    client = unix_http(sock)
    try:
        response, body = client.request("GET", "/report/index.html")
        assert response.status == 200
        assert _links(body) == ["../report/flag.html"]
        for url in ("/report/flag.html", "/flag/flag-report.html"):
            response, page = client.request("GET", url)
            assert response.status == 200, url
            for link in _links(page):
                response, body = client.request("GET", urllib.parse.urljoin(url, link))
                assert response.status == 200, (url, link)
        response, body = client.request("GET", urllib.parse.quote(f"/flag/plots/{PLOT}"))
        assert body == png

        serve.ReportHandler.button = "<a id='carta'>CARTA</a>"
        response, page = client.request("GET", "/flag/flag-report.html")
        assert b"id='carta'" in page
    finally:
        serve.ReportHandler.button = ""
        server.shutdown()
        server.server_close()

"""`report.collect` -- what a section's page shows, read from its directory.

Trees are built from the literal paths in docs/layout.md rather than with the
`layout` builders, so these tests pin the contract as well as the reader.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from shinobi_pipelines.report import collect
from shinobi_pipelines.report.collect import Panel, Plot, Product, Table


def _write(path: Path, body: str | bytes = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(body, bytes):
        path.write_bytes(body)
    else:
        path.write_text(body)
    return path


def _flag_summary(path: Path) -> Panel | None:
    """An application's reader, as it would pass one."""
    doc = collect.read_json(path)
    if not isinstance(doc, dict) or "percent" not in doc:
        return None
    return Panel("Flag statistics", path.name, rows=[("Flagged", f"{doc['percent']:.2f}%")])


READERS = [("-summary.json", _flag_summary)]


def test_a_section_is_read_into_plots_panels_and_products(tmp_path, png):
    out = tmp_path
    _write(out / "flag/plots/obs1-flag-ms_obs1_cal-summary.png", png)
    _write(out / "flag/plots/obs1-flag-ms_obs1_cal-waterfall.html", "<html></html>")
    _write(out / "flag/plots/obs1-flag-ms_obs1_cal-notes.txt")  # not a plot
    _write(out / "flag/obs1-flag-ms_obs1_cal-summary.json", '{"percent": 16.094}')
    _write(out / "flag/obs1-flag-ms_obs1_cal-gains.K0/table.dat", "abcd")  # a table directory
    _write(out / "flag/obs1-flag-ms_obs1_cal-image.fits", "f" * 10)
    (out / "flag/flag-report.html").symlink_to("../report/flag.html")

    report = collect.collect_section(out, "flag", "obs1", readers=READERS)

    assert report.directory == out / "flag"
    assert report.plots == [
        Plot(
            name="obs1-flag-ms_obs1_cal-summary.png",
            href="../flag/plots/obs1-flag-ms_obs1_cal-summary.png",
            group="ms obs1_cal",
            label="summary",
            embed=True,
        ),
        Plot(
            name="obs1-flag-ms_obs1_cal-waterfall.html",
            href="../flag/plots/obs1-flag-ms_obs1_cal-waterfall.html",
            group="ms obs1_cal",
            label="waterfall",
            embed=False,
        ),
    ]
    assert report.panels == [
        Panel("Flag statistics", "obs1-flag-ms_obs1_cal-summary.json", rows=[("Flagged", "16.09%")])
    ]
    # Neither plots/ nor the report symlink is a product. A FITS image and a
    # directory get no link, and the directory keeps the term a suffix
    # would have taken off its label.
    assert report.products == [
        Product(
            "obs1-flag-ms_obs1_cal-gains.K0", "directory", "4 B", None, "ms obs1_cal", "gains.K0"
        ),
        Product("obs1-flag-ms_obs1_cal-image.fits", "fits", "10 B", None, "ms obs1_cal", "image"),
        Product(
            "obs1-flag-ms_obs1_cal-summary.json",
            "json",
            "19 B",
            "../flag/obs1-flag-ms_obs1_cal-summary.json",
            "ms obs1_cal",
            "summary",
        ),
    ]
    assert not report.empty


def test_products_are_grouped_by_the_slice_their_tokens_name(tmp_path):
    for name in (
        "obs1-selfcal-gains-manifest.json",
        "obs1-selfcal-field_J0408_6545-ms_obs1_J0410_cal-cycle_00-MFS-image.fits",
        "obs1-selfcal-ms_obs1_J0410_cal-cycle_01-MFS-image.fits",
        "obs1-selfcal-ms_obs1_J0410_cal-cycle_02-MFS-image.fits",
        "obs1-selfcal-ms_obs2_J0410_cal-cycle_01-MFS-image.fits",
    ):
        _write(tmp_path / "selfcal" / name)

    report = collect.collect_section(tmp_path, "selfcal", "obs1")

    assert [(product.group, product.label) for product in report.products] == [
        ("field J0408_6545, ms obs1_J0410_cal, cycle 0", "MFS-image"),
        ("", "gains-manifest"),
        ("ms obs1_J0410_cal, cycle 1", "MFS-image"),
        ("ms obs1_J0410_cal, cycle 2", "MFS-image"),
        ("ms obs2_J0410_cal, cycle 1", "MFS-image"),
    ]


def test_names_outside_the_layout_are_still_listed(tmp_path):
    # `obs1-mosaic_input` starts like the section's stem but is not
    # `obs1-mosaic-` followed by a product.
    _write(tmp_path / "mosaic/notes.txt")
    _write(tmp_path / "mosaic/obs1-mosaic_input/a.fits")
    _write(tmp_path / "mosaic/obs1-mosaic-mosaic_output.fits")

    report = collect.collect_section(tmp_path, "mosaic", "obs1")

    assert [(p.name, p.group, p.label, p.href) for p in report.products] == [
        ("notes.txt", "", "notes.txt", "../mosaic/notes.txt"),
        ("obs1-mosaic-mosaic_output.fits", "", "mosaic_output", None),
        ("obs1-mosaic_input", "", "obs1-mosaic_input", None),
    ]


def test_image_statistics_are_a_built_in_panel(tmp_path):
    # The document the preview step writes.
    doc = {
        "section": "selfcal",
        "previewed": 2,
        "not_previewed": 3,
        "images": [
            {"name": "b.fits", "peak": 1.5, "rms": 0.001, "dynamic_range": 1500.2, "total": 2.25},
            {"name": "a.fits", "error": "no finite pixels"},
        ],
    }
    _write(tmp_path / "selfcal/obs1-selfcal-imagestats.json", json.dumps(doc))

    (panel,) = collect.collect_section(tmp_path, "selfcal", "obs1").panels

    assert panel == Panel(
        "Image statistics",
        "obs1-selfcal-imagestats.json",
        tables=[
            Table(
                ["image", "peak", "rms", "peak/rms", "sum"],
                [
                    ["a.fits", "no finite pixels", "", "", ""],
                    ["b.fits", "1.5", "0.001", "1500", "2.25"],
                ],
                "3 further FITS matched but were not opened (the preview limit)",
            )
        ],
    )


def test_image_statistics_skip_entries_that_say_nothing(tmp_path):
    images = [{"name": "a.fits", "peak": 2, "rms": True}, "bad", 3, None]
    _write(tmp_path / "selfcal/obs1-selfcal-imagestats.json", json.dumps({"images": images}))

    (panel,) = collect.collect_section(tmp_path, "selfcal", "obs1").panels

    # A JSON true is not a number.
    assert panel.tables[0].rows == [["a.fits", "2", "-", "-", "-"]]
    assert panel.tables[0].note == ""


def test_json_nested_too_deeply_gives_no_panel(tmp_path):
    _write(tmp_path / "selfcal/obs1-selfcal-imagestats.json", "[" * 100_000)

    report = collect.collect_section(tmp_path, "selfcal", "obs1")

    assert report.panels == []
    assert [product.name for product in report.products] == ["obs1-selfcal-imagestats.json"]


def test_an_application_reader_comes_first_and_unreadable_files_give_no_panel(tmp_path):
    _write(tmp_path / "selfcal/obs1-selfcal-imagestats.json", '{"images": []}')
    _write(tmp_path / "selfcal/obs1-selfcal-summary.json", "not json {")
    mine = [("-imagestats.json", lambda path: Panel("Mine", path.name)), *READERS]

    report = collect.collect_section(tmp_path, "selfcal", "obs1", readers=mine)

    assert report.panels == [Panel("Mine", "obs1-selfcal-imagestats.json")]
    # The unreadable file is still a product.
    assert "obs1-selfcal-summary.json" in [product.name for product in report.products]


def test_a_text_panel_is_cut_and_says_so(tmp_path):
    reader = collect.text_panel("listobs")
    long = _write(tmp_path / "obsinfo.txt", "\n".join(f"line {n}" for n in range(250)))
    blank = _write(tmp_path / "blank.txt", "  \n\n")

    panel = reader(long)

    lines = panel.text.splitlines()
    assert (panel.title, panel.source) == ("listobs", "obsinfo.txt")
    assert len(lines) == 201
    assert lines[199] == "line 199"
    assert lines[200] == "... 50 more lines in obsinfo.txt"
    assert reader(blank) is None


def test_a_product_filter_drops_and_collapses_rows(tmp_path):
    section = tmp_path / "line"
    for scan in ("scan0005", "scan0015", "full"):
        _write(section / f"p-line-uzeros-{scan}-dirty.fits", "d" * 10)
        _write(section / f"p-line-uzeros-{scan}-image.fits", "i" * 20)
    _write(section / "p-line-uzeros-cells.json", "{}")
    _write(section / "p-line-uzeros-stats.json", "{}")
    _write(section / "plots/p-line-uzeros-scans.png")
    seen = []

    def product_filter(paths):
        seen.extend(paths)
        fits = [path for path in paths if path.suffix == ".fits"]
        keep = [path for path in paths if path not in fits and "-cells" not in path.name]
        size = collect.format_size(sum(path.stat().st_size for path in fits))
        return keep, [Product(f"{len(fits)} uzeros images", "fits", size, None, "uzeros")]

    report = collect.collect_section(tmp_path, "line", "p", product_filter=product_filter)

    assert seen == sorted(seen)
    assert section / "plots" not in seen
    assert [(product.name, product.size) for product in report.products] == [
        ("p-line-uzeros-stats.json", "2 B"),
        ("6 uzeros images", "90 B"),
    ]


def test_a_missing_or_empty_section_is_empty(tmp_path):
    (tmp_path / "prep").mkdir()
    assert collect.collect_section(tmp_path, "prep", "obs1").empty
    assert collect.collect_section(tmp_path, "absent", "obs1").empty


@pytest.mark.parametrize(
    ("section", "prefix"), [("report", "obs1"), ("logs", "obs1"), ("flag", "")]
)
def test_a_section_or_prefix_the_layout_refuses_raises(tmp_path, section, prefix):
    with pytest.raises(ValueError):
        collect.collect_section(tmp_path, section, prefix)


def test_sections_are_found_by_the_layout_rules(tmp_path):
    for name in ("selfcal__2", "flag", "logs-20261215T180000Z", ".shinobi", "report"):
        (tmp_path / name).mkdir()
    (tmp_path / "logs").symlink_to("logs-20261215T180000Z")
    (tmp_path / "alias").symlink_to("flag")
    (tmp_path / "notes.txt").write_text("x")

    assert collect.find_sections(tmp_path) == ["flag", "selfcal__2"]
    assert collect.find_sections(tmp_path / "absent") == []


def test_sizes_read_for_people():
    assert [collect.format_size(n) for n in (90, 1536, 3 * 1024**3)] == ["90 B", "1.5 KB", "3.0 GB"]

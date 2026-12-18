"""The output layout, checked against the names and paths in docs/layout.md."""

from pathlib import Path

import pytest

from shinobi_pipelines import layout


def test_paths_match_the_documented_tree():
    assert layout.section_dir("out", "selfcal__2") == Path("out/selfcal__2")
    assert layout.plots_dir("out", "selfcal__2") == Path("out/selfcal__2/plots")
    assert layout.report_dir("out") == Path("out/report")
    assert layout.report_index("out") == Path("out/report/index.html")
    assert layout.report_page("out", "selfcal__2") == Path("out/report/selfcal__2.html")
    assert layout.report_link("out", "selfcal__2") == Path("out/selfcal__2/selfcal__2-report.html")


def test_report_links_start_from_the_output_and_are_encoded():
    # A page is opened as report/{section}.html or as {section}/{section}-report.html,
    # both one level below the output.
    assert layout.report_href("out", "out/report/index.html") == "../report/index.html"
    assert layout.report_href(Path("out"), Path("out/flag/plots/a b#1.png")) == (
        "../flag/plots/a%20b%231.png"
    )


@pytest.mark.parametrize("target", ["elsewhere/a.png", "/out/a.png", "out/../a.png"])
def test_report_links_outside_the_output_are_refused(target):
    with pytest.raises(ValueError):
        layout.report_href("out", target)


# Each row: prefix, section, product, tokens given, file name, tokens read back.
NAMES = [
    (
        "obs1",
        "transform__2",
        "obsinfo.json",
        {"field": "J0408-6545"},
        "obs1-transform__2-field_J0408_6545-obsinfo.json",
        {"field": "J0408_6545"},
    ),
    (
        "obs1",
        "selfcal",
        "MFS-image.fits",
        {"ms": "/data/msdir/obs1-J0410-cal.ms", "cycle": 2},
        "obs1-selfcal-ms_obs1_J0410_cal-cycle_02-MFS-image.fits",
        {"ms": "obs1_J0410_cal", "cycle": 2},
    ),
    ("obs1", "mosaic", "mosaic_input", {}, "obs1-mosaic-mosaic_input", {}),
    # Both the prefix and the section may contain the separator.
    (
        "gps-1",
        "uzero-flag",
        "image.fits",
        {"cycle": 0},
        "gps-1-uzero-flag-cycle_00-image.fits",
        {"cycle": 0},
    ),
    # An observation name with dots in it keeps them.
    (
        "obs1",
        "prep",
        "flags.json",
        {"field": "J0408+6545", "ms": Path("1234.5678.ms"), "cycle": 100},
        "obs1-prep-field_J0408+6545-ms_1234.5678-cycle_100-flags.json",
        {"field": "J0408+6545", "ms": "1234.5678", "cycle": 100},
    ),
]


@pytest.mark.parametrize(("prefix", "section", "product", "given", "name", "read"), NAMES)
def test_names_are_built_and_parsed(prefix, section, product, given, name, read):
    assert layout.product_name(prefix, section, product, **given) == name
    assert layout.parse_product_name(name, prefix, section) == layout.ProductName(product, **read)


def test_stem_is_what_a_tool_adding_its_own_suffix_needs():
    # wsclean is given the stem and writes "{stem}-MFS-image.fits" itself.
    stem = layout.name_stem("obs1", "selfcal", ms="a.ms", cycle=1)
    parsed = layout.parse_product_name(f"{stem}-MFS-image.fits", "obs1", "selfcal")
    assert parsed == layout.ProductName("MFS-image.fits", ms="a", cycle=1)


@pytest.mark.parametrize(
    "product", ["field_map.fits", "ms_list.txt", "cycle_02", "", "a/b.fits", "-image.fits"]
)
def test_products_that_could_not_be_read_back_are_refused(product):
    with pytest.raises(ValueError, match="product name"):
        layout.product_name("obs1", "selfcal", product)


@pytest.mark.parametrize(
    "name",
    [
        "other-selfcal-image.fits",  # another prefix
        "obs1-selfcal__2-image.fits",  # another section
        "obs1-selfcal-cycle_02",  # no product
        "obs1-selfcal-cycle_02-ms_a-image.fits",  # tokens out of order
        "obs1-selfcal-cycle_01-cycle_02-image.fits",  # a token twice
        "obs1-selfcal-cycle_2-image.fits",  # not padded
        "obs1-selfcal-cycle_best-image.fits",  # not a number
        "obs1-selfcal-field_-image.fits",  # no value
        "obs1-selfcal-field_a b-image.fits",  # not cleaned
    ],
)
def test_names_the_builder_could_not_write_are_refused(name):
    with pytest.raises(ValueError):
        layout.parse_product_name(name, "obs1", "selfcal")


@pytest.mark.parametrize("tokens", [{"field": ""}, {"ms": ""}, {"ms": ".ms"}, {"cycle": -1}])
def test_values_that_name_nothing_are_refused(tokens):
    with pytest.raises(ValueError):
        layout.product_name("obs1", "selfcal", "image.fits", **tokens)


@pytest.mark.parametrize(
    "section", ["report", "index", "logs", "logs-20261215T180000Z", ".shinobi", "", "a/b"]
)
def test_sections_that_clash_with_the_tree_are_refused(section):
    for build in (layout.section_dir, layout.report_page):
        with pytest.raises(ValueError, match="section name"):
            build("out", section)


@pytest.mark.parametrize(
    ("tag", "values", "token"),
    [
        ("field", ["A-1", "B", "A_1"], "field_A_1"),
        ("ms", ["/night1/obs.ms", "/night2/obs.ms"], "ms_obs"),
        ("cycle", [0, 1, 1], "cycle_01"),
    ],
)
def test_slices_that_would_overwrite_each_other_are_refused(tag, values, token):
    with pytest.raises(ValueError, match=token):
        layout.check_distinct(tag, values)


def test_the_naming_version_changes_with_the_names():
    # The run-time naming step takes NAMING_VERSION as an input, so that a
    # change to the names written here re-keys it. If one of these names or
    # paths has to change, bump NAMING_VERSION and change this test with it.
    assert layout.NAMING_VERSION == 1
    assert layout.section_dir("out", "selfcal") == Path("out/selfcal")
    assert layout.plots_dir("out", "selfcal") == Path("out/selfcal/plots")
    assert layout.name_stem("obs1", "selfcal", field="J0408-6545", ms="/d/a.ms", cycle=2) == (
        "obs1-selfcal-field_J0408_6545-ms_a-cycle_02"
    )
    assert layout.name_stem("obs1", "selfcal", field="3C 286+x.1", ms="/d/b.c.ms", cycle=0) == (
        "obs1-selfcal-field_3C_286+x.1-ms_b.c-cycle_00"
    )
    assert layout.product_name("obs1", "selfcal", "image.fits") == "obs1-selfcal-image.fits"


def test_distinct_slices_are_accepted():
    layout.check_distinct("field", ["J0408-6545", "J0408+6545"])

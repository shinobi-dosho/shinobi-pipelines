"""The preview step -- what it leaves in a section for the report to show.

The helpers are tested on their own. The step is run in a real recipe, on
Shinobi's native backend, so its body runs here with the installed numpy and
astropy. One test, marked `container`, runs it in its image instead; it is not
part of an ordinary run (see CONTRIBUTING.md). Trees are built from the literal
paths in docs/layout.md.
"""

from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from pydantic import create_model
from shinobi import Recipe
from shinobi.exceptions import StepError

from shinobi_pipelines.report import collect, preview
from shinobi_pipelines.report.collect import Plot, Table

SECTION = Path("out/selfcal")
STATS = SECTION / "obs1-selfcal-imagestats.json"
IMAGE = "obs1-selfcal-ms_a-cycle_01-MFS-image.fits"
PREVIEW = "obs1-selfcal-ms_a-cycle_01-MFS-image-preview.png"

# With no clipping these scale to themselves, 0 being black and 255 white.
GREYS = np.array([[0, 51, 102], [153, 204, 255]], dtype="float32")
GREYS_FROM_THE_TOP = [[153, 204, 255], [0, 51, 102]]


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    # Shinobi writes its state under the working directory and keeps an
    # ownership registry in ~/.shinobi; keep both inside the test's directory.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SHINOBI_OWNERSHIP_REGISTRY", str(tmp_path / "owners.json"))


def _write_fits(name: str, data: np.ndarray) -> None:
    SECTION.mkdir(parents=True, exist_ok=True)
    fits.PrimaryHDU(data).writeto(SECTION / name, overwrite=True)


def _run(*, call: dict | None = None, **settings):
    """Run the step as an application's recipe does and return its result."""
    recipe = Recipe(
        name="report",
        inputs_model=create_model("Inputs", output=(Path, ...)),
        outputs_model=create_model("Outputs", output=(Path, ...)),
    )
    given = {
        "directories": ["selfcal"],
        "plots": ["selfcal/plots"],
        "stats": ["selfcal/obs1-selfcal-imagestats.json"],
        "kinds": list(preview.PREVIEW_KINDS),
        "exclude": [],
        "limit": 0,
        "size": 900,
        "clip": 0.0,
        **settings,
    }
    recipe.add_step("preview", preview.preview_images, output=recipe.inputs.output, **given)
    recipe.set_output("output", recipe.outputs.preview.output)
    result = recipe(output=Path("out"), **({"backend": "native"} if call is None else call))
    assert result.outputs.output == Path("out")
    return result.sub_results["preview"]


def _stats() -> dict:
    """The statistics document, refusing the NaN and Infinity JSON has no word for."""

    def refuse(constant):
        raise AssertionError(f"{constant} is not JSON")

    return json.loads(STATS.read_text(), parse_constant=refuse)


def _rows(png: bytes) -> list[list[int]]:
    """The pixel rows of an 8-bit greyscale PNG, from the top."""
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    chunks, at = {}, 8
    while at < len(png):
        length, kind = struct.unpack_from(">I4s", png, at)
        body = png[at + 8 : at + 8 + length]
        assert struct.unpack_from(">I", png, at + 8 + length) == (zlib.crc32(kind + body),)
        chunks[kind] = body
        at += 12 + length
    assert list(chunks) == [b"IHDR", b"IDAT", b"IEND"]
    width, height, *form = struct.unpack(">IIBBBBB", chunks[b"IHDR"])
    assert form == [8, 0, 0, 0, 0]
    raw = zlib.decompress(chunks[b"IDAT"])
    assert len(raw) == height * (width + 1)
    lines = [raw[at : at + width + 1] for at in range(0, len(raw), width + 1)]
    assert {line[0] for line in lines} == {0}  # no row is filtered
    return [list(line[1:]) for line in lines]


def _preview_rows(name: str = PREVIEW) -> list[list[int]]:
    return _rows((SECTION / "plots" / name).read_bytes())


def test_a_png_decodes_to_the_rows_it_was_given():
    assert _rows(preview._encode_png([b"\x00\x80\xff", b"\x01\x02\x03"], 3, 2)) == [
        [0, 128, 255],
        [1, 2, 3],
    ]


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("obs1-selfcal-MFS-image.fits", "image"),
        ("obs1-selfcal-0003-residual.fits", "residual"),
        ("obs1-selfcal-MFS-I-model.fits", "model"),
        ("obs1-selfcal-dirty.fits", "dirty"),
        ("obs1-selfcal-psf.fits", "psf"),
        ("obs1-selfcal.app.restored.fits", "image"),
        ("obs1-selfcal.int.restored.fits", "image"),
        ("obs1-selfcal.app.model.fits", "model"),
        ("obs1-selfcal.int.residual.fits", "residual"),
        ("obs1-selfcal.dirty.corr.fits", "dirty"),
        ("obs1-selfcal.dirty.fits", "dirty"),
        ("obs1-selfcal.psf.fits", "psf"),
        # Not images to look at.
        ("obs1-selfcal-imageR.fits", ""),
        ("obs1-selfcal-mask.fits", ""),
        ("obs1-selfcal.residual01.fits", ""),
        ("obs1-selfcal.brutalRestored01.fits", ""),
    ],
)
def test_kinds_are_read_from_wsclean_and_ddfacet_names(name, kind):
    assert preview._classify(name) == kind


@pytest.mark.parametrize(
    ("chosen", "left_out"),
    [
        (["a-MFS-image"], ["a-0000-image", "a-0001-image"]),
        (["a-0000-image", "a-0001-image"], []),
        (["a-cycle_01-image", "a-cycle_02-MFS-image"], []),
        (["a-MFS-dirty", "b.app.restored"], []),
        (["a-0000-psf", "a-0001-psf", "a-MFS-image"], []),
        (["a-0000-Q-image", "a-MFS-I-image"], ["a-0000-I-image"]),
        (["obs-2024-MFS-image"], ["obs-2024-0000-image"]),
        (["obs-2024-selfcal-MFS-image"], ["obs-2024-selfcal-0000-image"]),
    ],
    ids=[
        "channels-of-an-mfs-image",
        "channels-only",
        "another-cycle",
        "ddfacet",
        "another-kind",
        "polarisations",
        "digits-beside-the-channel",
        "digits-in-the-prefix",
    ],
)
def test_only_channels_of_a_wanted_mfs_image_are_left_out(chosen, left_out):
    chosen = [f"{name}.fits" for name in chosen]
    names = [*chosen, *(f"{name}.fits" for name in left_out)]
    # Nothing counts as dropped, since the limit dropped nothing.
    assert preview._select(names, list(preview.PREVIEW_KINDS), [], 0) == (chosen, 0)


def test_the_limit_says_what_it_dropped():
    mfs = ["c1-MFS-image.fits", "c2-MFS-image.fits", "c3-MFS-image.fits"]
    channel = "c1-0000-image.fits"

    assert preview._select([*reversed(mfs), channel], ["image"], [], 2) == (mfs[:2], 1)
    # An MFS image that is not wanted does not stand in for its channels.
    assert preview._select([mfs[0], channel], ["image"], ["-MFS-"], 2) == ([channel], 0)


def test_only_previews_of_images_no_longer_chosen_are_stale():
    existing = ["a-image-preview.png", "b-image-preview.png", "b-image.png", "gains.png"]
    assert preview._stale(existing, ["a-image.fits"]) == ["b-image-preview.png"]


def _check_previews_and_statistics(call: dict):
    # As wsclean writes it, with axes for Stokes and frequency. The pixels that
    # are not numbers do not count, and +inf is drawn white.
    blank = np.array([[np.nan], [np.inf]], dtype="float32")
    _write_fits(IMAGE, np.hstack([GREYS, blank])[None, None])

    result = _run(call=call)

    assert _preview_rows() == [[153, 204, 255, 255], [0, 51, 102, 0]]
    assert _stats() == {
        "previewed": 1,
        "not_previewed": 0,
        "images": [
            {
                "name": IMAGE,
                "kind": "image",
                "peak": 255.0,
                "rms": 1.4826 * 76.5,
                "median": 127.5,
                "total": 765.0,
                "shape": [2, 4],
                "dynamic_range": 255.0 / (1.4826 * 76.5),
            }
        ],
    }
    report = collect.collect_section("out", "selfcal", "obs1")
    (panel,) = report.panels
    assert panel.tables == [
        Table(
            ["image", "peak", "rms", "peak/rms", "sum"], [[IMAGE, "255", "113.4", "2", "765"]], ""
        )
    ]
    assert report.plots == [
        Plot(
            name=PREVIEW,
            href=f"../selfcal/plots/{PREVIEW}",
            group="ms a, cycle 1",
            label="MFS-image-preview",
            embed=True,
        )
    ]
    return result


def test_a_section_gets_previews_and_statistics_the_report_reads():
    _check_previews_and_statistics({"backend": "native"})


@pytest.mark.container
def test_the_step_runs_in_its_image():
    # No backend is named, so the container runtime is the one Shinobi is
    # configured with: apptainer by default, docker in CI.
    step = _check_previews_and_statistics({})
    assert step.containerized
    assert step.image == preview.PREVIEW_IMAGE


def test_a_large_image_is_strided_down_to_the_size():
    data = np.full((4, 6), 7, dtype="float32")
    data[::2, ::2] = GREYS
    _write_fits(IMAGE, data)

    # A stride of 1.5 would fit exactly; it is rounded up, so the preview is
    # smaller than the size and never larger.
    _run(size=4)

    assert _preview_rows() == GREYS_FROM_THE_TOP
    assert _stats()["images"][0]["shape"] == [4, 6]


@pytest.mark.parametrize(
    ("pixels", "clip", "greys", "deviation"),
    [
        # Eleven finite values, so the cut takes exactly the lowest and the highest.
        (
            [-9999, 0, 51, 51, 102, 102, 153, 204, 204, 255, 9999, np.nan, -np.inf],
            10.0,
            [0, 0, 51, 51, 102, 102, 153, 204, 204, 255, 255, 0, 0],
            102,
        ),
        ([7] * 19 + [58, 262], 10.0, [0] * 19 + [51, 255], 0),
        ([7, 7, np.inf], 10.0, [0, 0, 255], 0),
    ],
    ids=["outliers-are-clipped", "mostly-constant", "constant"],
)
def test_outliers_spoil_neither_the_greys_nor_the_noise(pixels, clip, greys, deviation):
    _write_fits(IMAGE, np.array([pixels], dtype="float32"))

    _run(clip=clip)

    assert _preview_rows() == [greys]
    # The noise comes from the median absolute deviation, which outliers do not
    # move. There is no peak over noise to give where it is zero.
    (image,) = _stats()["images"]
    assert image["rms"] == 1.4826 * deviation
    assert ("dynamic_range" in image) == (deviation > 0)


def test_an_image_whose_strided_pixels_are_all_blank_is_black():
    data = np.full((4, 4), np.nan, dtype="float32")
    data[1, 1] = 5  # between the pixels a stride of 2 takes
    _write_fits(IMAGE, data)

    _run(size=2)

    assert _preview_rows() == [[0, 0], [0, 0]]
    (image,) = _stats()["images"]
    assert (image["peak"], image["shape"]) == (5.0, [4, 4])


def test_scaled_integer_images_are_previewed():
    # Stored as integers with BZERO, BSCALE and BLANK, which astropy refuses to
    # read through an explicit memory map. A cube, of which only the first plane
    # is read.
    hdu = fits.PrimaryHDU(np.stack([GREYS, GREYS[::-1]]) * 2 + 10)
    hdu.scale("int16", bscale=2, bzero=10)
    hdu.header["BLANK"] = 204
    SECTION.mkdir(parents=True)
    hdu.writeto(SECTION / IMAGE)

    _run()

    assert _preview_rows() == [[153, 0, 255], [0, 51, 102]]
    (image,) = _stats()["images"]
    assert (image["peak"], image["median"]) == (520.0, 214.0)


@pytest.mark.parametrize(
    ("bad", "error"),
    [
        ("not a FITS file", "OSError: "),
        # What the container sees of a symlink out of its mounts.
        (Path("not-mounted.fits"), "FileNotFoundError: "),
        (
            fits.HDUList([fits.PrimaryHDU(), fits.ImageHDU(GREYS)]),
            "ValueError: no image in the primary HDU",
        ),
        (
            fits.PrimaryHDU(np.arange(10, dtype="float32")),
            "ValueError: the primary HDU has one axis, not an image",
        ),
        (fits.PrimaryHDU(GREYS * np.nan), "ValueError: no finite pixels"),
    ],
    ids=["not-fits", "dangling-link", "empty-primary", "one-axis", "all-nan"],
)
def test_an_image_that_cannot_be_read_is_reported_and_the_rest_are_previewed(bad, error):
    _write_fits(IMAGE, GREYS)
    broken = SECTION / "obs1-selfcal-ms_a-cycle_00-MFS-image.fits"
    if isinstance(bad, str):
        broken.write_text(bad)
    elif isinstance(bad, Path):
        broken.symlink_to(bad)
    else:
        bad.writeto(broken)
    old = SECTION / "plots/obs1-selfcal-ms_a-cycle_00-MFS-image-preview.png"
    old.parent.mkdir()
    old.write_bytes(b"from a run when it could be read")

    _run()

    first, second = _stats()["images"]
    assert first["name"] == broken.name
    assert first["error"].startswith(error)
    assert not old.exists()
    assert second["peak"] == 255.0
    assert _preview_rows() == GREYS_FROM_THE_TOP


def test_only_the_first_plane_of_a_cube_is_used():
    _write_fits(IMAGE, np.stack([GREYS, GREYS * 100]))

    _run()

    assert _preview_rows() == GREYS_FROM_THE_TOP
    (image,) = _stats()["images"]
    assert (image["peak"], image["shape"]) == (255.0, [2, 3])


def test_previews_and_statistics_go_when_their_images_do():
    _write_fits(IMAGE, GREYS)
    _run()
    other = SECTION / "plots/obs1-selfcal-ms_a-gains.png"
    other.write_bytes(b"another step's plot")
    (SECTION / IMAGE).unlink()

    _run()

    assert list((SECTION / "plots").iterdir()) == [other]
    assert not STATS.exists()


def test_a_section_without_a_directory_is_skipped_not_created():
    _write_fits(IMAGE, GREYS)

    _run(
        directories=["flag", "selfcal"],
        plots=["flag/plots", "selfcal/plots"],
        stats=["flag/obs1-flag-imagestats.json", "selfcal/obs1-selfcal-imagestats.json"],
    )

    assert not Path("out/flag").exists()
    assert _stats()["previewed"] == 1


def test_an_output_that_cannot_be_seen_fails_the_step():
    # What the container sees when the output is a symlink out of its mounts.
    Path("out").symlink_to("not-mounted")
    with pytest.raises(StepError, match="output directory out is not there; if it is a symlink"):
        _run()


def test_only_the_kinds_and_names_asked_for_are_previewed():
    for name in (IMAGE, "obs1-selfcal-MFS-dirty.fits", "obs1-selfcal-uzeros-scan0001-image.fits"):
        _write_fits(name, GREYS)

    _run(kinds=["image"], exclude=["-uzeros-"])

    assert [path.name for path in (SECTION / "plots").iterdir()] == [PREVIEW]
    assert [image["name"] for image in _stats()["images"]] == [IMAGE]


def test_the_report_says_how_many_the_limit_dropped():
    for cycle in (1, 2, 3):
        _write_fits(f"obs1-selfcal-ms_a-cycle_0{cycle}-MFS-image.fits", GREYS)
    _write_fits("obs1-selfcal-ms_a-cycle_01-0000-image.fits", GREYS)

    _run(limit=1)

    assert [path.name for path in (SECTION / "plots").iterdir()] == [PREVIEW]
    (panel,) = collect.collect_section("out", "selfcal", "obs1").panels
    assert panel.tables[0].note == (
        "2 further FITS matched but were not opened (the preview limit)"
    )


def test_lists_of_different_lengths_are_refused():
    _write_fits(IMAGE, GREYS)
    with pytest.raises(StepError, match="zip"):
        _run(stats=[])


def test_a_rerun_with_caching_on_reads_the_tree_again(tmp_path):
    call = {"backend": "native", "cache": True, "cache_dir": str(tmp_path / "cache")}
    _write_fits(IMAGE, GREYS)
    _run(call=call)
    _write_fits(IMAGE, GREYS * 2)

    assert not _run(call=call).cached
    assert _stats()["images"][0]["peak"] == 510.0

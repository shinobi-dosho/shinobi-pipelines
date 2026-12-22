"""The report-making steps wired into an application's recipe."""

from __future__ import annotations

import json
import re
import struct
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from pydantic import BaseModel
from shinobi import Recipe, pystep

from shinobi_pipelines.report import render
from shinobi_pipelines.report.collect import Panel
from shinobi_pipelines.report.steps import add_report


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SHINOBI_BACKEND__DEFAULT", "native")
    monkeypatch.setenv("SHINOBI_OWNERSHIP_REGISTRY", str(tmp_path / "owners.json"))


class _Inputs(BaseModel):
    output: Path
    sections: list[str]


class _Outputs(BaseModel):
    index: Path
    output: Path


@pystep(cache=False)
def _given(output: Path, sections: list[str]) -> _Inputs:
    return _Inputs(output=output, sections=sections)


def _summary(path: Path) -> Panel:
    return Panel(title="Application summary", text=path.read_text())


@pystep(cache=True)
def _render(output: Path, sections: list[str], prefix: str, title: str) -> _Outputs:
    index = render.write_report(
        output, sections, prefix=prefix, title=title, readers=[("-summary.txt", _summary)]
    )
    return _Outputs(index=index, output=output)


def _recipe() -> Recipe:
    return Recipe(name="worker", inputs_model=_Inputs, outputs_model=_Outputs)


def _add(recipe: Recipe, **settings):
    index, output = add_report(recipe, _render, prefix="obs1", title="Run report", **settings)
    recipe.set_output("index", index)
    recipe.set_output("output", output)


def _image(root: Path, section: str, kind: str = "image", *, peak: float = 17) -> Path:
    directory = root / section
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"obs1-{section}-MFS-{kind}.fits"
    fits.PrimaryHDU(np.array([[1, 2], [3, peak]], dtype="float32")).writeto(path, overwrite=True)
    return path


def _section_names(index: Path) -> list[str]:
    return re.findall(r"<tr><td>(?:<a [^>]*>)?([^<]+)", index.read_text())


@pytest.mark.parametrize("refs", ["inputs", "outputs"])
def test_late_sections_and_output_are_wired_to_preview_and_render(tmp_path, refs):
    recipe = _recipe()
    if refs == "outputs":
        recipe.add_step(
            "given", _given, output=recipe.inputs.output, sections=recipe.inputs.sections
        )
        source = recipe.outputs.given
    else:
        source = recipe.inputs
    _add(
        recipe,
        output=source.output,
        sections=source.sections,
        name="diagnostics",
        kinds=("image", "dirty"),
        exclude=("-dirty",),
        limit=2,
        size=1,
        clip=0.0,
    )

    root = tmp_path / "late-output" if refs == "inputs" else Path("late-output")
    selected = ["selfcal__2", "missing", "selfcal"]
    _image(root, "selfcal__2")
    _image(root, "selfcal")
    _image(root, "selfcal", "dirty")
    _image(root, "selfcal", "residual")
    _image(root, "unrelated")
    (root / "selfcal/obs1-selfcal-summary.txt").write_text("Application-specific information")

    result = recipe(output=root, sections=selected, backend="native")

    paths = result.sub_results["diagnostics_paths"].outputs
    assert paths.directories == selected
    assert paths.plots == ["selfcal__2/plots", "missing/plots", "selfcal/plots"]
    assert paths.stats == [
        "selfcal__2/obs1-selfcal__2-imagestats.json",
        "missing/obs1-missing-imagestats.json",
        "selfcal/obs1-selfcal-imagestats.json",
    ]
    assert result.outputs.index == root / "report/index.html"
    assert result.outputs.output == root
    assert _section_names(result.outputs.index) == selected
    assert "Run report" in result.outputs.index.read_text()
    for section in ["selfcal__2", "selfcal"]:
        image = f"obs1-{section}-MFS-image"
        png = root / section / "plots" / f"{image}-preview.png"
        assert list(png.parent.iterdir()) == [png]
        assert png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
        assert struct.unpack_from(">II", png.read_bytes(), 16) == (1, 1)
        stats = json.loads((root / section / f"obs1-{section}-imagestats.json").read_text())
        assert [(entry["name"], entry["peak"]) for entry in stats["images"]] == [
            (f"{image}.fits", 17.0)
        ]
        page = (root / "report" / f"{section}.html").read_text()
        assert f"src='../{section}/plots/{png.name}'" in page
        assert "<td>17</td>" in page
    page = (root / "report/selfcal.html").read_text()
    assert "Application summary" in page
    assert "Application-specific information" in page
    assert not (root / "missing").exists()
    assert not (root / "unrelated/plots").exists()
    assert not (root / "report/unrelated.html").exists()


@pytest.mark.parametrize(
    ("kinds", "exclude"),
    [("image", ()), (("image", "dirty"), "-dirty")],
    ids=["single-kind", "single-exclusion"],
)
def test_single_strings_select_whole_image_kinds_and_exclusions(kinds, exclude):
    recipe = _recipe()
    root = Path("out")
    _add(recipe, output=root, sections=["selfcal"], kinds=kinds, exclude=exclude)
    wanted = _image(root, "selfcal")
    _image(root, "selfcal", "dirty")

    recipe(output=root, sections=[], backend="native")

    directory = root / "selfcal"
    assert sorted(path.name for path in (directory / "plots").iterdir()) == [
        f"{wanted.stem}-preview.png"
    ]
    stats = json.loads((directory / "obs1-selfcal-imagestats.json").read_text())
    assert [entry["name"] for entry in stats["images"]] == [wanted.name]


def test_empty_sections_discover_the_tree_when_run():
    recipe = _recipe()
    _add(recipe, output="out", sections=recipe.inputs.sections)
    root = Path("out")
    for section in ["selfcal", "calibrate", "report", "logs", "logs-20261222", ".shinobi"]:
        _image(root, section)
    (root / "alias").symlink_to("selfcal", target_is_directory=True)

    result = recipe(output=root, sections=[], backend="native")

    assert result.sub_results["report_paths"].outputs.directories == ["calibrate", "selfcal"]
    assert _section_names(result.outputs.index) == ["calibrate", "selfcal"]
    for section in ["calibrate", "selfcal"]:
        assert (root / section / f"obs1-{section}-imagestats.json").exists()
    for section in ["report", "logs", "logs-20261222", ".shinobi"]:
        assert not (root / section / "plots").exists()


def test_disabled_preview_renders_without_preview_steps():
    recipe = _recipe()
    root = Path("out")
    _add(
        recipe,
        output=recipe.inputs.output,
        sections=[],
        preview=False,
        kinds="unknown",
        exclude="-dirty",
    )
    _image(root, "selfcal")

    result = recipe(output=root, sections=[], backend="native")

    assert set(result.sub_results) == {"report_render"}
    assert result.outputs.index == root / "report/index.html"
    assert result.outputs.output == root
    assert _section_names(result.outputs.index) == ["selfcal"]
    assert not (root / "selfcal/plots").exists()
    assert not (root / "selfcal/obs1-selfcal-imagestats.json").exists()


@pytest.mark.parametrize("kinds", [("image", "invalid"), "invalid"])
def test_unknown_preview_kinds_are_rejected_before_adding_steps(kinds):
    recipe = _recipe()
    with pytest.raises(ValueError, match="unknown preview kinds: invalid"):
        _add(recipe, output="out", sections=[], kinds=kinds)
    assert recipe.steps == []


def test_rerunning_report_refreshes_discovery_previews_and_render(tmp_path):
    recipe = _recipe()
    root = Path("out")
    _add(recipe, output=root, sections=[])
    image = _image(root, "selfcal")
    options = {
        "output": root,
        "sections": [],
        "backend": "native",
        "cache": True,
        "cache_dir": str(tmp_path / "cache"),
    }
    first = recipe(**options)
    page = root / "report/selfcal.html"
    assert "<td>17</td>" in page.read_text()
    assert _section_names(first.outputs.index) == ["selfcal"]

    _image(root, "selfcal", peak=53)
    _image(root, "another")
    second = recipe(**options)
    assert not any(step.cached for step in second.sub_results.values())
    assert _section_names(second.outputs.index) == ["another", "selfcal"]
    assert "<td>53</td>" in page.read_text()
    assert "<td>17</td>" not in page.read_text()

    image.unlink()
    third = recipe(**options)
    assert not any(step.cached for step in third.sub_results.values())
    assert not (root / "selfcal/obs1-selfcal-imagestats.json").exists()
    assert not list((root / "selfcal/plots").iterdir())
    assert not page.exists()
    assert _render.step.cache is True

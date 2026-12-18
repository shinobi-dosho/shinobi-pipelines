"""The run-time naming step, run in real recipes.

Every test builds a recipe, runs it on Shinobi's native backend in a
temporary directory, and reads the names the step produced.
"""

from __future__ import annotations

import hashlib
import inspect
from pathlib import Path

import pytest
from pydantic import BaseModel, create_model
from shinobi import OutputRef, Recipe, pystep

from shinobi_pipelines import layout
from shinobi_pipelines.layout_rt import add_runtime_names


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    # Shinobi writes its state under the working directory and keeps an
    # ownership registry in ~/.shinobi; keep both inside the test's directory.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SHINOBI_BACKEND__DEFAULT", "native")
    monkeypatch.setenv("SHINOBI_OWNERSHIP_REGISTRY", str(tmp_path / "owners.json"))


class _NoOutputs(BaseModel):
    pass


def _recipe(**inputs):
    model = create_model("Inputs", **{key: (kind, ...) for key, kind in inputs.items()})
    return Recipe(name="worker", inputs_model=model, outputs_model=_NoOutputs)


def test_each_kind_of_name_follows_the_layout():
    recipe = _recipe(ms=Path)
    add_runtime_names(
        recipe,
        "names",
        output="out",
        section="selfcal",
        prefix="obs1",
        ms=recipe.inputs.ms,
        products={"gains": "gains.json"},
        plots={"summary": "summary.png"},
        basenames={"cube": "HI"},
    )
    result = recipe(backend="native", ms=Path("/data/msdir/obs1-J0410-cal.ms"))
    names = result.sub_results["names"].outputs

    assert names.stem == "out/selfcal/obs1-selfcal-ms_obs1_J0410_cal"
    assert names.gains == "out/selfcal/obs1-selfcal-ms_obs1_J0410_cal-gains.json"
    assert names.summary == "out/selfcal/plots/obs1-selfcal-ms_obs1_J0410_cal-summary.png"
    assert names.cube == "obs1-selfcal-ms_obs1_J0410_cal-HI"
    for name, expected in [
        (names.gains, layout.ProductName("gains.json", ms="obs1_J0410_cal")),
        (names.summary, layout.ProductName("summary.png", ms="obs1_J0410_cal")),
        (names.cube, layout.ProductName("HI", ms="obs1_J0410_cal")),
    ]:
        assert layout.parse_product_name(Path(name).name, "obs1", "selfcal") == expected


@pytest.mark.parametrize(
    ("tag", "kind", "values", "tokens"),
    [
        ("field", str, ["J0408-6545", "J0408+6545"], ["field_J0408_6545", "field_J0408+6545"]),
        ("ms", Path, [Path("/night1/obs1.ms"), Path("/night2/obs2.ms")], ["ms_obs1", "ms_obs2"]),
    ],
)
def test_scattered_slices_get_distinct_names(tag, kind, values, tokens):
    worker = Recipe(
        name="transform",
        inputs_model=create_model("WorkerInputs", **{tag: (kind, ...)}),
        outputs_model=create_model("WorkerOutputs", obsinfo=(str, ...)),
    )
    names = add_runtime_names(
        worker,
        "names",
        output="out",
        section="transform",
        prefix="obs1",
        products={"obsinfo": "obsinfo.json"},
        **{tag: worker.inputs(tag)},
    )
    worker.set_output("obsinfo", names.obsinfo)
    outer = _recipe(values=list[kind])
    outer.add_step("transform", worker, scatter=[tag], **{tag: outer.inputs.values})

    result = outer(backend="native", values=values)

    assert result.sub_results["transform"].outputs.obsinfo == [
        f"out/transform/obs1-transform-{token}-obsinfo.json" for token in tokens
    ]


class _Converged(BaseModel):
    done: Path | None = None


@pystep()
def _converge_in_cycle_2(sentinel: str, cycle: int) -> _Converged:
    if cycle == 2:
        Path(sentinel).parent.mkdir(parents=True, exist_ok=True)
        Path(sentinel).touch()
    return _Converged(done=Path(sentinel))


def test_loop_iterations_get_distinct_cycles():
    body = Recipe(
        name="cycle",
        inputs_model=create_model("BodyInputs", ms=(str, ...), cycle=(int, ...)),
        outputs_model=create_model("BodyOutputs", image=(str, ...), done=(Path | None, None)),
    )
    names = add_runtime_names(
        body,
        "names",
        output="out",
        section="selfcal",
        prefix="obs1",
        ms=body.inputs.ms,
        cycle=body.inputs.cycle,
        products={"image": "image.fits", "done": "converged"},
    )
    body.add_step("converge", _converge_in_cycle_2, sentinel=names.done, cycle=body.inputs.cycle)
    body.set_output("image", names.image)
    body.set_output("done", OutputRef(step="converge", field="done"))
    outer = _recipe(ms=str)
    outer.add_loop(
        "selfcal",
        body,
        max_iter=3,
        until="done",
        carry={},
        index_input="cycle",
        ms=outer.inputs.ms,
    )

    result = outer(backend="native", ms="/data/a.ms")

    # Cycle 2 wrote its sentinel, so cycle 3 did not run.
    ran = [result.sub_results[f"selfcal.{k}.names"] for k in (1, 2)]
    assert [names.outputs.image for names in ran] == [
        f"out/selfcal/obs1-selfcal-ms_a-cycle_0{k}-image.fits" for k in (1, 2)
    ]
    assert not any(names.skipped for names in ran)
    assert result.sub_results["selfcal.3.names"].skipped
    assert Path("out/selfcal/obs1-selfcal-ms_a-cycle_02-converged").exists()


def _cached_names(products, cache_dir):
    recipe = _recipe(ms=str)
    add_runtime_names(
        recipe,
        "names",
        output="out",
        section="selfcal",
        prefix="obs1",
        ms=recipe.inputs.ms,
        products=products,
    )
    result = recipe(backend="native", cache=True, cache_dir=str(cache_dir), ms="a.ms")
    return result.sub_results["names"]


def test_a_warm_cache_serves_names_until_they_would_change(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    assert not _cached_names({"image": "image.fits"}, cache).cached
    warm = _cached_names({"image": "image.fits"}, cache)
    assert warm.cached
    assert warm.outputs.image == "out/selfcal/obs1-selfcal-ms_a-image.fits"

    # The names `layout` writes changed, so every name must be built again.
    monkeypatch.setattr(layout, "NAMING_VERSION", 2)
    assert not _cached_names({"image": "image.fits"}, cache).cached

    renamed = _cached_names({"image": "MFS-image.fits"}, cache)
    assert not renamed.cached
    assert renamed.outputs.image == "out/selfcal/obs1-selfcal-ms_a-MFS-image.fits"


@pytest.mark.parametrize("wired", [False, True], ids=["literal", "wired-from-a-path-input"])
def test_the_step_is_keyed_on_the_measurement_sets_path_not_its_contents(tmp_path, wired):
    ms = tmp_path / "data" / "obs1.ms"
    ms.mkdir(parents=True)
    (ms / "table.dat").write_text("rows")

    def run(ms):
        recipe = _recipe(ms=Path) if wired else _recipe()
        add_runtime_names(
            recipe,
            "names",
            output="out",
            section="selfcal",
            prefix="obs1",
            ms=recipe.inputs.ms if wired else ms,
            products={"image": "image.fits"},
        )
        given = {"ms": ms} if wired else {}
        result = recipe(backend="native", cache=True, cache_dir=str(tmp_path / "cache"), **given)
        return result.sub_results["names"]

    assert not run(ms).cached
    (ms / "table.f1").write_text("more rows")
    names = run(ms)
    assert names.cached
    assert names.outputs.image == "out/selfcal/obs1-selfcal-ms_obs1-image.fits"

    # Moved, it is another measurement set, though its name is the same.
    (tmp_path / "moved").mkdir()
    names = run(ms.rename(tmp_path / "moved" / "obs1.ms"))
    assert not names.cached
    assert names.outputs.image == "out/selfcal/obs1-selfcal-ms_obs1-image.fits"


@pytest.mark.parametrize(
    ("given", "message"),
    [
        ({"products": {"map": "field_map.fits"}}, "starts like a 'field' token"),
        ({"section": "report"}, "reserved by the output layout"),
        ({"cycle": -1}, "must not be negative"),
        ({"products": {"image": "image.fits"}, "plots": {"image": "image.png"}}, "more than once"),
        ({"basenames": {"stem": "image"}}, "'stem' is always an output"),
        ({"products": {"a": "x.fits", "b": "x.fits"}}, "'x.fits' is given under two keys"),
        ({"products": {"image": "-image.fits"}}, "starts with '-'"),
        # Each would build a model whose output is missing, shadowed or unreachable.
        ({"products": {"_x": "x.fits"}}, "output key '_x' cannot name an output"),
        ({"plots": {"json": "x.png"}}, "output key 'json' cannot name an output"),
        ({"basenames": {"my-plot": "x"}}, "output key 'my-plot' cannot name an output"),
        ({"products": {"class": "x.fits"}}, "output key 'class' cannot name an output"),
    ],
)
def test_bad_names_are_refused_when_the_recipe_is_built(given, message):
    settings = {"output": "out", "section": "selfcal", "prefix": "obs1", **given}
    recipe = _recipe()
    with pytest.raises(ValueError, match=message):
        add_runtime_names(recipe, "names", **settings)
    assert recipe.steps == []


def test_the_step_body_is_unchanged():
    # Shinobi keys the naming step on the source of its body. If this fails,
    # the edit re-keys the naming step, and every step that reads a name, in
    # every application's cache: revert it, or make it on purpose and say so.
    recipe = _recipe()
    add_runtime_names(recipe, "names", output="out", section="selfcal", prefix="obs1")
    source = inspect.getsource(recipe.steps[0].func)
    assert (
        hashlib.sha256(source.encode()).hexdigest()
        == "0d3c2172e61f95c456189cd98af117dcb1bf4fff745f3ee12d11423e3d0093e4"
    )

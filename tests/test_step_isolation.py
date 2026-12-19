"""Containerised steps live alone (AGENTS.md).

Shinobi ships a containerised step's same-package helpers into the image and
adds them to its cache identity. Every such step here is meant to have none, so
that its module runs where this package is not installed.
"""

from __future__ import annotations

import importlib
import pkgutil

from shinobi import StepRef
from shinobi.source_helpers import resolve_source_helpers

import shinobi_pipelines
from shinobi_pipelines.report.preview import preview_images


def test_no_containerised_step_ships_helpers():
    modules = [
        importlib.import_module(info.name)
        for info in pkgutil.walk_packages(shinobi_pipelines.__path__, "shinobi_pipelines.")
    ]
    steps = [
        value
        for module in modules
        for value in vars(module).values()
        if isinstance(value, StepRef) and value.step.image
    ]

    assert any(step is preview_images for step in steps)
    assert [step.name for step in steps if resolve_source_helpers(step.func)] == []


def test_the_resolver_reports_a_step_that_imports_a_sibling(tmp_path, monkeypatch):
    # Without this, the test above would also pass if the resolver never
    # reported anything.
    package = tmp_path / "not_alone"
    package.mkdir()
    (package / "__init__.py").touch()
    (package / "helper.py").write_text("def double(x):\n    return 2 * x\n")
    (package / "step.py").write_text(
        "import shinobi\n"
        "from not_alone.helper import double\n"
        "\n"
        "@shinobi.pystep(image='image')\n"
        "def twice(x: int) -> None:\n"
        "    double(x)\n"
    )
    monkeypatch.syspath_prepend(tmp_path)

    step = importlib.import_module("not_alone.step").twice

    assert set(resolve_source_helpers(step.func).manifest) == {"not_alone.step", "not_alone.helper"}

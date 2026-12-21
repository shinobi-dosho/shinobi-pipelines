"""Smoke tests.

Deliberately thin. They hold the import-weight properties in AGENTS.md: the
top-level package, the report reader and the renderer import without pulling
in Shinobi or a numeric stack; the report server -- which runs on a remote
host where nothing is installed -- imports nothing beyond the standard library,
not even click by way of `report/__init__.py`; and the preview step, whose
module runs in an image without this package, imports no sibling. See
AGENTS.md, "Tests describe behaviour, not construction".
"""

import subprocess
import sys

import shinobi_pipelines


def test_version_matches_metadata():
    from importlib.metadata import version

    assert shinobi_pipelines.__version__ == version("shinobi-pipelines")


def test_import_is_light():
    # A fresh interpreter, so modules imported by pytest or other tests do not
    # hide a heavy import. `layout` is held to the same: only `layout_rt`
    # brings in Shinobi.
    code = (
        "import sys, shinobi_pipelines, shinobi_pipelines.layout\n"
        "heavy = {'shinobi', 'pydantic', 'numpy', 'astropy', 'matplotlib'} & set(sys.modules)\n"
        "print(sorted(heavy))\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout
    assert out.strip() == "[]"


def test_the_report_reader_and_renderer_are_light():
    # A fresh interpreter, as above. They run in the application's process,
    # in a step that should not wait on a numeric stack to write HTML.
    code = (
        "import sys, shinobi_pipelines.report.collect, shinobi_pipelines.report.render\n"
        "heavy = {'click', 'shinobi', 'pydantic', 'numpy', 'astropy', 'matplotlib'}\n"
        "print(sorted(heavy & set(sys.modules)))\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout
    assert out.strip() == "[]"


def test_the_report_server_imports_no_dependency():
    # A fresh interpreter, as above. click is this package's own dependency,
    # so it would be importable here and only this check would notice.
    code = (
        "import sys, shinobi_pipelines.report.serve\n"
        "heavy = {'click', 'shinobi', 'numpy', 'astropy', 'matplotlib'} & set(sys.modules)\n"
        "print(sorted(heavy))\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout
    assert out.strip() == "[]"


def test_the_preview_step_imports_no_numeric_stack_and_no_sibling():
    # A fresh interpreter, as above. numpy and astropy are in the step's image
    # and not on every host that builds the recipe. click is not checked:
    # Shinobi itself imports it.
    code = (
        "import sys, shinobi_pipelines.report.preview\n"
        "print(sorted({'numpy', 'astropy', 'matplotlib'} & set(sys.modules)))\n"
        "print(sorted(name for name in sys.modules if name.startswith('shinobi_pipelines')))\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout
    assert out.splitlines() == [
        "[]",
        "['shinobi_pipelines', 'shinobi_pipelines.report', 'shinobi_pipelines.report.preview']",
    ]

"""Smoke tests.

Deliberately thin. They hold the import-weight properties in AGENTS.md: the
top-level package, the report reader and the renderer import without pulling
in Shinobi or a numeric stack, and the report server -- which runs on a remote
host where nothing is installed -- imports nothing beyond the standard library,
not even click by way of `report/__init__.py`. See AGENTS.md, "Tests describe
behaviour, not construction".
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

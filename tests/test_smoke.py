"""Smoke tests.

Deliberately thin. They hold one property that matters before any code moves
in: the package imports without pulling in Shinobi or a numeric stack. See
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
    # hide a heavy import.
    code = (
        "import sys, shinobi_pipelines\n"
        "heavy = {'shinobi', 'numpy', 'astropy', 'matplotlib'} & set(sys.modules)\n"
        "print(sorted(heavy))\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout
    assert out.strip() == "[]"

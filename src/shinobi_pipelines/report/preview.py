"""Previews and statistics of a section's FITS images, made in a container.

A browser cannot show a FITS image, so the report needs a picture of each.
``preview_images`` writes a small greyscale PNG of each image into its section's
``plots/`` directory, and the statistics of the section's images into the one JSON
file that `collect` turns into a panel. It takes, for every section at once:

- ``output``, the layout's root directory, which is also the step's output, so that
  the step rendering the report can be wired to run after this one;
- ``directories``, ``plots`` and ``stats``, one entry per section in each: the section's
  directory, its plots directory and its statistics file;
- ``kinds``, the kinds of image to preview, from `PREVIEW_KINDS`;
- ``exclude``, strings that leave out a FITS whose file name contains any of them;
- ``limit``, the most images to preview in a section, with 0 or less for no limit;
- ``size``, the longest edge of a preview in pixels;
- ``clip``, the percentile cut from each end of the pixel values before scaling.

The per-section paths are strings relative to ``output``, on purpose. Shinobi mounts
the parent of every input typed as a path, so ``output`` alone brings in the whole
tree, while a path per section would add a mount for each, and under apptainer a
section that does not exist would then stop the container from starting.

A name ending in ``-preview.png`` in a plots directory belongs to this step. It removes
those whose image is gone or no longer chosen, and the statistics file of a section
with no image left, so the report never shows what an earlier run left behind.

The step is never cached. Its inputs name the tree and not the images in it, so a
cache hit would show the numbers of an earlier run.

This module is alone, importing nothing from this package, because the package is
not installed in the step's image. numpy and astropy come from that image and are
imported where they are used, since the host that builds the recipe need not have
them. The image has no plotting library, so the PNG encoder is written out here.
"""

from __future__ import annotations

import json
import re
import struct
import zlib
from pathlib import Path

import shinobi
from pydantic import BaseModel

__all__ = ["PREVIEW_IMAGE", "PREVIEW_KINDS", "preview_images"]

#: The image the step runs in, chosen because it has numpy and astropy.
PREVIEW_IMAGE = "ghcr.io/shinobi-dosho/breizorro:0.2.0-multiarch1-d0.1.0"

#: The kinds of image the step can preview.
PREVIEW_KINDS = ("image", "residual", "model", "dirty", "psf")

# DDFacet's names for the same kinds. "app" and "int" are the apparent and the
# beam-corrected version of one image. Its per-cycle files ("residual01",
# "mask01") are left out: there are tens in a run, and they would use up the
# limit before the final images.
_DDFACET_KINDS = {
    "app.restored": "image",
    "int.restored": "image",
    "app.model": "model",
    "int.model": "model",
    "app.residual": "residual",
    "int.residual": "residual",
    "dirty.corr": "dirty",
    "dirty": "dirty",
    "psf": "psf",
}

_PREVIEW_SUFFIX = "-preview.png"

# The channel in a wsclean name. The "-" after it is not consumed, so that a
# four-digit part next to another one is found too.
_CHANNEL = re.compile(r"-\d{4}(?=-)")


def _encode_png(rows: list[bytes], width: int, height: int) -> bytes:
    """An 8-bit greyscale PNG of ``rows``, given from the top."""

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = struct.pack(">I", zlib.crc32(tag + data))
        return struct.pack(">I", len(data)) + tag + data + crc

    # The byte before each row says that the row is not filtered.
    raw = b"".join(b"\x00" + row for row in rows)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _classify(name: str) -> str:
    """The kind of image a FITS file's name says it is, or "" for any other."""
    stem = name.removesuffix(".fits")
    for kind in PREVIEW_KINDS:
        if stem.endswith(f"-{kind}"):  # wsclean
            return kind
    for suffix, kind in _DDFACET_KINDS.items():
        if stem.endswith(f".{suffix}"):
            return kind
    return ""


def _select(
    names: list[str], kinds: list[str], exclude: list[str], limit: int
) -> tuple[list[str], int]:
    """The FITS files to preview, and how many more the limit left out."""
    wanted = [
        name
        for name in sorted(names)
        if _classify(name) in kinds and not any(part in name for part in exclude)
    ]

    def has_combined(name: str) -> bool:
        # A prefix may hold four digits too, so each such part is tried.
        return any(
            f"{name[: part.start()]}-MFS{name[part.end() :]}" in wanted
            for part in _CHANNEL.finditer(name)
        )

    # wsclean writes an image per channel ("-0000-") beside the combined one
    # ("-MFS-"). A channel is left out only when its own combined image is wanted.
    candidates = [name for name in wanted if not has_combined(name)]
    chosen = candidates[:limit] if limit > 0 else candidates
    return chosen, len(candidates) - len(chosen)


def _preview_name(fits_name: str) -> str:
    return fits_name.removesuffix(".fits") + _PREVIEW_SUFFIX


def _stale(existing: list[str], chosen: list[str]) -> list[str]:
    """The previews in ``existing`` that are not of a chosen FITS file."""
    current = {_preview_name(name) for name in chosen}
    return [name for name in existing if name.endswith(_PREVIEW_SUFFIX) and name not in current]


def _preview(path: Path, size: int, clip: float) -> tuple[dict, bytes]:
    """The statistics of one FITS image, and its preview as a PNG."""
    import numpy as np
    from astropy.io import fits

    # Not memmap=True, which refuses an image with BZERO, BSCALE or BLANK.
    with fits.open(path) as hdus:
        axes = len(hdus[0].shape)
        if axes == 0:
            raise ValueError("no image in the primary HDU")
        if axes == 1:
            raise ValueError("the primary HDU has one axis, not an image")
        # The first plane only: `.data` would load all of a scaled cube.
        plane = hdus[0].section[(0,) * (axes - 2)]
        # Copied before the file closes.
        data = np.array(plane, dtype="float64")
    finite = data[np.isfinite(data)]
    if finite.size == 0:
        raise ValueError("no finite pixels")

    median = float(np.median(finite))
    # From the median absolute deviation, so that sources do not raise it.
    rms = 1.4826 * float(np.median(np.abs(finite - median)))
    peak = float(finite.max())
    stats = {
        "peak": peak,
        "rms": rms,
        "median": median,
        "total": float(finite.sum()),
        "shape": list(data.shape),
    }
    if rms > 0:
        stats["dynamic_range"] = peak / rms

    # Every nth pixel, with n rounded up so that no edge is longer than size.
    stride = max(1, -(-max(data.shape) // max(size, 1)))
    view = data[::stride, ::stride]
    shown = view[np.isfinite(view)]
    lo, hi = np.percentile(shown, [clip, 100.0 - clip]) if shown.size else (0.0, 1.0)
    if not hi > lo:
        lo, hi = shown.min(), shown.max()
    if not hi > lo:
        hi = lo + 1.0
    filled = np.nan_to_num(view, nan=lo, posinf=hi, neginf=lo)
    scaled = np.clip((filled - lo) / (hi - lo), 0.0, 1.0)
    # FITS counts rows from the bottom, PNG from the top.
    pixels = (scaled * 255.0).astype("uint8")[::-1]
    height, width = pixels.shape
    return stats, _encode_png([row.tobytes() for row in pixels], width, height)


class _PreviewOutputs(BaseModel):
    output: Path


@shinobi.pystep(image=PREVIEW_IMAGE, cache=False)
def preview_images(
    output: Path,
    directories: list[str],
    plots: list[str],
    stats: list[str],
    kinds: list[str],
    exclude: list[str],
    limit: int,
    size: int,
    clip: float,
) -> _PreviewOutputs:
    """Write a preview and the statistics of each section's FITS images."""
    root = Path(output)
    if not root.is_dir():
        # Every section would look missing, and old previews would stay.
        raise NotADirectoryError(
            f"the output directory {root} is not there; if it is a symlink, check that its"
            " target is mounted in the container"
        )
    for directory, plots_path, stats_path in zip(directories, plots, stats, strict=True):
        section, plots_dir, stats_file = root / directory, root / plots_path, root / stats_path
        if not section.is_dir():
            continue
        # Not is_file(), which would pass over a symlink the container cannot
        # follow; opening that one fails, and the failure is reported.
        names = [
            path.name
            for path in section.iterdir()
            if path.name.endswith(".fits") and not path.is_dir()
        ]
        chosen, dropped = _select(names, kinds, exclude, limit)
        if plots_dir.is_dir():
            for name in _stale([path.name for path in plots_dir.iterdir()], chosen):
                (plots_dir / name).unlink()
        if not chosen:
            stats_file.unlink(missing_ok=True)
            continue

        plots_dir.mkdir(parents=True, exist_ok=True)
        images = []
        for name in chosen:
            preview = plots_dir / _preview_name(name)
            try:
                entry, png = _preview(section / name, size, clip)
            except Exception as exc:
                # One bad image must not lose the others, nor keep the preview
                # an earlier run made of it.
                preview.unlink(missing_ok=True)
                images.append({"name": name, "error": f"{type(exc).__name__}: {exc}"})
                continue
            preview.write_bytes(png)
            images.append({"name": name, "kind": _classify(name), **entry})
        document = {"previewed": len(chosen), "not_previewed": dropped, "images": images}
        stats_file.write_text(json.dumps(document, indent=2))
    return _PreviewOutputs(output=root)

"""Reading a section's plots, panels and products for the report.

A section's directory, laid out as in ``docs/layout.md``, is read into a
`SectionReport`: its diagnostics from ``plots/``, a panel for each file a
reader recognises, and a row for every other entry in the directory. Names are
read with `layout.parse_product_name`, so plots and products are grouped by the
slice their tokens name (``field``, ``ms``, ``cycle``).

What a product means is the application's to say. It passes readers, which
turn a file into a panel, and a product filter, which drops or collapses rows.
The one reader built in is for the image statistics the preview step writes.

Standard library only, apart from `layout`: nothing here needs a plotting or
numeric stack, so FITS products are listed rather than opened.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from shinobi_pipelines import layout

__all__ = [
    "IMAGE_STATS",
    "Panel",
    "PanelReader",
    "Plot",
    "Product",
    "ProductFilter",
    "SectionReport",
    "Table",
    "collect_section",
    "find_sections",
    "format_size",
    "read_json",
    "text_panel",
]

#: The product the preview step writes its per-image statistics to, as
#: ``{prefix}-{section}-imagestats.json``. The built-in reader matches it.
IMAGE_STATS = "imagestats.json"

#: Shown inline, in a plot grid.
_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp"}
#: Linked from the plot grid but not embedded (interactive HTML plots, PDFs).
_LINKED_SUFFIXES = {".html", ".htm", ".pdf"}
#: Linked from the product listing, since a browser can show them.
_TEXT_SUFFIXES = {".txt", ".log", ".md"}
#: Lines of a text product a panel shows before it is cut.
_TEXT_LINES = 200


@dataclass
class Table:
    """A headed table in a panel."""

    headers: list[str]
    rows: list[list[str]]
    note: str = ""


@dataclass
class Panel:
    """A block of summary information read from one file: key and value rows,
    tables and verbatim text, any of which may be empty."""

    title: str
    source: str = ""
    rows: list[tuple[str, str]] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)
    text: str = ""


@dataclass
class Plot:
    """A diagnostic in the section's ``plots/`` directory.

    ``href`` is its link from a report page. ``group`` names the slice its
    tokens give, empty when there are none, and ``label`` is the product
    without its extension. An image is embedded; anything else is linked.
    """

    name: str
    href: str
    group: str
    label: str
    embed: bool


@dataclass
class Product:
    """A row in a section's product listing: an entry that is not a plot.

    Grouped and labelled as plots are. ``href`` is None for an entry a
    browser cannot show, such as a FITS image or a directory.
    """

    name: str
    kind: str
    size: str
    href: str | None
    group: str = ""
    label: str = ""


@dataclass
class SectionReport:
    """Everything one section's page shows."""

    section: str
    directory: Path
    panels: list[Panel] = field(default_factory=list)
    plots: list[Plot] = field(default_factory=list)
    products: list[Product] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (self.panels or self.plots or self.products)


#: Turns a file into a panel, or returns None when it has nothing to show.
PanelReader = Callable[[Path], Panel | None]

#: Given a section's sorted product paths, returns the paths to list and extra
#: rows to append after them, such as one row standing for many files.
ProductFilter = Callable[[list[Path]], tuple[list[Path], list[Product]]]


def find_sections(output: str | Path) -> list[str]:
    """The section directories under ``output``, sorted by name.

    Symlinks (such as ``logs``) and names the layout reserves (``report``,
    ``logs*``, dot-directories) are not sections.
    """
    root = Path(output)
    if not root.is_dir():
        return []
    sections = []
    for path in sorted(root.iterdir()):
        if not path.is_dir() or path.is_symlink():
            continue
        try:
            layout.section_dir(root, path.name)
        except ValueError:
            continue
        sections.append(path.name)
    return sections


def collect_section(
    output: str | Path,
    section: str,
    prefix: str,
    *,
    readers: Sequence[tuple[str, PanelReader]] = (),
    product_filter: ProductFilter | None = None,
) -> SectionReport:
    """Read one section's directory into a `SectionReport`.

    ``readers`` pairs a file-name tail, such as ``"-summary.json"``, with the
    reader for files whose name ends in it; the first match wins. The reader
    for `IMAGE_STATS` is tried after them. ``product_filter`` sees the
    product paths once panels have been read.

    Only reads. A missing or empty directory gives an empty report; a section
    name or prefix the layout refuses raises ``ValueError``.
    """
    directory = layout.section_dir(output, section)
    layout.name_stem(prefix, section)
    report = SectionReport(section=section, directory=directory)
    if not directory.is_dir():
        return report

    plots = layout.plots_dir(output, section)
    if plots.is_dir():
        candidates = sorted(
            path
            for path in plots.iterdir()
            if path.is_file() and path.suffix.lower() in (_IMAGE_SUFFIXES | _LINKED_SUFFIXES)
        )
        for path in candidates:
            group, label = _group_and_label(path, prefix, section)
            report.plots.append(
                Plot(
                    name=path.name,
                    href=layout.report_href(output, path),
                    group=group,
                    label=label,
                    embed=path.suffix.lower() in _IMAGE_SUFFIXES,
                )
            )

    report.panels = _panels_for(directory, (*readers, (f"-{IMAGE_STATS}", _image_stats_panel)))

    skipped = {plots, layout.report_link(output, section)}
    product_paths = sorted(path for path in directory.iterdir() if path not in skipped)
    extra: list[Product] = []
    if product_filter is not None:
        product_paths, extra = product_filter(product_paths)

    for path in product_paths:
        linkable = path.is_file() and path.suffix.lower() in (
            _IMAGE_SUFFIXES | _LINKED_SUFFIXES | _TEXT_SUFFIXES | {".json"}
        )
        group, label = _group_and_label(path, prefix, section)
        report.products.append(
            Product(
                name=path.name,
                kind="directory" if path.is_dir() else path.suffix.lstrip(".") or "file",
                size=_human_size(path),
                href=layout.report_href(output, path) if linkable else None,
                group=group,
                label=label,
            )
        )
    report.products.extend(extra)
    return report


def read_json(path: Path) -> Any:
    """The JSON document in ``path``, or None when it cannot be read or parsed."""
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError, RecursionError):
        # RecursionError: nested too deeply for the parser.
        return None


def text_panel(title: str) -> PanelReader:
    """A reader that shows a text product verbatim under ``title``.

    At most 200 lines are shown, with a line saying how many more there are.
    A blank file gives no panel.
    """

    def reader(path: Path) -> Panel | None:
        body = _head(path)
        return Panel(title, path.name, text=body) if body.strip() else None

    return reader


def format_size(total: float) -> str:
    """A byte count for people, such as ``"90 B"`` or ``"1.5 MB"``."""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if total < 1024 or unit == "TB":
            return f"{total:.0f} {unit}" if unit == "B" else f"{total:.1f} {unit}"
        total /= 1024
    return "-"


def _human_size(path: Path) -> str:
    """Size of a file, or of a directory tree (a calibration table is a directory)."""
    try:
        if path.is_dir():
            total = sum(item.stat().st_size for item in path.rglob("*") if item.is_file())
        else:
            total = path.stat().st_size
    except OSError:
        return "-"
    return format_size(total)


def _head(path: Path, limit: int = _TEXT_LINES) -> str:
    """First `limit` lines of a text file, with a marker when it was cut."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    if len(lines) <= limit:
        return "\n".join(lines)
    return "\n".join(lines[:limit] + [f"... {len(lines) - limit} more lines in {path.name}"])


def _group_and_label(path: Path, prefix: str, section: str) -> tuple[str, str]:
    """The slice a name's tokens give, such as ``"ms obs1_cal, cycle 2"``, and
    the product without its extension. A name outside the layout has no
    group and is labelled with itself."""
    try:
        name = layout.parse_product_name(path.name, prefix, section)
    except ValueError:
        return "", path.name
    tokens = name._asdict()
    product = tokens.pop("product")
    group = ", ".join(f"{tag} {value}" for tag, value in tokens.items() if value is not None)
    # A directory keeps its whole name: `Path.stem` would take the term off a
    # calibration table named like ``gains.K0``.
    return group, product if path.is_dir() else Path(product).stem


def _panels_for(directory: Path, readers: Sequence[tuple[str, PanelReader]]) -> list[Panel]:
    panels: list[Panel] = []
    for path in sorted(directory.iterdir()):
        if path.is_dir():
            continue
        for tail, reader in readers:
            if path.name.endswith(tail):
                panel = reader(path)
                if panel is not None:
                    panels.append(panel)
                break
    return panels


def _image_stats_panel(path: Path) -> Panel | None:
    """The per-image statistics the preview step writes.

    Ordered by image name, so a self-calibration's cycles read in sequence:
    peak and total flux rising or falling across the cycles is what says
    whether the loop deepened the model.
    """
    doc = read_json(path)
    if not isinstance(doc, dict) or not isinstance(doc.get("images"), list):
        return None
    panel = Panel("Image statistics", path.name)
    rows = []
    # An entry that is not an object says nothing; it is skipped, not fatal.
    entries = [entry for entry in doc["images"] if isinstance(entry, dict)]
    for entry in sorted(entries, key=lambda item: str(item.get("name", ""))):
        name = str(entry.get("name", "?"))
        if entry.get("error"):
            rows.append([name, str(entry["error"]), "", "", ""])
            continue
        rows.append(
            [
                name,
                _number(entry.get("peak"), ".4g"),
                _number(entry.get("rms"), ".4g"),
                _number(entry.get("dynamic_range"), ".0f"),
                _number(entry.get("total"), ".4g"),
            ]
        )
    dropped = doc.get("not_previewed") or 0
    note = ""
    if dropped:
        note = f"{dropped} further FITS matched but were not opened (the preview limit)"
    panel.tables.append(Table(["image", "peak", "rms", "peak/rms", "sum"], rows, note))
    return panel


def _number(value: object, spec: str) -> str:
    # A JSON true is a bool, which Python counts as an int.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "-"
    return format(value, spec)

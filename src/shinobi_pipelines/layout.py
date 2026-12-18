"""The output layout: where a pipeline's products go and what they are called.

The specification is ``docs/layout.md``, and this module is its only
implementation. Nothing here touches the filesystem.

Run directories (``logs-<UTC timestamp>/``) and engine state (``.shinobi/``)
have no builders here, because Shinobi writes both.
"""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

__all__ = [
    "NAMING_VERSION",
    "ProductName",
    "check_distinct",
    "name_stem",
    "parse_product_name",
    "plots_dir",
    "product_name",
    "report_dir",
    "report_href",
    "report_index",
    "report_link",
    "report_page",
    "section_dir",
]

#: The version of the names this module writes. A step that names products at
#: run time (`layout_rt`) takes it as an input, so that its cache key changes
#: when the names do. Bump it when this module would write a different path
#: or name for arguments it accepts today; a new tag, which leaves names
#: without it unchanged, does not need a bump.
NAMING_VERSION = 1

# In the order they appear in a name. `cycle` stays last.
_TAGS = ("field", "ms", "cycle")


class ProductName(NamedTuple):
    """What a product's file name says about it, as `parse_product_name` reads it.

    ``field`` and ``ms`` are the cleaned values in the name, which may differ
    from the originals: ``J0408-6545`` reads back as ``J0408_6545``.
    """

    product: str
    field: str | None = None
    ms: str | None = None
    cycle: int | None = None


def section_dir(output: str | Path, section: str) -> Path:
    """The directory of one section instance, such as ``selfcal`` or ``selfcal__2``."""
    return Path(output) / _checked_section(section)


def plots_dir(output: str | Path, section: str) -> Path:
    """The directory of a section's diagnostics."""
    return section_dir(output, section) / "plots"


def report_dir(output: str | Path) -> Path:
    """The directory of the HTML report."""
    return Path(output) / "report"


def report_index(output: str | Path) -> Path:
    """The report's index page."""
    return report_dir(output) / "index.html"


def report_page(output: str | Path, section: str) -> Path:
    """A section's page in the report."""
    return report_dir(output) / f"{_checked_section(section)}.html"


def report_link(output: str | Path, section: str) -> Path:
    """The symlink to a section's report page, inside the section's directory."""
    return section_dir(output, section) / f"{section}-report.html"


def report_href(output: str | Path, target: str | Path) -> str:
    """The link to ``target`` from a report page, which may be opened as
    ``report/{section}.html`` or through the section's symlink.

    Both sit one level below ``output``, so the link is ``target`` relative to
    ``output``, after ``../``. It is percent-encoded, since a product name is
    free text. Raises ``ValueError`` for a target outside ``output``.
    """
    relative = Path(target).relative_to(output)
    if ".." in relative.parts:
        raise ValueError(f"{str(target)!r} is not inside {str(output)!r}")
    return f"../{urllib.parse.quote(relative.as_posix())}"


def name_stem(
    prefix: str,
    section: str,
    *,
    field: str | None = None,
    ms: str | Path | None = None,
    cycle: int | None = None,
) -> str:
    """Everything in a product's name before the product itself.

    For tools that take a prefix and add ``-{product}`` themselves, as wsclean
    does. Use `product_name` when the whole name is known.
    """
    _check_prefix(prefix)
    parts = [prefix, _checked_section(section)]
    for tag, value in zip(_TAGS, (field, ms, cycle), strict=True):
        if value is not None:
            parts.append(f"{tag}_{_token_value(tag, value)}")
    return "-".join(parts)


def product_name(
    prefix: str,
    section: str,
    product: str,
    *,
    field: str | None = None,
    ms: str | Path | None = None,
    cycle: int | None = None,
) -> str:
    """The file name of a product or plot.

    ``product`` is used as given, extension included. ``ms`` may be a path; its
    file name without ``.ms`` is used.
    """
    _check_product(product)
    return f"{name_stem(prefix, section, field=field, ms=ms, cycle=cycle)}-{product}"


def parse_product_name(name: str, prefix: str, section: str) -> ProductName:
    """Read a file name written by `product_name`.

    Raises ``ValueError`` for a name `product_name` could not have written.
    """
    stem = f"{name_stem(prefix, section)}-"
    if not name.startswith(stem):
        raise ValueError(f"{name!r} does not start with {stem!r}")
    rest = name[len(stem) :]
    values = {}
    for tag in _TAGS:
        if rest.startswith(f"{tag}_"):
            token, _, rest = rest.partition("-")
            values[tag] = token[len(tag) + 1 :]
    # Also catches a repeated or misplaced token, which is left over here.
    _check_product(rest)
    for tag, value in values.items():
        pattern = "[0-9]{2,}" if tag == "cycle" else "[A-Za-z0-9.+_]+"
        if not re.fullmatch(pattern, value):
            raise ValueError(f"{name!r} has a malformed {tag!r} token: {value!r}")
    cycle = values.get("cycle")
    return ProductName(
        product=rest,
        field=values.get("field"),
        ms=values.get("ms"),
        cycle=None if cycle is None else int(cycle),
    )


def check_distinct(tag: str, values: Iterable[str | Path | int]) -> None:
    """Refuse slice values that would be written as the same token.

    Cleaning a value loses information, so two slices could otherwise overwrite
    each other's products. Call this wherever a scatter's full list of values is
    known; a step that sees only its own slice cannot check.
    """
    if tag not in _TAGS:
        raise ValueError(f"unknown tag {tag!r}; expected one of {', '.join(_TAGS)}")
    seen = {}
    for value in values:
        token = _token_value(tag, value)
        if token in seen:
            raise ValueError(
                f"{tag} values {str(seen[token])!r} and {str(value)!r} are both written as "
                f"'{tag}_{token}', so their products would overwrite each other"
            )
        seen[token] = value


def _token_value(tag: str, value: str | Path | int) -> str:
    if tag == "cycle":
        if value < 0:
            raise ValueError(f"cycle must not be negative, got {value}")
        return f"{value:02d}"
    text = Path(value).name.removesuffix(".ms") if tag == "ms" else str(value)
    if not text:
        raise ValueError(f"{tag} value {str(value)!r} leaves nothing to name a product with")
    return re.sub(r"[^A-Za-z0-9.+_]", "_", text)


def _checked_section(section: str) -> str:
    if not section or "/" in section:
        raise ValueError(f"not a section name: {section!r}")
    # These are skipped when the report looks for sections, or, for `index`,
    # would put the section's page where the report's index goes.
    if section in ("report", "index") or section.startswith(("logs", ".")):
        raise ValueError(f"section name {section!r} is reserved by the output layout")
    return section


def _check_prefix(prefix: str) -> None:
    if not prefix or "/" in prefix:
        raise ValueError(f"not a product prefix: {prefix!r}")


def _check_product(product: str) -> None:
    if not product or "/" in product:
        raise ValueError(f"not a product name: {product!r}")
    if product.startswith("-"):
        raise ValueError(
            f"product name {product!r} starts with '-'; the layout adds the '-' itself"
        )
    for tag in _TAGS:
        if product.startswith(f"{tag}_"):
            raise ValueError(f"product name {product!r} starts like a {tag!r} token")

"""Writing the HTML report from what `collect` reads.

`write_report` writes an index and one page per section into
``{output}/report/``, and links each page from its section's directory, as
``docs/layout.md`` lays out. Every link is written relative to ``{output}``
and starts with ``../``, so a page works opened from either place. Pages are
self-contained: the stylesheet is inline and there is no script.

The report is a reader over the output tree: it shows what is on disk when it
runs, whether the run finished, failed or is still going.
"""

from __future__ import annotations

import html
import os
from collections.abc import Iterable, Sequence
from datetime import datetime, timezone
from pathlib import Path

from shinobi_pipelines import layout
from shinobi_pipelines.report import collect
from shinobi_pipelines.report.collect import (
    Panel,
    PanelReader,
    Plot,
    Product,
    ProductFilter,
    SectionReport,
    Table,
)

__all__ = ["write_report"]


def write_report(
    output: str | Path,
    sections: Iterable[str],
    *,
    prefix: str,
    title: str,
    readers: Sequence[tuple[str, PanelReader]] = (),
    product_filter: ProductFilter | None = None,
) -> Path:
    """Write the report for ``sections`` of ``output`` and return its index.

    The index lists the sections in the order given, and an empty
    ``sections`` means every section `collect.find_sections` finds. A
    section with nothing in it is listed without a page, and a page and link
    left by an earlier report are removed. Each page is linked from the
    section's directory by a symlink, which replaces a file or symlink at
    that path. A directory there raises ``FileExistsError`` before anything
    is written. ``readers`` and ``product_filter`` are passed to
    `collect.collect_section`.
    """
    output = Path(output)
    sections = list(sections) or collect.find_sections(output)
    stamp = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M %Z")
    reports = [
        collect.collect_section(
            output, section, prefix, readers=readers, product_filter=product_filter
        )
        for section in sections
    ]

    for report in reports:
        link = layout.report_link(output, report.section)
        if link.is_dir() and not link.is_symlink():
            raise FileExistsError(f"{link} is a directory, where the report links its page")

    layout.report_dir(output).mkdir(parents=True, exist_ok=True)
    for report in reports:
        page = layout.report_page(output, report.section)
        link = layout.report_link(output, report.section)
        if report.empty:
            # A section that has emptied since the last report keeps no page.
            page.unlink(missing_ok=True)
            if link.is_symlink() or link.is_file():
                link.unlink()
            continue
        page.write_text(_render_section(report, output, title, stamp), encoding="utf-8")
        link.unlink(missing_ok=True)
        # Resolved, so the link works where a symlinked section really lives.
        link.symlink_to(os.path.relpath(page.resolve(), link.parent.resolve()))

    index = layout.report_index(output)
    index.write_text(_render_index(reports, output, title, stamp), encoding="utf-8")
    return index


_CSS = """
:root {
  --bg: #ffffff; --fg: #16181d; --muted: #5c6370; --line: #e3e6ea;
  --card: #f7f8fa; --accent: #1f6feb;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #14161a; --fg: #e6e8ec; --muted: #9aa1ad; --line: #2b2f36;
    --card: #1b1e24; --accent: #6ea8fe;
  }
}
* { box-sizing: border-box; }
body { margin: 0; padding: 2rem 1.5rem 4rem; background: var(--bg); color: var(--fg);
       font: 15px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica,
             Arial, sans-serif; }
main { max-width: 1200px; margin: 0 auto; }
h1 { font-size: 1.6rem; margin: 0 0 .25rem; }
h2 { font-size: 1.15rem; margin: 2.5rem 0 .75rem; padding-bottom: .35rem;
     border-bottom: 1px solid var(--line); }
h3 { font-size: .95rem; margin: 1.5rem 0 .6rem; color: var(--muted);
     text-transform: uppercase; letter-spacing: .06em; }
a { color: var(--accent); }
.sub { color: var(--muted); margin: 0 0 .15rem; font-size: .9rem; }
.sub code { background: var(--card); padding: .1rem .35rem; border-radius: 4px; }
.panel { background: var(--card); border: 1px solid var(--line); border-radius: 8px;
         padding: 1rem 1.15rem; margin: 0 0 1rem; }
.panel h4 { margin: 0 0 .6rem; font-size: 1rem; }
.panel .src { color: var(--muted); font-size: .8rem; margin: -.45rem 0 .8rem;
              word-break: break-all; }
dl { display: grid; grid-template-columns: max-content 1fr; gap: .3rem 1.2rem; margin: 0; }
dt { color: var(--muted); }
dd { margin: 0; word-break: break-word; }
table { border-collapse: collapse; width: 100%; margin: .9rem 0 .2rem; font-size: .9rem; }
th, td { text-align: left; padding: .3rem .6rem; border-bottom: 1px solid var(--line); }
th { color: var(--muted); font-weight: 600; }
td:nth-child(n+2) { font-variant-numeric: tabular-nums; }
.note { color: var(--muted); font-size: .8rem; margin: .35rem 0 0; }
pre { background: var(--bg); border: 1px solid var(--line); border-radius: 6px;
      padding: .75rem; overflow-x: auto; font-size: .82rem; margin: .5rem 0 0; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(340px, 1fr)); gap: 1rem; }
figure { margin: 0; border: 1px solid var(--line); border-radius: 8px; overflow: hidden;
         background: var(--card); }
figure img { display: block; width: 100%; height: auto; background: #fff; }
figcaption { padding: .5rem .7rem; font-size: .85rem; color: var(--muted); word-break: break-word; }
.linkcard { padding: .9rem; }
.empty { color: var(--muted); font-style: italic; }
.wrap { overflow-x: auto; }
"""


def _esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def _page(title: str, body: str) -> str:
    return (
        "<!doctype html>\n<html lang='en'>\n<head>\n<meta charset='utf-8'>\n"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>\n"
        f"<title>{_esc(title)}</title>\n<style>{_CSS}</style>\n</head>\n<body>\n<main>\n"
        f"{body}\n</main>\n</body>\n</html>\n"
    )


def _render_table(table: Table) -> str:
    head = "".join(f"<th>{_esc(header)}</th>" for header in table.headers)
    rows = "".join(
        "<tr>" + "".join(f"<td>{_esc(cell)}</td>" for cell in row) + "</tr>" for row in table.rows
    )
    note = f"<p class='note'>{_esc(table.note)}</p>" if table.note else ""
    return (
        f"<div class='wrap'><table><thead><tr>{head}</tr></thead>"
        f"<tbody>{rows}</tbody></table></div>{note}"
    )


def _render_panel(panel: Panel) -> str:
    parts = [f"<h4>{_esc(panel.title)}</h4>"]
    if panel.source:
        parts.append(f"<p class='src'>{_esc(panel.source)}</p>")
    if panel.rows:
        items = "".join(f"<dt>{_esc(key)}</dt><dd>{_esc(value)}</dd>" for key, value in panel.rows)
        parts.append(f"<dl>{items}</dl>")
    parts.extend(_render_table(table) for table in panel.tables)
    if panel.text:
        parts.append(f"<pre>{_esc(panel.text)}</pre>")
    return f"<section class='panel'>{''.join(parts)}</section>"


def _render_plots(plots: list[Plot]) -> str:
    if not plots:
        return "<p class='empty'>No plots in this section.</p>"
    groups: dict[str, list[Plot]] = {}
    for plot in plots:
        groups.setdefault(plot.group or "plots", []).append(plot)
    out = []
    for group, items in groups.items():
        out.append(f"<h3>{_esc(group)}</h3><div class='grid'>")
        for plot in items:
            if plot.embed:
                out.append(
                    f"<figure><a href='{_esc(plot.href)}'>"
                    f"<img loading='lazy' src='{_esc(plot.href)}' alt='{_esc(plot.label)}'></a>"
                    f"<figcaption>{_esc(plot.label)}</figcaption></figure>"
                )
            else:
                out.append(
                    f"<figure class='linkcard'><a href='{_esc(plot.href)}'>{_esc(plot.label)}</a>"
                    f"<figcaption>{_esc(plot.name)}</figcaption></figure>"
                )
        out.append("</div>")
    return "".join(out)


def _render_products(products: list[Product]) -> str:
    if not products:
        return "<p class='empty'>No data products in this section.</p>"
    groups: dict[str, list[Product]] = {}
    for product in products:
        groups.setdefault(product.group or "products", []).append(product)
    out = []
    for group, items in groups.items():
        rows = []
        for product in items:
            label = product.label or product.name
            cell = (
                f"<a href='{_esc(product.href)}'>{_esc(label)}</a>" if product.href else _esc(label)
            )
            rows.append(
                f"<tr><td>{cell}</td><td>{_esc(product.kind)}</td>"
                f"<td>{_esc(product.size)}</td></tr>"
            )
        heading = f"{group} ({len(items)})"
        out.append(
            f"<h3>{_esc(heading)}</h3><div class='wrap'><table>"
            "<thead><tr><th>product</th><th>kind</th><th>size</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></div>"
        )
    return "".join(out)


def _render_section(report: SectionReport, output: Path, title: str, stamp: str) -> str:
    index = layout.report_href(output, layout.report_index(output))
    body = [
        f"<p class='sub'><a href='{_esc(index)}'>&larr; {_esc(title)}</a></p>",
        f"<h1>{_esc(report.section)}</h1>",
        f"<p class='sub'><code>{_esc(report.directory)}</code></p>",
        f"<p class='sub'>generated {_esc(stamp)}</p>",
    ]
    if report.panels:
        body.append("<h2>Summary</h2>")
        body.extend(_render_panel(panel) for panel in report.panels)
    body.append("<h2>Diagnostics</h2>")
    body.append(_render_plots(report.plots))
    body.append("<h2>Products</h2>")
    body.append(_render_products(report.products))
    return _page(f"{report.section} - {title}", "".join(body))


def _render_index(reports: list[SectionReport], output: Path, title: str, stamp: str) -> str:
    rows = []
    for report in reports:
        if report.empty:
            name, state = _esc(report.section), "-"
        else:
            href = layout.report_href(output, layout.report_page(output, report.section))
            name = f"<a href='{_esc(href)}'>{_esc(report.section)}</a>"
            state = f"{len(report.plots)} plots, {len(report.products)} products"
        rows.append(f"<tr><td>{name}</td><td>{_esc(state)}</td></tr>")
    ran = sum(1 for report in reports if not report.empty)
    body = [
        f"<h1>{_esc(title)}</h1>",
        f"<p class='sub'><code>{_esc(output)}</code></p>",
        (
            f"<p class='sub'>{ran} of {len(reports)} sections produced output "
            f"&middot; generated {_esc(stamp)}</p>"
        ),
        "<h2>Sections</h2>",
        (
            "<div class='wrap'><table><thead><tr><th>section</th><th>output</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></div>"
        ),
    ]
    return _page(title, "".join(body))

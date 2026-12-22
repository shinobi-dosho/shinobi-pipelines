"""Add the report's preview and render steps to a recipe.

The application supplies its own host render step, where it can pass panel
readers and a product filter to `render.write_report`. The paths the preview
step needs are built by a host step, so their names and section discovery can
follow values known only at run time.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel
from shinobi import InputRef, OutputRef, Recipe, StepRef, pystep

from shinobi_pipelines import layout
from shinobi_pipelines.report import collect
from shinobi_pipelines.report.preview import PREVIEW_KINDS, preview_images

__all__ = ["add_report"]


class _PreviewPaths(BaseModel):
    directories: list[str]
    plots: list[str]
    stats: list[str]


@pystep(cache=False)
def _preview_paths(output: Path, sections: list[str], prefix: str) -> _PreviewPaths:
    sections = sections or collect.find_sections(output)
    directories = [layout.section_dir(output, section) for section in sections]
    return _PreviewPaths(
        directories=[directory.relative_to(output).as_posix() for directory in directories],
        plots=[
            layout.plots_dir(output, section).relative_to(output).as_posix() for section in sections
        ],
        stats=[
            (directory / layout.product_name(prefix, section, collect.IMAGE_STATS))
            .relative_to(output)
            .as_posix()
            for section, directory in zip(sections, directories, strict=True)
        ],
    )


def add_report(
    recipe: Recipe,
    render_step: StepRef,
    *,
    output: str | Path | InputRef | OutputRef,
    sections: list[str] | InputRef | OutputRef,
    prefix: str,
    title: str,
    preview: bool = True,
    kinds: Sequence[str] = ("image", "residual", "model"),
    exclude: Sequence[str] = (),
    limit: int = 24,
    size: int = 900,
    clip: float = 0.5,
    name: str = "report",
) -> tuple[OutputRef, OutputRef]:
    """Add the report-making steps and return refs to the index and output directory.

    Args:
        recipe: The recipe to add the steps to.
        render_step: The application's bare host `shinobi.pystep`. Its inputs
            are ``output: Path``, ``sections: list[str]``, ``prefix: str`` and
            ``title: str``, and it returns a Pydantic model with ``index: Path``
            and ``output: Path``. It calls `render.write_report`, supplying any
            application-specific readers and product filter there.
        output: The layout's root directory, or a ref to it.
        sections: Section instances in report order, or a ref to that list.
            An empty list discovers sections from the tree at run time.
        prefix: The product prefix.
        title: The report title.
        preview: Whether to generate FITS previews and statistics before rendering.
        kinds: The kinds of FITS image to preview, from `preview.PREVIEW_KINDS`.
            A single string names one kind; a sequence names multiple kinds.
        exclude: Leave out FITS whose name contains any of these strings.
            A single string gives one substring; a sequence gives multiple substrings.
        limit: The most images to preview per section (0 or less for no limit).
        size: The longest edge of a preview in pixels.
        clip: The percentile cut from each end of the pixel values before scaling.
        name: The stem of the step names, ``{name}_paths``, ``{name}_preview``
            and ``{name}_render``. Only the render step is added if previews
            are disabled.

    The enclosing report recipe or the first step added here must be wired to
    run after the steps producing the report's data. The render step follows
    the preview step when enabled. None of these steps is cached, since the
    contents of the output tree may have changed. The supplied render step
    definition is left unmodified.

    Raises:
        ValueError: If an enabled preview requests an unknown image kind.
    """
    if preview:
        kinds = [kinds] if isinstance(kinds, str) else list(kinds)
        exclude = [exclude] if isinstance(exclude, str) else list(exclude)
        unknown = set(kinds) - set(PREVIEW_KINDS)
        if unknown:
            raise ValueError(f"unknown preview kinds: {', '.join(sorted(unknown))}")
        paths_name = f"{name}_paths"
        preview_name = f"{name}_preview"
        recipe.add_step(paths_name, _preview_paths, output=output, sections=sections, prefix=prefix)
        recipe.add_step(
            preview_name,
            preview_images,
            output=output,
            directories=recipe.outputs(paths_name, "directories"),
            plots=recipe.outputs(paths_name, "plots"),
            stats=recipe.outputs(paths_name, "stats"),
            kinds=kinds,
            exclude=exclude,
            limit=limit,
            size=size,
            clip=clip,
        )
        output = recipe.outputs(preview_name, "output")

    render_name = f"{name}_render"
    render_step = render_step.model_copy(
        update={"step": render_step.step.model_copy(update={"cache": False})}
    )
    recipe.add_step(
        render_name, render_step, output=output, sections=sections, prefix=prefix, title=title
    )
    return recipe.outputs(render_name, "index"), recipe.outputs(render_name, "output")

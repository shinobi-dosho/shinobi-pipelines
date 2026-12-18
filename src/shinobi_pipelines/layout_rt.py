"""Name products by the output layout when a value is known only at run time.

`layout` builds a product's name from its tokens, and most names can be built
when the recipe is: the prefix, the section and the product are all literals.
A token's value is not always. Under a scatter, every slice shares the one
recipe but gets its own ``field`` or ``ms``; in a loop, every iteration
gets its own ``cycle``. A name built from those at build time would be the
same in every slice, and the slices would overwrite each other's products.
`add_runtime_names` adds a step that builds the names from the values the step
receives, and other steps are wired to its outputs.

The step is keyed on the source of its body, ``_names``, and on its inputs,
not on `layout`. Editing ``_names``, even its whitespace, re-keys the step and
every step that reads a name from it, in every application's cache. A change to
the names `layout` writes is recorded by bumping `layout.NAMING_VERSION`,
which is one of the step's inputs.

``ms`` is not typed as a path: the step reads only the value it is given,
never the measurement set. Its cache key follows that value, the path as given,
so moving or renaming the measurement set re-keys the step, while changing its
contents does not.

The step is a plain Python function on a bare ``Scope``, because its outputs
differ from one call to the next and ``shinobi.pystep`` takes its outputs from
a fixed annotation. Shinobi's mixed-allocation offload refuses a recipe that
contains such a step, so a recipe using this cannot be offloaded that way.
"""

from __future__ import annotations

from collections.abc import Mapping
from keyword import iskeyword
from pathlib import Path
from typing import Any

from pydantic import BaseModel, create_model
from shinobi import InputRef, OutputRef, Recipe, Scope, StepRef
from shinobi.results import StepResult

from shinobi_pipelines import layout

__all__ = ["add_runtime_names"]

# The type of each token's input. `ms` is not a `Path`; see the module docstring.
_TOKENS = {"field": str, "ms": Any, "cycle": int}


class _Settings(BaseModel):
    output: str
    section: str
    prefix: str
    products: dict[str, str]
    plots: dict[str, str]
    basenames: dict[str, str]
    naming_version: int


def _names(ctx):
    given = ctx.prepare_inputs()
    tokens = {tag: value for tag, value in given.items() if tag not in _Settings.model_fields}
    output, section, prefix = given["output"], given["section"], given["prefix"]
    home = layout.section_dir(output, section)
    plots = layout.plots_dir(output, section)

    def name(product):
        return layout.product_name(prefix, section, product, **tokens)

    values = {"stem": str(home / layout.name_stem(prefix, section, **tokens))}
    values.update({key: str(home / name(product)) for key, product in given["products"].items()})
    values.update({key: str(plots / name(product)) for key, product in given["plots"].items()})
    values.update({key: name(product) for key, product in given["basenames"].items()})
    return StepResult(
        name=ctx.scope.name,
        returncode=0,
        outputs=ctx.scope.outputs_model(**values),
        inputs=ctx.inputs,
        kind="pyfunc",
    )


def add_runtime_names(
    recipe: Recipe,
    name: str,
    *,
    output: str | Path,
    section: str,
    prefix: str,
    field: str | InputRef | OutputRef | None = None,
    ms: str | Path | InputRef | OutputRef | None = None,
    cycle: int | InputRef | OutputRef | None = None,
    products: Mapping[str, str] | None = None,
    plots: Mapping[str, str] | None = None,
    basenames: Mapping[str, str] | None = None,
):
    """Add a step to ``recipe`` that names products by the output layout.

    Each name is built as `layout.product_name` builds it, from token values
    the step receives when it runs.

    Args:
        recipe: The recipe to add the step to.
        name: The step's name in the recipe.
        output: The layout's root directory.
        section: The section instance, such as ``selfcal`` or ``selfcal__2``.
        prefix: The product prefix.
        field: The ``field`` token: a literal, or a ref to the value.
        ms: The ``ms`` token: a literal, or a ref to the value. Its file name
            without ``.ms`` is used.
        cycle: The ``cycle`` token: a literal, or a ref to the value. Under
            ``Recipe.add_loop``, pass the body input bound as ``index_input``.
        products: Output name to product, each resolving to
            ``{output}/{section}/{stem}-{product}``. The product is used as given,
            so it may be a tool's prefix or a glob.
        plots: The same, under the section's ``plots/`` directory.
        basenames: The same, with no directory, for a tool that takes the
            directory separately.

    Only the tokens given appear in the names. With no token given, every
    name is known when the recipe is built, and `layout` can be used directly.

    Returns:
        The step's outputs, ``recipe.outputs.<name>``. Each is a ref to a string,
        under its key in ``products``, ``plots`` or ``basenames``, and
        ``stem`` is always there: the name before the product, as a path, for a
        tool such as wsclean that adds ``-{product}`` itself.

    Raises:
        ValueError: For a section, prefix, product or literal token the layout
            refuses, for a product given twice in one of ``products``,
            ``plots`` or ``basenames``, for a key used twice or named ``stem``, and for a key
            that cannot name an output: one that is not a Python identifier,
            starts with an underscore, or is an attribute of pydantic's
            ``BaseModel``.

    The step sees one slice of a scatter, so it cannot tell whether two
    slices' values are written as the same token. Call `layout.check_distinct`
    where the scatter's full list of values is known.
    """
    kinds = [dict(products or {}), dict(plots or {}), dict(basenames or {})]
    keys = [key for kind in kinds for key in kind]
    for key in keys:
        if key == "stem":
            raise ValueError("'stem' is always an output of the naming step; use another key")
        if keys.count(key) > 1:
            raise ValueError(f"output key {key!r} is given more than once")
        if not key.isidentifier() or iskeyword(key) or key[0] == "_" or hasattr(BaseModel, key):
            raise ValueError(
                f"output key {key!r} cannot name an output: use a Python identifier that does"
                " not start with '_' and is not an attribute of pydantic's BaseModel"
            )
    tokens = {
        tag: value
        for tag, value in (("field", field), ("ms", ms), ("cycle", cycle))
        if value is not None
    }
    literal = {
        tag: value for tag, value in tokens.items() if not isinstance(value, (InputRef, OutputRef))
    }
    layout.name_stem(prefix, section, **literal)
    for kind in kinds:
        for product in kind.values():
            layout.product_name(prefix, section, product)
            if list(kind.values()).count(product) > 1:
                raise ValueError(
                    f"product {product!r} is given under two keys, which would share a file"
                )

    inputs_model = create_model(
        f"{name}_names_inputs",
        __base__=_Settings,
        **{tag: (_TOKENS[tag], ...) for tag in tokens},
    )
    outputs_model = create_model(
        f"{name}_names_outputs", **dict.fromkeys(["stem", *keys], (str, ...))
    )
    scope = Scope(name=name, inputs_model=inputs_model, outputs_model=outputs_model)
    recipe.add_step(
        name,
        StepRef(name=name, step=scope, func=_names),
        output=str(output),
        section=section,
        prefix=prefix,
        products=kinds[0],
        plots=kinds[1],
        basenames=kinds[2],
        naming_version=layout.NAMING_VERSION,
        **tokens,
    )
    return getattr(recipe.outputs, name)

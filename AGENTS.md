# shinobi-pipelines -- design conventions

Read this before changing anything structural. `shinobi-pipelines` is a
library for building config-driven, worker-based pipeline applications on
Shinobi (`stimela-ninja`). It holds what such pipelines have in common, so
that each does not carry its own copy. It starts with the HTML report, its
remote server and the output layout the report reads. Other shared pieces,
such as the layer that nests worker recipes in one top-level recipe, come in
only once a second pipeline shows it would reuse them.

The mistake it exists to make impossible: two pipelines each carrying their
own drifting copy of the same report code.

Read the [organisation-wide agent conventions](https://github.com/shinobi-dosho/.github/blob/main/AGENTS.md)
before starting work. It covers worktree isolation, cross-repository references,
context management, verification and attribution. Explicit repository-specific
rules here take precedence.

## Scope

Not here, and where it belongs instead:

- **Scheduling, step backends, caching, snapshots of mutated data, the
  recipe graph itself** -- Shinobi (`stimela-ninja`). This library builds
  ordinary Shinobi recipes; it does not extend the engine.
- **Anything that mirrors Shinobi's internals** -- its log formats, its step
  runner, its cache layout -- Shinobi. Code that has to track another
  package's private details belongs in that package.
- **Cab schemas and tool images** -- Dosho.
- **Anything about a particular instrument or data format** -- the
  application. Measurement-set helpers, calibration, imaging builders, worker
  schemas and the workers themselves stay in the application. Nothing here
  may import an application.
- **Run-time references between steps.** Anything this library adds to a
  recipe is explicit `InputRef`/`OutputRef` wiring or a declared step.
  Shinobi leaves string references between steps out on purpose; so does
  this library.

A function earns a place here when a second pipeline would otherwise copy it.
Generic from a sample of one is a guess: move code when it is needed, not in
anticipation.

## Architecture

Read [the layout specification](docs/layout.md) and the relevant modules
under `src/shinobi_pipelines/`. Report serving, remote client, collection,
rendering and containerised previews each belong in their own module. Recipe
integration owns the preview and render steps; the layout modules own path
construction, parsing and run-time product naming.

Invariants that are easy to break by accident:

- **Dependencies point one way.** This package depends on Shinobi;
  applications depend on this package. Shinobi and Dosho never import it, it
  never imports an application, and it uses only Shinobi's public API.
- **Explicit arguments, no profile object.** Shared functions take what they
  need as arguments: names, directory exclusions, panel readers, product
  filters. Callables such as panel readers cannot be step parameters, so the
  application owns the small host step that passes them to `render`.
- **Containerised steps live alone.** A containerised step's module has no
  same-package imports and no recipe-building code beside it, so Shinobi's
  source-helper resolver returns `None` for it. That keeps the step's cache
  identity to its own source, and keeps the module importable inside a tool
  image where this library is not installed. Settings reach it as step
  parameters.
- **Cache keys are part of the contract.** Shinobi keys a function step on
  its source. Moving a step here must not change its key: keep the body
  byte-identical, and check against the application's recorded keys. The
  run-time naming step (`layout_rt`) is keyed on its own body and inputs,
  not on `layout`: a change to the names `layout` writes bumps
  `layout.NAMING_VERSION`, and either change re-keys every step that reads
  a name.
- **Light core.** Importing the top-level package pulls in neither Shinobi
  nor a numeric stack (`tests/test_smoke.py` holds this); modules that build
  steps import Shinobi. FITS previews get numpy and astropy from their
  container image, so no extra is needed.
- **The report server stays standard-library only.** Its source is shipped to
  the remote host and run under the system Python, where nothing else is
  installed. Its settings arrive as argv. That Python may be older than this
  package's floor: `serve.py` is linted as Python 3.7 (`pyproject.toml`).
- **Moves are refactors, except adopting the layout.** An application's
  command line, output tree, report and cache keys are unchanged when code
  it owned moves here. The one exception is an application adopting the
  output layout (`docs/layout.md`): that changes its output tree, and so its
  cache keys, once and in its own pull request.
- **The layout is a contract.** `docs/layout.md` is the specification and
  the `layout` module its only implementation; nothing else builds or
  parses those paths. Once two pipelines depend on it, changing it is a
  breaking change.

## Documentation verification

Use absolute GitHub links to repository-root files in `CONTRIBUTING.md`,
which is rendered by Sphinx. Check the warning-as-error docs build when
changing those references.

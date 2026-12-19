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

Organisation-wide conventions live in
[`shinobi-dosho/.github`](https://github.com/shinobi-dosho/.github/blob/main/AGENTS.md) -- this file states what is
specific to `shinobi-pipelines` and wins where the two disagree.

## Core rule

Avoid unnecessary complexity like the plague.

Prefer the boring construct a reader understands on sight. A mechanism earns its
place by removing more complexity than it adds. When this file says a thing is
deliberately left out, it is left out on purpose -- do not helpfully add it back.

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

`layout.py`, `layout_rt.py`, `report/serve.py`, `report/client.py`,
`report/collect.py`, `report/preview.py` and `report/render.py` exist; the
rest has not moved in yet. The target shape is:

| Module | Owns |
| --- | --- |
| `report/serve.py` | the report server, run on the remote host |
| `report/client.py` | the client that starts the server over ssh and forwards it |
| `report/collect.py` | reading a section's plots, panels and products |
| `report/render.py` | HTML rendering |
| `report/preview.py` | the containerised FITS preview step, alone in its module |
| `report/steps.py` | `add_report`: the preview and render steps for a recipe |
| `layout.py`, `layout_rt.py` | the output layout in `docs/layout.md`: path builders, the token builder and parser, and the step that names run-time products |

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

## Tests describe behaviour, not construction

A test asserting an object was built without error has tested nothing a reviewer
cares about. Assert the shape a real caller depends on -- the values a reader
returns from a real file, the argv a command builds. A bug fix comes with a
regression test that fails without the fix.

## Attribution: commit trailers yes, PR trailers no

A commit made with an assistant's help says so in a trailer on the
**commit message**, naming the assistant and the model behind it:

```
Assisted-by: <LLM> <MODEL>
```

-- e.g. `Assisted-by: Claude Opus 5`, `Assisted-by: Codex GPT-5`. One
line, last in the message, after any `Co-authored-by:` for real people.

Agents default to a `Co-authored-by:` trailer with an address; replace
it. Both halves of that default are wrong here. `Co-authored-by:` claims
more than happened -- these tools assist, and the person who ran them
owns the change and answers for it. The address is what makes the claim
bite: GitHub renders a trailer as co-authorship only when one is
present, so `Co-authored-by: Claude <noreply@anthropic.com>` attaches a
vendor to the authorship of work this organisation owns. `Assisted-by:`
with no address records the same fact as plain text and attaches nobody.

This reverses the rule as it stood until August 2026, which argued that
co-authorship was the honest description of tools doing real work. The
consideration that changed it is ownership, not accuracy of credit:
these are paid services operating on our IP, and the history should not
carry anything a vendor could read as a stake in it.

**Pull request descriptions carry no trailer at all** -- no
`Assisted-by:`, no `Co-authored-by:`, no "Generated with", no tool
badge. A PR body is review material: it exists to tell a reviewer what
changed and why, and what to check. Provenance already lives on every
commit the PR contains, where it is attached to the specific change
rather than repeated once per PR, so a trailer in the description is
duplication in the one place that has no room for it. Agents default to adding one; delete it.

Neither form is a substitute for the message itself. A commit that
explains a decision badly does not improve by naming the model that
helped make it -- see the existing history for the standard: what
changed, what it deviates from and why, and what a reviewer should not
assume held still.

## Reviewing changes: check the tree, not just the diff

A claim that something "doesn't exist" or "is unused" should be verified against
the actual tree before acting on it -- a symbol absent from the diff is usually
present in the repo. This is not hypothetical: relative links in a
`CONTRIBUTING.md` that Sphinx also renders will fail a `-W` docs build even
though nothing in the diff looks wrong.

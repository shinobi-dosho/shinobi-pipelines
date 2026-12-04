# shinobi-pipelines -- design conventions

Read this before changing anything structural. `shinobi-pipelines` is a
library for building config-driven, worker-based pipeline applications on
Shinobi (`stimela-ninja`). It holds what such pipelines have in common --
run reporting, the HTML report, the section layout and the connection layer
that nests worker recipes in one top-level recipe -- so that each pipeline
does not carry its own copy.

The mistake it exists to make impossible: two pipelines each carrying their
own drifting copy of the same report and wiring code.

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
- **Cab schemas and tool images** -- Dosho.
- **Anything about a particular instrument or data format** -- the
  application. Measurement-set helpers, calibration, imaging builders, worker
  schemas and the workers themselves stay in the application. Nothing here
  may import an application.
- **Run-time references between steps.** Keys such as `ms_from` are resolved
  while the recipe is built, into explicit `InputRef`/`OutputRef` wiring.
  Shinobi leaves string references between steps out on purpose; so does
  this library.

A function earns a place here when a second pipeline would otherwise copy it.
Generic from a sample of one is a guess: move code when it is needed, not in
anticipation.

## Architecture

Nothing has moved in yet. The target shape is:

| Module | Owns |
| --- | --- |
| `profile.py` | the application profile: name, logger, log and cache directory names, section layout, auto-wire field table, report panel readers |
| `workers.py` | worker registry and the `build_recipe(config)` contract |
| `config.py` | the ordered-section pipeline YAML parser |
| `wiring.py` | `build_pipeline`: nesting, auto-wiring, `*_from` keys, scatter propagation |
| `layout.py` | the `{output}/{section}` directory convention |
| `runlog.py` | progress lines, failure reports, run log |
| `report/` | product collection, HTML rendering, panel registry, report steps, the report server |

Invariants that are easy to break by accident:

- **Dependencies point one way.** This package depends on Shinobi;
  applications depend on this package. Shinobi and Dosho never import it, and
  it never imports an application.
- **The application describes itself once**, in its profile. Shared code
  reads the profile; a hard-coded application name, path or field table in
  this package is a bug.
- **Light core.** Importing the package pulls in neither Shinobi nor a
  numeric stack (`tests/test_smoke.py` holds this). FITS previews and CARTA
  support go behind extras.
- **The report server stays standard-library only.** It runs under the remote
  host's system Python, where nothing else is installed.
- **Recipe shape never depends on the filesystem.** Data-dependent values
  come from dispatch-time plan steps; fan-outs scatter over a planned list.
- **Moves are refactors.** An application's command line, output tree and
  report are unchanged when code it owned moves here. Once two pipelines depend on the section
  layout, changing it is a breaking change.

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

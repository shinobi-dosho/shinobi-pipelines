# Output layout

Status: draft. Nothing implements it yet; the `layout` module, the
run-time naming step and the report will be written against it.

This page specifies where a pipeline built on this library puts what it
produces. Applications and the report get every path from the `layout`
module; nothing re-derives a path from this page by hand.

## The tree

```
{output}/                                    the root, chosen by the user
  {section}/                                 one per section instance
    {prefix}-{section}-{product}             data products
    {prefix}-{section}-{tokens}-{product}    scattered or cycled products
    plots/                                   diagnostics, named the same way
    {section}-report.html -> ../report/{section}.html
  report/                                    the HTML report
    index.html
    {section}.html
    assets/
  logs-<UTC timestamp>/                      one per run
  logs -> logs-<latest>
  .shinobi/                                  engine state: cache, work, runs, states
```

Large data an application reads or writes in bulk, such as visibility
data, lives outside `{output}`, in a location the application owns.

## Rules

### The section instance is the key

A section's directory is named after its instance: the section name, or
`name__N` for its Nth repeat, numbered by execution order. Everything
about a section sits under a path that contains that name: its products,
its plots and the link to its report page.

Grouping by section rather than by product type means a repeated section
can never overwrite the products of an earlier one, and a reader can find
everything one section did in one place. A by-type view, if wanted, is an
export, not the layout.

### Product names are stable

A product's name does not change from run to run: no timestamps, no run
numbers. Shinobi's cache and anything a user keeps pointing at depend on
it. Only run-scoped artefacts (`logs-<UTC timestamp>/`) carry a time.

Every product name starts with `{prefix}-{section}-`, even though the
directory already says the section. Files stay identifiable when several
are open side by side in a viewer, or after they are copied out of the
tree.

### One grammar for tokens

A product that belongs to one slice of a scatter, or to one self-cal
cycle, carries tokens between the section and the product name. Tokens:

- come in one fixed order, the same for every application;
- are tagged, so a reader knows which axis each one is;
- pad integers to a fixed width (`c02`); cycle 0 means before
  self-calibration;
- never contain the separator; values are sanitised when built.

The `layout` module holds one builder and one parser for this grammar.
The report and any archive step recover a product's axes with the parser,
never with their own patterns.

### Plots are kept apart

Diagnostics for people (PNG, HTML plots, previews) go in the section's
`plots/` directory, named like products. Everything else in the section
directory is a data product.

### The report is one directory

The report lives in `{output}/report/`: an index, one page per section
and shared assets. Each section directory holds a symlink to its page,
`{section}-report.html`, so a reader browsing a section finds its report
there.

So that a page works whether it is opened through `report/` or through
the symlink, every link in a report page is written relative to
`{output}` and starts with `../`: `../{section}/plots/...`,
`../report/assets/...`, `../report/index.html`. Both locations are one
level below `{output}`, so these links resolve the same from either. A
link without `../` (such as `assets/style.css`) would break through the
symlink.

Symlinks sit only one level below `{output}`; there is no
`{output}/index.html` link, because its `../` links would leave the tree.

When the report collects a section, it skips the report symlink, and
section discovery skips `report/`, `logs*` and dot-directories.

### Each run gets its own directory

`logs-<UTC timestamp>/` (sortable, `YYYYmmddTHHMMSSZ`) holds what is true
of one run: the run log, the resolved configuration, the versions of the
application, this library and Shinobi, and the command line. `logs`
points at the latest. Shinobi's run display writes the log; the
application adds the rest.

### Engine state is Shinobi's

Shinobi's cache, sandbox scratch, run manifests and dataset state go under
`{output}/.shinobi/`. The layout does not name them further and does not
duplicate them.

## What the layout does not do

- **Pass products between steps.** Steps receive their inputs through
  declared `InputRef`/`OutputRef` wiring, never by searching the layout.
  The layout serves people and the report.
- **Separate scratch from products.** Shinobi's per-step sandbox keeps a
  step's declared outputs and deletes the rest; which products count as
  final is declared by pattern at report or archive time.
- **Decide what to rerun.** Shinobi's cache does.
- **Tell the report which files this run produced.** The report reads
  Shinobi's run manifest, which records every step's resolved inputs and
  outputs, rather than guessing from modification times.

## Open points

- The exact token syntax: the separator, the tags and their order.
- The run manifest is written only when provenance is on, which also
  pins container images by digest. The report needs the manifest without
  the pinning; that is a request to Shinobi.
- Whether a self-calibration cycle is a token within a section, a section
  repeat or a Shinobi loop iteration. The layout supports all three; the
  first pipeline with cycles will show which is natural.

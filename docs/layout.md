# Output layout

Status: draft. The `layout` module implements its paths and names,
`layout_rt` names products at run time, and the report (`report.collect`
and `report.render`) reads and writes by it. `report.preview` writes the
previews and image statistics described under "Plots are kept apart".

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
    assets/                                  shared files, when the report has any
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

A section cannot be named `report` or `index`, or start with `logs` or a
dot. Those names belong to the rest of the tree.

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
cycle, carries tokens between the section and the product name. A token is
`{tag}_{value}`, and `-` separates tokens from each other and from what
surrounds them:

```
obs1-transform__2-field_J0408_6545-obsinfo.json
obs1-selfcal-ms_obs1_J0410_cal-cycle_02-MFS-image.fits
obs1-mosaic-mosaic_input                     no tokens: "mosaic" is not a tag
```

The tags, in the one order every application uses:

| Tag | Value |
| --- | --- |
| `field` | the field's name |
| `ms` | the measurement set's file name, without `.ms` |
| `cycle` | the self-calibration cycle, padded to two digits; `cycle_00` means before self-calibration |

A name carries only the tokens that apply to it, each at most once.
`cycle` stays last, so that a slice's cycles sort together. A new axis is
added here, before `cycle`, when a pipeline needs it. Names without the new
tag do not change.

**Values.** A value keeps ASCII letters, digits, `.`, `+` and `_`; every
other character becomes `_`. So `J0408-6545` is written `J0408_6545`, and
`J0408+6545` stays distinct from it. An empty value is an error.

This loses information: `A-1` and `A_1` both become `A_1`, and one slice
would overwrite the other. Where the full list of slices is known, two
values that become the same token are an error. A step that sees only its
own slice cannot detect this. The original value comes from Shinobi's run
manifest, never from the file name.

**Parsing.** The parser is given the prefix and the section, because both
may contain `-`. After them it reads tokens until the first piece that does
not start with a known tag and `_`; that piece and everything after it are
the product. The builder therefore refuses a product name that starts like a
token, such as `field_map.fits`. It also refuses one that starts with `-`,
since the builder writes the `-` before the product itself.

### A cycle is named by where it runs

A self-calibration cycle that runs inside one section, such as a worker
that iterates calibration and imaging itself, puts the `cycle` token in
its products' names. A cycle made of whole sections (`calibrate`,
`image`, `calibrate__2`, `image__2`, ...) is a section repeat, and the
section instance already names it. If Shinobi gains loops, a loop
iteration is named by the same rule: an iteration inside a section is a
token, an iteration of sections is a repeat.

The `layout` module holds one builder and one parser for this grammar.
The report and any archive step recover a product's axes with the parser,
never with their own patterns.

### Plots are kept apart

Diagnostics for people (PNG, HTML plots, previews) go in the section's
`plots/` directory, named like products. Everything else in the section
directory is a data product.

The report's preview step writes a PNG of each FITS image it opens, named
after the image: `{stem}-MFS-image.fits` gives
`plots/{stem}-MFS-image-preview.png`. Names ending in `-preview.png` in
`plots/` are reserved for that step, which removes those whose image is
gone, unreadable or no longer chosen. It writes the statistics of a section's
images to `{prefix}-{section}-imagestats.json` in the section directory, and
removes that file when the section has no image to preview.

### The report is one directory

The report lives in `{output}/report/`: an index, one page per section
and, when the report has any, shared assets under `assets/`. Each
section directory holds a symlink to its page, `{section}-report.html`,
so a reader browsing a section finds its report there.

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


# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project adheres
to [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Initial project skeleton.
- `layout`: path builders for the output layout, and the builder and parser for
  product names.
- `report.serve`: the report server, moved from caracal2. It serves a report
  directory over a Unix socket at mode 0600 on the remote host, optionally
  beside a CARTA backend, and runs on the remote's system `python3` (3.7 or
  later) with its settings as argv.
- `report.client`: `serve_report`, moved from caracal2's `--remote-report`.
  It starts the server over ssh and forwards a local port to it. Unlike
  caracal2, both ssh calls put `--` before the host, and the serving session
  never joins a shared ssh connection (`ControlMaster`), whose master would
  keep its forwarded ports after the session ends. The served directory is an
  output directory in the layout: the browser opens on `report/index.html`,
  where caracal2 opened `index.html` at the served root.
- `click` (>=8.5.1) as the first runtime dependency, for the client's output
  and errors.
- `layout_rt.add_runtime_names`: adds a step that names products by the
  output layout from token values known only when the step runs, such as a
  scatter slice's field or a loop's cycle.
- `layout.NAMING_VERSION`, an input of the naming step, bumped when the names
  `layout` writes change, so that the step's cache key changes with them.
- `stimela-ninja` (>=0.2.0b1) and `pydantic` (>=2.14.4) as runtime
  dependencies, for the modules that build steps. Importing the top-level
  package or `layout` still pulls in neither. Development and CI use
  stimela-ninja from its `main` branch, at the commit `uv.lock` pins. No
  tests run against a PyPI release of stimela-ninja: the publish workflow
  only installs the newest one with the wheel and imports `layout_rt`.
- `report.collect`: reads a section's plots, panels and products from the
  output layout, moved from caracal2's report. Plots and products are grouped
  by the slice their name's tokens give, rather than by caracal2's guess from
  shared leading words. What a product means stays the application's: it
  passes panel readers and a product filter. The reader for the preview
  step's image statistics is built in.
- `report.render`: `write_report` writes the index and the section pages
  into `report/` and links each page from its section's directory, with
  every link starting `../` so a page works from either place. Unlike
  caracal2, links are percent-encoded, so a product name with a space or `#`
  no longer breaks its link, and pages carry no "worker" column.
- `layout.report_index` and `layout.report_href`: the report's index page,
  and the link to a file from a report page.

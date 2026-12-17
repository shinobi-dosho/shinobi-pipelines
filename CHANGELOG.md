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
  keep its forwarded ports after the session ends.
- `click` (>=8.5.1) as the first runtime dependency, for the client's output
  and errors.

# shinobi-pipelines

Shared building blocks for config-driven, worker-based pipeline applications on
[Shinobi](https://github.com/shinobi-dosho/stimela-ninja): run reporting, the
HTML report and its section layout, and the connection layer that nests each
worker's recipe in one top-level recipe and wires the workers together.

Shinobi schedules, caches and runs steps; Dosho supplies cabs and tool images.
This library does neither. It holds what pipelines built on them have in
common and nothing specific to one instrument or pipeline.

## Installation

```bash
pip install shinobi-pipelines
```

For development:

```bash
git clone https://github.com/shinobi-dosho/shinobi-pipelines.git
cd shinobi-pipelines
uv sync --group dev
git config core.hooksPath .githooks
uv run pytest
```

## Academic attribution

Please acknowledge this project and its contributors when using the work
in research, and cite the associated publications and software release
where applicable. This is a scholarly request, not an additional licence
condition.
Citation information can be found in [CITATION.cff](CITATION.cff).

## License

Apache License 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).

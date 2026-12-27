# Contributing

```bash
uv sync
uv run pytest
uv run ruff format . && uv run ruff check . && uv run mypy
```

A provider behaving differently from its docs is the most useful bug report there is. Include the reply it sent, with keys, names, emails and account numbers removed.

New providers: read [docs/adding-a-provider.md](docs/adding-a-provider.md). Publish it as your own package, or open an issue if you think it belongs here.

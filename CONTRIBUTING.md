# Contributing to Scribeo

Thanks for helping. Bug reports, themes, boards, languages, stack presets,
docs and fixes are all welcome.

## Set up

```bash
git clone https://github.com/Hasib105/scribeo && cd scribeo
uv sync --all-extras --group dev
```

You need Python 3.12+, [uv](https://docs.astral.sh/uv/) and FFmpeg. Everything
runs through `uv run`; there is no virtualenv to activate.

## Where things go

The engine is the `scribeo` package in `src/scribeo/`. Scripts, videos, audio and scratch
files live under `projects/<slug>/` (gitignored), created with
`uv run scribeo new <slug>`. See [AGENTS.md](AGENTS.md) for the full rule and the repo layout.

## Before you open a pull request

All four must pass, exactly as CI runs them:

```bash
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run pytest -q -m "not network"
```

`tests/test_frame_golden.py` is a pixel gate: it fails if a render changes by
one pixel. If your change is *meant* to change pixels, say so in the pull
request. The baseline is recorded on Windows (fonts differ per OS), so the
maintainer updates it from the CI run rather than from your machine.

## Good first contributions

- **A theme**: one JSON file in `src/scribeo/themes/`. See [its README](src/scribeo/themes/README.md);
  `uv run tools/theme_gallery.py <name>` renders a preview.
- **A board**: one JSON file in `src/scribeo/boards/`, optionally with an OFL font in
  `src/scribeo/fonts/`. See [its README](src/scribeo/boards/README.md).
- **A language**: one `Language(...)` entry in `src/scribeo/languages.py`, with a test in
  `tests/test_languages.py`. Give it a deny list for anything that would run
  commands or reach the network.
- **A stack preset**: one TOML file in `src/scribeo/stacks/`.
- **A demo script**: add one to `examples/` that shows a feature off.

## Pull requests

- Keep one change per pull request, and say what it fixes and how you checked it.
- Add a test that fails without your change when you fix a bug.
- Write commit messages that say what changed and why.

By contributing you agree that your work is released under the
[MIT License](LICENSE), and to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

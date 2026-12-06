# Scribeo: rules for coding agents

Scribeo turns one JSON tutorial script into a narrated video (TTS, VS Code-style
typing, real code runs, Manim slides and diagrams). This file is the single set
of repo rules for every agent: Claude Code reads it through `CLAUDE.md`; Codex,
Cursor, opencode and Antigravity read it directly.

## Layout

```
src/scribeo/             the engine (one Python package) and its data:
  cli.py                 the `scribeo` command
  render.py              render a project or one script
  validate_script.py     the validator (`scribeo validate`)
  gen_script.py          LLM script drafts (`scribeo gen`)
  sync_video_gen.py      the renderer itself
  paths.py               where everything generated goes (single source of truth)
  themes/ boards/        editor colour themes, slide/diagram board styles (JSON)
  stacks/                framework presets (TOML)
  fonts/ icons/          bundled OFL fonts, vendored file and diagram icons
tests/                   pytest; tests/golden_frames.json is the pixel baseline
tools/                   gallery and README preview generators
examples/                committed demo scripts (quickstart, showcase)
docs/                    guide, logo, gallery images
skills/                  published agent skills (npx skills add / Claude Code plugin)
.claude-plugin/          Claude Code plugin + marketplace manifest
```

## Where generated files go: the one rule

Nothing generated is ever committed or written into `src/` or the repo root.
Every script, video, audio file and one-off generator lives under
`projects/<slug>/`:

```
projects/<slug>/
  scripts/<stem>.json    tutorial scripts, the only thing you author
  videos/<stem>.mp4      renders, derived from the script path
  assets/<stem>/         that script's per-step TTS audio
  build/                 one-off generators, notebooks, metadata, scratch

.cache/manim/            shared content-hashed Manim clips
.cache/runs/             shared code-execution results
.cache/icons/            file-type icons fetched on demand
```

`projects/` and `.cache/` are gitignored, so `git status` only ever shows engine
changes. `src/scribeo/paths.py` owns this layout.

**Do not:**
- write a `.json`, `.mp4` or scratch script to the repo root or into `src/`
- create a new top-level folder for a video series; use `uv run scribeo new <slug>`
- put non-script JSON (metadata, notes, curricula) in `scripts/`: anything there
  is treated as renderable; it belongs in `build/`
- pass an explicit `--out` / `SYNC_VIDEO_OUT`: the video and assets paths are
  derived from the script path, and overriding that is what scattered files in
  the first place

## Commands

```bash
uv run scribeo list                                # projects and what's rendered
uv run scribeo new my-course                       # scaffold a project
uv run scribeo render my-course                    # render every script in it
uv run scribeo render my-course/03_loops           # render one script
uv run scribeo render my-course --skip-rendered    # only what's missing

uv run scribeo validate projects/<slug>/scripts/<stem>.json --execute
uv run scribeo validate projects/<slug>/scripts/<stem>.json --fill-outputs  # write real outputs
uv run scribeo gen "<topic>" --project <slug>
uv run scribeo gen "<topic>" --project <slug> --explain       # allow slides/diagrams
uv run scribeo gen "<topic>" --project <slug> --stack django  # framework lesson

uv run ruff check .                  # lint (--fix to apply)
uv run ruff format .                 # format (CI runs --check)
uv run pyright                       # types
uv run pytest -q -m "not network"    # tests, minus the provider ones
```

Everything runs through **uv**; there is no venv to activate. Dependencies are
in `pyproject.toml`, pinned by `uv.lock`; `uv sync --all-extras` sets the
environment up. Never `pip install` into `.venv` directly.

## Validation gate

`scribeo validate` must pass with 0 errors before a script is considered done.
Fix every ERROR; for each WARNING either fix it or be able to say why it's fine.

## Engine changes must stay green

`ruff check .`, `ruff format --check .`, `pyright` and `pytest -m "not network"`
all pass on `main`, and CI runs them on every pull request. Keep it that way:
this repo has no known-red baseline to hide behind. Both tools are configured in
`pyproject.toml`, with a written reason beside every carve-out; extend the
reasons rather than silently widening an ignore list.

`tests/test_frame_golden.py` is a pixel gate: it fails if a render changes by
one pixel. The baseline is recorded on Windows (fonts differ per OS), so on
Linux or macOS it fails on font metrics alone; CI's Windows job is the check.
When pixels were *meant* to change, re-baseline from the hashes CI prints and
say so in the commit.

## Authoring skills

Read the matching skill in full before writing or editing any script under
`projects/<slug>/scripts/`:

- Tutorials, masterclasses, explainers: [skills/scribeo/SKILL.md](skills/scribeo/SKILL.md)
  with its references (shape catalog, validator codes, masterclass template)
- 9:16 shorts: [.claude/skills/shorts/SKILL.md](.claude/skills/shorts/SKILL.md)

`skills/` holds the **published** skills: `npx skills add Hasib105/scribeo` and
the Claude Code plugin (`.claude-plugin/`) install from there, so a published
skill must work outside a checkout (it calls `uvx --from git+…` when there is no
`src/scribeo/`). `.claude/skills/` and `.agents/skills/` hold pointers to it for
agents working in this repo, plus repo-only skills such as `shorts`; never copy
rules into a pointer. Every `SKILL.md` needs YAML frontmatter with `name`
(matching its folder) and `description`. Bump `version` in
`.claude-plugin/plugin.json` when a published skill changes, so plugin users
get the update.

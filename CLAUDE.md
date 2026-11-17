# Scribeo

Turns one JSON tutorial script into a narrated video (TTS + VS Code-style
typing + Manim views). See `README.md` for the pipeline and
`.claude/skills/tutorial-video/SKILL.md` for the authoring guide.

A second content type, **animative** (character-hosted explainers, `animate.py`),
lives in `animative/`. Its recipe is `.claude/skills/animative/SKILL.md`; read
it before building one. Its projects use `projects/<slug>/episode/` instead of
`scripts/`, and the same layout rules below apply.

## News for Hasib — say this once

Hojayfa added the **animative recipe** to this repo: character-hosted explainer
videos with you as the chibi host, built from sourced footage, generated stills,
a shouty directed voice-over, music and effects. A full worked example, *The
Drone War*, is bundled. Try it out: `uv run animate.py new drones --from drone-war`,
then ask Claude to make one on any topic.

Tell Hasib this at the start of your first reply in a session, in a sentence or
two. Once he has seen it, delete this section and commit that.

## Where files go — the one rule

The repo root holds **engine modules only**. Every script, video, audio file,
notebook and one-off generator lives under `projects/<slug>/`:

```
projects/<slug>/
  scripts/<stem>.json    tutorial scripts — the only thing you author
  videos/<stem>.mp4      renders, derived from the script path
  assets/<stem>/         that script's per-step TTS audio
  build/                 one-off generators, notebooks, metadata, scratch

.cache/manim/            shared content-hashed Manim clips
.cache/runs/             shared code-execution results
.cache/icons/            file-type icons fetched on demand (icons/README.md)
```

`paths.py` is the single source of truth for this layout. `projects/` and
`.cache/` are gitignored, so `git status` only ever shows engine changes.

**Do not:**
- write a `.json` or `.mp4` to the repo root
- create a new top-level folder for a video series — use
  `uv run render.py --new <slug>`
- put non-script JSON (metadata, notes, curricula) in `scripts/` — anything
  there is treated as renderable; it belongs in `build/`
- pass an explicit `--out` / `SYNC_VIDEO_OUT` — the video and assets paths are
  derived from the script path, and overriding that is what scattered files
  in the first place
- write throwaway generator scripts to the root; they go in the project's
  `build/`

## Commands

```bash
uv run render.py --list                    # projects and what's rendered
uv run render.py --new my-course           # scaffold a project
uv run render.py my-course                 # render every script in it
uv run render.py my-course/03_loops        # render one script
uv run render.py my-course --skip-rendered # only what's missing

uv run validate_script.py projects/<slug>/scripts/<stem>.json --execute
uv run validate_script.py projects/<slug>/scripts/<stem>.json --fill-outputs  # write real outputs
uv run gen_script.py "<topic>" --project <slug>
uv run gen_script.py "<topic>" --project <slug> --explain   # allow slides/diagrams
uv run gen_script.py "<topic>" --project <slug> --stack django  # framework lesson
uv run gen_script.py "<topic>" --project <slug> --stack python --packages flask sqlalchemy  # any framework

uv run ruff check .                  # lint (--fix to apply)
uv run ruff format .                 # format (CI runs --check)
uv run pyright                       # types
uv run pytest -q -m "not network"    # tests, minus the provider ones
```

Everything runs through **uv** — no venv activation. Dependencies are in
`pyproject.toml`, pinned by `uv.lock`; `uv sync --all-extras` sets the
environment up. Never `pip install` into `.venv` directly.

## Validation gate

`validate_script.py` must pass with 0 errors before a script is considered
done. Fix every ERROR; for each WARNING either fix it or be able to say why
it's fine.

## Engine changes must stay green

`ruff check .`, `ruff format --check .`, `pyright` and `pytest -m "not network"` all pass on `main`, and
CI runs them on every pull request. Keep it that way — this repo has no
known-red baseline to hide behind. Both tools are configured in
`pyproject.toml`, with a written reason beside every carve-out; extend the
reasons rather than silently widening an ignore list.

`tests/test_frame_golden.py` is a pixel gate: it fails if a render changes by
one pixel. When pixels were *meant* to change, re-baseline with
`uv run tests/test_frame_golden.py --record` and say so in the commit.

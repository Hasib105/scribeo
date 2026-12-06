# Synced code-tutorial video generator

[![CI](https://github.com/Hasib105/scribeo/actions/workflows/ci.yml/badge.svg)](https://github.com/Hasib105/scribeo/actions/workflows/ci.yml)

English voice (TTS) + VS Code-style typing animation, synced. Voice first →
duration → code types (or terminal runs) within that duration.

Supports **single-file** and **multi-file project** tutorials with a file tree,
editor tabs, and a scripted terminal panel.

See `.claude/skills/tutorial-video/SKILL.md` for the full authoring guide
(step schema, Python/CS tutorial templates, validation rules).

## Repo layout — where things go

Engine modules live in the repo root. **Everything else — every script, every
video, every byte of audio — lives under `projects/`.** Nothing is ever written
to the repo root, and `projects/` and `.cache/` are both gitignored, so git
only ever shows engine changes.

```
projects/<slug>/
  scripts/<stem>.json    the tutorial script — author here
  videos/<stem>.mp4      the render — derived from the script path
  assets/<stem>/         that script's per-step TTS audio
  build/                 one-off generators, notebooks, metadata, scratch

.cache/manim/            content-hashed Manim clips, shared across projects
.cache/runs/             code-execution results, shared across projects
.cache/icons/            file-type icons fetched on demand, shared
```

`paths.py` is the single source of truth. Naming a script is enough — its
video and assets directory are derived from it, so two projects can never
collide on `assets/step_000.mp3` the way they used to.

```bash
uv run render.py --list                    # projects and what's rendered
uv run render.py --new my-course           # scaffold projects/my-course/
uv run render.py my-course                 # render every script in it
uv run render.py my-course/03_loops        # render one script
uv run render.py my-course --skip-rendered # only what's missing
```

Never create a new top-level folder for a series — `uv run render.py --new <slug>`
instead. Never write a JSON or MP4 to the repo root.

## View modes

| Action | What you see | Renderer |
|--------|----------------|----------|
| `diagram` | Neon icon architecture diagrams (phone, LB, servers, DB, …) | Manim |
| `slide` | Title + bullets + optional highlight footer | Manim |
| `whiteboard` / `listing` | Numbered or bulleted progressive reveal (derivations, code listings) | Manim |
| `math` | Equation via matplotlib mathtext, wrapped in Manim | Manim |
| `type` / `open` / `create` / `run` | VS Code-style IDE, syntax-highlighted, real code execution on `run` | PIL |

All non-IDE views render through Manim — one visual language for every
explanation shot. No Excalidraw, no Mermaid, no PIL sketch boards.

```bash
uv run render.py --new demo
# author projects/demo/scripts/stateless.json, then:
uv run render.py demo/stateless
```

```json
{
  "action": "diagram",
  "diagram": {
    "title": "STATELESS",
    "nodes": [
      {"id": "phone", "shape": "phone", "color": "pink", "x": 80, "y": 140, "w": 220, "h": 440},
      {"id": "lb", "label": "LOAD BALANCER", "shape": "load_balancer", "color": "cyan", "x": 420, "y": 260, "w": 280, "h": 200},
      {"id": "srv", "shape": "servers", "color": "cyan", "x": 820, "y": 200, "w": 320, "h": 220}
    ],
    "edges": [],
    "annotations": []
  }
}
```

Full shape catalog (120 names, verified against the renderer by
`tests/test_catalog_sync.py`): `catalog.py`, or the generated
`.claude/skills/tutorial-video/references/shapes.md`. Never invent a shape
name — an unrecognized one silently renders a plain box.

Domains auto-detected by `gen_script.py`: `system_design`, `physics`,
`cs_theory`, `math`, `ml`, `programming`.

## Languages

The language of a file is its extension — there is no `lang` field to set.
`languages.py` is the registry; everything language-specific resolves through
it.

| What | Coverage |
|------|----------|
| Syntax highlighting | Anything Pygments knows (~500 languages). The registry pins the lexer where guessing is ambiguous; unknown extensions fall back to Pygments' filename guess, then plain text. |
| File icons, tabs, tree | Any extension — resolved from the Material Icon Theme manifest on demand. |
| Breadcrumb scope | Registry-driven: `func` for Go, `impl` for Rust, `class`/`def` for Python. |
| Manim views | Language-agnostic (plain text). |
| **Real execution** | 19 languages: bash, c, cpp, elixir, go, haskell, java, javascript, julia, lua, perl, php, python, r, ruby, rust, swift, typescript, zig. |

A `run` step's `cmd` must be a launcher the registry allows, naming one file
that exists at that point:

```
python main.py        go run main.go        node app.js
java Main.java        ruby app.rb           bash demo.sh
gcc main.c -o app     ./app                 # compile step, then run the artifact
```

Execution never runs the authored string — it runs the registry's own argv, so
a stray flag in a script can't reach a real process. Toolchains are looked up on
`PATH`. One that isn't installed runs from its official Docker image instead
(`eclipse-temurin` for Java, `golang`, `gcc`, `node`, `rust`, … — the `image`
on each toolchain), when Docker or Podman is available: no network, capped
memory, only the work dir mounted, image pulled on first use. So teaching a new
language needs no install on the host. `SCRIBEO_CONTAINERS=always` prefers the
image even when the toolchain is installed (same output on every machine);
`=off` disables it. With neither a toolchain nor a container engine, the step
keeps its written `output` (the validator flags this as `W-EXEC-UNAVAILABLE`,
since that output is then unverified). Compiler build caches live in
`.cache/toolchains/`, shared across runs — a per-run cache would recompile the
standard library every step.

Adding a language is one `Language(...)` entry in `languages.py`. Note that only
Python's gate understands the code (an AST walk); every other language is gated
by regex patterns, which is weaker by design — see that module's docstring.

## Frameworks

Any framework works without engine code or a new file. A script lists what the
lesson needs:

```json
"workspace": {"stack": "python", "packages": ["flask>=3", "SQLAlchemy>=2"]}
```

— or simply types a `requirements.txt`, `pyproject.toml` or `package.json`,
whose dependencies are installed automatically. Packages install once per
machine into `.cache/envs/`, and every CLI they bring (`flask`, `uvicorn`,
`django-admin`, `vitest`) becomes a valid `run`/`serve` command. Presets in
`stacks/` (`django`, `fastapi`, `express`, `react-vite`, …) are optional
shortcuts with a default version and notes. Details:
[the tutorial-video skill](.claude/skills/tutorial-video/SKILL.md#stacks--any-framework-no-engine-code-no-new-files).

## Install

Dependencies live in `pyproject.toml` and are pinned by `uv.lock`. `uv sync`
creates and manages `.venv` — you never activate it, `uv run` does that.

```bash
uv sync                       # core: render + default edge-tts voices
uv sync --extra llm           # + gen_script.py (Groq)
uv sync --extra tts-cloud     # + Deepgram / Gemini voices
uv sync --extra tts-local     # + local Kokoro TTS (large, pulls torch)
uv sync --all-extras          # everything
uv sync --group dev           # + pytest
```

`uv sync` prunes anything not in the lock, so pass the extras you actually
use — a bare `uv sync` will remove the optional TTS backends.

Also needed on the system: **ffmpeg**
(`winget install Gyan.FFmpeg` / `brew install ffmpeg`).

Run anything through uv — no venv activation, no `python` on PATH needed:

```bash
uv run render.py --list
uv run pytest
```

## Quickstart

A 30-second example lives in `examples/quickstart/`: one JSON script that
writes a small Python file, runs it for real, and narrates every step with the
free default voice.

```bash
uv sync
uv run validate_script.py examples/quickstart/scripts/01_hello_scribeo.json
SYNC_VIDEO_PROJECTS=examples uv run render.py quickstart/01_hello_scribeo
# -> examples/quickstart/videos/01_hello_scribeo.mp4
```

## Themes

Ten colour themes come with Scribeo. Pick one per script with a top-level
`"theme"`, or for one run with `--theme`:

```bash
uv run render.py --themes                       # list them
uv run render.py my-course --theme tokyo-night  # override for this run
```

| | |
| --- | --- |
| ![scribeo](docs/themes/scribeo.png) `scribeo` (default) | ![dracula](docs/themes/dracula.png) `dracula` |
| ![one-dark](docs/themes/one-dark.png) `one-dark` | ![monokai](docs/themes/monokai.png) `monokai` |
| ![github-dark](docs/themes/github-dark.png) `github-dark` | ![github-light](docs/themes/github-light.png) `github-light` |
| ![tokyo-night](docs/themes/tokyo-night.png) `tokyo-night` | ![catppuccin-mocha](docs/themes/catppuccin-mocha.png) `catppuccin-mocha` |
| ![nord](docs/themes/nord.png) `nord` | ![gruvbox-dark](docs/themes/gruvbox-dark.png) `gruvbox-dark` |

A theme colours everything: the IDE, syntax, terminal, notebook cells, browser
frame, and the Manim slides and diagrams. Each theme is one JSON file. To add
your own, see [`themes/README.md`](themes/README.md).

## Boards

The explanation shots (slides, diagrams, whiteboard reveals, math) have their
own style, separate from the IDE theme: a top-level `"board"`, or `--board`
for one run. Without one, they follow the IDE theme.

| | |
| --- | --- |
| ![chalkboard](docs/boards/chalkboard.jpg) `chalkboard` | ![whiteboard](docs/boards/whiteboard.jpg) `whiteboard` |
| ![blueprint](docs/boards/blueprint.jpg) `blueprint` | ![neon](docs/boards/neon.jpg) `neon` |
| ![notebook](docs/boards/notebook.jpg) `notebook` | ![terminal](docs/boards/terminal.jpg) `terminal` |
| ![classic](docs/boards/classic.jpg) `classic` | ![minimal](docs/boards/minimal.jpg) `minimal` |
| ![gradient](docs/boards/gradient.jpg) `gradient` | ![theme](docs/boards/theme.jpg) `theme` (default) |

Each board sets a background texture, colours and a bundled handwriting or
display font. See [`boards/README.md`](boards/README.md) to add your own.

## Script format (IDE)

```json
{
  "title": "Tiny Python Project",
  "files": { "main.py": "", "greet.py": "" },
  "active_file": "greet.py",
  "voice": "en-US-AndrewNeural",
  "theme": "dracula",
  "board": "chalkboard",
  "steps": [
    { "action": "type", "file": "greet.py", "say": "...", "add": "def hello(name):\\n", "cmd": "", "output": "" },
    { "action": "open", "file": "main.py", "say": "Switch to main...", "add": "", "cmd": "", "output": "" },
    { "action": "run", "file": "main.py", "say": "Run it...", "add": "", "cmd": "python main.py", "output": "Hello, Ada!" }
  ]
}
```

`files` declares every file the script may touch. A declaration with an empty
body is a placeholder: it appears in the explorer and the tab strip at the step
that first `create`s or `open`s it, not at frame one. Give a file a body here
only if it is already in the workspace when the video starts.

Legacy single-file scripts (`file` + `initial_code` + `add`-only steps) still work.

## Build

```bash
uv run render.py <slug>            # whole project
uv run render.py <slug>/<stem>     # one script
```

Videos land in `projects/<slug>/videos/`, TTS audio in
`projects/<slug>/assets/<stem>/`. `sync_video_gen.py` can also be called
directly — `uv run sync_video_gen.py <slug>/<stem>` — and derives the same
paths through `paths.py`.

## Validate before building

```bash
uv run validate_script.py projects/<slug>/scripts/<stem>.json --execute
uv run validate_script.py projects/<slug>/scripts/<stem>.json --fill-outputs  # write real outputs
```

Hard-fails on fabricated terminal output, narration/code mismatches, unknown
shape names, and (with `--execute`) scripted output that disagrees with what
the code actually prints. See
`.claude/skills/tutorial-video/references/validator-codes.md` for every
code. `gen_script.py` runs this automatically and does one Groq repair
round-trip on errors before writing the file.

## Checks

```bash
uv run ruff check .                  # lint (--fix to apply)
uv run pyright                       # types
uv run pytest -q -m "not network"    # tests, minus the provider ones
```

`.github/workflows/ci.yml` runs all three on every pull request. Both tools are
configured in `pyproject.toml`, and the reasoning behind each carve-out is
written there rather than left implicit:

* **ruff** is a bug-finding gate (`E,F,I,B,UP,RUF`), not a style gate. The
  refactoring families are deliberately off — they flag the renderer's explicit
  degradation paths and its aligned literal tables, which are choices, not
  oversights.
* **pyright** runs in `basic` mode and skips `manim_engine.py` /
  `manim_icons.py` / `manim_views.py`. Manim's stubs declare geometry as
  `Point3DLike` while its runtime takes plain lists, which is what those
  modules and Manim's own docs pass; that one disagreement produces 278 errors,
  none of them real. Ruff still covers those files and the golden-frame test
  covers their output.
* **pytest** marks the TTS provider tests `network`; they need Deepgram/Gemini
  keys and reach real endpoints, so CI skips them. Run them with
  `uv run pytest -m network`.

Types and tests run on Windows in CI on purpose: `tests/test_frame_golden.py`
compares rendered frames against recorded hashes, and the renderer picks its
font from an OS-specific list (Consolas here, DejaVu on Linux), so the baseline
is only valid on the platform that recorded it.

## Notes
- `.env` is gitignored — never commit API keys.
- **`run` steps execute for real by default** (`code_runner.py`): the
  terminal shows the actual stdout/traceback of the accumulated file, not
  just the scripted `output`. A source safety gate refuses anything that
  spawns a process, opens a socket or writes files, falling back to the
  scripted `output` in that case. Set `SYNC_VIDEO_EXECUTE=0` to disable
  execution entirely. See **Languages** below for what runs.
- Each typed `add` gets a trailing newline so accumulated code stays on separate lines.
- Math uses **matplotlib mathtext** (no LaTeX install needed/used anywhere in
  this pipeline) rendered into a Manim `ImageMobject`. Formulas must not be
  dumped into `type`/`add` — use a `math` step.
- Manim clips are cached under `.cache/manim/`, keyed by content + duration +
  a renderer version (bumped whenever a change would alter already-rendered
  pixels, so stale caches can't silently linger).
- Manim rendering is deliberately **serial**, not thread-pooled — its
  `tempconfig` mutates process-global state, and running two scenes
  concurrently in threads was verified to corrupt one of them.
- Voice is prefetched concurrently (async TTS); Manim views are then warmed
  serially using the exact per-step audio durations, so a rebuild with
  unchanged steps is a fast cache hit for every view, not a re-render.
- Each step's voice is attached to that step's video clip so canvas and audio stay in sync.
- The IDE editor is syntax-highlighted (pygments) and, on a `run` step,
  focuses/dims to the lines added since the last run on that file instead of
  always showing the file's tail.

## License

[MIT](LICENSE). The bundled file icons are from the
[Material Icon Theme](https://github.com/material-extensions/vscode-material-icon-theme)
(MIT, see [icons/LICENSE](icons/LICENSE)).

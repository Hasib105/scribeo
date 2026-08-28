---
name: tutorial-video
description: >
  Author or fix a tutorial script JSON for the code-tutorial-video-gen
  pipeline — programming tutorials with explanation (Python and CS are the
  worked tracks; Go, JavaScript, Rust, C and 15 more execute for real too) and
  computer-science tutorials with explanation, rendered as narrated VS-Code
  typing, real terminal output, and Manim diagrams/slides/whiteboards. Use when
  the user asks to make, plan, script, or fix a tutorial video, a lesson
  script, a tutorial script JSON, or a video about a programming or CS topic.
---

# Tutorial video script authoring

This pipeline turns one JSON script into a narrated video: `uv run render.py
<slug>/<stem>` reads `projects/<slug>/scripts/<stem>.json`, generates TTS per
step, renders each step to a clip (VS Code-style IDE, or a Manim view), and
concatenates them into `projects/<slug>/videos/<stem>.mp4`. Every step's `say`
sets that clip's duration.

## Where files go — read this before creating anything

Every script, video and audio file lives under `projects/<slug>/`. Nothing
goes in the repo root, and no new top-level folder is ever created for a
series.

```
projects/<slug>/
  scripts/<stem>.json    author the script HERE
  videos/<stem>.mp4      render lands here automatically
  assets/<stem>/         that script's TTS audio
  build/                 one-off generator scripts, notes, metadata JSON
```

* New series → `uv run render.py --new <slug>` first, then author into
  `projects/<slug>/scripts/`.
* Existing series → `uv run render.py --list` to see the slugs.
* Non-script JSON (metadata, notes) belongs in `build/`, never in
  `scripts/` — anything in `scripts/` is treated as renderable.
* Never pass an explicit output path. `paths.py` derives the video and
  assets directory from the script path; overriding it is how files ended up
  scattered.

## Why this skill exists — the three real bugs it prevents

1. **Fabricated terminal output.** A `run` step's `output` used to be
   whatever the LLM typed, not what the code actually prints — the video
   could show output for a function that doesn't exist yet. The pipeline now
   really executes `run` steps (see `code_runner.py`), but the script you
   write should still be internally honest, because `validate_script.py`
   will catch a mismatch as a hard error.
2. **Narration/code mismatch.** A step's `say` narrating a different
   function than the one in `add`. Caught as `W-SAY-CODE-MISMATCH` /
   `E-SAY-WRONG-STEP`.
3. **Invented shape names.** The Manim diagram renderer silently draws a
   plain box for any shape name it doesn't recognize. `references/shapes.md`
   is the complete, verified list — never use a name that isn't in it.

## The six rules

- **R1 — Never invent terminal output.** A `run` step's `output` must be
  exactly what the code typed *so far* prints. If unsure, don't guess —
  leave it and let `validate_script.py --execute` tell you the real value,
  or run the accumulated file yourself with `uv run python <file>`.
  Never write output for code that appears in a *later* step.
- **R2 — One idea per step; narrate what's on screen.** `say` must name the
  identifiers *this* step's `add` introduces, and must not talk about
  identifiers from other steps.
- **R3 — Explain before code.** Per concept: `slide` (what/why, 3-4 bullets)
  → `type` (minimal snippet) → `run` (real output) → one-line takeaway
  (`whiteboard`). Never open a concept with bare syntax.
- **R4 — Small `add` chunks.** 1-6 source lines per `type`/`create`, ≤72
  chars per line. When a file passes ~25 lines, start a new file
  (`01_basic.py`, `02_map.py`, …) — the editor only shows ~15 rows.
- **R5 — Use `focus` on `run` when it's not obvious.** The renderer already
  defaults a `run` step's editor focus to "the lines added since the last
  run on this file," so you usually don't need to set it explicitly. Set
  `"focus": [start, end]` (1-based source lines) only when you want it to
  point somewhere else.
- **R6 — No LaTeX in `add`.** Math goes in a `math` step. Math steps render
  via matplotlib mathtext (no LaTeX install on this machine) — plain
  mathtext syntax (`x^2`, `\frac{a}{b}`, `\sigma`) works fine.

## Step schema

See `references/step-schema.md` for the full field table. Actions:
`slide`, `diagram`, `math`, `whiteboard`, `listing` (all render via Manim —
`references/shapes.md` has the diagram shape catalog) and `type`, `open`,
`create`, `run` (the VS Code-style IDE, real code execution on `run`).

## Languages other than Python

The tracks below are Python and CS because that's what most videos are. The
pipeline itself is not Python-only: name the file with the right extension and
highlighting, icons, tabs and the breadcrumb all follow. There is no `lang`
field — the extension *is* the declaration.

`run` steps really execute in 19 languages (bash, c, cpp, elixir, go, haskell,
java, javascript, julia, lua, perl, php, python, r, ruby, rust, swift,
typescript, zig). Write the idiomatic command:

```json
{"action": "run", "cmd": "go run main.go", "output": "[1 2 3 4] 4"}
{"action": "run", "cmd": "node app.js",    "output": "[ 2, 4, 6 ]"}
{"action": "run", "cmd": "gcc main.c -o app", "output": ""}
{"action": "run", "cmd": "./app",          "output": "42"}
```

R1 still applies, and now bites in every one of those languages: `--execute`
compares your `output` against what the code really prints. Two cases to know:

* A language with **no** runner (`.cs`, `.kt`, `.sql`, `.dart`) renders fine but
  its output can't be verified — you are hand-writing it, so check it yourself.
* A language whose toolchain isn't installed here reports
  `W-EXEC-UNAVAILABLE`. That is a real gap in verification, not noise: say so
  rather than waving it through.

Go and other tab-indented languages: use real tabs in `add`; they are expanded
to 4 columns for display.

## Track A — Python tutorial with explanation (priority #1)

See `references/python-track.md` for a full worked before/after example.
Six-beat template per concept, repeated 4-6 times per video, new file each
time:

```
slide       what & why, 3-4 bullets, no syntax
type        the minimal snippet (1-6 lines), say names the new identifiers
run         real output
whiteboard  the rule generalized in 2-3 short lines
type        a contrasting second case (edge case / wrong way)
run         real output for the contrast
```

## Track B — Computer science tutorial with explanation (priority #2)

See `references/cs-track.md` for a full worked example (hash tables).
Seven-beat template:

```
slide       the problem, in plain language
diagram     the structure — pick shapes from references/shapes.md's
            data_structure / cs_algorithms categories
whiteboard  the invariant or complexity, 2-4 lines
type + run  a short EXECUTABLE Python model of the concept — turns
            unverifiable narration into verifiable output, even for a
            pure-theory topic
diagram     the structure after an operation (a second frame)
slide       takeaways
```

## Picking a shape

Read `references/shapes.md` (generated from `catalog.py` — the only source
of truth; it is kept in sync with the renderer by `tests/test_catalog_sync.py`).
Pick by the "use for" column. Never invent a name. 2-4 distinct shapes per
diagram. Always set `x, y, w, h`.

## Validation gate — mandatory before calling a script done

```bash
uv run validate_script.py projects/<slug>/scripts/<stem>.json --execute
```

Fix every **ERROR**. For each **WARNING**, either fix it or be able to say
why it's fine. If `--execute` finds the scripted `output` doesn't match the
real run, update the JSON's `output` to the real value it reports, then
re-read that step's `say` — the narration was written against the old
(wrong) output, so it may now be describing the wrong thing (rule R2).

See `references/validator-codes.md` for what each code means and how to fix it.

## Generating with gen_script.py (Groq path)

`uv run gen_script.py "<topic>" --out projects/<slug>/scripts/<stem>.json`
detects intent/domain, builds a prompt from the same `catalog.py` shape
reference this skill uses, calls Groq, validates the result, and does one
automatic repair round-trip on errors. It refuses to write the file if
validation still fails (`--force` overrides). Always pass `--out` with a
path inside a project — the default writes to the repo root.
Prefer authoring directly with this skill for anything on the priority
tracks — a 70B model via `gen_script.py` is a reasonable fallback for
system-design/math topics.

## Build

```bash
uv run render.py <slug>/<stem>     # one script
uv run render.py <slug>            # the whole project
```

Reads `projects/<slug>/scripts/<stem>.json`, writes
`projects/<slug>/videos/<stem>.mp4`. Real code execution is
on by default (`SYNC_VIDEO_EXECUTE=0` to disable) — a `run` step's terminal
shows the actual output/traceback of the accumulated file, not the scripted
`output`, unless execution is refused by the safety gate in `code_runner.py`.

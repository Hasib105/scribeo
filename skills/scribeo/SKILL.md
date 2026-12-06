---
name: scribeo
description: Make narrated tutorial and explainer videos with Scribeo from one JSON script - coding lessons with real code running in a VS Code-style editor, framework and frontend lessons with live servers and browsers, DevOps/Terraform, math and science explainers with Manim slides, diagrams, plots and equations, system design walkthroughs, and courses narrated in other languages. Use when the user asks for a tutorial video, coding lesson, course video, explainer, screencast or edtech video, or to write, validate or render a Scribeo script.
---

# Scribeo: tutorial and explainer videos from a JSON script

Scribeo turns one JSON script into a finished MP4: a voice reads each step's
`say`, the code is typed at a human pace in a VS Code-style (or Jupyter) editor,
`run` steps **really execute** and show the true output, and Manim draws slides,
diagrams, plots and equations when a picture explains better than code.

You write the script; the validator checks it against the real code before
anything renders. Never invent terminal output: let `--fill-outputs` write it.

## Setup: how to run `scribeo`

Pick the first that applies, and use it as `scribeo` everywhere below:

| Where you are | Command |
| --- | --- |
| Inside a Scribeo checkout (there is `src/scribeo/`) | `uv run scribeo …` |
| `scribeo` is already on PATH (`scribeo --version` works) | `scribeo …` |
| Anywhere else | `uvx --from git+https://github.com/Hasib105/scribeo scribeo …` |

Needs [uv](https://docs.astral.sh/uv/); uv fetches Python 3.12+ itself. For a
permanent install: `uv tool install git+https://github.com/Hasib105/scribeo`.

Optional extras, only when a lesson needs them: `tts-cloud` (Deepgram and Gemini
voices), `browser` (frontend `browser` steps; needs Chrome or Chromium), `stem`
(circuits and molecules). Name them in the package spec:

```bash
uvx --from 'scribeo[tts-cloud,browser] @ git+https://github.com/Hasib105/scribeo' scribeo …
uv tool install 'scribeo[tts-cloud,browser,stem] @ git+https://github.com/Hasib105/scribeo'
```

Outside a checkout, Scribeo works in the **current folder**: it creates
`projects/` and `.cache/` there. API keys go in a `.env` in that folder (or the
environment). With no key the narration uses the free Edge voices, which need
internet.

## Workflow

```bash
scribeo new my-course                                   # scaffold projects/my-course/
# write projects/my-course/scripts/01_topic.json (leave every run "output" empty)
scribeo validate projects/my-course/scripts/01_topic.json --fill-outputs   # real outputs in
scribeo validate projects/my-course/scripts/01_topic.json --execute        # 0 errors required
scribeo render my-course/01_topic                       # -> projects/my-course/videos/01_topic.mp4
scribeo render my-course --theme dracula --board chalkboard   # restyle a run, scripts unchanged
scribeo list | themes | boards                          # what exists
```

Scripts **always live in `projects/<slug>/scripts/<stem>.json`**; the video and
audio paths are derived from it. Never pass `--out`. Fix every validator ERROR;
for each WARNING fix it or be able to say why it is fine.

## Worked examples: copy the closest one

Every kind of video below exists as a validated, rendered one-minute script.
Start from the closest instead of a blank file (in a checkout they are in
`examples/showcase/scripts/`; otherwise fetch the raw file):

| Making… | Start from | It shows |
| --- | --- | --- |
| A coding lesson | [`01_coding_python.json`](https://github.com/Hasib105/scribeo/blob/main/examples/showcase/scripts/01_coding_python.json) | `create` / `type` / `run`, a `theme` |
| A framework lesson with a live server | [`02_framework_fastapi.json`](https://github.com/Hasib105/scribeo/blob/main/examples/showcase/scripts/02_framework_fastapi.json) | `workspace.stack`, `serve`, `request`, `stop` |
| A frontend lesson | [`03_frontend_react.json`](https://github.com/Hasib105/scribeo/blob/main/examples/showcase/scripts/03_frontend_react.json) | the `react-vite` stack, `browser` clicks and typing |
| DevOps / infrastructure | [`04_deploy_terraform.json`](https://github.com/Hasib105/scribeo/blob/main/examples/showcase/scripts/04_deploy_terraform.json) | `"workspace": true`, `terraform init` / `apply` |
| A science explainer | [`05_physics_projectile.json`](https://github.com/Hasib105/scribeo/blob/main/examples/showcase/scripts/05_physics_projectile.json) | `slide`, icon diagram, `math`, `plot`, a `board` |
| A math explainer checked by code | [`06_math_derivative.json`](https://github.com/Hasib105/scribeo/blob/main/examples/showcase/scripts/06_math_derivative.json) | `math` + `plot`, then code that verifies it |
| System design | [`07_system_design_request.json`](https://github.com/Hasib105/scribeo/blob/main/examples/showcase/scripts/07_system_design_request.json) | `flow` and `hub` layouts, neon icons, edge labels |
| A compiled language | [`08_rust_borrow.json`](https://github.com/Hasib105/scribeo/blob/main/examples/showcase/scripts/08_rust_borrow.json) | `rustc` build then `./main` run |

Raw files: `https://raw.githubusercontent.com/Hasib105/scribeo/main/examples/showcase/scripts/<name>.json`.

## Scope

- **Narrow topic** → one focused 5–8 minute video.
- **Medium topic** → one 10–18 minute video, or 2–4 parts.
- **Broad topic (OOP, DSA, system design)** → outline the series first, script one part, and say what the other parts cover. Don't pretend 6 minutes covers it.

## Beginner-clear style: the default for a new video

Topics may be advanced, but write for **a beginner who wants to learn the
advanced topic**: slow, concrete, the picture before the code. This overrides
"IDE only until asked" below for the one small picture in point 2.

1. **`"pace": "slow"`** at the top level (steady 18–24 chars/s, linear — real
   typing speed, never stretched). `scribeo validate` warns `W-PACE-CHUNK` when a step is too big.
2. **Clear picture first (20–40 s):** a `slide` with the problem in plain words
   ("your program gives the wrong total and you don't know why"), one everyday
   comparison, then ONE small `diagram` (≤ 5 nodes) of how the thing works.
   Then code.
3. **Code sync — 1 to 3 lines per `type` step.** The `say` explains exactly
   the line(s) being typed, in order, while they appear: name the line, then
   say what it does and why. Never summarise a block that's already typed.
   A function = header step, then body 1–3 lines at a time.
4. **Define every term the first time** it is said (breakpoint, stack,
   frame, closure…) in one short plain sentence. No jargon chains.
5. **After every `run`, walk through the output** line by line in a follow-up
   `open` step (or the run's `say`), pointing at what changed.
6. **One idea per file / section.** Small, real examples (prices, students,
   shopping cart), not abstract `foo`/`bar`.
7. **End with a recap `slide`:** 3–4 bullets ≤ 40 chars.
8. Speak ~2.5 words/s worth of narration per step; 15–45 words per code step.

## Visual mode — IDE only until asked

**A long video is `create` / `type` / `open` / `run` and nothing else.** No
intro slide, no roadmap, no chapter card, no diagram, no recap — the teaching
lives in `say` over an IDE frame. A diagram or a slide is an *explanation of the
topic*, and explanations are opt-in.

The gate opens when the user asks for one — "explain", "with explanation",
"diagram this", "add a roadmap" — and only for what they asked for. Adding a
roadmap slide because the topic is broad, or a diagram because the concept feels
abstract, is not the user asking.

`scribeo gen` enforces this: `allows_views()` decides from the topic wording
(or `--explain`), the shape catalog and diagram rules are held out of the prompt
entirely on the IDE-only track, and `postprocess` **drops** any view step that
comes back anyway. Hand-authored scripts get no such gate, so the rule is yours
to keep.

When views have been asked for:

- `slide` — intro, roadmap, section title (`"centered": true`), recap, comparison. Narration must match the visible title, bullets, and highlight.
- `diagram` — only when a mental model needs structure: relationships, memory references, architecture, data movement. Pick a `layout` that matches the idea and never write coordinates (see "Diagrams" below); shapes come from the catalog in `references/shapes.md`.
- `whiteboard` / `math` / `listing` — only when explicitly useful or requested.

## Which IDE

- **Default is VS Code style**. Omit `"ide"`, or set `"ide": "vscode"`.
- **`"ide": "jupyter"` is for Python only**, and only for notebook-style lessons or when the user asks. A non-Python script asking for jupyter is forced back to vscode by the renderer.

## Masterclass & Tutorial Architecture

A masterclass is still IDE-only by default. Length is not a reason to add
slides — a 40-minute course of `create`/`run` pairs on well-named files is the
default shape, and chaptering comes from fresh files and narration:

```
[ Code 01_blueprint + Run ]  →  [ Code 02_self + Run ]  →  [ Code 03_state + Run ]  →  ...
```

**Only once the user has asked for explanation views**, the slide-framed
progression below becomes available:

```
[ Roadmap Slide ]  →  [ Chapter 1 Card ]  →  [ Code 01 + Run ]  →  [ Code 02 + Run ]  →  [ Chapter 2 Card ]  →  ...
```

Sections 1 and 2 below describe that opt-in shape. Sections 3 and 4 apply
always.

### 1. Opening Roadmap Slide (opt-in)
Once views are asked for, open a masterclass with a roadmap slide establishing the curriculum:
```json
{
  "action": "slide",
  "say": "Welcome to the definitive guide on Python Object-Oriented Programming. In this deep dive, we explore classes, inheritance, encapsulation, and magic methods. Here is the full roadmap of everything we will cover.",
  "reveal": "all",
  "slide": {
    "title": "Python OOP Masterclass",
    "bullets": [
      "Classes vs Objects (The Blueprint)",
      "The Constructor & Self in Depth",
      "Instance Variables vs Class Variables",
      "Class Methods & Static Methods",
      "Inheritance & the Super Function",
      "Polymorphism & Multiple Inheritance",
      "Encapsulation, Getters, and Setters",
      "Advanced Magic (Dunder) Methods"
    ],
    "style": "numbered"
  }
}
```

### 2. Chapter Title Slides (opt-in)
With views asked for, a centered chapter card makes a clean transition into a new conceptual section:
```json
{
  "action": "slide",
  "say": "Let's start at the absolute foundation. What exactly is a class, and how does it differ from an object?",
  "reveal": "all",
  "slide": {
    "title": "Chapter 1: The Blueprint",
    "subtitle": "Classes vs Objects",
    "centered": true
  }
}
```

### 3. Modular File Progression
For multi-part concepts, create sequential, focused files (`01_empty_class.py`, `02_type_check.py`, etc.) or structured multi-file modules (`main.py`, `models.py`, `service.py`). Modular files keep terminal output clean and make each concept distinct.

Declare all of them in `files` with an empty body — an empty declaration is a
*placeholder*, and the explorer and tab strip stay empty of it until the step
that `create`s or `open`s it. So a nine-file course opens on one file and grows
a row per chapter, instead of spoiling the syllabus in frame one. Give a file a
non-empty body in `files` only when it is genuinely already in the workspace
(a data file, a module the lesson reads but never writes).

### 4. Paired Code & Run Actions
Every code addition (`create` or `type`) must be paired with a corresponding `run` step that executes the code and displays the real terminal output:
```json
{
  "action": "create",
  "file": "01_empty_class.py",
  "say": "A class is a blueprint. Creating a User class and instantiating user1 creates a unique object in memory.",
  "add": "class User:\n    pass\n\nuser1 = User()\nprint(user1.__class__.__name__)\n"
},
{
  "action": "run",
  "file": "01_empty_class.py",
  "cmd": "python 01_empty_class.py",
  "output": "User",
  "say": "Printing the class name confirms that user1 was instantiated directly from our User blueprint."
}
```

---

### 5. Tools, frameworks and a persistent workspace

A `run` step can call a project tool, not just `python file.py`:

| `cmd` | Needs in `files` |
|---|---|
| `pytest -q test_cart.py`, `python -m pytest -k add` | — |
| `python -m unittest -v` | — |
| `python manage.py migrate` / `test` / `check` | `manage.py` |
| `npm test`, `npm run build`, `node --test` | `package.json` (npm only) |
| `go test ./...` | — |
| `cargo test`, `cargo run` | `Cargo.toml` |
| `terraform init`, `terraform plan`, `terraform apply -auto-approve` | a `.tf` file; set `"workspace": true` so state carries between steps. Needs `terraform` on PATH. Provisioners, `external` and `http` data sources are refused. |

Arguments are forwarded to the tool as written; any that point outside the
work dir (`../x`, `/etc`, `C:\\x`) are refused. A tool that isn't installed is
reported as unavailable — it never falls back to plain `python`.

By default every `run` starts from a clean directory. When a lesson builds on
what an earlier command left behind (`migrate` then `test`, `npm install` then
`npm test`), set top-level `"workspace": true`: all `run` steps then share one
persistent directory, exactly like the viewer's own terminal.

#### Stacks — any framework, no engine code, no new files

Name a language (or a preset) and list the packages the lesson needs:

```json
"workspace": {"stack": "python", "packages": ["flask>=3", "SQLAlchemy>=2"]}
```

Or let the lesson's own manifest say it: when the script types or declares a
`requirements*.txt`, `pyproject.toml` or `package.json`, its dependencies are
installed too — a lesson that `create`s `requirements.txt` with `flask` needs
nothing else (`"workspace": {}` even picks the language from that file).
`"detect": false` turns manifest reading off.

`stack` is either a **language** (`python`, `javascript`, `typescript`, `go`,
`rust`, `ruby`, `java`, …) or a **preset** shipped with Scribeo (`django`,
`fastapi`, `flask`, `express`, `react-vite`, `uv`, …). A preset is only a
shortcut — a default version, its packages, the output noise it prints and
authoring notes. Script `packages` win over a preset's pin of the same
package; a manifest only adds packages nobody named yet. Packages install for
Python (uv/pip) and JavaScript (npm); Go and Rust fetch dependencies from the
lesson's `go.mod` / `Cargo.toml` on first build.

Optional extras on the same object: `"ignore": ["*.db"]` (hide from the
explorer), `"normalize": ["regex"]` (output noise to ignore when re-checking),
`"ready": "regex"` (a server's "I'm up" line), `"allow": [...]`.

Packages are installed once per machine into `.cache/envs/`, and **every CLI
they install becomes a valid `cmd`** — `django-admin startproject mysite .`,
`flask --app app run`, `uvicorn main:app`, `vitest run`.

Files a command generates (`startproject`, `startapp`, `makemigrations`)
appear in the explorer on their own. `type` or `create` on one of them
appends below what the command wrote — e.g. `INSTALLED_APPS += ["shop"]` at
the end of `settings.py`. Never retype a generated file. A preset's own
authoring notes live in its TOML `notes` field.

#### Servers — serve, request, stop

A workspace can run one dev server in the background:

```json
{"action": "serve", "cmd": "uvicorn main:app --port 8000", "say": "..."},
{"action": "request", "url": "/items/1", "say": "..."},
{"action": "request", "method": "POST", "url": "/items", "body": {"name": "pen"}, "say": "..."},
{"action": "request", "url": "/items/1", "status": true, "say": "..."},
{"action": "stop", "say": "..."}
```

- `serve` waits for the server's ready line (the stack's `ready`, a step's own
  `ready` regex, or else the first local URL it prints) and shows its startup
  log. Requests go to the URL it printed, so the port is never guessed.
- `request` is drawn as the equivalent `curl` command; the output is the
  response body (`"status": true` adds the `HTTP/1.1 200 OK` line). `body`
  as an object/list is sent as JSON. URLs are paths on the lesson's server.
- Editing code between requests restarts the server before the next one, the
  way a dev server's reloader would (in-memory state starts over).
- `stop` shows `^C` and the server's own shutdown log. A server still running
  at the end of the script is stopped automatically.

#### Frontends — browser steps

With a server running, a `browser` step opens a page, does what it says and
shows the result in a browser window — a real 2x screenshot after each action,
with a cursor that travels to what is clicked and typing that appears as it
happens:

```json
{"action": "serve", "cmd": "vite --port 5173", "say": "..."},
{"action": "browser", "url": "/", "do": [{"click": "#add"}, {"click": "#add"}], "say": "..."},
{"action": "browser", "url": "/", "do": [{"type": ["#name", "Ana"]}], "say": "..."}
```

Actions: `{"click": sel}`, `{"type": [sel, text]}`, `{"press": key}`,
`{"wait": sel}` (e.g. `"text=Count: 2"`). Give clickable elements an `id`.
Each `browser` step loads the page fresh. `"animate": true` captures a few
extra frames after clicks so CSS transitions show. The step's `output` is the
page's visible text — `--fill-outputs` writes it, the validator compares it.

Needs `uv sync --extra browser` and an installed Chrome, Chromium or Edge (no
browser download; `SYNC_VIDEO_BROWSER=/path/to/chrome` to pick one). Without
them the validator warns and the video holds the editor instead.

#### Terminal only when needed

Every VS Code script defaults to `"terminal": "auto"` (the Jupyter layout keeps
its classic panel): the terminal panel is
hidden while code is typed (the editor gets the full height), slides in for
`run`, `request`, `serve` and `stop` output, stays while the narration is
still on that output, and collapses at the next code change. Commands are
typed at the prompt like a person would (Enter, then the output streams in
line by line and a fresh prompt returns), so a `serve` step shows
`python manage.py runserver` being typed and its real startup log; while the
server runs a small "● running · localhost:PORT" badge stays even with the
terminal collapsed, and `stop` shows `^C` and the prompt coming back. A plain
file can run as `uv run main.py` as well as `python main.py`. Force it per step
with `"terminal": true/false`, or keep the classic always-on panel with
top-level `"terminal": "show"`.

The explorer follows the same idea: only the folders on the way to the file on
screen are open, every other folder is a single closed row, and `.git` never
appears.

#### Activating a virtual environment

In a workspace, `run` steps may be `source .venv/bin/activate` (or
`.venv\Scriptsctivate`) and `deactivate`. They are real: until `deactivate`,
commands run inside that venv — `pytest`, `uvicorn`, `python x.py` use its
programs, no `uv run` needed — and the terminal prompt shows the environment's
name, `(todo-api) $ pytest -q`. A created `.venv` appears in the explorer as one
closed folder (only its `pyvenv.cfg` is ever collected).

**Commands belong in the terminal, not in a file.** Never type `uv add ...` into
a `.sh` file and then `run` it: a `run` step already draws `$ cmd` and its real
output in the terminal, which slides in for the run and away again for the code.
A script may start with a `run` step and an empty editor.

#### Lessons about guarded modules

The runner's safety gate refuses imports like `signal` or `subprocess`. A
lesson *about* one of them can exempt it: `"workspace": {"allow": ["signal"]}`
(module names, bare calls, `module.attr`, or a pattern gate's reason text).

**Leave `output` empty and fill it from the code** instead of writing it:

```bash
scribeo validate projects/<slug>/scripts/<stem>.json --fill-outputs
```

That runs every step, writes the real transcript into each empty `output`,
saves the file, then validates. `--refill` overwrites outputs already there.
Timings, memory addresses, ports and dates are ignored when outputs are
compared, so `2 passed in 0.03s` still matches a later `0.05s` run.

## Instructor Narration & Grounding Rules

### 1. Grounding (Crucial for `scribeo validate`)
`scribeo validate` checks that narration and output match the visible code:
- **Mention declared names**: When a step declares a class (`class BankAccount`), function (`def deposit`), or variable (`total_count`), the `say` string **must mention that identifier** (e.g. "In BankAccount, we define deposit...") to avoid `W-SAY-CODE-MISMATCH`.
- **Never narrate ahead**: Do not mention classes or functions that haven't been typed yet (`E-SAY-WRONG-STEP`).
- **Authentic terminal output**: `run.output` must match what the command actually prints. Never fabricate output tokens (`E-OUTPUT-UNGROUNDED`).

### 2. Narration Pacing & Balance
- **Typing speed**: The engine types at ~24 to 38 characters per second (`"pace": "slow"`: steady 18 to 24, linear — use it for every new video).
- **Narration length**: Aim for balanced word counts (roughly 15–45 words per code step). Narration that is too short leaves silent typing; narration that is too long creates dead air after typing finishes (`W-SAY-LENGTH`).
- **Colour theme**: a top-level `"theme"` picks the look: `scribeo` (default), `dracula`, `one-dark`, `monokai`, `github-dark`, `github-light`, `tokyo-night`, `catppuccin-mocha`, `nord`, `gruvbox-dark`. Leave it out to keep the default. `scribeo validate` flags an unknown name (`E-THEME`). Previews: [themes gallery](https://github.com/Hasib105/scribeo/tree/main/docs/themes).
- **Board style**: a top-level `"board"` styles the slides, diagrams, listings and math: `theme` (default, follows the IDE theme), `chalkboard`, `whiteboard`, `blueprint`, `neon`, `notebook`, `terminal`, `classic`, `minimal`, `gradient`. It is independent of `"theme"`. `scribeo validate` flags an unknown name (`E-BOARD`). Previews: [boards gallery](https://github.com/Hasib105/scribeo/tree/main/docs/boards).

---

## Voices

Specify the voice in the top-level script config `"voice"`:

| Provider | Voice Identifier | Description |
|---|---|---|
| **Deepgram** | `deepgram:aura-2-odysseus-en` | Authoritative, clear male voice (recommended for masterclasses) |
| **Deepgram** | `deepgram:aura-2-arcas-en` | Professional, natural male voice |
| **Deepgram** | `deepgram:aura-2-orpheus-en` | Expressive, engaging voice |
| **Kokoro** | `kokoro:am_puck` | Clear, crisp British English narrator |
| **Kokoro** | `kokoro:af_heart` | Warm, clear female narrator |
| **Edge-TTS** | `en-US-GuyNeural` | Standard American male tech narrator (default) |
| **Edge-TTS** | `en-US-AriaNeural` | Expressive American female narrator |
| **Edge-TTS** | `en-GB-RyanNeural` | British male narrator |
| **Gemini** | `gemini:Puck` | Gemini Cloud TTS voice |

### Narration language

Narration is English unless the script says otherwise. To narrate in another
language, set the top-level `"language"` field — a code, name or alias from
`speech.LANGUAGES` (`bn`/`bangla`/`bengali`, `hi`, `es`, `ja`, …):

```json
{
  "title": "Module 01 - Variables (Bangla)",
  "voice": "gemini:Achird",
  "language": "bn",
  "steps": []
}
```

Three rules, all handled by `speech.plan_voice`:

- **An unrecognised language falls back to English** rather than failing the
  render, so a typo costs you a note in the log, not a run.
- **A provider that cannot speak the language hands off to edge_tts**, which
  covers every language in the table. Groq and Deepgram are English-only;
  Gemini is multilingual and is what to use for non-English narration. Keeping
  the language matters more than keeping the provider — the narration text is
  already written in that language.
- **A missing API key also hands off to edge_tts**, so no credential means a
  plainer voice, not a crash.

### API keys and rotation

Keys live in `.env` (gitignored) or the environment — never in a script. See
`.env.example`. One variable takes one key or many, comma-separated:

```bash
GEMINI_API_KEY=key_one,key_two,key_three
```

Extra keys are rotated when one hits its quota, which a full course will do:
a rate-limit error moves to the next key immediately, and only once every key
is spent does the ring back off. Any other error (bad request, revoked key)
fails at once instead of being replayed against every remaining key.
Duplicates are dropped, so a repeated key cannot fake rotation headroom.

---

## Visual View Modes Reference

| Action | Purpose | Key Fields |
|---|---|---|
| `create` | Create a new file (or overwrite existing) and type code | `file`, `add`, `say` |
| `type` | Append code to the active file | `file`, `add`, `say` |
| `open` | Switch the active editor tab to another file | `file`, `say` |
| `run` | Execute code in the terminal and display output | `file`, `cmd`, `output`, `say` |
| `slide` | Title slide, chapter card, roadmap, recap | `slide: { title, subtitle, bullets, highlight, centered, style }` |
| `diagram` | Neon architecture / system design diagram | `diagram: { layout, title, nodes, edges, annotations }`; a node may use `shape: "icon:<concept>"` or `shape: "plot"` |
| `whiteboard`| Progressive bullet/numbered point-by-point reveal | `whiteboard: { lines }` |
| `math` | LaTeX mathematical equation (matplotlib mathtext) | `math: { formula, parts, caption }` |
| `listing` | Visual code listing outside editor | `listing: { lines, language }` |

For diagrams, reference the 120-shape catalog in `references/shapes.md` (`phone`, `load_balancer`, `server`, `servers`, `database`, `redis`, `dns`, `table`, etc.).

---

## Diagrams: say what the picture IS, never where things go

**Do not write `x`, `y`, `w` or `h`.** Set `diagram.layout` and describe the
content; the renderer places every node, sizes it to its own label, routes the
arrows around whatever is in the way, and keeps the title clear.

| `layout` | The picture | Reach for it when |
|---|---|---|
| `auto` | Ranks nodes by following the edges | Default. Right for most diagrams. |
| `flow` | Left-to-right pipeline | Request path, ETL stages, compiler phases |
| `layers` | Stacked bands, top to bottom | Network layers, a tech stack, memory hierarchy |
| `tree` | Hierarchy branching downward | Inheritance, a binary tree, a directory, recursion |
| `cycle` | A ring | Event loop, state machine, feedback loop |
| `hub` | First node centered, rest around it | Scheduler and workers, broker and clients |
| `grid` | Even rows and columns | Peers with no flow: cache slots, a matrix |
| `compare` | Two columns (set `node.side`) | Before vs after, list vs tuple |
| `timeline` | One row read as elapsed time | A sequence of events, a schedule |

**Choosing the layout from the idea is what stops a course looking
repetitive.** Every diagram used to come out as the same horizontal row of
boxes, because a row was the only thing the old engine could build and the only
thing an LLM could reliably compute coordinates for.

```json
{"action": "diagram", "say": "...",
 "diagram": {"layout": "tree", "title": "CLASS HIERARCHY",
   "nodes": [{"id": "s", "shape": "box", "label": "Shape"},
             {"id": "p", "shape": "box", "label": "Polygon"}],
   "edges": [{"from": "s", "to": "p", "label": "extends"}]}}
```

Edges also take `"style": "dashed"` for an implied or optional relationship,
and `"from" == "to"` draws a self-loop (a retry, a recursive call).

Explicit `x`/`y` still works and is still honoured exactly, for the rare
diagram that genuinely needs hand placement — but pinning every node makes the
validator warn (`W-DIAGRAM-PINNED`), because it turns the layout engine off.

### Beyond the shape list

The 120-shape catalog covers CS well and STEM barely — it has two physics
shapes and none for chemistry, biology, electronics or astronomy. Two escape
hatches cover the rest, and they are not interchangeable:

**`icon:<concept>`** — any of ~338,000 Iconify glyphs, resolved by *concept*, so
write the plain English idea and let the pipeline find the glyph:

```json
{"id": "b", "shape": "icon:beaker",   "label": "Analyte"}
{"id": "r", "shape": "icon:resistor", "label": "10 kΩ"}
{"id": "d", "shape": "icon:dna",      "label": "Genome"}
```

Pin an exact glyph as `icon:<set>:<name>` (e.g. `icon:mdi:flask-outline`) only
if you already know it. A concept with no glyph anywhere falls back to the
node's plain shape and the renderer says so; the validator warns
(`W-ICON-UNKNOWN`) once it has learned that a name is dead.

**`plot`** — a chart, with the spec in the node's `plot` field. Reach for this,
never an icon, for **anything with axes**: a distribution, a titration curve,
decay, a growth curve. No icon set contains those — searching all 338,000
glyphs for "titration" returns zero, because a titration curve is a plot.

```json
{"action": "diagram", "say": "...",
 "diagram": {"layout": "auto", "title": "TITRATION CURVE",
   "nodes": [{"id": "c", "shape": "plot", "label": "", "plot": {
     "kind": "function", "expr": "7 + 5*tanh((x - 25)/2.2)",
     "domain": [0, 50], "xlabel": "titrant added (mL)", "ylabel": "pH",
     "grid": true}}]}}
```

`kind` is `function` | `line` | `scatter` | `bar`. A `function` takes `expr` in
terms of `x`; the others take `x` and `y` arrays. Use `series: [{…}, {…}]` for
more than one line. Expressions are checked against a whitelist — `x`,
`+ - * / ** %`, and `sin/cos/tan/exp/log/sqrt/tanh/erf/abs/min/max`, plus
`pi`/`e`/`tau` — and anything else is `E-PLOT-EXPR` at validation time rather
than a blank panel in a finished video.

**`circuit`** — a real schematic, *with the wiring*, from a parts list. An icon
set has a resistor glyph; it has no resistor in series with a capacitor.

```json
{"id": "c", "shape": "circuit", "label": "",
 "circuit": {"parts": [{"type": "battery", "label": "9V"},
                       {"type": "resistor", "label": "1k"},
                       {"type": "led", "label": "D1"}],
             "loop": true}}
```

A **series chain** only — `loop: true` closes it back to the start. Part names
are validated (`E-CIRCUIT-PART`) against the real element list.

**`mol:<SMILES>`** — a structural formula for *any* molecule, from a string.
`mol:c1ccccc1` is benzene, `mol:CCO` is ethanol,
`mol:CC(=O)Oc1ccccc1C(=O)O` is aspirin. This is why a generator beats a catalog:
no enumerated list of names reaches every molecule. The SMILES is parsed at
validation time, so a typo is `E-SMILES` rather than a blank panel.

`circuit` and `mol` need the optional extra:

```bash
uv sync --extra stem     # schemdraw + rdkit
```

Without it those nodes render as their plain shape and the validator warns
(`W-STEM-EXTRA`) instead of failing.

A `plot`, `circuit` or `mol` node alone in a diagram fills the frame, which is
how to get a full-screen chart or schematic. Give a plot at most three series,
a `label` on each (it becomes the legend) and short `xlabel`/`ylabel` text: it
is drawn bold so it still reads on a phone, and crowding it undoes that.

A node whose picture cannot be drawn (an icon concept with no glyph, a `mol:`
without the `stem` extra, a `plot` with no spec) is drawn as a clean labelled
box instead, so a rare topic costs a picture, never the render.

**Size reads as clarity.** Icons and plots scale to fill their node's box, and
the whole diagram scales to fill the frame, so fewer nodes means bigger art.
Keep a `flow` row to about five nodes and a diagram to about seven; split a
bigger idea across two `diagram` steps rather than shrinking one. Fetched glyphs are cached under
`.cache/visuals/`; the common STEM ones ship with Scribeo, so
`SYNC_VIDEO_ICON_FETCH=0` and an offline machine still render.

---

## Formatting Constraints

- **Line length**: Keep code lines <= 72 characters. Longer lines wrap and desynchronize the editor gutter (`W-CODE-WIDTH`).
- **Slide bullets**: Keep each bullet <= 70 characters to fit on screen without clipping (`W-SAY-LENGTH`).

---

## Validation Workflow

Always validate scripts with execution enabled before generating videos:

```bash
scribeo validate projects/<slug>/scripts/<stem>.json --execute
```

- **0 errors required**. Fix every `[ERROR]`.
- For `[WARNING]`, ensure declared identifiers are mentioned in `say` and line widths stay within limits. See `references/validator-codes.md` for details.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/logo/dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/logo/light.svg">
    <img alt="Scribeo" src="docs/logo/light.svg" width="440">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/Hasib105/scribeo/actions/workflows/ci.yml"><img src="https://github.com/Hasib105/scribeo/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white" alt="Python 3.12+">
  <a href="https://docs.astral.sh/uv/"><img src="https://img.shields.io/badge/built%20with-uv-DE5FE9" alt="Built with uv"></a>
  <a href="#give-your-coding-agent-the-skill-recommended"><img src="https://img.shields.io/badge/agent%20skill-npx%20skills%20add-D97757" alt="Agent skill: npx skills add Hasib105/scribeo"></a>
</p>

<p align="center"><b>Open-source AI tutorial video generator for edtech: write a script, get a narrated lesson video.</b></p>

<p align="center">One JSON file in. A coding lesson, science explainer or course video out, with real code running, a real voice, and diagrams that explain.</p>

<p align="center">
  <a href="https://hasib105.github.io/scribeo/">Website</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#made-with-scribeo">Showcase</a> ·
  <a href="#themes">Themes</a> ·
  <a href="#boards">Boards</a> ·
  <a href="docs/guide.md">Guide</a> ·
  <a href="skills/scribeo/SKILL.md">Script reference</a> ·
  <a href="CONTRIBUTING.md">Contributing</a>
</p>

Scribeo turns a tutorial script into a finished educational video. You write what to type, what to run and what to say. Scribeo speaks the narration, types the code at a human pace in a VS Code-style editor, **runs it for real** and shows the true output, opens real browsers for frontend lessons, and draws slides, diagrams, graphs and equations with Manim for the parts that need a picture. Every step is timed to its voice, so the code appears while it is being explained.

It is built for coding agents as much as for people: a script is plain JSON, a validator checks it before anything renders, and the [scribeo skill](skills/scribeo/SKILL.md) teaches Claude Code, Codex, Cursor or any agent to write good ones: `npx skills add Hasib105/scribeo`.

## Made with Scribeo

Every video below was rendered by Scribeo from one JSON script in [`examples/showcase/`](examples/showcase/scripts), about a minute each. The previews play every step of the video; click one to watch the full MP4 with sound, or [watch all eight back to back](https://github.com/Hasib105/scribeo/releases/download/showcase/scribeo-showcase.mp4).

<table>
<tr>
<td align="center" width="25%" valign="top"><a href="https://github.com/Hasib105/scribeo/releases/download/showcase/01_coding_python.mp4"><img src="docs/showcase/01_coding_python.gif" width="200" alt="Python coding tutorial video: counting words with Counter, typed and run in a Dracula-themed editor"></a><br><b>Coding lesson</b><br><sub>Python, real output<br><code>dracula</code></sub><br><sub><a href="https://github.com/Hasib105/scribeo/releases/download/showcase/01_coding_python.mp4">▶ watch</a> · <a href="examples/showcase/scripts/01_coding_python.json">script</a></sub></td>
<td align="center" width="25%" valign="top"><a href="https://github.com/Hasib105/scribeo/releases/download/showcase/02_framework_fastapi.mp4"><img src="docs/showcase/02_framework_fastapi.gif" width="200" alt="FastAPI tutorial video: an endpoint is written, uvicorn starts, and real requests return JSON and a 422"></a><br><b>Framework lesson</b><br><sub>FastAPI, live server<br><code>tokyo-night</code></sub><br><sub><a href="https://github.com/Hasib105/scribeo/releases/download/showcase/02_framework_fastapi.mp4">▶ watch</a> · <a href="examples/showcase/scripts/02_framework_fastapi.json">script</a></sub></td>
<td align="center" width="25%" valign="top"><a href="https://github.com/Hasib105/scribeo/releases/download/showcase/03_frontend_react.mp4"><img src="docs/showcase/03_frontend_react.gif" width="200" alt="React tutorial video: a counter component, Vite dev server, and real clicks in a browser window"></a><br><b>Frontend lesson</b><br><sub>React in a real browser<br><code>github-light</code></sub><br><sub><a href="https://github.com/Hasib105/scribeo/releases/download/showcase/03_frontend_react.mp4">▶ watch</a> · <a href="examples/showcase/scripts/03_frontend_react.json">script</a></sub></td>
<td align="center" width="25%" valign="top"><a href="https://github.com/Hasib105/scribeo/releases/download/showcase/04_deploy_terraform.mp4"><img src="docs/showcase/04_deploy_terraform.gif" width="200" alt="Terraform tutorial video: init, apply, then a change that adds one server"></a><br><b>DevOps lesson</b><br><sub>Terraform init + apply<br><code>nord</code></sub><br><sub><a href="https://github.com/Hasib105/scribeo/releases/download/showcase/04_deploy_terraform.mp4">▶ watch</a> · <a href="examples/showcase/scripts/04_deploy_terraform.json">script</a></sub></td>
</tr>
<tr>
<td align="center" width="25%" valign="top"><a href="https://github.com/Hasib105/scribeo/releases/download/showcase/05_physics_projectile.mp4"><img src="docs/showcase/05_physics_projectile.gif" width="200" alt="Physics explainer video on a chalkboard: projectile motion with a diagram, the trajectory equation and three plotted throws"></a><br><b>Physics explainer</b><br><sub>Projectile motion<br><code>chalkboard</code> board</sub><br><sub><a href="https://github.com/Hasib105/scribeo/releases/download/showcase/05_physics_projectile.mp4">▶ watch</a> · <a href="examples/showcase/scripts/05_physics_projectile.json">script</a></sub></td>
<td align="center" width="25%" valign="top"><a href="https://github.com/Hasib105/scribeo/releases/download/showcase/06_math_derivative.mp4"><img src="docs/showcase/06_math_derivative.gif" width="200" alt="Math explainer video on a blueprint board: the derivative as a slope, with a graph, the limit definition and Python that checks it"></a><br><b>Math explainer</b><br><sub>The derivative, checked in code<br><code>blueprint</code> board</sub><br><sub><a href="https://github.com/Hasib105/scribeo/releases/download/showcase/06_math_derivative.mp4">▶ watch</a> · <a href="examples/showcase/scripts/06_math_derivative.json">script</a></sub></td>
<td align="center" width="25%" valign="top"><a href="https://github.com/Hasib105/scribeo/releases/download/showcase/07_system_design_request.mp4"><img src="docs/showcase/07_system_design_request.gif" width="200" alt="System design explainer video: DNS, load balancer, app servers, cache and database, drawn as animated diagrams"></a><br><b>System design</b><br><sub>One web request, end to end<br><code>neon</code> board</sub><br><sub><a href="https://github.com/Hasib105/scribeo/releases/download/showcase/07_system_design_request.mp4">▶ watch</a> · <a href="examples/showcase/scripts/07_system_design_request.json">script</a></sub></td>
<td align="center" width="25%" valign="top"><a href="https://github.com/Hasib105/scribeo/releases/download/showcase/08_rust_borrow.mp4"><img src="docs/showcase/08_rust_borrow.gif" width="200" alt="Rust tutorial video: borrowing a vector with a reference, compiled with rustc and run"></a><br><b>Rust lesson</b><br><sub>Borrowing, compiled and run<br><code>catppuccin-mocha</code></sub><br><sub><a href="https://github.com/Hasib105/scribeo/releases/download/showcase/08_rust_borrow.mp4">▶ watch</a> · <a href="examples/showcase/scripts/08_rust_borrow.json">script</a></sub></td>
</tr>
</table>

## Who it's for

- **Edtech platforms and online course creators** who need hundreds of consistent lesson videos, and need to update one when the code changes, without re-recording.
- **Teachers, bootcamps and universities** making programming, math, physics and computer science course material.
- **Developer educators and YouTube channels** making coding tutorials, explainers and shorts.
- **Docs and DevRel teams** turning a getting-started guide into a screencast that stays in sync with the code.
- **Multilingual education**: the same lesson narrated in English, Bangla, Hindi, Spanish, Japanese and more, with the code left in English.

Because every video is generated from a script, a whole course can be re-rendered after a fix, translated, or restyled with a new theme in one command. That is the part screen recording can't do.

## What you can make

| Video | How |
| --- | --- |
| Coding lessons in Python, Go, Rust, Java, C, JavaScript and [more](docs/guide.md#languages), with the real output of every run | `create` / `type` / `run` steps; code runs for real, locally or in the language's official Docker image |
| Framework lessons with a live server: FastAPI, Django, Flask, Express, or any package you list | `"workspace": {"stack": "fastapi"}`, then `serve`, `request`, `stop` |
| Frontend lessons where the page is clicked and typed into in a real browser | the `react-vite` stack and `browser` steps |
| DevOps and infrastructure: Terraform's plan/apply loop, CLI tools, test runners | `"workspace": true` and `run` steps such as `terraform apply` or `pytest -q` |
| Science explainers with icons for any concept, plotted curves, circuits and molecules | `diagram` nodes with `icon:<concept>`, `plot`, `circuit` or `mol:<SMILES>` |
| Math explainers with equations revealed part by part and graphs | `math` and `plot`, optionally followed by code that checks the result |
| System design and architecture walkthroughs | `diagram` with a `layout` (flow, tree, hub, layers, …); nodes are placed for you and always fit the frame |
| Courses narrated in Bangla, Hindi, Spanish, Japanese and other languages, with code kept in English | `"language": "bn"` and a Gemini voice |
| Vertical shorts for YouTube, Instagram and TikTok | `SYNC_VIDEO_RATIO=9:16` |

## Quick start

Using Claude Code, Codex, Cursor, Gemini CLI or another coding agent? Install the skill once, then ask your agent for a video. All it needs on your machine is [uv](https://docs.astral.sh/uv/): the skill runs Scribeo with `uvx`, so there is nothing to clone.

### Give your coding agent the skill (recommended)

```bash
npx skills add Hasib105/scribeo
```

### Claude Code plugin

```bash
claude plugin marketplace add Hasib105/scribeo
claude plugin install scribeo@scribeo
```

Then just ask:

> _Make a one-minute video that teaches Python's `Counter`, with the dracula theme._

The agent writes the script, fills in the real output of every run, validates it and renders the MP4 in your current folder (`projects/<slug>/videos/`). The skill is [`skills/scribeo/SKILL.md`](skills/scribeo/SKILL.md).

### By hand

Run it without installing anything (uv fetches Python and the dependencies):

```bash
uvx --from git+https://github.com/Hasib105/scribeo scribeo new my-course
# write projects/my-course/scripts/01_hello.json, then:
uvx --from git+https://github.com/Hasib105/scribeo scribeo validate projects/my-course/scripts/01_hello.json --fill-outputs
uvx --from git+https://github.com/Hasib105/scribeo scribeo render my-course/01_hello
```

Or install the `scribeo` command for good, with the extras you want:

```bash
uv tool install 'scribeo[tts-cloud,browser,stem] @ git+https://github.com/Hasib105/scribeo'
scribeo render my-course/01_hello            # -> projects/my-course/videos/01_hello.mp4
```

Extras: `tts-cloud` (Deepgram and Gemini voices), `browser` (frontend lessons), `stem` (circuits and molecules), `llm` (`scribeo gen`). Without a voice key the narration uses the free Edge voices. A 30-second example to try first is in [`examples/quickstart/`](examples/quickstart). To work on Scribeo itself, clone it and see [CONTRIBUTING.md](CONTRIBUTING.md).

A script is short. This is the start of the coding demo above:

```json
{
  "title": "Count words with Counter",
  "voice": "deepgram:aura-2-odysseus-en",
  "theme": "dracula",
  "pace": "slow",
  "files": { "words.py": "" },
  "steps": [
    { "action": "create", "file": "words.py", "add": "from collections import Counter\n\n",
      "say": "We import Counter from collections. A Counter is a dictionary that tallies things for us." },
    { "action": "type", "file": "words.py", "add": "counts = Counter(\"the cat sat on the mat the end\".split())\nprint(counts.most_common(2))\n",
      "say": "counts tallies every word, and most_common prints the top two." },
    { "action": "run", "file": "words.py", "cmd": "python words.py", "output": "",
      "say": "The word the wins with three. Every other word appears once." }
  ]
}
```

Leave `output` empty and `--fill-outputs` writes what the code really prints.

## Themes

Ten colour themes for the editor, terminal, syntax and browser frame. Pick one with `"theme"` in a script, or `--theme` for one run (`uv run scribeo themes` lists them).

| | |
| --- | --- |
| ![scribeo](docs/themes/scribeo.png) `scribeo` (default) | ![dracula](docs/themes/dracula.png) `dracula` |
| ![one-dark](docs/themes/one-dark.png) `one-dark` | ![monokai](docs/themes/monokai.png) `monokai` |
| ![github-dark](docs/themes/github-dark.png) `github-dark` | ![github-light](docs/themes/github-light.png) `github-light` |
| ![tokyo-night](docs/themes/tokyo-night.png) `tokyo-night` | ![catppuccin-mocha](docs/themes/catppuccin-mocha.png) `catppuccin-mocha` |
| ![nord](docs/themes/nord.png) `nord` | ![gruvbox-dark](docs/themes/gruvbox-dark.png) `gruvbox-dark` |

Each theme is one JSON file; [`src/scribeo/themes/README.md`](src/scribeo/themes/README.md) shows how to add your own.

## Boards

Slides, diagrams, graphs and equations have their own look, separate from the editor theme: `"board"` in a script, or `--board` for one run. Without one, they follow the editor theme.

| | |
| --- | --- |
| ![chalkboard](docs/boards/chalkboard.jpg) `chalkboard` | ![whiteboard](docs/boards/whiteboard.jpg) `whiteboard` |
| ![blueprint](docs/boards/blueprint.jpg) `blueprint` | ![neon](docs/boards/neon.jpg) `neon` |
| ![notebook](docs/boards/notebook.jpg) `notebook` | ![terminal](docs/boards/terminal.jpg) `terminal` |
| ![classic](docs/boards/classic.jpg) `classic` | ![minimal](docs/boards/minimal.jpg) `minimal` |
| ![gradient](docs/boards/gradient.jpg) `gradient` | ![theme](docs/boards/theme.jpg) `theme` (default) |

Each board brings a background, colours and a bundled open-licence font; see [`src/scribeo/boards/README.md`](src/scribeo/boards/README.md).

## How it works

1. **Voice first.** Every step's `say` is spoken (Deepgram, Gemini, Kokoro or the free Edge voices), and its length sets the step's duration.
2. **Code at a human pace.** The editor types the step's code within that time, with syntax highlighting, tabs, a file tree and a terminal that slides in for output.
3. **Real execution.** `run`, `serve`, `request` and `browser` steps really run, behind a safety gate, and the video shows what actually happened.
4. **Pictures when they help.** `slide`, `diagram`, `math`, `whiteboard` and `listing` steps render through Manim. Diagram nodes are laid out for you and always fit the frame.
5. **Checked before it renders.** `scribeo validate` refuses made-up output, narration that talks about code not on screen yet, unknown shapes, themes and boards.

Everything is cached by content, so changing one step re-renders one step. The full guide is in [`docs/guide.md`](docs/guide.md): repo layout, every view, languages, frameworks, the script format and the checks.

## Contributing

Bug reports, new themes, boards, languages and stack presets are all welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) to set up and run the checks; please follow the [Code of Conduct](CODE_OF_CONDUCT.md). Security issues go to [SECURITY.md](SECURITY.md), not the issue tracker.

## License

[MIT](LICENSE). The bundled file icons are from the [Material Icon Theme](https://github.com/material-extensions/vscode-material-icon-theme) (MIT, see [src/scribeo/icons/LICENSE](src/scribeo/icons/LICENSE)); the board fonts are under the SIL Open Font License (see [src/scribeo/fonts/](src/scribeo/fonts)).

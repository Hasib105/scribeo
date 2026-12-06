# Validator Error and Warning Codes

`scribeo validate` validates tutorial script JSONs against the schema and simulated playback state. Run with `--execute` for ground-truth execution verification.

## Error Codes (Must be fixed — video generation will fail or produce broken clips)

| Code | Cause | Fix |
|---|---|---|
| `E-SCHEMA` | Malformed JSON structure or invalid field types. | Ensure JSON matches `Script` and `Step` schema in `script_model.py`. |
| `E-ACTION` | Unknown action string. | Use supported actions: `type`, `create`, `open`, `run`, `serve`, `request`, `stop`, `slide`, `diagram`, `whiteboard`, `math`, `listing`, `switch_scene`. |
| `E-NO-PAYLOAD` | `type` or `create` step has empty or whitespace-only `add`. | Provide non-empty code to type in `add`. |
| `E-LATEX-IN-CODE` | LaTeX formula detected in code editor string (`\frac`, `\sum`, `$...$`). | Use `"action": "math"` for mathematical formulas instead of typing them into code files. |
| `E-FILE-UNKNOWN` | `open` references a file that has not been created yet. | Use `create` first to initialize the file before calling `open`. |
| `E-CMD-FILE` | `run` command references a file that does not exist in the script at this point. | Check filename spelling in `cmd` and ensure the target file was created in an earlier step. |
| `E-OUTPUT-MISMATCH` | Scripted `output` does not match the real output when validated with `--execute` (timings, addresses, ports, dates and a stack's own noise are ignored). | Run `scribeo validate --fill-outputs` to write the real output, or fix the code. |
| `E-STACK` | `workspace.stack` names no file in `src/scribeo/stacks/`, or its environment could not be built. | Use a shipped stack (`python`, `django`, `fastapi`, `flask`, `node`, `express`, `react-vite`, `go`, `rust`) or add `src/scribeo/stacks/<name>.toml`. |
| `E-SERVE-WORKSPACE` | `serve`/`request`/`stop` in a script without a workspace. | Add `"workspace": true` or `"workspace": {"stack": "..."}`. |
| `E-SERVE-CMD` | `serve` step without a `cmd`. | e.g. `"cmd": "uvicorn main:app --port 8000"`. |
| `E-SERVER-RUNNING` | A second `serve` while one is running. | Add a `stop` step first. |
| `E-NO-SERVER` | `request` or `stop` with no server running. | Add a `serve` step before it. |
| `E-REQUEST-METHOD` | Unknown HTTP method. | GET, POST, PUT, PATCH, DELETE, HEAD, OPTIONS. |
| `E-REQUEST-URL` | `request.url` points somewhere other than the lesson's own server. | Use a path like `"/items/1"`. |
| `E-BROWSER-ACTION` | A `browser` step's `do` list is malformed. | Each item is one of `{"click": sel}`, `{"type": [sel, text]}`, `{"press": key}`, `{"wait": sel}`. |
| `E-BROWSER-FAILED` | With `--execute`: a page action failed (selector not found, timeout). | Check the selector; give the element an `id`. |
| `E-SERVE-FAILED` | With `--execute`: the server never printed its ready line, or a server step could not run. | Check the server's output in the hint; set `ready` on the step if it prints no local URL. |
| `E-OUTPUT-UNGROUNDED` | `output` contains words or identifiers that were never printed or created in the code so far. | Ensure the code actually computes or prints what is written in `output`. |
| `E-OUTPUT-EXCEEDS-PRINTS` | `output` contains more output lines than `print()` calls in non-looping code. | Ensure every printed line corresponds to actual code execution. |
| `E-SAY-WRONG-STEP` | Narration mentions an identifier (class/function/variable) before it has been typed. | Only narrate concepts and identifiers that are on screen in this step or preceding steps. |
| `E-DIAGRAM-EMPTY` | `diagram` step has an empty `nodes` list. | Add at least one node with `id`, `shape` and `label`. Coordinates are not needed — set `diagram.layout`. |
| `E-LAYOUT` | `diagram.layout` is not a known arrangement. | Use one of: `auto`, `flow`, `layers`, `tree`, `cycle`, `hub`, `grid`, `compare`, `timeline`. |
| `E-PLOT-SPEC` | A `plot` node has no `plot` spec, an unknown `kind`, mismatched `x`/`y` lengths, or no data at all. | Add `plot: {"kind": "function", "expr": "...", "domain": [lo, hi]}`. |
| `E-PLOT-EXPR` | A plot `expr` uses something outside the whitelist. | Expressions may use `x`, `+ - * / ** %`, and `sin/cos/tan/exp/log/sqrt/tanh/erf/abs/min/max`, plus `pi`/`e`/`tau`. |
| `E-CIRCUIT-SPEC` | A `circuit` node has no `circuit` spec with `parts`. | Add `circuit: {"parts": [{"type": "battery", "label": "9V"}], "loop": true}`. |
| `E-CIRCUIT-PART` | An unknown circuit part type. | The error lists every valid part; the map is explicit so an invented name cannot reach the renderer. |
| `E-SMILES` | `mol:<SMILES>` is not a parseable molecule. | e.g. `mol:c1ccccc1` (benzene), `mol:CCO` (ethanol). Note an EMPTY SMILES parses to a zero-atom molecule and is rejected too. |
| `E-NODE-ID` | Node is missing `id`, contains duplicate `id`, or an edge references a non-existent node `id`. | Assign unique string IDs to each node and match `from`/`to` edge pointers. |
| `E-SHAPE` / `E-SHAPE-DEAD` | Node specifies an unrecognized shape or a dead/deprecated shape. | Refer to `references/shapes.md` for valid shapes. |
| `E-PAYLOAD-MISSING` | `slide`, `math`, `whiteboard`, or `listing` action missing required payload. | Add `slide: { "title": "...", "bullets": [...] }` or equivalent payload. |

## Warning Codes

| Code | Cause | Fix |
|---|---|---|
| `W-BROWSER-UNAVAILABLE` | No Playwright extra or no Chromium-family browser on this machine. | `uv sync --extra browser` and install Chrome/Chromium/Edge, or set `SYNC_VIDEO_BROWSER`. |
| `W-SAY-CODE-MISMATCH` | A step introduces a new class, function, or variable name, but the narration does not mention it. | Mention the declared identifier (or a natural variation) in the step's `say` string. |
| `W-CODE-WIDTH` | Source code line exceeds 72 characters. | Wrap long lines so code fits cleanly in the editor window without gutter overflow. |
| `W-SAY-LENGTH` | Slide bullet exceeds 70 characters, or narration is under 4 words or over 70 words. | Keep bullets concise (<= 70 chars) and maintain natural, balanced narration pacing. |
| `W-OUTPUT-NO-PRINT` | `run` step specifies a command but empty output. | If the command produces output, provide it in `output`. If silent (e.g. exit code 0 without stdout), this warning can be ignored. |
| `W-IDE-JUPYTER` | Script sets `"ide": "jupyter"` on non-Python files. | Jupyter is Python-only. For multi-language tutorials, omit `ide` or use `"ide": "vscode"`. |
| `W-DIAGRAM-PINNED` | Every node carries explicit `x`/`y`, bypassing the layout engine. | Drop the coordinates and set `diagram.layout`; nodes then size to their labels and arrows route around them. |
| `W-DIAGRAM-PARTIAL-XY` | Some nodes are pinned and some are not, so auto-placed nodes may land on the pinned ones. | Pin all of them or none. |
| `W-PLOT-DOMAIN` | A function plot has no `domain`, so it is drawn over `[0, 1]`. | Set `domain: [lo, hi]` to the range that actually shows the behaviour. |
| `W-STEM-EXTRA` | A `circuit` or `mol:` node needs the optional `stem` extra, which isn't installed. | `uv sync --extra stem`. Without it the node renders as its plain shape. |
| `W-ICON-UNKNOWN` | The resolver already learned this concept has no glyph in any of Iconify's 237 sets, so the node renders as its plain shape. | Name a more common object, or use `plot` if it is really a chart. Only fires for a concept looked up before; an unseen name is resolved at render time. |

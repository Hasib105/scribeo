"""Shared script schema + step-state simulation.

Single source of truth for the tutorial JSON step schema. Used by:
  - sync_video_gen.py   (rendering)
  - validate_script.py  (validation, incl. grounding checks against fabricated output)
  - gen_script.py       (generation)

Previously the Pydantic models lived in gen_script.py and were validated there,
but the validation result was discarded (`except Exception: print(...)`) — the
raw dict was always written regardless of errors. Consolidating the models here
and giving validate_script.py real teeth is what makes that check meaningful.
"""

from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

#: Steps drawn as a command line plus its output in the terminal panel. `run`
#: executes and exits; `serve` starts a background dev server, `request` sends
#: it an HTTP request (shown as the equivalent curl), `stop` interrupts it.
TERMINAL_ACTIONS = frozenset({"run", "serve", "request", "stop"})
#: Steps that need a running server. `browser` opens a page on it and is drawn
#: as a browser window, not in the terminal.
SERVER_ACTIONS = frozenset({"serve", "request", "stop", "browser"})
CODE_ACTIONS = frozenset({"type", "open", "create"}) | TERMINAL_ACTIONS
# "listing" and "slide" are recognized by schema even before their renderers
# land (Phase 5) — validate_script warns rather than errors on those until then.
VIEW_ACTIONS = frozenset({"diagram", "math", "whiteboard", "listing", "slide"})
KNOWN_ACTIONS = CODE_ACTIONS | VIEW_ACTIONS | {"switch_scene", "browser"}

# Actions the CURRENT renderer (sync_video_gen.py) actually has a clip factory
# for. Anything in KNOWN_ACTIONS but not here is schema-valid but would still
# render wrong today — see sync_video_gen.HANDLED_ACTIONS.
RENDERED_ACTIONS = KNOWN_ACTIONS


class DiagramNode(BaseModel):
    id: str = ""
    label: str = ""
    label_color: str = ""
    #: Optional on purpose. Absent means "the renderer places this", which is
    #: the normal case — see `Diagram.layout`. A concrete int pins the node
    #: exactly where the author put it. These used to default to 100/300, which
    #: read as "every node is pinned to the same spot".
    x: int | None = None
    y: int | None = None
    #: Size floors, not fixed sizes: a node always grows to fit its own label.
    w: int | None = None
    h: int | None = None
    #: `compare` layout only — which column this node belongs to.
    side: str = ""
    shape: str = "box"
    color: str = "blue"
    code: str = ""
    scale: float | None = None
    units: int = 2
    count: int = 2
    fields: list[str] = Field(default_factory=list)
    with_feed: bool = True
    card_width: float = 2.4
    title: str = ""


class DiagramEdge(BaseModel):
    from_: str = Field(default="", alias="from")
    to: str = ""
    label: str = ""
    style: str = "solid"
    color: str = ""
    width: float | None = None
    icon: str = ""
    icon_label: str = ""

    model_config = ConfigDict(populate_by_name=True)


class Annotation(BaseModel):
    text: str = ""
    label: str = ""
    #: Anchor this callout to a node id — `near` is what an author almost always
    #: means, and it needs no coordinates. `side` is above|below|left|right.
    near: str = ""
    side: str = "above"
    #: Historic explicit placement. Still honoured, but a diagram whose nodes are
    #: laid out by the engine cannot know where to put these.
    x: float | None = None
    y: float | None = None
    size: int = 22
    color: str = ""


class Diagram(BaseModel):
    title: str = ""
    #: What KIND of picture this is. The renderer owns placement from here, so
    #: an author describes the idea and never computes a pixel — see
    #: `diagram_layout` for why asking for coordinates produced the same row of
    #: boxes every time.
    layout: str = "auto"
    direction: str = "LR"
    nodes: list[DiagramNode] = Field(default_factory=list)
    edges: list[DiagramEdge] = Field(default_factory=list)
    annotations: list[Annotation] = Field(default_factory=list)


class Math(BaseModel):
    formula: str = ""
    parts: list[str] = Field(default_factory=list)
    caption: str = ""


class Whiteboard(BaseModel):
    lines: list[str] = Field(default_factory=list)


class Slide(BaseModel):
    title: str = ""
    subtitle: str = ""
    bullets: list[str] = Field(default_factory=list)
    highlight: str = ""
    centered: bool = False
    style: str = "bullet"

    model_config = ConfigDict(extra="ignore")


class Listing(BaseModel):
    lines: list[str] = Field(default_factory=list)
    language: str = "python"


class Step(BaseModel):
    say: str = ""
    action: str = "type"
    file: str = ""
    add: str = ""
    cmd: str = ""
    output: str = ""
    focus: list[int] | None = None
    reveal: str = "progressive"
    scene: str = ""
    diagram: Diagram | None = None
    math: Math | None = None
    whiteboard: Whiteboard | None = None
    slide: Slide | None = None
    listing: Listing | None = None
    duration: float | None = None
    # -- request / serve ----------------------------------------------------
    method: str = ""
    #: a path on the running server ("/items/1"), or a full localhost URL
    url: str = ""
    #: request body: an object or list is sent as JSON, a string as-is
    body: dict | list | str | None = None
    headers: dict[str, str] | None = None
    #: show the status line first, like `curl -i` without the headers
    status: bool = False
    #: `serve`: regex for the server's "I'm up" line (default: the stack's,
    #: else the first local URL the server prints)
    ready: str = ""
    # -- browser --------------------------------------------------------------
    #: actions on the page: {"click": sel}, {"type": [sel, text]},
    #: {"press": key}, {"wait": sel}; a screenshot follows each
    do: list[dict] | None = None
    #: capture a few frames after each click/press so CSS motion shows
    animate: bool = False
    #: force the terminal panel on/off for this step (default: terminal_plan)
    terminal: bool | None = None
    # -- interactive sessions (debugger / REPL) -------------------------------
    #: `run` typed at an interactive prompt instead of `$` — e.g. "(Pdb)" — so
    #: a debugger session is one command per step, each with its own narration.
    #: Never executed; `output` is the recorded transcript and should end with
    #: the prompt that follows ("(Pdb) ", or "$ " once the program exits).
    prompt: str = ""
    #: a `$` command that starts an interactive session (a script that hits
    #: `breakpoint()`, `python -m pdb x.py`). Never executed; `output` is the
    #: recorded transcript, ending at the session's first prompt.
    interactive: bool = False
    #: `type`/`create`: continue the part above on the very next row, with no
    #: blank line before it (see `separate_parts`), so line numbers match a
    #: file the lesson quotes elsewhere (a debugger's `cart.py(4)`).
    tight: bool = False

    model_config = ConfigDict(extra="forbid")


class Script(BaseModel):
    title: str = ""
    ide: Literal["jupyter", "vscode"] = "vscode"
    files: dict[str, str] = Field(default_factory=dict)
    active_file: str = "main.py"
    voice: str = ""
    #: narration language: a code, name or alias from `speech.LANGUAGES`
    #: ("bn", "bangla", "Hindi"). Blank means English, and an unrecognised
    #: value falls back to English rather than failing the render.
    language: str = ""
    intent: str = ""
    domain: str = ""
    #: `true` (or an options object, reserved for stacks) runs every `run` step
    #: in one persistent work dir instead of a fresh one each — see workspace.py.
    workspace: bool | dict = False
    #: "auto" shows the terminal only when a step needs it, "show" keeps it
    #: always on. Blank: "auto" for the VS Code layout, "show" for Jupyter.
    terminal: Literal["", "auto", "show"] = ""
    #: typing speed: "normal" (24-38 chars/s, eased) or "slow" (steady 18-24
    #: chars/s, linear) for beginner, line-by-line lessons.
    pace: Literal["", "normal", "slow"] = ""
    #: colour theme, a file name in themes/ ("dracula", "github-light").
    #: Blank means the default warm "scribeo" theme. See themes/README.md.
    theme: str = ""
    #: board style for slides, diagrams, listings and math, a file name in
    #: boards/ ("chalkboard", "blueprint"). Blank follows the IDE theme.
    board: str = ""
    steps: list[Step] = Field(default_factory=list)

    model_config = ConfigDict(extra="ignore")


_PORT_PATTERNS = (
    re.compile(r"(?:--port|-p)[ =](\d{2,5})\b"),
    re.compile(r"\brunserver\s+(?:[\w.]+:)?(\d{2,5})\b"),
    re.compile(r":(\d{4,5})\b"),
)
#: Where common dev servers listen when the command names no port.
_DEFAULT_PORTS = (
    ("runserver", "8000"),
    ("uvicorn", "8000"),
    ("flask", "5000"),
    ("vite", "5173"),
    ("npm run dev", "5173"),
)


def serve_port(cmd: str) -> str:
    """The port a `serve` command will listen on, as far as its text says."""
    for pattern in _PORT_PATTERNS:
        m = pattern.search(cmd or "")
        if m:
            return m.group(1)
    for marker, port in _DEFAULT_PORTS:
        if marker in (cmd or ""):
            return port
    return ""


def request_url(step: dict, port: str = "") -> str:
    """The URL a `request` step targets, as the viewer sees it."""
    url = (step.get("url") or "/").strip()
    if url.startswith(("http://", "https://")):
        return url
    host = f"localhost:{port}" if port else "localhost"
    return f"http://{host}{url if url.startswith('/') else '/' + url}"


def terminal_command(step: dict, port: str = "") -> str:
    """The command line a terminal step shows after `$ `."""
    action = step.get("action", "run")
    if action == "request":
        parts = ["curl", "-s"]
        if step.get("status"):
            parts.append("-i")
        method = (step.get("method") or "GET").upper()
        body = step.get("body")
        if method != "GET" or body is not None:
            parts += ["-X", method]
        for key, value in (step.get("headers") or {}).items():
            parts += ["-H", shlex.quote(f"{key}: {value}")]
        if isinstance(body, (dict, list)):
            parts += [
                "-H",
                shlex.quote("Content-Type: application/json"),
                "-d",
                shlex.quote(json.dumps(body, separators=(",", ":"))),
            ]
        elif isinstance(body, str):
            parts += ["-d", shlex.quote(body)]
        parts.append(request_url(step, port))
        return " ".join(parts)
    if action == "stop":
        return "^C"
    if action == "browser":
        return f"open {request_url(step, port)}"
    return (step.get("cmd") or "").strip()


def terminal_plan(data: dict) -> list[tuple[bool, str]] | None:
    """Per step: (show the terminal panel, status badge). None means the
    classic layout — terminal always on, no badge — which every script that
    predates this keeps.

    In "auto" the terminal appears when its output is the point (`run`,
    `request`, and a dev server's `serve`/`stop` — `runserver` printing its
    address and `^C` handing the prompt back are what a viewer needs to see),
    stays while the narration is still on that output (`open`, view steps),
    and collapses when code is typed again. While a server runs, a badge says
    so even with the terminal collapsed; `stop` removes it.
    """
    # The notebook layout has no collapsible terminal, so it keeps the classic
    # panel; every VS Code layout shows the terminal only when a step needs it.
    mode = data.get("terminal") or ("show" if data.get("ide") == "jupyter" else "auto")
    if mode == "show":
        return None
    plan, shown, badge, port = [], False, "", ""
    for step in data.get("steps") or []:
        action = step.get("action", "type")
        if action == "serve":
            port = serve_port(step.get("cmd") or "")
            badge = f"running · localhost:{port}" if port else "server running"
        elif action == "stop":
            badge = ""
        if step.get("terminal") is not None:
            shown = bool(step["terminal"])
        elif action in TERMINAL_ACTIONS:
            shown = True
        elif action in ("create", "type"):
            shown = False
        plan.append((shown, badge))
    return plan


def uses_workspace(data: dict) -> bool:
    """Whether a script's `run` steps share one persistent work dir."""
    ws = data.get("workspace")
    return ws is True or isinstance(ws, dict)


# ---------------------------------------------------------------------------
# Normalization — one canonical implementation, replacing the two that had
# already drifted apart (sync_video_gen.normalize_script/coerce_view_fields
# vs gen_script._coerce_view_fields).
# ---------------------------------------------------------------------------


def coerce_view_fields(step: dict) -> None:
    """Fix common LLM schema drift for diagram/math/whiteboard/slide/listing."""
    wb = step.get("whiteboard")
    if isinstance(wb, list):
        step["whiteboard"] = {"lines": [str(x) for x in wb]}
    elif isinstance(wb, str):
        step["whiteboard"] = {"lines": [wb]}
    elif wb is None and step.get("action") == "whiteboard":
        step["whiteboard"] = {"lines": []}

    math = step.get("math")
    if isinstance(math, str):
        step["math"] = {"formula": math, "parts": [], "caption": ""}
    elif isinstance(math, list):
        step["math"] = {
            "formula": " ".join(str(x) for x in math),
            "parts": [str(x) for x in math],
            "caption": "",
        }

    diagram = step.get("diagram")
    if isinstance(diagram, str):
        step["diagram"] = {"title": "Architecture", "nodes": [], "edges": []}
    elif isinstance(diagram, list):
        step["diagram"] = {"nodes": diagram, "edges": []}
    elif isinstance(diagram, dict):
        diagram.pop("mermaid", None)
        diagram.pop("source", None)

    slide = step.get("slide")
    if isinstance(slide, list):
        step["slide"] = {"title": "", "bullets": [str(x) for x in slide], "highlight": ""}
    elif slide is None and step.get("action") == "slide":
        step["slide"] = {"title": "", "bullets": [], "highlight": ""}

    listing = step.get("listing")
    if isinstance(listing, str):
        step["listing"] = {"lines": listing.splitlines(), "language": "python"}
    elif isinstance(listing, list):
        step["listing"] = {"lines": [str(x) for x in listing], "language": "python"}


def _first_code_line(text: str) -> str:
    return next((ln for ln in text.splitlines() if ln.strip()), "")


def _last_code_line(text: str) -> str:
    return next((ln for ln in reversed(text.splitlines()) if ln.strip()), "")


def _is_import(line: str) -> bool:
    return line.startswith(("import ", "from "))


def separate_parts(data: dict) -> dict:
    """Start each new top-level part of a file one blank line below the last.

    A step that types onto a file which already has code and begins at column 0
    is a new part, so it gets a blank line first — otherwise `print(...)` lands
    on the very next row of the `except:` block above it. A step that continues
    an indented block, a run of imports, or already opens with a blank line is
    left alone, so applying this twice changes nothing.
    """
    files = dict(data.get("files") or {})
    for step in data.get("steps", []):
        if step.get("action") not in ("type", "create") or not step.get("add"):
            continue
        target = step.get("file") or data.get("active_file") or ""
        prev, add = files.get(target, ""), step["add"]
        if step.get("tight"):
            files[target] = prev + add
            continue
        first, last = _first_code_line(add), _last_code_line(prev)
        new_part = (
            prev.strip()
            and first
            and not first[0].isspace()
            and not add.startswith("\n")
            and not prev.endswith("\n\n")
            and not (_is_import(first) and _is_import(last))
        )
        if new_part:
            step["add"] = add = "\n" + add
        files[target] = prev + add
    return data


def normalize(data: dict) -> dict:
    """Accept legacy, new multi-file, and view-mode scripts; fill defaults."""
    steps = data.get("steps", [])
    view_only = bool(steps) and all(s.get("action") in VIEW_ACTIONS for s in steps)

    if "files" not in data or data["files"] is None:
        data["files"] = {}

    if not data["files"] and not view_only:
        file_name = data.get("file") or data.get("active_file") or "main.py"
        data["files"] = {file_name: data.get("initial_code", "")}
        data["active_file"] = file_name

    if data.get("files") and data.get("active_file") not in data["files"]:
        data["active_file"] = next(iter(data["files"]))
    elif not data.get("active_file"):
        data["active_file"] = next(iter(data["files"]), "")

    for step in steps:
        step.setdefault("action", "type")
        step.setdefault("file", "")
        step.setdefault("add", "")
        step.setdefault("cmd", "")
        step.setdefault("output", "")
        step.setdefault("reveal", "progressive")
        coerce_view_fields(step)
        if step["action"] in ("type", "create") and step["add"] and not step["add"].endswith("\n"):
            step["add"] += "\n"
        if step["action"] in ("type", "open", "create") and not step["file"]:
            step["file"] = data.get("active_file") or ""
    return separate_parts(data)


# ---------------------------------------------------------------------------
# Step-state simulation — replaying the file/terminal accumulation exactly as
# the renderer does, so the validator checks the SAME state the video shows.
# ---------------------------------------------------------------------------


@dataclass
class StepState:
    index: int
    action: str
    target: str
    files_before: dict[str, str]
    files_after: dict[str, str]
    active_file_before: str
    active_file_after: str
    added_range: tuple[int, int] | None  # 1-based inclusive lines this step added to `target`
    pending_range: tuple[int, int] | None  # union of added ranges since the last run on `target`
    terminal_before: list[str]
    step: dict = field(repr=False, default_factory=dict)


def _line_count(text: str) -> int:
    if not text:
        return 0
    return text.count("\n") + (0 if text.endswith("\n") or text == "" else 1)


def workspace_seed(data: dict) -> dict[str, str]:
    """The files that exist on screen when the video opens.

    A declaration with a body is a file that is already in the workspace. A
    declaration with an empty body is a *placeholder* for something a later
    step writes, and treating it as real is what made a nine-file course show
    nine explorer rows and nine tabs before the first line was typed. Those
    files appear at the step that creates or opens them instead.

    Every name in `data["files"]` stays a legal `open`/`type` target — that
    check reads the declaration, not this seed (see E-FILE-UNKNOWN).
    """
    return {name: text for name, text in (data.get("files") or {}).items() if text}


def simulate(data: dict) -> list[StepState]:
    """Replay a normalized script's steps, tracking file/terminal state.

    Mirrors sync_video_gen.main()'s SCENE_CODE accumulation loop so the
    validator and the renderer never disagree about "what's on screen yet".
    """
    files: dict[str, str] = workspace_seed(data)
    active_file = data.get("active_file") or ""
    terminal_lines: list[str] = []
    pending_by_file: dict[str, tuple[int, int]] = {}
    out: list[StepState] = []
    serve_cmd = ""

    for i, step in enumerate(data.get("steps") or []):
        action = step.get("action", "type")
        target = step.get("file") or active_file
        files_before = dict(files)
        active_before = active_file
        terminal_before = list(terminal_lines)
        added_range = None

        if action in VIEW_ACTIONS or action in ("switch_scene", "browser"):
            pass
        elif action == "open":
            if target not in files:
                files[target] = ""
            active_file = target
        elif action == "create":
            if target not in files:
                files[target] = ""
            active_file = target
            add_code = step.get("add", "")
            if add_code:
                start = _line_count(files[target]) + 1
                files[target] += add_code
                end = _line_count(files[target])
                added_range = (start, end)
        elif action in TERMINAL_ACTIONS:
            if action == "serve":
                serve_cmd = (step.get("cmd") or "").strip()
            cmd = terminal_command(step, serve_port(serve_cmd))
            output = step.get("output") or ""
            if cmd:
                terminal_lines.append(f"$ {cmd}")
            for line in output.splitlines():
                terminal_lines.append(line)
            terminal_lines[:] = terminal_lines[-8:]
            pending_by_file.pop(target, None)
        else:  # "type" (default)
            if target not in files:
                files[target] = ""
            active_file = target
            add_code = step.get("add", "")
            start = _line_count(files[target]) + 1
            files[target] += add_code
            end = _line_count(files[target])
            if add_code:
                added_range = (start, end)

        if added_range:
            prev = pending_by_file.get(target)
            pending_by_file[target] = (
                min(prev[0], added_range[0]) if prev else added_range[0],
                max(prev[1], added_range[1]) if prev else added_range[1],
            )

        pending_range = pending_by_file.get(target) if action == "run" else None
        if action == "run" and pending_range is None:
            # No tracked additions on this file (e.g. it came pre-populated in
            # `files` at script start) — fall back to "whole file so far".
            n = _line_count(files.get(target, ""))
            if n:
                pending_range = (1, n)

        out.append(
            StepState(
                index=i,
                action=action,
                target=target,
                files_before=files_before,
                files_after=dict(files),
                active_file_before=active_before,
                active_file_after=active_file,
                added_range=added_range,
                pending_range=pending_range,
                terminal_before=terminal_before,
                step=step,
            )
        )

    return out


def resolve_focus(state: StepState) -> tuple[int, int] | None:
    """Resolution order for the IDE focus window: explicit > run's pending
    additions > this step's own additions > none (renders the plain tail)."""
    explicit = state.step.get("focus")
    if isinstance(explicit, (list, tuple)) and len(explicit) == 2:
        try:
            return int(explicit[0]), int(explicit[1])
        except (TypeError, ValueError):
            pass
    if state.action == "run" and state.pending_range:
        return state.pending_range
    if state.added_range:
        return state.added_range
    return None

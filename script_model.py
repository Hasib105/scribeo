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

from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

CODE_ACTIONS = frozenset({"type", "open", "create", "run"})
# "listing" and "slide" are recognized by schema even before their renderers
# land (Phase 5) — validate_script warns rather than errors on those until then.
VIEW_ACTIONS = frozenset({"diagram", "math", "whiteboard", "listing", "slide"})
KNOWN_ACTIONS = CODE_ACTIONS | VIEW_ACTIONS | {"switch_scene"}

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
    steps: list[Step] = Field(default_factory=list)

    model_config = ConfigDict(extra="ignore")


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
        step["math"] = {"formula": " ".join(str(x) for x in math), "parts": [str(x) for x in math], "caption": ""}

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
    return data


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

    for i, step in enumerate(data.get("steps") or []):
        action = step.get("action", "type")
        target = step.get("file") or active_file
        files_before = dict(files)
        active_before = active_file
        terminal_before = list(terminal_lines)
        added_range = None

        if action in VIEW_ACTIONS or action == "switch_scene":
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
        elif action == "run":
            cmd = (step.get("cmd") or "").strip()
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

        out.append(StepState(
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
        ))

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

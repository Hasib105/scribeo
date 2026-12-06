"""Hard validator for tutorial script JSON.

Directly targets the two reported quality complaints:
  - "terminal shows answers for code that isn't implemented yet"  -> E-OUTPUT-UNGROUNDED
  - "narrating one thing while coding another"                    -> E-SAY-WRONG-STEP / W-SAY-CODE-MISMATCH

Previously `gen_script.py` parsed the script into Pydantic models and then
DISCARDED the result on failure (just printed a warning), so nothing was ever
actually enforced. This module is meant to be a hard gate: run it, fix every
ERROR, and only then build the video.

CLI:
    scribeo validate script_sync.json
    scribeo validate script_sync.json --json
    scribeo validate script_sync.json --warnings-as-errors

Importable:
    from scribeo.validate_script import validate_script
    report = validate_script(data)
    report.raise_if_errors()
"""

from __future__ import annotations

import ast
import copy
import json
import re
import urllib.parse
from dataclasses import asdict, dataclass, field

from scribeo import boards, catalog, code_runner, languages, normalize, stacks, themes
from scribeo import browser as browser_mod
from scribeo import script_model as sm
from scribeo.workspace import activation_request

#: LaTeX commands worth catching in typed code (rule R6: math belongs in a
#: `math` step). This is an explicit vocabulary rather than the older
#: `\[a-zA-Z]{2,}` catch-all, which fired on every ordinary Python escape
#: followed by letters — `print("a\nb")` and `io.StringIO("x\nsecond")` both
#: read as LaTeX. Some overlap is unavoidable (`\times` is also tab + "imes"),
#: but LaTeX is much the likelier reading for a name on this list.
_LATEX_COMMANDS = (
    "frac|dfrac|tfrac|sqrt|sum|prod|int|oint|lim|exp|"
    "alpha|beta|gamma|delta|epsilon|varepsilon|zeta|theta|vartheta|iota|kappa|"
    "lambda|sigma|tau|upsilon|varphi|chi|omega|"
    "Gamma|Delta|Theta|Lambda|Sigma|Upsilon|Phi|Psi|Omega|"
    "cdot|times|div|pm|mp|leq|geq|neq|equiv|propto|approx|"
    "infty|partial|nabla|forall|exists|emptyset|subset|supset|cup|cap|"
    "rightarrow|leftarrow|Rightarrow|Leftarrow|mapsto|"
    "begin|end|textbf|textit|mathbb|mathbf|mathrm|mathcal|"
    "hat|bar|vec|tilde|overline|underline|binom|matrix|quad|qquad"
)
#: The lookahead is letters-only, not `\b`: `\sum_{i=0}` and `\frac{a}{b}` are
#: LaTeX, but `_` and `{` are word/boundary characters that `\b` gets wrong.
#: `$...$` stays on one line, and its body must carry a superscript, subscript
#: or command for the pair to count as math — otherwise two unrelated dollar
#: signs in one string (`"$name owes $amount"`, `"$5 and $7"`) read as a formula.
_LATEX_RE = re.compile(
    rf"\\({_LATEX_COMMANDS})(?![a-zA-Z])"
    r"|\$(?=[^$\n]*[\^_\\])[^$\n]+\$"
)

_STOPWORDS = {
    "the",
    "a",
    "an",
    "is",
    "are",
    "was",
    "were",
    "be",
    "been",
    "to",
    "of",
    "in",
    "on",
    "for",
    "and",
    "or",
    "so",
    "we",
    "it",
    "this",
    "that",
    "then",
    "now",
    "our",
    "here",
    "output",
    "result",
    "prints",
    "print",
    "value",
    "values",
    "true",
    "false",
    "none",
    "error",
    "exception",
    "line",
    "file",
    "module",
    "traceback",
    "call",
    "last",
    "most",
    "recent",
}


@dataclass(frozen=True)
class Issue:
    level: str  # "error" | "warning"
    code: str
    step: int | None
    field: str
    message: str
    hint: str = ""

    def format(self) -> str:
        loc = f"step {self.step}" if self.step is not None else "script"
        head = f"[{self.level.upper()}] {loc} {self.field} — {self.code}"
        body = f"  {self.message}"
        return f"{head}\n{body}" + (f"\n  hint: {self.hint}" if self.hint else "")


@dataclass
class Report:
    issues: list[Issue] = field(default_factory=list)

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "error"]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "warning"]

    def format(self) -> str:
        if not self.issues:
            return "OK: no issues."
        lines = [i.format() for i in self.issues]
        lines.append(f"\n{len(self.errors)} error(s), {len(self.warnings)} warning(s).")
        return "\n\n".join(lines)

    def as_json(self) -> dict:
        return {
            "issues": [asdict(i) for i in self.issues],
            "error_count": len(self.errors),
            "warning_count": len(self.warnings),
        }

    def raise_if_errors(self) -> None:
        if self.errors:
            raise ScriptInvalid(self)


class ScriptInvalid(Exception):
    def __init__(self, report: Report):
        self.report = report
        super().__init__(f"{len(report.errors)} validation error(s):\n\n{report.format()}")


# ---------------------------------------------------------------------------
# Identifier / literal extraction — the grounding vocabulary for a file
# ---------------------------------------------------------------------------


def _is_python(filename: str) -> bool:
    lang = languages.for_filename(filename or "")
    return lang is not None and lang.name == "python"


def _names_missing_file(cmd: str, files) -> bool:
    """True when the reason a command won't run is a filename that doesn't exist
    yet — a script bug worth an error, as opposed to a command shape the runner
    simply can't execute, which is only worth a warning."""
    named = [t for t in cmd.split() if not t.startswith("-") and "." in t]
    if not named:
        return False
    return not any(t in files for t in named)


def _extract_vocabulary(source: str, filename: str = "") -> set[str]:
    """Every identifier and string-literal token a file's code could legitimately
    produce as printed output.

    Python goes through the AST, which distinguishes a name from a keyword.
    Every other language takes the regex pass below: coarser, so it over-accepts
    rather than raising a false alarm. Real grounding for those comes from
    executing the code (E-OUTPUT-MISMATCH), which is exact.
    """
    vocab: set[str] = set()
    if filename and not _is_python(filename):
        vocab.update(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", source))
        for m in re.findall(r"""(['"])((?:(?!\1).)*)\1""", source):
            vocab.update(re.findall(r"[A-Za-z_][A-Za-z0-9_]*|-?\d+(?:\.\d+)?", m[1]))
        vocab.update(re.findall(r"-?\d+(?:\.\d+)?", source))
        return vocab
    try:
        tree = ast.parse(source)
    except SyntaxError:
        # Code isn't finished yet (typed incrementally) — fall back to a
        # lightweight regex pass so grounding checks degrade, not crash.
        vocab.update(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", source))
        for m in re.findall(r"""(['"])((?:(?!\1).)*)\1""", source):
            vocab.update(re.findall(r"[A-Za-z_][A-Za-z0-9_]*|-?\d+(?:\.\d+)?", m[1]))
        return vocab

    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            vocab.add(node.id)
        elif isinstance(node, ast.Attribute):
            vocab.add(node.attr)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            vocab.add(node.name)
        elif isinstance(node, ast.arg):
            vocab.add(node.arg)
        elif isinstance(node, ast.alias):
            vocab.add(node.asname or node.name)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            vocab.add(node.name)
        elif isinstance(node, ast.Constant):
            if isinstance(node.value, str):
                vocab.update(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", node.value))
            elif isinstance(node.value, (int, float)):
                vocab.add(str(node.value))
                vocab.add(repr(node.value))
        elif isinstance(node, ast.JoinedStr):
            for v in node.values:
                if isinstance(v, ast.Constant) and isinstance(v.value, str):
                    vocab.update(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", v.value))
    return vocab


def _has_computation(source: str) -> bool:
    """True if the file does anything beyond literal prints — i.e. numeric
    output could legitimately be something other than a literal in the source."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return True  # can't prove otherwise; don't false-positive
    for node in ast.walk(tree):
        if isinstance(
            node,
            (
                ast.BinOp,
                ast.Compare,
                ast.For,
                ast.While,
                ast.ListComp,
                ast.SetComp,
                ast.DictComp,
                ast.GeneratorExp,
                ast.Call,
            ),
        ):
            return True
    return False


def _print_call_count(source: str) -> int:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source.count("print(")
    return sum(
        1
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "print"
    )


# Names a non-Python line introduces. Ordered most-specific first; every
# pattern captures the new identifier in group 1.
_NAME_PATTERNS = (
    re.compile(r"^\s*([A-Za-z_$][\w$]*)\s*:="),  # Go short decl
    re.compile(
        r"\b(?:let|const|var|val|mut|my|our|local)\s+([A-Za-z_$][\w$]*)"
    ),  # JS/TS/Rust/Perl/Lua
    re.compile(r"\$([A-Za-z_]\w*)\s*=(?!=)"),  # PHP/Perl scalars
    re.compile(r"^\s*(?:[A-Za-z_$][\w$:<>\[\]*&]*\s+)+([A-Za-z_$][\w$]*)\s*=(?!=)"),  # typed decl
    re.compile(r"^\s*([A-Za-z_$][\w$]*)\s*(?:=(?!=)|<-)"),  # plain assignment / R
)


def _declared_names(add: str, filename: str = "") -> set[str]:
    """Identifiers a chunk of typed code introduces.

    Python uses its AST (exact). Other languages use the registry's declaration
    regex plus the assignment forms above — a heuristic, but the alternative was
    what this replaced: `ast.parse` throwing on every non-Python snippet, which
    silently switched off the narration checks entirely rather than loosening
    them.
    """
    names: set[str] = set()
    if filename and not _is_python(filename):
        decl_re = sync_scope_re(filename)
        for line in (add or "").splitlines():
            m = decl_re.match(line)
            if m:
                names.add(m.group(3))
            # Not `continue`: a one-line body declares a name too, as in
            # `fn compute(x: i32) -> i32 { let result = x * 2; result }`.
            for pattern in _NAME_PATTERNS:
                m = pattern.search(line)
                if m:
                    names.add(m.group(1))
                    break
        return names

    try:
        tree = ast.parse(add)
    except SyntaxError:
        return names
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
    return names


def sync_scope_re(filename: str):
    """The declaration regex the renderer's breadcrumb uses, so the validator
    and the video agree on what counts as a declaration."""
    lang = languages.for_filename(filename)
    if lang is None:
        return languages.declaration_re("")
    return languages.declaration_re(lang.name)


def _identifier_origin(states: list) -> dict[str, int]:
    """First step index that introduces each identifier via `add`."""
    origin: dict[str, int] = {}
    for st in states:
        add = (st.step.get("add") or "") if st.action in sm.CODE_ACTIONS else ""
        if not add:
            continue
        for name in _declared_names(add, st.target):
            if name not in origin:
                origin[name] = st.index
    return origin


def _narration_forms(identifier: str) -> set[str]:
    forms = {identifier.lower()}
    forms.add(identifier.replace("_", " ").lower())
    # de-camel: isEven -> is even
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", identifier).lower()
    forms.add(spaced)
    return forms


# ---------------------------------------------------------------------------
# Main validation
# ---------------------------------------------------------------------------


def _check_provider_node(i, node, shape, err, warn) -> None:
    """Validate a provider-backed shape (`icon:…` / `plot`).

    What is checkable differs by provider, and saying so beats pretending:

    * `plot` — fully checkable offline. The expression goes through the same AST
      whitelist the renderer uses, so a typo or a disallowed call is an ERROR
      here rather than a blank panel in a finished video.
    * `icon:` — NOT checkable offline. There are ~338,000 glyph names behind a
      network call, so the only honest checks are the name grammar and, when the
      resolver has already learned that a concept has no glyph anywhere, saying
      so. An unknown name stays silent: the render resolves it, and if it can't,
      the node falls back to a drawn shape and the renderer logs it.
    """
    raw = str(shape or "").strip().lower()

    if raw == "plot":
        spec = node.get("plot")
        if not isinstance(spec, dict) or not spec:
            err(
                "E-PLOT-SPEC",
                i,
                "diagram.nodes[].plot",
                "a 'plot' node has no 'plot' spec.",
                'add plot: {"kind": "function", "expr": "...", "domain": [lo, hi]}',
            )
            return
        kind = str(spec.get("kind") or "function").lower()
        from scribeo import plots

        if kind not in plots.KINDS:
            err(
                "E-PLOT-SPEC",
                i,
                "diagram.nodes[].plot.kind",
                f"unknown plot kind {kind!r}.",
                f"use one of: {', '.join(plots.KINDS)}",
            )
        raw_series = spec.get("series")
        series: list = raw_series if isinstance(raw_series, list) else [spec]
        saw_data = False
        for s in series:
            if not isinstance(s, dict):
                continue
            if s.get("expr"):
                saw_data = True
                try:
                    plots.eval_expr(s["expr"], [1.0, 2.0])
                except plots.ExprError as exc:
                    err(
                        "E-PLOT-EXPR",
                        i,
                        "diagram.nodes[].plot.expr",
                        f"{exc}",
                        "expressions may use x, + - * / ** %, and "
                        "sin/cos/exp/log/sqrt/tanh/erf/abs/min/max",
                    )
            elif s.get("x") is not None or s.get("y") is not None:
                saw_data = True
                if len(s.get("x") or []) != len(s.get("y") or []):
                    err("E-PLOT-SPEC", i, "diagram.nodes[].plot", "x and y have different lengths.")
        if not saw_data:
            err(
                "E-PLOT-SPEC",
                i,
                "diagram.nodes[].plot",
                "the plot spec has neither an 'expr' nor 'x'/'y' data.",
            )
        if spec.get("expr") and not spec.get("domain"):
            warn(
                "W-PLOT-DOMAIN",
                i,
                "diagram.nodes[].plot.domain",
                "a function plot with no 'domain' is drawn over [0, 1].",
                "set domain: [lo, hi] to the range that shows the behaviour",
            )
        return

    if raw == "circuit":
        spec = node.get("circuit")
        if not isinstance(spec, dict) or not spec.get("parts"):
            err(
                "E-CIRCUIT-SPEC",
                i,
                "diagram.nodes[].circuit",
                "a 'circuit' node has no 'circuit' spec with parts.",
                'add circuit: {"parts": [{"type": "battery", "label": "9V"}]}',
            )
            return
        try:
            from scribeo import domain_visuals
        except ImportError:
            warn(
                "W-STEM-EXTRA",
                i,
                "diagram.nodes[].shape",
                "'circuit' needs the optional 'stem' extra; this node will "
                "render as its plain shape.",
                "uv sync --extra stem",
            )
            return
        for part in spec["parts"]:
            if not isinstance(part, dict):
                continue
            kind = str(part.get("type") or "").lower()
            if kind not in domain_visuals.CIRCUIT_PARTS:
                err(
                    "E-CIRCUIT-PART",
                    i,
                    "diagram.nodes[].circuit.parts[].type",
                    f"unknown circuit part {kind!r}.",
                    f"use one of: {', '.join(sorted(domain_visuals.CIRCUIT_PARTS))}",
                )
        return

    if raw.startswith("mol:"):
        # A SMILES string is fully checkable offline, which makes it the only
        # provider argument besides a plot expression that can be a hard error
        # rather than a surprise in a finished video.
        smiles = str(shape).strip()[4:].strip()
        try:
            from scribeo import domain_visuals
        except ImportError:
            warn(
                "W-STEM-EXTRA",
                i,
                "diagram.nodes[].shape",
                "'mol:' needs the optional 'stem' extra; this node will render as its plain shape.",
                "uv sync --extra stem",
            )
            return
        if not domain_visuals.available("mol"):
            warn(
                "W-STEM-EXTRA",
                i,
                "diagram.nodes[].shape",
                "rdkit is not installed, so this molecule will render as its plain shape.",
                "uv sync --extra stem",
            )
        elif domain_visuals.parse_smiles(smiles) is None:
            err(
                "E-SMILES",
                i,
                "diagram.nodes[].shape",
                f"{smiles!r} is not a valid SMILES string.",
                "e.g. c1ccccc1 (benzene), CCO (ethanol), CC(=O)Oc1ccccc1C(=O)O (aspirin)",
            )
        return

    # icon:<something>
    from scribeo import icon_pack

    query = raw.split(":", 1)[1].strip()
    icon_set, name = icon_pack.split_name(query)
    if not name:
        err(
            "E-SHAPE",
            i,
            "diagram.nodes[].shape",
            f"{raw!r} names no icon.",
            "write icon:<concept>, e.g. icon:beaker",
        )
        return
    if icon_set:
        return  # an explicitly pinned set:name is taken at face value
    known = icon_pack.cached_lookup(name)
    if known is False:
        warn(
            "W-ICON-UNKNOWN",
            i,
            "diagram.nodes[].shape",
            f"no glyph anywhere for {name!r} — this node will render as its plain shape instead.",
            "name a more common object, or use 'plot' if it is really a chart",
        )


def validate_script(
    data: dict,
    *,
    warnings_as_errors: bool = False,
    execute: bool = False,
    runner_cfg: code_runner.RunnerConfig | None = None,
) -> Report:
    issues: list[Issue] = []

    def err(code, step, field_, message, hint=""):
        issues.append(Issue("error", code, step, field_, message, hint))

    def warn(code, step, field_, message, hint=""):
        level = "error" if warnings_as_errors else "warning"
        issues.append(Issue(level, code, step, field_, message, hint))

    data = sm.normalize(dict(data))

    try:
        sm.Script(**data)
    except Exception as exc:
        err("E-SCHEMA", None, "steps", f"schema validation failed: {exc}")
        return Report(issues)  # can't safely simulate a malformed script

    if data.get("ide") == "jupyter":
        non_py = [n for n in (data.get("files") or {}) if languages.language_id(n) != "python"]
        if non_py:
            warn(
                "W-IDE-JUPYTER",
                None,
                "ide",
                f"ide is 'jupyter' but {non_py[0]!r} isn't Python — the renderer "
                f"will fall back to the vscode layout.",
                'drop the "ide" field to get the vscode default.',
            )

    theme = data.get("theme") or ""
    if theme:
        try:
            themes.load(theme)
        except ValueError as exc:
            err("E-THEME", None, "theme", str(exc), "run `uv run scribeo themes` for the list.")
    board = data.get("board") or ""
    if board:
        try:
            boards.load(board)
        except ValueError as exc:
            err("E-BOARD", None, "board", str(exc), "run `uv run scribeo boards` for the list.")

    steps = data.get("steps") or []
    for i, step in enumerate(steps):
        action = step.get("action", "type")
        if action not in sm.KNOWN_ACTIONS:
            err(
                "E-ACTION",
                i,
                "action",
                f"unknown action {action!r}.",
                f"known actions: {sorted(sm.KNOWN_ACTIONS)}",
            )
        elif action not in sm.RENDERED_ACTIONS:
            warn(
                "W-ACTION-UNHANDLED",
                i,
                "action",
                f"action {action!r} is schema-valid but the renderer doesn't build a "
                f"clip for it yet — this step will render incorrectly until that lands.",
            )

        if action == "diagram":
            diagram = step.get("diagram") or {}
            nodes = diagram.get("nodes") or []
            if not nodes:
                err("E-DIAGRAM-EMPTY", i, "diagram.nodes", "diagram has no nodes.")

            layout = str(diagram.get("layout") or "auto").lower()
            if layout not in catalog.LAYOUT_NAMES:
                err(
                    "E-LAYOUT",
                    i,
                    "diagram.layout",
                    f"unknown layout {layout!r}.",
                    f"use one of: {', '.join(catalog.LAYOUT_NAMES)}",
                )
            # Pinning is legal but almost never what an author wants now: the
            # renderer sizes nodes to their labels and routes arrows around
            # them, and it can do neither for coordinates it was handed.
            pinned = [n for n in nodes if n.get("x") is not None and n.get("y") is not None]
            if pinned and len(pinned) == len(nodes) and len(nodes) > 1:
                warn(
                    "W-DIAGRAM-PINNED",
                    i,
                    "diagram.nodes[].x",
                    f"all {len(nodes)} nodes carry explicit x/y, so the layout "
                    f"engine is bypassed entirely.",
                    "drop x/y and set diagram.layout instead unless this "
                    "diagram genuinely needs hand placement",
                )
            elif pinned:
                warn(
                    "W-DIAGRAM-PARTIAL-XY",
                    i,
                    "diagram.nodes[].x",
                    f"{len(pinned)} of {len(nodes)} nodes carry x/y — the rest "
                    f"are auto-placed and may land on top of them.",
                    "pin all of them or none",
                )

            seen_ids = set()
            for node in nodes:
                shape = node.get("shape", "box")
                if catalog.is_provider_shape(shape):
                    _check_provider_node(i, node, shape, err, warn)
                elif catalog.resolve_shape(shape) is None:
                    if shape in catalog.DEAD_SHAPES:
                        err(
                            "E-SHAPE-DEAD",
                            i,
                            "diagram.nodes[].shape",
                            f"shape {shape!r} has no implementation — it silently renders a plain box.",
                            f"use {catalog.DEAD_SHAPES[shape]!r} instead",
                        )
                    else:
                        err(
                            "E-SHAPE",
                            i,
                            "diagram.nodes[].shape",
                            f"unknown shape {shape!r}.",
                            f"did you mean: {catalog.suggest(shape)}",
                        )
                nid = node.get("id")
                if not nid:
                    err("E-NODE-ID", i, "diagram.nodes[].id", "node missing 'id'.")
                elif nid in seen_ids:
                    err("E-NODE-ID", i, "diagram.nodes[].id", f"duplicate node id {nid!r}.")
                seen_ids.add(nid)
            for ann in diagram.get("annotations") or []:
                if not isinstance(ann, dict):
                    continue
                near = str(ann.get("near") or "")
                if near and near not in seen_ids:
                    err(
                        "E-NODE-ID",
                        i,
                        "diagram.annotations[].near",
                        f"annotation anchors to unknown node id {near!r}.",
                        f"use one of: {', '.join(sorted(seen_ids)) or '(no nodes)'}",
                    )
                elif not near and ann.get("x") is None and ann.get("y") is None:
                    warn(
                        "W-ANNOTATION-FLOATING",
                        i,
                        "diagram.annotations[]",
                        "annotation has neither 'near' nor x/y, so it lands at a "
                        "default spot that has nothing to do with the diagram.",
                        'set near: "<node id>" (and optionally side: above|below|left|right)',
                    )
                side = str(ann.get("side") or "above").lower()
                if near and side not in (
                    "above",
                    "below",
                    "under",
                    "bottom",
                    "left",
                    "right",
                    "top",
                ):
                    warn(
                        "W-ANNOTATION-SIDE",
                        i,
                        "diagram.annotations[].side",
                        f"unknown side {side!r} — treated as 'above'.",
                        "use above, below, left or right",
                    )

            for edge in diagram.get("edges") or []:
                frm, to = edge.get("from") or edge.get("from_"), edge.get("to")
                if frm not in seen_ids or to not in seen_ids:
                    err(
                        "E-NODE-ID",
                        i,
                        "diagram.edges[]",
                        f"edge references unknown node id(s): from={frm!r} to={to!r} — "
                        f"it will silently vanish instead of drawing.",
                    )

        if action == "math":
            math = step.get("math") or {}
            if not (math.get("formula") or math.get("parts")):
                err("E-PAYLOAD-MISSING", i, "math", "math step has no formula/parts.")
        if action == "whiteboard":
            wb = step.get("whiteboard") or {}
            if not wb.get("lines"):
                err("E-PAYLOAD-MISSING", i, "whiteboard.lines", "whiteboard step has no lines.")
        if action == "slide":
            sl = step.get("slide") or {}
            if not sl.get("title") and not sl.get("bullets"):
                err("E-PAYLOAD-MISSING", i, "slide", "slide step has no title or bullets.")
            for b in sl.get("bullets") or []:
                if len(b) > 70:
                    warn(
                        "W-SAY-LENGTH",
                        i,
                        "slide.bullets[]",
                        f"bullet is {len(b)} chars — keep under ~70 to fit on screen.",
                    )

        if action in ("type", "create"):
            add = step.get("add") or ""
            if not add.strip():
                err("E-NO-PAYLOAD", i, "add", f"{action!r} step has empty add.")
            if _LATEX_RE.search(add):
                err(
                    "E-LATEX-IN-CODE",
                    i,
                    "add",
                    "typed code looks like it contains LaTeX — put math in a 'math' step instead.",
                )
            for line in add.splitlines():
                if len(line) > 72:
                    warn(
                        "W-CODE-WIDTH",
                        i,
                        "add",
                        f"source line is {len(line)} chars (>72) — it will wrap and the gutter numbering will desync.",
                    )

        say = step.get("say") or ""
        if (
            action in ("type", "create")
            and (data.get("pace") or "").lower() == "slow"
            and (step.get("add") or "").strip()
        ):
            # Beginner pace: the voice walks through each line as it is typed,
            # so a step is 1-3 code lines and its narration (~2.5 words/s)
            # lasts as long as typing at ~18 chars/s takes.
            add = step.get("add") or ""
            n_lines = len([ln for ln in add.splitlines() if ln.strip()])
            if n_lines > 3:
                warn(
                    "W-PACE-CHUNK",
                    i,
                    "add",
                    f"slow pace: this step types {n_lines} lines — split it into steps of 1-3 lines, "
                    "each narrated as it is typed.",
                )
            speak_s = len(say.split()) / 2.5
            type_s = len(add.strip()) / 18.0
            if type_s > speak_s + 2.0:
                warn(
                    "W-PACE-CHUNK",
                    i,
                    "say",
                    f"slow pace: ~{type_s:.0f}s of typing under ~{speak_s:.0f}s of narration — "
                    "explain more, or type less in this step.",
                )
        if action in sm.CODE_ACTIONS and say:
            wc = len(say.split())
            if wc < 4:
                warn(
                    "W-SAY-LENGTH",
                    i,
                    "say",
                    f"narration is only {wc} words — clip may feel too short.",
                )
            elif wc > 70:
                warn(
                    "W-SAY-LENGTH",
                    i,
                    "say",
                    f"narration is {wc} words — clip may run long with dead air after typing finishes.",
                )

    # Simulation-dependent checks
    try:
        states = sm.simulate(data)
    except Exception as exc:
        err("E-SIMULATE", None, "steps", f"could not replay step state: {exc}")
        return Report(issues)

    origin = _identifier_origin(states)
    has_stack = False
    if isinstance(data.get("workspace"), dict):
        try:
            has_stack = stacks.from_script(data) is not None
        except stacks.StackError as exc:
            err("E-STACK", None, "workspace", str(exc))
            return Report(issues)

    # One persistent work dir for the whole script when it opts in; it cleans
    # itself up when it goes out of scope, whichever return path is taken.
    ws = None
    if execute:
        try:
            ws = stacks.open_workspace(data)
        except stacks.StackError as exc:
            err("E-STACK", None, "workspace", f"could not build the stack environment: {exc}")
            return Report(issues)
    rules = ws.normalize_rules if ws is not None else ()
    gen = _Generated()
    serving = False

    for st in states:
        step = st.step
        i = st.index
        action = st.action

        if (
            action in ("open", "type")
            and st.target
            and st.target not in st.files_before
            and st.target not in (data.get("files") or {})
        ):
            # 'type'/'open' on 'create's target is fine (create makes it); this
            # only flags a genuinely unknown file. A file a command generated
            # is known, and typing into it appends, as in the renderer.
            if st.target in gen.produced:
                pass
            elif action == "open":
                err(
                    "E-FILE-UNKNOWN",
                    i,
                    "file",
                    f"'open' references file {st.target!r} which doesn't exist yet.",
                )

        if action in sm.SERVER_ACTIONS:
            serving = _check_server_step(
                data,
                step,
                i,
                action,
                serving,
                err,
                warn,
                ws=ws,
                execute=execute,
                cfg=runner_cfg,
                gen=gen,
                st=st,
                rules=rules,
            )

        if action == "run" and (step.get("prompt") or step.get("interactive")):
            # Debugger/REPL transcript: recorded by the author from a real
            # session (Step.prompt); nothing here can execute it.
            if not (step.get("output") or "").strip():
                warn(
                    "W-SESSION-OUTPUT", i, "output", "interactive step has no recorded transcript."
                )
        elif action == "run":
            cmd = (step.get("cmd") or "").strip()
            output = step.get("output") or ""
            source = st.files_after.get(st.target, "")

            # Output a tool writes (pytest's report, Django's migrate log) is
            # the tool's own text, not something the lesson's code prints, so
            # the word-level grounding checks below don't apply to it.
            tool_output = False
            if cmd and ws is not None and activation_request(cmd):
                tool_output = True  # `source .venv/bin/activate`: a shell built-in
            elif cmd:
                # The runner's own resolver decides what a valid command is, so
                # the validator can never disagree with what will actually run.
                if ws is not None:
                    plan, why = languages.resolve_command(
                        cmd,
                        gen.merge(st.files_after),
                        extra_bins=ws.bins,
                        bins_language=ws.language,
                    )
                else:
                    plan, why = code_runner.plan_for(cmd, st.files_after)
                tool_output = plan is not None and plan.toolchain.passthrough
                if plan is None and (has_stack or sm.uses_workspace(data)) and not execute:
                    # A stack's own CLIs are only known once its env is built,
                    # which only --execute does; don't call them unrunnable.
                    tool_output = True
                elif plan is None:
                    if _names_missing_file(cmd, st.files_after):
                        err(
                            "E-CMD-FILE",
                            i,
                            "cmd",
                            f"run command {cmd!r} references a file that isn't known at this point.",
                            why,
                        )
                    else:
                        warn(
                            "W-CMD-UNRUNNABLE",
                            i,
                            "cmd",
                            f"run command {cmd!r} can't be executed, so its output can't be verified.",
                            f"{why}. Runnable launchers: {', '.join(languages.launcher_prefixes())}.",
                        )

            # Real execution is authoritative — if it confirms the scripted
            # output verbatim, skip the static heuristics below entirely.
            # They exist to catch fabrication when we DON'T have ground
            # truth; they can false-positive on legitimately computed
            # strings (e.g. "Ada" * 2 -> "AdaAda" never appears literally in
            # the source), which real execution already disproves as a
            # problem.
            confirmed_by_execution = False
            if execute and cmd:
                cfg = runner_cfg or code_runner.RunnerConfig()
                result = code_runner.execute(gen.merge(st.files_after), cmd, cfg, workspace=ws)
                gen.note_run(result.files)
                if result.source == "refused":
                    warn(
                        "W-EXEC-REFUSED",
                        i,
                        "cmd",
                        f"execution refused: {result.reason} — using scripted output.",
                    )
                elif result.source == "unavailable":
                    warn(
                        "W-EXEC-UNAVAILABLE",
                        i,
                        "cmd",
                        f"{result.reason} — the written output can't be verified on this machine.",
                        "Install the toolchain to check it, or confirm the output by hand.",
                    )
                elif result.executed or result.source == "cached":
                    real = (
                        result.stdout if result.exit_code == 0 else (result.stdout + result.stderr)
                    )
                    # Either the raw text or what the terminal panel shows
                    # (a condensed traceback) is a faithful transcript.
                    wanted = normalize.for_compare(output, rules)
                    shown = code_runner.display_output(result)
                    if wanted not in (
                        normalize.for_compare(real, rules),
                        normalize.for_compare(shown, rules),
                    ):
                        hint = f"real output was:\n{shown.strip()[:500]}"
                        if not output.strip():
                            hint += "\nrun with --fill-outputs to write it into the script."
                        err(
                            "E-OUTPUT-MISMATCH",
                            i,
                            "output",
                            "scripted output does not match the code's real output.",
                            hint,
                        )
                    else:
                        confirmed_by_execution = True

            if output and not confirmed_by_execution and not tool_output:
                vocab = _extract_vocabulary(source, st.target)
                word_tokens = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", output))
                num_tokens = set(re.findall(r"-?\d+(?:\.\d+)?", output))
                ungrounded_words = {
                    t
                    for t in word_tokens
                    if t.lower() not in _STOPWORDS and t not in vocab and t.lower() not in vocab
                }
                for tok in ungrounded_words:
                    later = origin.get(tok)
                    if later is not None and later > i:
                        err(
                            "E-OUTPUT-UNGROUNDED",
                            i,
                            "output",
                            f"output mentions {tok!r} but that isn't typed until step {later}.",
                            f"move this run after step {later}, or fix the output.",
                        )
                    else:
                        err(
                            "E-OUTPUT-UNGROUNDED",
                            i,
                            "output",
                            f"output mentions {tok!r} which doesn't appear anywhere in the code typed so far.",
                        )

                # The two checks below read Python's AST to prove a negative
                # ("this code cannot produce that"). There is no equivalent for
                # the other languages without a parser each, so they are Python
                # only — deliberately, rather than by accident of ast.parse
                # failing. Executing the code covers every language instead.
                if _is_python(st.target):
                    if not _has_computation(source):
                        ungrounded_nums = {t for t in num_tokens if t not in vocab}
                        for tok in ungrounded_nums:
                            warn(
                                "W-OUTPUT-NUMBER-UNGROUNDED",
                                i,
                                "output",
                                f"output has number {tok!r} not present in the code, which has no arithmetic to derive it.",
                            )

                    n_prints = _print_call_count(source)
                    n_out_lines = len([ln for ln in output.splitlines() if ln.strip()])
                    if not _has_computation(source) and n_prints and n_out_lines > n_prints:
                        err(
                            "E-OUTPUT-EXCEEDS-PRINTS",
                            i,
                            "output",
                            f"output has {n_out_lines} line(s) but the code only has {n_prints} print call(s) "
                            f"and no loop/comprehension to produce more.",
                        )
            elif cmd and not output and not confirmed_by_execution:
                warn(
                    "W-OUTPUT-NO-PRINT",
                    i,
                    "output",
                    "run step has a command but no output — is that intentional?",
                )

        # Narration/code grounding
        if action in ("type", "create") and st.added_range:
            add = step.get("add") or ""
            new_names = {n for n in _declared_names(add, st.target) if len(n) > 2}
            say_lower = (step.get("say") or "").lower()

            if new_names:
                mentioned = any(
                    any(form in say_lower for form in _narration_forms(name)) for name in new_names
                )
                if not mentioned:
                    warn(
                        "W-SAY-CODE-MISMATCH",
                        i,
                        "say",
                        f"this step introduces {sorted(new_names)} but narration doesn't mention any of them.",
                    )

            for tok in set(re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", step.get("say") or "")):
                if tok.lower() in _STOPWORDS:
                    continue
                first = origin.get(tok)
                if first is not None and first > i and tok not in st.files_after.get(st.target, ""):
                    err(
                        "E-SAY-WRONG-STEP",
                        i,
                        "say",
                        f"narration mentions {tok!r}, but that identifier isn't typed until step {first}.",
                        "narrate what's on screen in THIS step, not a later one.",
                    )

    if ws is not None:
        ws.close()  # also stops a server the script never stopped
    return Report(issues)


_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})


def _check_server_step(
    data, step, i, action, serving, err, warn, *, ws, execute, cfg, gen, st, rules
) -> bool:
    """Static and (with --execute) live checks for serve/request/stop/browser.
    Returns whether a server is running after this step."""
    if not sm.uses_workspace(data):
        err(
            "E-SERVE-WORKSPACE",
            i,
            "action",
            f"'{action}' needs a persistent workspace.",
            'add "workspace": true, or a stack: "workspace": {"stack": "fastapi"}.',
        )
    if action == "serve":
        if serving:
            err(
                "E-SERVER-RUNNING",
                i,
                "action",
                "a server is already running here.",
                "add a stop step before starting another.",
            )
        if not (step.get("cmd") or "").strip():
            err("E-SERVE-CMD", i, "cmd", "a serve step needs a cmd (e.g. 'uvicorn main:app').")
    elif not serving:
        err(
            "E-NO-SERVER",
            i,
            "action",
            f"'{action}' needs a running server.",
            "add a serve step before it.",
        )
    if action == "request":
        method = (step.get("method") or "GET").upper()
        if method not in _METHODS:
            err("E-REQUEST-METHOD", i, "method", f"unknown HTTP method {method!r}.")
        url = (step.get("url") or "/").strip()
        host = urllib.parse.urlsplit(url).hostname if "://" in url else "localhost"
        if host not in ("localhost", "127.0.0.1"):
            err(
                "E-REQUEST-URL",
                i,
                "url",
                f"requests only go to the lesson's own server, not {url!r}.",
                'use a path like "/items/1".',
            )

    if action == "browser":
        bad = browser_mod.validate_actions(step.get("do"))
        if bad:
            err("E-BROWSER-ACTION", i, "do", bad)

    now_serving = (serving or action == "serve") and action != "stop"
    if not (execute and ws is not None):
        return now_serving

    result = code_runner.run_step(
        step, gen.merge(st.files_after), cfg or code_runner.RunnerConfig(), workspace=ws
    )
    gen.note_run(result.files)
    if action == "browser" and result.source == "unavailable":
        warn(
            "W-BROWSER-UNAVAILABLE",
            i,
            "action",
            f"no screenshots on this machine: {result.reason}.",
            "the video will hold the editor here instead of showing the page.",
        )
        return now_serving
    if action == "browser" and result.exit_code != 0:
        err("E-BROWSER-FAILED", i, "do", f"the page action failed: {result.reason}")
        return ws.serving
    if result.source not in ("executed", "cached"):
        err("E-SERVE-FAILED", i, "action", f"'{action}' could not run: {result.reason}")
        return now_serving and ws.serving
    shown = code_runner.display_output(result)
    if action == "serve" and result.exit_code != 0:
        err(
            "E-SERVE-FAILED",
            i,
            "cmd",
            "the server did not come up.",
            f"it printed:\n{shown.strip()[:500]}",
        )
        return False
    if normalize.for_compare(step.get("output") or "", rules) != normalize.for_compare(
        shown, rules
    ):
        hint = f"real output was:\n{shown.strip()[:500]}"
        if not (step.get("output") or "").strip():
            hint += "\nrun with --fill-outputs to write it into the script."
        err(
            "E-OUTPUT-MISMATCH",
            i,
            "output",
            "scripted output does not match the real output.",
            hint,
        )
    return ws.serving


class _Generated:
    """Files commands created, merged into each step's files the way the
    renderer does it. The simulation starts a file it has never seen as "",
    while the renderer starts it with what the command wrote; `type` and
    `create` both append, so the merged file is the generated content followed
    by whatever the script added."""

    def __init__(self):
        self.produced: dict[str, str] = {}

    def note_run(self, produced: dict) -> None:
        self.produced.update(produced)

    def merge(self, files: dict) -> dict:
        out = dict(self.produced)
        for name, content in files.items():
            out[name] = self.produced.get(name, "") + content
        return out


def fill_outputs(
    data: dict, runner_cfg: code_runner.RunnerConfig | None = None, *, refill: bool = False
) -> tuple[int, list[str]]:
    """Run every `run` step and write its real output into `data` in place.

    This is what lets an author — or an LLM — leave `output` empty: the
    transcript comes from the code, never from a guess about the code. A step
    that already has an output is left alone unless `refill`. Returns (number
    of steps filled, notes about steps that could not run).
    """
    cfg = runner_cfg or code_runner.RunnerConfig()
    # Simulate on a normalized copy, write outputs into the caller's steps, so
    # the saved file gains outputs and nothing else (no defaulted fields).
    norm = sm.normalize(copy.deepcopy(data))
    states = sm.simulate(norm)
    steps = data.get("steps", [])
    ws = stacks.open_workspace(data)
    filled, notes = 0, []
    gen = _Generated()
    try:
        for st in states:
            if st.action not in sm.TERMINAL_ACTIONS and st.action != "browser":
                continue
            step = steps[st.index]
            nstep = norm["steps"][st.index]
            cmd = sm.terminal_command(nstep)
            if not cmd:
                continue
            # Run even when the output is kept: in a workspace, later steps
            # depend on this one having happened.
            result = code_runner.run_step(nstep, gen.merge(st.files_after), cfg, workspace=ws)
            gen.note_run(result.files)
            if result.source not in ("executed", "cached"):
                notes.append(f"step {st.index}: {cmd!r} not run ({result.source}: {result.reason})")
                continue
            if refill or not (step.get("output") or "").strip():
                step["output"] = code_runner.display_output(result)
                filled += 1
    finally:
        if ws is not None:
            ws.close()
    return filled, notes


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="scribeo validate", description="Validate a tutorial script JSON."
    )
    parser.add_argument("path")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--warnings-as-errors", action="store_true")
    parser.add_argument(
        "--execute",
        action="store_true",
        help="actually run each 'run' step's code and check scripted output for real",
    )
    parser.add_argument("--no-run-cache", action="store_true")
    parser.add_argument(
        "--allow-unsafe-exec",
        action="store_true",
        help="skip the source safety gate (only for scripts you trust completely)",
    )
    parser.add_argument(
        "--fill-outputs",
        action="store_true",
        help="run every 'run' step and write its real output into empty "
        "'output' fields, saving the script (implies --execute)",
    )
    parser.add_argument(
        "--refill",
        action="store_true",
        help="with --fill-outputs, overwrite outputs that are already written",
    )
    args = parser.parse_args(argv)

    with open(args.path, encoding="utf-8") as f:
        data = json.load(f)

    runner_cfg = code_runner.RunnerConfig(
        use_cache=not args.no_run_cache,
        allow_unsafe=args.allow_unsafe_exec,
    )
    if args.fill_outputs:
        filled, notes = fill_outputs(data, runner_cfg, refill=args.refill)
        for note in notes:
            print(f"[fill] {note}")
        if filled:
            with open(args.path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
                f.write("\n")
        print(f"[fill] wrote {filled} output(s) into {args.path}")
        args.execute = True
    report = validate_script(
        data,
        warnings_as_errors=args.warnings_as_errors,
        execute=args.execute,
        runner_cfg=runner_cfg,
    )

    if args.json:
        print(json.dumps(report.as_json(), indent=2))
    else:
        print(report.format())

    return 1 if report.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Charts for diagrams — the STEM visuals that are curves, not glyphs.

An icon set, however large, cannot supply a titration curve, a normal
distribution, a decay envelope or a phase diagram. Searching all ~338,000
Iconify glyphs for "titration" returns exactly zero hits, and that is not a gap
in the icon set: those things are *plots*. They are parametric, so they belong
to a generator rather than to a catalog of names.

matplotlib is already a dependency (it renders the `math` view's LaTeX), so this
adds no install. Output is a transparent PNG rather than an SVG because that is
the path already proven in this repo — `manim_views._mathtex_png` composites a
matplotlib PNG through `ImageMobject`, while Manim's SVG parser is picky about
the clip paths and `<use>` elements matplotlib emits.

Expressions are evaluated through an AST whitelist, never `eval`. A tutorial
script is data that a language model wrote, so `"expr"` is untrusted input in
exactly the way `code_runner` already assumes for `run` steps.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path

import numpy as np

from scribeo import boards, themes
from scribeo.boards import SCENE as THEME  # the board (boards.py); default = IDE theme
from scribeo.paths import VISUALS_CACHE_DIR

#: Bumped when a spec's pixels change for unchanged input, so `visuals` can
#: stamp it into the Manim cache key.
PLOT_VERSION = 2

KINDS = ("function", "line", "scatter", "bar")

#: Series colours, in order. Drawn from the shared IDE palette so a chart sits
#: in the same world as the diagrams and code frames around it.
_SERIES_COLORS = (THEME["accent"], THEME["orange"], THEME["green"], THEME["red"], THEME["yellow"])

#: Functions an `expr` may call. Everything is elementwise over a numpy array,
#: so a domain sweep is one evaluation rather than a Python loop.
_FUNCS = {
    "sin": np.sin,
    "cos": np.cos,
    "tan": np.tan,
    "asin": np.arcsin,
    "acos": np.arccos,
    "atan": np.arctan,
    "sinh": np.sinh,
    "cosh": np.cosh,
    "tanh": np.tanh,
    "exp": np.exp,
    "log": np.log,
    "log2": np.log2,
    "log10": np.log10,
    "sqrt": np.sqrt,
    "abs": np.abs,
    "sign": np.sign,
    "floor": np.floor,
    "ceil": np.ceil,
    "min": np.minimum,
    "max": np.maximum,
    "erf": None,  # filled in below when scipy-free erf is available
}
_CONSTS = {"pi": math.pi, "e": math.e, "tau": math.tau}


def _erf(x):
    """Vectorised erf without scipy — needed for the Gaussian CDF, which is
    what a "how much of the distribution is below here" plot actually wants."""
    return np.vectorize(math.erf)(np.asarray(x, dtype=float))


_FUNCS["erf"] = _erf


class ExprError(ValueError):
    """An `expr` that the whitelist refuses. Carries a human-readable reason."""


def _check(node, allowed_names: set[str]) -> None:
    import ast

    if isinstance(node, ast.Expression):
        return _check(node.body, allowed_names)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)):
            return None
        raise ExprError(f"only numbers are allowed, got {type(node.value).__name__}")
    if isinstance(node, ast.Name):
        if node.id in allowed_names or node.id in _CONSTS:
            return None
        raise ExprError(f"unknown name {node.id!r}")
    if isinstance(node, ast.UnaryOp):
        if not isinstance(node.op, (ast.UAdd, ast.USub)):
            raise ExprError("only unary + and - are allowed")
        return _check(node.operand, allowed_names)
    if isinstance(node, ast.BinOp):
        if not isinstance(
            node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod, ast.FloorDiv)
        ):
            raise ExprError(f"operator {type(node.op).__name__} is not allowed")
        _check(node.left, allowed_names)
        return _check(node.right, allowed_names)
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _FUNCS:
            name = getattr(node.func, "id", "?")
            raise ExprError(f"unknown function {name!r}")
        if node.keywords:
            raise ExprError("keyword arguments are not allowed")
        for arg in node.args:
            _check(arg, allowed_names)
        return None
    raise ExprError(f"{type(node).__name__} is not allowed in an expression")


def eval_expr(expr: str, x) -> np.ndarray:
    """Evaluate `expr` over `x`. Raises ExprError for anything off-whitelist.

    Deliberately not `eval` with a stripped `__builtins__`: that is a
    blacklist, and a script's `expr` is text a language model produced.
    """
    import ast

    src = str(expr or "").strip()
    if not src:
        raise ExprError("empty expression")
    if len(src) > 300:
        raise ExprError("expression is too long")
    try:
        tree = ast.parse(src, mode="eval")
    except SyntaxError as exc:
        raise ExprError(f"cannot parse {src!r}: {exc.msg}") from exc
    _check(tree, {"x"})
    env = {"x": np.asarray(x, dtype=float), **_CONSTS, **_FUNCS}
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        out = eval(
            compile(tree, "<expr>", "eval"), {"__builtins__": {}}, env
        )  # AST-whitelisted above
    return np.broadcast_to(np.asarray(out, dtype=float), np.shape(env["x"])).copy()


def _series_of(spec: dict) -> list[dict]:
    if isinstance(spec.get("series"), list) and spec["series"]:
        return [s for s in spec["series"] if isinstance(s, dict)]
    keep = {k: spec[k] for k in ("expr", "x", "y", "label") if k in spec}
    return [keep] if keep else []


def cache_key(spec: dict) -> str:
    payload = json.dumps(
        {"v": PLOT_VERSION, "s": spec, **themes.cache_tag(), **boards.cache_tag()},
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


def render_plot(spec: dict, width_px: int = 1100, height_px: int = 760) -> Path | None:
    """Render a plot spec to a transparent PNG. Returns None if it can't.

    Never raises for bad content: a malformed spec logs and falls back to the
    node's drawn shape, the same way a missing icon does. A render minutes from
    done must not die because one `expr` had a typo.
    """
    if not isinstance(spec, dict):
        return None
    series = _series_of(spec)
    if not series:
        return None

    key = cache_key(spec)
    out_dir = VISUALS_CACHE_DIR / "plots"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"plot_{key}.png"
    if out.is_file() and out.stat().st_size > 0:
        return out

    try:
        return _draw(spec, series, out, width_px, height_px)
    except ExprError as exc:
        print(f"[plot] {exc}")
        return None
    except Exception as exc:  # matplotlib, bad data shapes, …
        print(f"[plot] could not render: {exc}")
        return None


def _draw(spec, series, out: Path, width_px, height_px) -> Path | None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    kind = str(spec.get("kind") or "function").lower()
    if kind not in KINDS:
        kind = "function"
    dom = spec.get("domain") or [0.0, 1.0]
    try:
        lo, hi = float(dom[0]), float(dom[1])
    except (TypeError, ValueError, IndexError):
        lo, hi = 0.0, 1.0
    if not (hi > lo):
        lo, hi = 0.0, 1.0

    dpi = 100
    fig, ax = plt.subplots(figsize=(width_px / dpi, height_px / dpi), dpi=dpi)
    fig.patch.set_alpha(0.0)
    ax.patch.set_alpha(0.0)

    ink, muted = THEME["text"], THEME["muted"]
    labelled = False
    for i, s in enumerate(series):
        color = s.get("color") or _SERIES_COLORS[i % len(_SERIES_COLORS)]
        label = str(s.get("label") or "")
        labelled = labelled or bool(label)
        if s.get("expr"):
            xs = np.linspace(lo, hi, 400)
            ys = eval_expr(s["expr"], xs)
        else:
            xs = s.get("x") or []
            ys = s.get("y") or []
        if kind == "bar":
            ax.bar(
                [str(v) for v in xs],
                [float(v) for v in ys],
                color=color,
                alpha=0.85,
                label=label or None,
            )
        elif kind == "scatter":
            ax.scatter(xs, ys, s=140, color=color, label=label or None, zorder=3)
        else:
            ax.plot(xs, ys, color=color, linewidth=5.5, label=label or None, solid_capstyle="round")

    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(muted)
        ax.spines[side].set_linewidth(2.4)
    ax.tick_params(colors=muted, labelsize=24, width=2.0, length=7)
    for lbl in (*ax.get_xticklabels(), *ax.get_yticklabels()):
        lbl.set_color(muted)
    if spec.get("xlabel"):
        ax.set_xlabel(str(spec["xlabel"]), color=ink, fontsize=28, labelpad=10)
    if spec.get("ylabel"):
        ax.set_ylabel(str(spec["ylabel"]), color=ink, fontsize=28, labelpad=10)
    if spec.get("grid"):
        ax.grid(True, color=muted, alpha=0.25, linewidth=1.4)
    if labelled:
        leg = ax.legend(frameon=False, fontsize=26, handlelength=1.6)
        for text in leg.get_texts():
            text.set_color(ink)
    # The diagram's own title already sits above the frame, so a chart title
    # here would be a second one; `caption` is offered for the rare case where
    # the plot needs naming independently of the step.
    if spec.get("caption"):
        ax.set_title(str(spec["caption"]), color=ink, fontsize=30, pad=14)

    fig.tight_layout(pad=1.2)
    fig.savefig(out, transparent=True, dpi=dpi)
    plt.close(fig)
    return out if out.is_file() and out.stat().st_size > 0 else None


def describe_kinds() -> str:
    """One-line summary of the spec, for a prompt."""
    return (
        'plot spec: {"kind": "function|line|scatter|bar", '
        '"expr": "sin(x)/x" (function; x is the variable), '
        '"x": [...], "y": [...] (line/scatter/bar), '
        '"domain": [lo, hi], "xlabel": "", "ylabel": "", "grid": true, '
        '"series": [{"expr"|"x"/"y", "label"}] for more than one line'
    )


def _selftest() -> int:  # pragma: no cover - manual helper
    os.environ.setdefault("MPLBACKEND", "Agg")
    p = render_plot(
        {
            "kind": "function",
            "expr": "1/x**4",
            "domain": [0.4, 0.75],
            "xlabel": "wavelength",
            "ylabel": "scattering",
            "grid": True,
        }
    )
    print("wrote", p)
    return 0 if p else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_selftest())

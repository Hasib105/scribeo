"""Generators for the STEM subjects a glyph cannot represent.

`icon_pack` covers the long tail of *things* — ~338,000 named glyphs. It cannot
cover the long tail of *structures*, because those are parametric:

* A circuit is not a symbol, it is symbols **plus the wiring between them**. An
  icon set has a resistor glyph; it has no "resistor in series with a capacitor
  across a 9V supply".
* A molecule is not a symbol either. `mol:c1ccccc1` is benzene and
  `mol:CC(=O)Oc1ccccc1C(=O)O` is aspirin — every molecule that exists, from a
  string. No enumerated catalog reaches that.

So both are generated. `schemdraw` (MIT) draws the schematic, `rdkit` (BSD-3)
draws the structure, and both land as a transparent PNG through `ImageMobject`
— the path already proven by `plots` and by `manim_views._mathtex_png`.

Both are in the optional `stem` extra. A missing generator returns None and the
node falls back to its drawn shape, which is the same contract a missing icon
has: a provider costs a node its glyph, never the render its life.

    uv sync --extra stem
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from scribeo import boards, themes
from scribeo.boards import SCENE as THEME  # the board (boards.py); default = IDE theme
from scribeo.paths import VISUALS_CACHE_DIR

#: Bumped when either generator's pixels change for unchanged input. Folded into
#: the Manim clip cache key by `visuals.version_key`.
DOMAIN_VERSION = 1

#: schemdraw part name -> its element class name. An explicit map, not
#: `getattr(elm, name.title())`: that would silently accept any attribute of the
#: module (including functions and submodules) and it is exactly the "prompt
#: advertises fiction" problem `catalog.py` exists to prevent.
CIRCUIT_PARTS: dict[str, str] = {
    "resistor": "Resistor",
    "capacitor": "Capacitor",
    "capacitor2": "Capacitor2",
    "inductor": "Inductor2",
    "battery": "Battery",
    "cell": "BatteryCell",
    "source": "Source",
    "source_v": "SourceV",
    "source_i": "SourceI",
    "source_sin": "SourceSin",
    "diode": "Diode",
    "led": "LED",
    "zener": "Zener",
    "switch": "Switch",
    "ground": "Ground",
    "opamp": "Opamp",
    "fuse": "Fuse",
    "speaker": "Speaker",
    "lamp": "Lamp",
    "potentiometer": "Potentiometer",
    "crystal": "Crystal",
    "antenna": "Antenna",
    "transistor": "BjtNpn",
    "nmos": "NFet",
    "pmos": "PFet",
    "line": "Line",
    "dot": "Dot",
}


def _cache_path(kind: str, payload) -> Path:
    key = hashlib.sha1(
        json.dumps(
            {
                "v": DOMAIN_VERSION,
                "k": kind,
                "p": payload,
                **themes.cache_tag(),
                **boards.cache_tag(),
            },
            sort_keys=True,
            ensure_ascii=False,
            default=str,
        ).encode("utf-8")
    ).hexdigest()[:16]
    out_dir = VISUALS_CACHE_DIR / kind
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir / f"{kind}_{key}.png"


def available(kind: str) -> bool:
    """Whether this generator's optional dependency is installed."""
    import importlib.util

    mod = {"circuit": "schemdraw", "mol": "rdkit"}.get(kind)
    return bool(mod) and importlib.util.find_spec(mod) is not None


# ---------------------------------------------------------------------------
# circuit — schemdraw
# ---------------------------------------------------------------------------


def render_circuit(spec: dict, width_px: int = 1100) -> Path | None:
    """Draw a schematic from a parts list. Returns None if it can't.

    The spec is a series chain, because that is what a tutorial diagram wants
    and it is the one topology that can be laid out without the author placing
    anything:

        {"parts": [{"type": "battery", "label": "9V"},
                   {"type": "resistor", "label": "1k"},
                   {"type": "led"}],
         "loop": true}

    `loop` closes the circuit back to the start, which is what makes it read as
    a circuit rather than a row of components.
    """
    if not isinstance(spec, dict):
        return None
    parts = [p for p in (spec.get("parts") or []) if isinstance(p, dict)]
    if not parts:
        return None
    out = _cache_path("circuit", spec)
    if out.is_file() and out.stat().st_size > 0:
        return out
    try:
        return _draw_circuit(parts, bool(spec.get("loop", True)), out, width_px)
    except Exception as exc:
        print(f"[circuit] could not draw: {exc}")
        return None


def _draw_circuit(parts, loop: bool, out: Path, width_px: int) -> Path | None:
    import matplotlib

    matplotlib.use("Agg")
    import schemdraw  # pyright: ignore[reportMissingImports]
    import schemdraw.elements as elm  # pyright: ignore[reportMissingImports]

    unknown = [
        str(p.get("type")) for p in parts if str(p.get("type") or "").lower() not in CIRCUIT_PARTS
    ]
    if unknown:
        print(f"[circuit] unknown part(s): {', '.join(unknown)}")
        return None

    ink = THEME["text"]
    d = schemdraw.Drawing(show=False, color=ink, lw=2.2, fontsize=15)
    first = None
    for p in parts:
        cls = getattr(elm, CIRCUIT_PARTS[str(p["type"]).lower()])
        el = cls().right()
        label = str(p.get("label") or "")
        if label:
            el = el.label(label, color=ink)
        d += el
        if first is None:
            first = el
    if loop and first is not None:
        # A literal rather than `d.unit * 1.2`: schemdraw types `unit` as
        # optional, and the return leg only has to clear the labels below the
        # parts — it is a drop height, not a component length.
        d += elm.Line().down().length(2.2)
        d += elm.Line().to((first.start[0], d.here[1]))
        d += elm.Line().to(first.start)

    d.save(str(out), transparent=True, dpi=110)
    return out if out.is_file() and out.stat().st_size > 0 else None


# ---------------------------------------------------------------------------
# mol — rdkit, from SMILES
# ---------------------------------------------------------------------------


def parse_smiles(smiles: str):
    """The parsed molecule, or None. Importable by the validator: a SMILES
    string is one of the few provider arguments that IS checkable offline."""
    try:
        # rdkit ships no py.typed, so pyright cannot see either name. Both are
        # the documented public API; the ignores are narrow on purpose.
        from rdkit import Chem, RDLogger  # type: ignore[import-not-found]  # stem extra
    except ImportError:
        return None
    # Silence rdkit's own stderr chatter: a bad SMILES is ours to report, with
    # the offending string, rather than a raw parser warning in the log.
    RDLogger.DisableLog("rdApp.*")  # type: ignore[attr-defined]  # no rdkit stubs
    text = str(smiles or "").strip()
    if not text:
        return None
    try:
        mol = Chem.MolFromSmiles(text)
    except Exception:
        return None
    # An EMPTY SMILES parses successfully into a molecule with zero atoms, so
    # `is not None` alone would have called `mol:` valid and then drawn nothing.
    if mol is None or mol.GetNumAtoms() == 0:
        return None
    return mol


def render_mol(smiles: str, width_px: int = 900, height_px: int = 620) -> Path | None:
    """Draw a structural formula from a SMILES string."""
    key = {"smiles": str(smiles or "").strip(), "w": width_px, "h": height_px}
    if not key["smiles"]:
        return None
    out = _cache_path("mol", key)
    if out.is_file() and out.stat().st_size > 0:
        return out
    if not available("mol"):
        # Said plainly: this used to report "not a valid SMILES string" for a
        # correct formula like O=C=O, sending the author to fix the wrong thing.
        print("[mol] rdkit is not installed (uv sync --extra stem); drawing the plain shape")
        return None
    mol = parse_smiles(smiles)
    if mol is None:
        print(f"[mol] not a valid SMILES string: {smiles!r}")
        return None
    try:
        from rdkit.Chem import rdDepictor  # type: ignore[import-not-found]  # stem extra
        from rdkit.Chem.Draw import rdMolDraw2D  # type: ignore[import-not-found]  # stem extra

        rdDepictor.Compute2DCoords(mol)
        drawer = rdMolDraw2D.MolDraw2DCairo(width_px, height_px)
        opts = drawer.drawOptions()
        # Transparent ground and one ink colour: these diagrams are neon strokes
        # on dark, and rdkit's default is black-on-white with CPK element
        # colours, which lands as a bright rectangle in the middle of the frame.
        opts.clearBackground = False
        opts.useBWAtomPalette()
        rgb = _rgb(THEME["text"])
        opts.setAtomPalette({-1: rgb})
        opts.bondLineWidth = 3
        rdMolDraw2D.PrepareAndDrawMolecule(drawer, mol)
        drawer.FinishDrawing()
        out.write_bytes(drawer.GetDrawingText())
    except Exception as exc:
        print(f"[mol] could not draw {smiles!r}: {exc}")
        return None
    return out if out.is_file() and out.stat().st_size > 0 else None


def _rgb(hex_color: str) -> tuple[float, float, float]:
    h = str(hex_color or "#FFFFFF").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        return (int(h[0:2], 16) / 255, int(h[2:4], 16) / 255, int(h[4:6], 16) / 255)
    except ValueError:
        return (1.0, 1.0, 1.0)


def describe() -> str:
    """The two specs, for a prompt."""
    return (
        'circuit spec (node "circuit" field): {"parts": [{"type": "battery", '
        '"label": "9V"}, {"type": "resistor", "label": "1k"}], "loop": true} — '
        f"types: {', '.join(sorted(CIRCUIT_PARTS))}. "
        "mol:<SMILES> draws a structural formula, e.g. mol:c1ccccc1 (benzene), "
        "mol:CCO (ethanol), mol:CC(=O)Oc1ccccc1C(=O)O (aspirin)."
    )

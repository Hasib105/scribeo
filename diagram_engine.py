"""Diagram engines for tutorial frames: Mermaid (primary) + Graphviz + PIL fallback.

Mermaid is rendered with `@mermaid-js/mermaid-cli` via npx (Node required).
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from functools import lru_cache

from PIL import Image


ASSETS_DIAGRAM_DIR = os.path.join("assets", "diagrams")


def _ensure_dir(path: str) -> None:
    os.makedirs(path, exist_ok=True)


def _npx_cmd() -> list[str] | None:
    """Return argv prefix to run npx on this OS (Windows needs npx.cmd)."""
    if shutil.which("mmdc"):
        return None  # caller uses mmdc directly
    if os.name == "nt":
        for name in ("npx.cmd", "npx.exe", "npx"):
            path = shutil.which(name)
            if path:
                return [path]
        # Common install path
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        candidate = os.path.join(pf, "nodejs", "npx.cmd")
        if os.path.exists(candidate):
            return [candidate]
        return None
    path = shutil.which("npx")
    return [path] if path else None


def mermaid_available() -> bool:
    return bool(shutil.which("mmdc") or _npx_cmd())


def graphviz_available() -> bool:
    return shutil.which("dot") is not None


def _mermaid_hash(source: str, theme: str) -> str:
    h = hashlib.sha1(f"{theme}\n{source}".encode("utf-8")).hexdigest()[:16]
    return h


def _write_mermaid_config(path: str, dark: bool = True) -> None:
    if dark:
        cfg = """{
  "theme": "dark",
  "themeVariables": {
    "primaryColor": "#4564c4",
    "primaryTextColor": "#e8eef8",
    "primaryBorderColor": "#89b4fa",
    "lineColor": "#94a3b8",
    "secondaryColor": "#1e293b",
    "tertiaryColor": "#0f172a",
    "background": "#11111a",
    "mainBkg": "#1e293b",
    "nodeBorder": "#89b4fa",
    "clusterBkg": "#1a1f2e",
    "titleColor": "#89b4fa",
    "edgeLabelBackground": "#1e293b",
    "fontFamily": "Segoe UI, Arial, sans-serif",
    "fontSize": "18px"
  },
  "flowchart": { "curve": "basis", "padding": 16, "htmlLabels": true },
  "sequence": { "actorMargin": 40, "messageMargin": 30 }
}
"""
    else:
        cfg = '{"theme": "default"}\n'
    with open(path, "w", encoding="utf-8") as f:
        f.write(cfg)


def render_mermaid_to_file(source: str, out_png: str, dark: bool = True, scale: int = 2) -> bool:
    """Render Mermaid source to a PNG file. Returns True on success."""
    source = (source or "").strip()
    if not source:
        return False
    # Strip markdown fences if the LLM wrapped them
    if source.startswith("```"):
        lines = source.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        source = "\n".join(lines).strip()

    _ensure_dir(os.path.dirname(out_png) or ".")
    theme = "dark" if dark else "default"
    cache_key = _mermaid_hash(source, theme)
    cache_png = os.path.join(ASSETS_DIAGRAM_DIR, f"mmd_{cache_key}.png")
    _ensure_dir(ASSETS_DIAGRAM_DIR)
    if os.path.exists(cache_png) and os.path.getsize(cache_png) > 0:
        if os.path.abspath(cache_png) != os.path.abspath(out_png):
            Image.open(cache_png).save(out_png)
        return True

    with tempfile.TemporaryDirectory(prefix="mmd_") as tmp:
        mmd_path = os.path.join(tmp, "diagram.mmd")
        cfg_path = os.path.join(tmp, "config.json")
        tmp_out = os.path.join(tmp, "out.png")
        with open(mmd_path, "w", encoding="utf-8") as f:
            f.write(source)
        _write_mermaid_config(cfg_path, dark=dark)

        mmdc = shutil.which("mmdc")
        if mmdc:
            cmd = [
                mmdc, "-i", mmd_path, "-o", tmp_out,
                "-c", cfg_path, "-b", "transparent", "-s", str(scale),
            ]
            use_shell = False
        else:
            npx = _npx_cmd()
            if not npx:
                print("[mermaid] npx/mmdc not found — install Node.js")
                return False
            cmd = [
                *npx, "--yes", "@mermaid-js/mermaid-cli",
                "-i", mmd_path, "-o", tmp_out,
                "-c", cfg_path, "-b", "transparent", "-s", str(scale),
            ]
            # On Windows, .cmd launchers sometimes need shell=True
            use_shell = os.name == "nt"

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=180,
                cwd=tmp,
                shell=use_shell,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f"[mermaid] spawn failed: {exc}")
            return False

        if proc.returncode != 0 or not os.path.exists(tmp_out):
            err = (proc.stderr or proc.stdout or "").strip()
            if err:
                print(f"[mermaid] render failed: {err[:500]}")
            return False

        img = Image.open(tmp_out).convert("RGBA")
        img.save(cache_png)
        if os.path.abspath(cache_png) != os.path.abspath(out_png):
            img.save(out_png)
        return True


def nodes_to_mermaid(nodes: list, edges: list, direction: str = "LR") -> str:
    """Convert legacy node/edge diagram JSON into a Mermaid flowchart."""
    direction = direction if direction in ("LR", "TD", "BT", "RL") else "LR"
    lines = [f"flowchart {direction}"]
    seen = set()
    for n in nodes or []:
        nid = str(n.get("id", "")).strip()
        if not nid or nid in seen:
            continue
        seen.add(nid)
        label = (n.get("label") or nid).replace("\n", "<br/>").replace('"', "'")
        shape = n.get("shape", "box")
        safe_id = "".join(c if c.isalnum() or c == "_" else "_" for c in nid)
        if shape == "circle":
            lines.append(f'  {safe_id}(("{label}"))')
        elif shape == "diamond":
            lines.append(f'  {safe_id}{{{label}}}')
        else:
            lines.append(f'  {safe_id}["{label}"]')

    id_map = {
        str(n.get("id", "")).strip(): "".join(
            c if c.isalnum() or c == "_" else "_" for c in str(n.get("id", "")).strip()
        )
        for n in (nodes or [])
        if n.get("id")
    }

    for e in edges or []:
        frm = id_map.get(str(e.get("from") or e.get("from_") or "").strip())
        to = id_map.get(str(e.get("to") or "").strip())
        if not frm or not to:
            continue
        label = (e.get("label") or "").replace('"', "'")
        style = e.get("style", "solid")
        arrow = "-.->" if style == "dashed" else "-->"
        if label:
            lines.append(f'  {frm} {arrow}|"{label}"| {to}')
        else:
            lines.append(f"  {frm} {arrow} {to}")
    return "\n".join(lines)


def render_graphviz_to_file(dot_source: str, out_png: str) -> bool:
    """Render Graphviz DOT to PNG if `dot` is installed."""
    if not graphviz_available():
        return False
    dot_source = (dot_source or "").strip()
    if not dot_source:
        return False
    _ensure_dir(os.path.dirname(out_png) or ".")
    with tempfile.TemporaryDirectory(prefix="dot_") as tmp:
        dot_path = os.path.join(tmp, "g.dot")
        with open(dot_path, "w", encoding="utf-8") as f:
            f.write(dot_source)
        try:
            proc = subprocess.run(
                ["dot", "-Tpng", "-Gbgcolor=transparent", "-o", out_png, dot_path],
                capture_output=True,
                text=True,
                timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return proc.returncode == 0 and os.path.exists(out_png)


@lru_cache(maxsize=64)
def cached_mermaid_image(source: str, dark: bool = True):
    """Return a PIL RGBA image for Mermaid source, or None."""
    _ensure_dir(ASSETS_DIAGRAM_DIR)
    key = _mermaid_hash(source, "dark" if dark else "light")
    path = os.path.join(ASSETS_DIAGRAM_DIR, f"mmd_{key}.png")
    if not os.path.exists(path):
        ok = render_mermaid_to_file(source, path, dark=dark)
        if not ok:
            return None
    try:
        return Image.open(path).convert("RGBA")
    except OSError:
        return None


def resolve_diagram_mermaid(diagram: dict | None) -> str:
    """Pick Mermaid source from diagram dict (explicit or converted from nodes)."""
    if not diagram:
        return ""
    if isinstance(diagram, str):
        return diagram.strip()
    mmd = (diagram.get("mermaid") or diagram.get("source") or "").strip()
    if mmd:
        return mmd
    nodes = diagram.get("nodes") or []
    edges = diagram.get("edges") or []
    if nodes:
        direction = diagram.get("direction") or "LR"
        return nodes_to_mermaid(nodes, edges, direction=direction)
    return ""

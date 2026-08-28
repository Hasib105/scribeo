# File-type icons

The real [Material Icon Theme](https://github.com/material-extensions/vscode-material-icon-theme)
icons — the same set VS Code shows in its explorer — rasterized to 128×128
RGBA PNG so the renderer needs nothing but Pillow at runtime.
`sync_video_gen.py` maps a filename to one of these names (`_icon_name`),
loads it once per (name, size), and alpha-composites it into the explorer,
the tab strip and the breadcrumb.

Upstream: `material-extensions/vscode-material-icon-theme`, commit
`dbdaf3dec361471986530da138053538dfce9d6a` (2026-08-25), MIT — see `LICENSE`.
Each PNG is `icons/<name>.svg` from that commit, unmodified except
`folder-base`, which drops the second `<path id="motive">` (the theme composes
its open-folder state from it; we draw one folder glyph and let the twistie
show the state).

## Regenerating

```bash
uv run --with resvg-py python - <<'EOF'
import pathlib, re, urllib.request
import resvg_py

COMMIT = "dbdaf3dec361471986530da138053538dfce9d6a"
BASE = ("https://raw.githubusercontent.com/material-extensions/"
        f"vscode-material-icon-theme/{COMMIT}/icons")
OUT = pathlib.Path("icons")

for png in sorted(OUT.glob("*.png")):
    svg = urllib.request.urlopen(f"{BASE}/{png.stem}.svg", timeout=30).read().decode()
    if png.stem == "folder-base":
        svg = re.sub(r'<path id="motive".*?/>', "", svg, flags=re.S)
    png.write_bytes(bytes(resvg_py.svg_to_bytes(svg_string=svg, width=128, height=128)))
    print(png)
EOF
```

Adding a type: add its `<name>.png` here (same recipe) and point an extension
at it in `_ICON_BY_EXT` / `_ICON_BY_NAME` in `sync_video_gen.py`.

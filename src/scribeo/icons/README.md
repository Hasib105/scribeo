# File-type icons

The real [Material Icon Theme](https://github.com/material-extensions/vscode-material-icon-theme)
icons — the same set VS Code shows in its explorer.

## How an icon is found

`sync_video_gen.py` resolves a filename to an icon in three layers, so a render
is never blocked on the network and never limited to a hardcoded list of
languages:

1. **This folder** — a vendored offline baseline, 128×128 RGBA PNG, covering
   the types tutorials actually use (Python, web, data, config) plus the
   theme's `file` / `folder` / `folder-open` defaults.
2. **`.cache/icons/`** — anything downloaded on an earlier render.
3. **The CDN** — the theme's own manifest
   (`material-icon-theme@<version>/dist/material-icons.json`, ~440 KB, cached
   once) maps ~1400 extensions, ~2100 filenames and ~4600 folder names to an
   icon. The matching SVG is fetched, rasterized once with `resvg-py`, and
   written to `.cache/icons/`.

So a Rust tutorial gets the Rust icon, `src/` gets the green source folder and
`tests/` the test-tube folder, with nobody editing a table here. A machine with
no network still renders every common type from layer 1, and anything it can't
resolve falls back to the theme's generic file icon.

`SYNC_VIDEO_ICON_FETCH=0` pins the renderer to the vendored set (no network,
no manifest).

## Vendoring more types

Only worth doing for a type used constantly enough that you don't want to rely
on layer 3. Rasterize it in here under the theme's own icon name:

```bash
uv run python - <<'EOF'
import pathlib, urllib.request
import resvg_py

CDN = "https://cdn.jsdelivr.net/npm/material-icon-theme@5.38.1/icons"
for name in ["rust", "go", "java"]:          # theme icon names, not extensions
    svg = urllib.request.urlopen(f"{CDN}/{name}.svg", timeout=30).read().decode()
    out = pathlib.Path("icons") / f"{name}.png"
    out.write_bytes(bytes(resvg_py.svg_to_bytes(svg_string=svg, width=128, height=128)))
    print(out)
EOF
```

The existing PNGs came from that same recipe, except `file`, `folder` and
`folder-open`, which are the manifest's defaults, and the set is otherwise
unmodified upstream art.

Upstream: `material-extensions/vscode-material-icon-theme`, MIT — see
`LICENSE`. The npm package `material-icon-theme@5.38.1` (jsDelivr) is what both
the recipe above and the runtime fetch read.

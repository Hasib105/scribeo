# Diagram glyphs — the offline baseline

SVGs resolved by `icon_pack.py` for a diagram node's `icon:<concept>` shape.
This folder is layer 1 of three: a render never depends on the network for the
concepts a STEM tutorial reaches for constantly.

```
icons/diagram/          this folder, vendored and committed
.cache/visuals/icons/   fetched by an earlier render
api.iconify.design      everything else, on demand
```

Filenames are `<set>__<name>.svg`, which is how `icon_pack` addresses them —
`mdi__beaker-outline.svg` is Iconify's `mdi:beaker-outline`. Keep that shape or
the resolver will not find them.

## Source and licensing

Fetched from [Iconify](https://iconify.design), which aggregates 237 icon sets.
Everything here is from:

- **Material Design Icons** (`mdi`) — Pictogrammers, Apache-2.0.
- **Tabler Icons** (`tabler`) — MIT.

Both permit redistribution. Anything vendored later must come from a set with
compatible terms; Iconify's `/collections` response carries each set's licence.

## Adding one

Only worth it for a concept used often enough that you don't want to rely on
layer 3, or one you want available with `SYNC_VIDEO_ICON_FETCH=0`.

```bash
uv run python - <<'EOF'
import shutil
from pathlib import Path
import icon_pack

for concept in ("pendulum", "galaxy"):
    p = icon_pack.resolve(concept)
    if p:
        shutil.copy2(p, Path("icons/diagram") / p.name)
        print("vendored", p.name)
EOF
```

Prefer the `-outline` variant where a set ships one: these diagrams are neon
strokes on a dark ground, so a solid glyph lands as a filled blob next to the
drawn shapes. `icon_pack.resolve` already asks for `-outline` first.

Note this folder is separate from `icons/` above it, which holds the Material
**Icon Theme** PNGs for the IDE explorer's file-type icons — a different set,
a different pipeline, and rasterized rather than vector.

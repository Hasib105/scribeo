"""Render a sample slide and diagram on every board style, for the README.

    uv run tools/board_gallery.py                  # every board -> docs/boards/<name>.jpg
    uv run tools/board_gallery.py chalkboard neon  # just these

Each board renders in its own process (a board is fixed per render process,
see boards.py). Needs Manim; no TTS, no network. Output is one image per board:
the slide on the left, the diagram on the right.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OUT_DIR = ROOT / "docs" / "boards"
HALF_W = 800  # each half of the gallery image

SLIDE = {
    "title": "How a request travels",
    "bullets": [
        "The browser sends a request",
        "The server asks the database",
        "The answer comes back",
    ],
    "highlight": "Every hop adds time",
}
DIAGRAM = {
    "layout": "flow",
    "title": "REQUEST FLOW",
    "nodes": [
        {"id": "u", "shape": "phone", "label": "Browser"},
        {"id": "s", "shape": "server", "label": "API server"},
        {"id": "d", "shape": "database", "label": "Database"},
    ],
    "edges": [
        {"from": "u", "to": "s", "label": "GET /items"},
        {"from": "s", "to": "d", "label": "SELECT"},
    ],
}


def _last_frame(mp4: str, png: str) -> None:
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-y", "-sseof", "-0.1", "-i", mp4, "-frames:v", "1", png],
        check=True,
    )


def _draw_one(name: str) -> None:
    os.environ.setdefault("SYNC_VIDEO_GPU", "0")
    from PIL import Image

    import manim_engine
    import manim_views

    with tempfile.TemporaryDirectory() as tmp:
        slide_mp4, diag_mp4 = f"{tmp}/slide.mp4", f"{tmp}/diagram.mp4"
        assert manim_views.render_manim_view("slide", SLIDE, 3.0, slide_mp4, title="Gallery")
        assert manim_engine.render_manim_diagram(DIAGRAM, 3.0, diag_mp4, title=DIAGRAM["title"])
        halves = []
        for mp4 in (slide_mp4, diag_mp4):
            png = mp4.replace(".mp4", ".png")
            _last_frame(mp4, png)
            im = Image.open(png).convert("RGB")
            halves.append(
                im.resize((HALF_W, round(im.height * HALF_W / im.width)), Image.Resampling.LANCZOS)
            )
    out = Image.new("RGB", (HALF_W * 2 + 8, halves[0].height), (12, 12, 14))
    out.paste(halves[0], (0, 0))
    out.paste(halves[1], (HALF_W + 8, 0))
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"{name}.jpg"  # textures are noisy: JPEG is ~5x smaller than PNG
    out.save(path, quality=88, optimize=True)
    print(f"wrote {path.relative_to(ROOT)}")


def main(argv: list[str]) -> int:
    import boards

    if len(argv) == 2 and argv[0] == "--child":
        _draw_one(argv[1])
        return 0
    names = argv or boards.available()
    for name in names:
        boards.load(name)
        env = {**os.environ, boards.ENV_VAR: name}
        rc = subprocess.run(
            [sys.executable, __file__, "--child", name], env=env, cwd=str(ROOT)
        ).returncode
        if rc:
            return rc
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

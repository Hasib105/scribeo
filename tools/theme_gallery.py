"""Render one sample IDE frame per colour theme, for the README gallery.

    uv run tools/theme_gallery.py               # every theme -> docs/themes/<name>.png
    uv run tools/theme_gallery.py dracula nord  # just these

Each theme is drawn in its own process, because a theme is fixed for the life
of a render process (see themes.py). No TTS, no network: one still frame of a
ten-line Python file and a terminal run.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OUT_DIR = ROOT / "docs" / "themes"
WIDTH = 960  # gallery images are half size: sharp enough, light in the repo

SAMPLE = """@dataclass
class Order:
    qty: int = 3

    def total(self, price: float) -> float:
        # 10% off from three items up
        rate = 0.9 if self.qty >= 3 else 1.0
        return round(price * self.qty * rate, 2)

print(Order().total(4.5), True)
"""


def _draw_one(name: str) -> None:
    """Runs inside a child process with SCRIBEO_THEME set."""
    os.environ.setdefault("SYNC_VIDEO_GPU", "0")
    import sync_video_gen as s

    frame = s.frame_from_state(
        title="Scribeo",
        files={"main.py": SAMPLE, "README.md": "# demo\n"},
        active_file="main.py",
        terminal_lines=[
            s._prompt_line("python main.py"),
            "12.15 True",
            s._prompt_line(""),
        ],
        cursor="",
        ide="vscode",
        chrome=(True, ""),
    )
    from PIL import Image

    img = Image.fromarray(frame) if not isinstance(frame, Image.Image) else frame
    img = img.convert("RGB")
    img = img.resize((WIDTH, round(img.height * WIDTH / img.width)), Image.Resampling.LANCZOS)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"{name}.png"
    img.save(out, optimize=True)
    print(f"wrote {out.relative_to(ROOT)}")


def main(argv: list[str]) -> int:
    import themes

    if len(argv) == 2 and argv[0] == "--child":
        _draw_one(argv[1])
        return 0
    names = argv or themes.available()
    for name in names:
        themes.load(name)  # fail early on a typo
        env = {**os.environ, themes.ENV_VAR: name}
        rc = subprocess.run(
            [sys.executable, __file__, "--child", name], env=env, cwd=str(ROOT)
        ).returncode
        if rc:
            return rc
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

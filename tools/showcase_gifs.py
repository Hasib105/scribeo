"""Build the README preview GIFs for the showcase demos.

    uv run tools/showcase_gifs.py <project dir> <videos dir> [out dir]

    uv run tools/showcase_gifs.py projects/showcase projects/showcase/videos

Each demo's GIF is a montage of a slice from EVERY step of its video (the end
of the step, where its code, output or picture is complete), so the preview
autoplays the whole lesson on the README. Step times come from the per-step
voice clips in `<project>/assets/<stem>/`, scaled to the video's real length.
`hero.gif` is two finished moments from each demo, back to back.

GIF rather than WebP or <video>: GitHub autoplays a GIF everywhere, the mobile
app included, and the frames are mostly still code, so they stay small.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

FPS = 10
COLORS = 96
WIDTH = 640
HERO_WIDTH = 820

#: (start, length) in seconds of the two hero moments per demo.
HERO = {
    "01_coding_python": [(17, 2.5), (47, 3)],
    "02_framework_fastapi": [(14, 2.5), (38, 3)],
    "03_frontend_react": [(16, 2.5), (33, 5)],
    "04_deploy_terraform": [(18, 2.5), (47, 3)],
    "05_physics_projectile": [(16, 2.5), (36, 3)],
    "06_math_derivative": [(14, 2.5), (57.5, 2.5)],
}


_FF = ["ffmpeg", "-loglevel", "error", "-y"]


def _duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return float(out)


def _palette_vf(width: int, colors: int) -> str:
    return (
        f"scale={width}:-1:flags=lanczos,split[a][b];"
        f"[a]palettegen=max_colors={colors}:stats_mode=diff[p];"
        "[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle"
    )


def step_slices(project: Path, videos: Path, stem: str) -> list[tuple[float, float]]:
    steps = json.loads((project / "scripts" / f"{stem}.json").read_text(encoding="utf-8"))["steps"]
    voice = [_duration(w) for w in sorted((project / "assets" / stem).glob("step_*.wav"))]
    scale = _duration(videos / f"{stem}.mp4") / sum(voice)
    t, out = 0.0, []
    for step, seconds in zip(steps, voice, strict=False):
        d = seconds * scale
        shows_output = step.get("action") in ("run", "request", "browser", "serve")
        length = min(3.6 if shows_output else 3.0, d * 0.9)
        end = t + d * 0.92
        out.append((max(t, end - length), length))
        t += d
    return out


def build_gif(video: Path, slices: list[tuple[float, float]], out: Path) -> None:
    keep = "+".join(f"between(t,{s:.2f},{s + n:.2f})" for s, n in slices)
    # fps first: the selected frames are then exactly FPS apart, so the GIF
    # plays at real speed whatever the source frame rate.
    vf = f"fps={FPS},select='{keep}',setpts=N/({FPS}*TB)," + _palette_vf(WIDTH, COLORS)
    cmd = [
        "ffmpeg",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(video),
        "-vf",
        vf,
        "-loop",
        "0",
        str(out),
    ]
    subprocess.run(cmd, check=True)


def build_hero(videos: Path, out: Path) -> None:
    with tempfile.TemporaryDirectory() as td:
        clips = []
        for stem, parts in HERO.items():
            for start, length in parts:
                clip = Path(td) / f"{len(clips):02d}.mp4"
                src = str(videos / f"{stem}.mp4")
                cut = ["-ss", str(start), "-t", str(length), "-i", src, "-an"]
                enc = ["-vf", f"fps={FPS},scale=1280:-2", "-c:v", "libx264", "-crf", "16"]
                subprocess.run([*_FF, *cut, *enc, str(clip)], check=True)
                clips.append(clip)
        listing = Path(td) / "list.txt"
        listing.write_text("".join(f"file '{c}'\n" for c in clips), encoding="utf-8")
        joined = Path(td) / "hero.mp4"
        concat = ["-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy"]
        subprocess.run([*_FF, *concat, str(joined)], check=True)
        vf = f"fps={FPS}," + _palette_vf(HERO_WIDTH, 128)
        subprocess.run([*_FF, "-i", str(joined), "-vf", vf, "-loop", "0", str(out)], check=True)


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    project, videos = Path(argv[0]), Path(argv[1])
    out_dir = Path(argv[2]) if len(argv) > 2 else Path("docs/showcase")
    out_dir.mkdir(parents=True, exist_ok=True)
    for script in sorted((project / "scripts").glob("*.json")):
        slices = step_slices(project, videos, script.stem)
        target = out_dir / f"{script.stem}.gif"
        build_gif(videos / f"{script.stem}.mp4", slices, target)
        print(f"{target}  {len(slices)} steps  {target.stat().st_size // 1024} KB")
    hero = out_dir / "hero.gif"
    build_hero(videos, hero)
    print(f"{hero}  {hero.stat().st_size // 1024} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

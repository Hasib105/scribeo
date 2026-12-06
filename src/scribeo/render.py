"""Render one script, a whole project, or list what exists.

Replaces the hardcoded per-series PowerShell runners: every path comes from
`paths.py`, so a render can never scatter files into the repo root.

    scribeo list                       # projects and their scripts
    scribeo render python-mastery               # every script in the project
    scribeo render python-mastery/03_loops      # one script
    scribeo render python-mastery --only 03     # scripts whose stem contains "03"
    scribeo new my-course              # scaffold a project
    scribeo themes                     # list colour themes
    scribeo render my-course --theme dracula    # render with another theme
    scribeo boards                     # list slide/diagram board styles
    scribeo render my-course --board chalkboard # slides and diagrams on a chalkboard
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from scribeo import boards, paths, themes

PYTHON = sys.executable
#: The renderer runs in its own process: Manim and moviepy hold global state.
GEN = ["-m", "scribeo.sync_video_gen"]


def cmd_list() -> int:
    projects = paths.list_projects()
    if not projects:
        print(f"No projects yet under {paths.PROJECTS_DIR}")
        print("Create one:  scribeo new my-course")
        return 0
    for proj in projects:
        scripts = proj.scripts()
        videos = {p.stem for p in proj.videos_dir.glob("*.mp4")}
        print(f"\n{proj.slug}  ({len(scripts)} script(s), {len(videos)} rendered)")
        for s in scripts:
            mark = "OK " if s.stem in videos else "   "
            print(f"  {mark} {s.stem}")
    print()
    return 0


def cmd_new(slug: str) -> int:
    proj = paths.project(slug).ensure()
    print(f"Created {proj.dir}")
    print(f"  scripts/  <- author {proj.slug}/scripts/01_topic.json here")
    print("  videos/   <- renders land here")
    print("  assets/   <- per-script TTS audio")
    print("  build/    <- one-off generators and scratch")
    return 0


def cmd_themes() -> int:
    for name in themes.available():
        th = themes.load(name)
        tag = " (default)" if name == themes.DEFAULT else ""
        print(f"  {name:<18} {th.label} — {th.kind}{tag}")
    print('\nUse one with "theme": "<name>" in a script, or --theme <name> for a run.')
    return 0


def cmd_boards() -> int:
    for name in boards.available():
        b = boards.load(name)
        tag = " (default)" if name == boards.DEFAULT else ""
        font = f", font {b['font']}" if b["font"] else ""
        print(f"  {name:<12} {b['label']}{font}{tag}")
    print('\nUse one with "board": "<name>" in a script, or --board <name> for a run.')
    return 0


def render_one(script_path: Path) -> int:
    out_path = paths.video_for(script_path)
    assets_dir = paths.assets_for(script_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    assets_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n=== {script_path.name} -> {out_path} ===")
    env = dict(os.environ)
    env["SYNC_VIDEO_SCRIPT"] = str(script_path)
    env["SYNC_VIDEO_OUT"] = str(out_path)
    env["SYNC_VIDEO_ASSETS"] = str(assets_dir)
    return subprocess.run([PYTHON, *GEN], env=env, cwd=str(paths.ROOT)).returncode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="scribeo render",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        "target", nargs="?", help="<slug> for the whole project, or <slug>/<stem> for one script"
    )
    ap.add_argument("--list", "-l", action="store_true", help="list projects and scripts")
    ap.add_argument("--new", metavar="SLUG", help="scaffold a new project")
    ap.add_argument("--only", help="within a project, render stems containing this")
    ap.add_argument(
        "--skip-rendered", action="store_true", help="skip scripts whose video already exists"
    )
    ap.add_argument(
        "--theme", help='colour theme for this run, overriding each script\'s own "theme"'
    )
    ap.add_argument("--themes", action="store_true", help="list the colour themes")
    ap.add_argument(
        "--board", help="board style for slides/diagrams this run (chalkboard, blueprint, ...)"
    )
    ap.add_argument("--boards", action="store_true", help="list the board styles")
    args = ap.parse_args(argv)

    if args.themes:
        return cmd_themes()
    if args.boards:
        return cmd_boards()
    if args.board:
        try:
            boards.load(args.board)
        except ValueError as e:
            print(e, file=sys.stderr)
            return 2
        os.environ[boards.ENV_VAR] = args.board
    if args.theme:
        try:
            themes.load(args.theme)
        except ValueError as e:
            print(e, file=sys.stderr)
            return 2
        os.environ[themes.ENV_VAR] = args.theme

    if args.new:
        return cmd_new(args.new)
    if args.list or not args.target:
        return cmd_list()

    paths.ensure_caches()

    proj = paths.project(args.target)
    if proj.exists() and "/" not in args.target and ":" not in args.target:
        scripts = proj.scripts()
        if not scripts:
            print(f"No scripts in {proj.scripts_dir}", file=sys.stderr)
            return 1
    else:
        script_path, _, _ = paths.resolve(args.target)
        if not script_path.exists():
            print(f"Not found: {script_path}", file=sys.stderr)
            print(
                f"Projects: {', '.join(p.slug for p in paths.list_projects()) or '(none)'}",
                file=sys.stderr,
            )
            return 1
        scripts = [script_path]

    if args.only:
        scripts = [s for s in scripts if args.only in s.stem]
        if not scripts:
            print(f"No script stem contains {args.only!r}", file=sys.stderr)
            return 1
    if args.skip_rendered:
        scripts = [s for s in scripts if not paths.video_for(s).exists()]
        if not scripts:
            print("Everything is already rendered.")
            return 0

    for script_path in scripts:
        rc = render_one(script_path)
        if rc != 0:
            print(f"FAILED: {script_path.name} (exit {rc})", file=sys.stderr)
            return rc

    print(f"\nDone. {len(scripts)} video(s) rendered.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

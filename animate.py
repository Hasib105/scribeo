"""Animative: character-hosted explainer videos built from sourced footage, stills and a 2D rig.

The recipe, step by step, is the skill at `.claude/skills/animative/SKILL.md`.
Every path comes from `paths.py` and `animative/layout.py`; nothing is written to
the repo root except `.animative.json`, the gitignored record of which tools
this person chose for image, video, voice, music and effects.

    uv run animate.py doctor                       # what this machine has, what is chosen
    uv run animate.py providers                    # every option per capability
    uv run animate.py providers set voice gemini-api --voice Fenrir
    uv run animate.py new my-video [--from drone-war]
    uv run animate.py list
    uv run animate.py sheet hasib                  # the host's model sheet (Hasib ships ready to use)
    uv run animate.py character new rumi           # scaffold another host: sheets go in sources/
    uv run animate.py inspect rumi                 # number every piece on its sheets, to write rig.json
    uv run animate.py cut rumi [--bundle]          # cut it; --bundle ships the parts in the repo
    uv run animate.py plan my-video                # the script and shot plan as one page
    uv run animate.py voice my-video estimate|prompt|record [beat ...]
    uv run animate.py takes my-video               # score takes against the script
    uv run animate.py stills my-video [id ...]     # agy image provider
    uv run animate.py music my-video               # builtin music bed
    uv run animate.py import my-video still s05 ~/Downloads/x.png --via chatgpt-web
    uv run animate.py draft my-video [timing|compose|render|mix|assemble]
    uv run animate.py pin my-video --by Hasib --via "approved the draft"
    uv run animate.py final my-video
    uv run animate.py credits my-video
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

import paths
from animative import layout, providers


def cmd_doctor(_: argparse.Namespace) -> int:
    def tool(name: str) -> str:
        return "found" if shutil.which(name) else "MISSING"

    print("tools")
    for t, why in [("node", "HyperFrames renders through Node 22+"), ("npx", "runs HyperFrames"),
                   ("ffmpeg", "media prep, mix and assembly"), ("ffprobe", "durations and frame counts"),
                   ("docker", "optional: pinned, identical renders")]:
        print(f"  {t:<8} {tool(t):<8} {why}")
    kit = layout.kit_dir() / "node_modules" / "hyperframes"
    print(f"  kit      {'found' if kit.exists() else 'MISSING':<8} npm ci --prefix {layout.kit_dir()}")
    try:
        import scipy  # noqa: F401
        print("  scipy    found    character cutting")
    except ImportError:
        print("  scipy    MISSING  uv sync --extra animative")
    print("\ncharacters")
    for name in layout.list_characters():
        if layout.bundle_is_fresh(name):
            state = "ready (bundled parts)"
        elif (layout.character_cut_dir(name) / "rig.lock.json").exists():
            state = "cut (cache)"
        else:
            state = f"not cut yet (uv run animate.py cut {name})"
        print(f"  {name:<10} {state}")
    gaps = providers.missing()
    print("\nproviders" + (f"  (not chosen yet: {', '.join(gaps)})" if gaps else ""))
    print(providers.report())
    return 0


def cmd_providers(a: argparse.Namespace) -> int:
    if a.action == "set":
        settings = dict(zip(a.rest[0::2], a.rest[1::2], strict=False))
        providers.set_choice(a.capability, a.choice, **{k.lstrip("-"): v for k, v in settings.items()})
    print(providers.report())
    return 0


def cmd_new(a: argparse.Namespace) -> int:
    ep = layout.Episode(a.slug)
    if ep.exists():
        raise SystemExit(f"{ep.dir} already exists")
    src = paths.ANIMATIVE_EXAMPLES_DIR / (a.from_ or "_blank")
    if not (src / "episode.json").exists():
        known = [d.name for d in paths.ANIMATIVE_EXAMPLES_DIR.iterdir() if (d / "episode.json").exists()]
        raise SystemExit(f"no example {a.from_!r}. Examples: {', '.join(known)}")
    shutil.copytree(src, ep.dir, ignore=shutil.ignore_patterns("README.md", "credits.md"))
    for d in (ep.assets / "inbox", ep.assets / "sources" / "licenses", ep.assets / "sound" / "licenses", ep.videos):
        d.mkdir(parents=True, exist_ok=True)
    print(f"Created {ep.root}")
    print("  episode/   <- the script (beats/), the shot plan (episode.json), the edit (edit.json)")
    print("  assets/    <- sources, voice takes, sound, generated stills; inbox/ for dropped files")
    print("  videos/    <- the draft and the final")
    return 0


def cmd_list(_: argparse.Namespace) -> int:
    eps = layout.list_episodes()
    if not eps:
        print("No animative projects yet. Start one: uv run animate.py new my-video")
    for ep in eps:
        e = ep.load("episode.json")
        have = [p.name for p in (ep.videos.glob("*.mp4") if ep.videos.is_dir() else [])]
        print(f"{ep.slug:<24} {e.get('title', ''):<32} {len(e.get('shots', []))} shots  {', '.join(have) or 'not built'}")
    return 0


def cmd_cut(a: argparse.Namespace) -> int:
    from animative import rig
    rig.cut(a.character, bundle=a.bundle)
    if a.bundle:
        rig.sheet(a.character)
    return 0


def cmd_inspect(a: argparse.Namespace) -> int:
    from animative import rig
    rig.inspect(a.character, a.min_area)
    return 0


def cmd_character(a: argparse.Namespace) -> int:
    d = layout.character_dir(a.name)
    if d.exists():
        raise SystemExit(f"{d} already exists")
    (d / "sources").mkdir(parents=True)
    template = paths.ANIMATIVE_CHARACTERS_DIR / "_template"
    for f in ("rig.json", "README.md"):
        text = (template / f).read_text(encoding="utf-8").replace("<name>", a.name)
        (d / f).write_text(text, encoding="utf-8")
    print(f"Created {d}")
    print("  reference.png  <- the base figure (step 1 in README.md)")
    print("  sources/       <- the sprite sheets (step 2)")
    print("  rig.json       <- name every piece (step 3: uv run animate.py inspect " + a.name + ")")
    return 0


def cmd_sheet(a: argparse.Namespace) -> int:
    from animative import rig
    rig.sheet(a.character)
    return 0


def cmd_plan(a: argparse.Namespace) -> int:
    from animative import plan
    print(plan.build(a.slug))
    return 0


def cmd_voice(a: argparse.Namespace) -> int:
    from animative import voice
    ep = layout.Episode(a.slug)
    if a.action == "estimate":
        voice.estimate(ep, a.takes)
    elif a.action == "prompt":
        voice.show_prompts(ep, a.beats)
    else:
        voice.record(ep, a.beats, a.pace)
    return 0


def cmd_takes(a: argparse.Namespace) -> int:
    from animative import takes
    takes.report(a.slug)
    return 0


def cmd_stills(a: argparse.Namespace) -> int:
    from animative import stills
    stills.generate(a.slug, a.ids, a.accounts.split(",") if a.accounts else None)
    return 0


def cmd_music(a: argparse.Namespace) -> int:
    from animative import music_bed
    music_bed.write(layout.Episode(a.slug).assets / "sound" / "music" / "bed.wav")
    return 0


def cmd_import(a: argparse.Namespace) -> int:
    from animative import inbox
    text = Path(a.prompt_file).read_text(encoding="utf-8") if a.prompt_file else None
    inbox.import_file(a.slug, a.kind, a.id, a.file, a.via, text, a.license, a.page)
    return 0


def _build(slug: str, final: bool, step: str) -> int:
    from animative import build
    ep = build.Ep(slug, final=final)
    steps = {"timing": build.cmd_timing, "compose": build.cmd_compose, "mix": build.cmd_mix,
             "assemble": build.cmd_assemble}
    if step == "all":
        build.build_all(ep)
    elif step == "render":
        build.cmd_render(ep, [])
    else:
        steps[step](ep)
    return 0


def cmd_draft(a: argparse.Namespace) -> int:
    return _build(a.slug, False, a.step)


def cmd_final(a: argparse.Namespace) -> int:
    return _build(a.slug, True, a.step)


def cmd_pin(a: argparse.Namespace) -> int:
    from animative import pin
    ep = layout.Episode(a.slug)
    if a.check:
        for beat, take in pin.check(ep).items():
            print(f"{beat}: {take}")
    elif a.beat:
        pin.pin_voice(ep, a.beat, a.take, a.by, a.via)
    else:
        pin.pin_draft(ep, a.by, a.via)
    return 0


def cmd_credits(a: argparse.Namespace) -> int:
    from animative import credits
    credits.write(a.slug)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor").set_defaults(fn=cmd_doctor)
    p = sub.add_parser("providers")
    p.add_argument("action", nargs="?", choices=["show", "set"], default="show")
    p.add_argument("capability", nargs="?")
    p.add_argument("choice", nargs="?")
    p.add_argument("rest", nargs=argparse.REMAINDER, help="--key value settings, e.g. --voice Fenrir")
    p.set_defaults(fn=cmd_providers)
    p = sub.add_parser("new")
    p.add_argument("slug")
    p.add_argument("--from", dest="from_", help="start from an example, e.g. drone-war")
    p.set_defaults(fn=cmd_new)
    sub.add_parser("list").set_defaults(fn=cmd_list)
    p = sub.add_parser("cut")
    p.add_argument("character")
    p.add_argument("--bundle", action="store_true", help="write the parts into the repo, ready to commit")
    p.set_defaults(fn=cmd_cut)
    p = sub.add_parser("sheet")
    p.add_argument("character")
    p.set_defaults(fn=cmd_sheet)
    p = sub.add_parser("inspect")
    p.add_argument("character")
    p.add_argument("--min-area", type=int, default=60)
    p.set_defaults(fn=cmd_inspect)
    p = sub.add_parser("character")
    p.add_argument("action", choices=["new"])
    p.add_argument("name")
    p.set_defaults(fn=cmd_character)
    for name, fn in (("plan", cmd_plan), ("takes", cmd_takes), ("music", cmd_music), ("credits", cmd_credits)):
        p = sub.add_parser(name)
        p.add_argument("slug")
        p.set_defaults(fn=fn)
    p = sub.add_parser("voice")
    p.add_argument("slug")
    p.add_argument("action", choices=["estimate", "prompt", "record"])
    p.add_argument("beats", nargs="*")
    p.add_argument("--takes", type=int, default=1)
    p.add_argument("--pace", default="", choices=["", "fast"])
    p.set_defaults(fn=cmd_voice)
    p = sub.add_parser("stills")
    p.add_argument("slug")
    p.add_argument("ids", nargs="*")
    p.add_argument("--accounts")
    p.set_defaults(fn=cmd_stills)
    p = sub.add_parser("import")
    p.add_argument("slug")
    p.add_argument("kind", choices=["voice", "still", "clip", "music", "sfx"])
    p.add_argument("id")
    p.add_argument("file")
    p.add_argument("--via", required=True, help="the provider that made it, e.g. ai-studio-web, chatgpt-web, manual")
    p.add_argument("--prompt-file")
    p.add_argument("--license")
    p.add_argument("--page")
    p.set_defaults(fn=cmd_import)
    for name, fn in (("draft", cmd_draft), ("final", cmd_final)):
        p = sub.add_parser(name)
        p.add_argument("slug")
        p.add_argument("step", nargs="?", default="all", choices=["all", "timing", "compose", "render", "mix", "assemble"])
        p.set_defaults(fn=fn)
    p = sub.add_parser("pin")
    p.add_argument("slug")
    p.add_argument("beat", nargs="?")
    p.add_argument("take", nargs="?")
    p.add_argument("--by", default="")
    p.add_argument("--via", default="")
    p.add_argument("--check", action="store_true")
    p.set_defaults(fn=cmd_pin)

    a = ap.parse_args(argv)
    import speech
    speech.load_env_file()  # .env keys (GEMINI_API_KEY, ...) count as available, as they do for render.py
    if a.cmd == "pin" and not a.check and not (a.by and a.via):
        ap.error("pin needs --by and --via: who approved, and how they said it")
    return a.fn(a)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as e:
        sys.exit(f"command failed ({e.returncode}): {' '.join(map(str, e.cmd))[:300]}")

"""animative: the bundled character cuts cleanly, the rig is consistent, and the
example episode plans and times without any media, keys or network."""

from __future__ import annotations

import json
import os
import sys
from itertools import pairwise

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import animate
import paths
from animative import build, layout, providers, rig, voice


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """Projects, cache and the provider choices in a temp dir, so tests touch nothing real."""
    monkeypatch.setattr(paths, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setattr(paths, "ANIMATIVE_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(paths, "ANIMATIVE_CHOICES", tmp_path / "choices.json")
    return tmp_path


@pytest.fixture(scope="module")
def hasib_lock(tmp_path_factory):
    """Cut Hasib once for the module: three 1536x1024 sheets take a few seconds."""
    mp = pytest.MonkeyPatch()
    mp.setattr(paths, "ANIMATIVE_CACHE_DIR", tmp_path_factory.mktemp("cut"))
    try:
        yield rig.cut("hasib")
    finally:
        mp.undo()


def test_hasib_cuts_into_every_labelled_part(hasib_lock):
    kinds: dict[str, int] = {}
    for p in hasib_lock["parts"].values():
        kinds[p["kind"]] = kinds.get(p["kind"], 0) + 1
    assert kinds == {"pose": 36, "eye": 12, "mouth": 44, "beard": 6, "nose": 14}


def test_every_facing_pose_has_a_plausible_face(hasib_lock):
    rigj = json.loads((layout.character_dir("hasib") / "rig.json").read_text(encoding="utf-8"))
    for name, p in hasib_lock["parts"].items():
        if p["kind"] != "pose":
            continue
        if name in rigj["faceless"]:
            assert p["face"] is None
            continue
        x0, y0, x1, y1 = p["face"]["box"]
        w, h = p["size"]
        # the face sits in the top two thirds and is a real fraction of the figure's width
        assert 0 <= y0 < y1 <= h * 0.67, name
        assert 0.2 * w < x1 - x0 < 0.75 * w, name
        assert y0 < p["face"]["beard_y"] <= y1 + 1, name


def test_rig_names_only_parts_the_cut_produced(hasib_lock):
    rigj = json.loads((layout.character_dir("hasib") / "rig.json").read_text(encoding="utf-8"))
    parts = hasib_lock["parts"]
    refs = [rigj["face"][k] for k in ("eye_ref", "mouth_ref", "nose", "blink", "shout_mouth")]
    for name, e in rigj["expressions"].items():
        if name != "_":
            refs += [e["pose"], e["mouth"], *[x for x in e["eyes"] if x != "mirror"]]
    refs += [v["mouth"] for k, v in rigj["visemes"].items() if k != "_"]
    assert [r for r in refs if r not in parts] == []


def test_example_presenter_cues_use_real_poses_and_feelings():
    rigj = json.loads((layout.character_dir("hasib") / "rig.json").read_text(encoding="utf-8"))
    poses = {i for g in rigj["groups"] if g["kind"] == "pose" for i in g["items"]}
    ep = json.loads((paths.ANIMATIVE_EXAMPLES_DIR / "drone-war" / "episode.json").read_text(encoding="utf-8"))
    for s in ep["shots"]:
        if s.get("presenter"):
            assert s["presenter"]["pose"] in poses, s["id"]
            assert s["presenter"]["feeling"] in rigj["expressions"], s["id"]


def test_visemes_close_the_lips_on_m_b_p():
    assert build.visemes("mob")[0] == "MBP"
    assert build.visemes("show") == ["etc", "O"]
    assert build.visemes("1918") == build.visemes("number")


def test_voice_prompt_directs_but_never_speaks_a_stage_note(sandbox):
    animate.main(["new", "drones", "--from", "drone-war"])
    ep = layout.Episode("drones")
    beats = {b["id"]: b for b in voice.beats(ep)}
    text = voice.prompt(beats["hunters"], ep.load("episode.json"))
    assert "(SHOUT it" in text
    assert "(pause)" not in text and "[beat]" not in text
    assert "combat drones" in text  # the episode's own voice_style, not a generic one
    assert "M-Q nine" in text or "MQ-1" in text


def test_provider_choices_persist_and_validate(sandbox):
    assert providers.missing() == list(providers.CAPABILITIES)
    providers.set_choice("voice", "vertex", vertex_project="demo-project")
    assert providers.chosen("voice") == "vertex"
    assert providers.setting("voice", "vertex_project") == "demo-project"
    assert "voice" not in providers.missing()
    with pytest.raises(SystemExit):
        providers.set_choice("voice", "no-such-voice")


def test_example_times_contiguously_with_no_voice_yet(sandbox):
    animate.main(["new", "drones", "--from", "drone-war"])
    timing = build.cmd_timing(build.Ep("drones"))
    shots = timing["shots"]
    assert timing["source"] == "planned"
    assert len(shots) == 38
    assert shots[0]["f0"] == 0
    assert all(a["f1"] == b["f0"] for a, b in pairwise(shots))
    assert all(s["f1"] > s["f0"] for s in shots)


def test_new_refuses_an_unknown_example(sandbox):
    with pytest.raises(SystemExit):
        animate.main(["new", "x", "--from", "no-such-example"])


def test_hasib_ships_ready_to_use():
    """A fresh clone needs no cutting: the bundled parts match the current rig and sheets."""
    assert layout.bundle_is_fresh("hasib")
    d = layout.bundled_cut_dir("hasib")
    lock = json.loads((d / "rig.lock.json").read_text(encoding="utf-8"))
    assert len(lock["parts"]) == 112  # 36 poses, 12 eyes, 14 noses, 44 mouths, 6 beards
    assert [n for n, p in lock["parts"].items() if not (d / p["file"]).exists()] == []
    assert (d / "index.html").exists()
    assert layout.character_cut_dir("hasib") == d


def test_bundled_parts_are_what_a_fresh_cut_produces(hasib_lock):
    """Guards a stale bundle: change the cutter or the rig, and the bundle must be re-cut."""
    d = layout.bundled_cut_dir("hasib")
    bundled = json.loads((d / "rig.lock.json").read_text(encoding="utf-8"))["parts"]
    fresh = hasib_lock["parts"]
    assert bundled.keys() == fresh.keys()
    for name in fresh:
        assert bundled[name]["size"] == fresh[name]["size"], name
        assert bundled[name].get("face") == fresh[name].get("face"), name


def test_a_new_character_scaffolds_a_valid_rig(sandbox, monkeypatch):
    chars = sandbox / "characters"
    import shutil
    shutil.copytree(paths.ANIMATIVE_CHARACTERS_DIR / "_template", chars / "_template")
    monkeypatch.setattr(paths, "ANIMATIVE_CHARACTERS_DIR", chars)
    animate.main(["character", "new", "rumi"])
    rigj = json.loads((chars / "rumi" / "rig.json").read_text(encoding="utf-8"))
    assert rigj["id"] == "rumi"
    assert set(rigj["visemes"]) - {"_"} == {"rest", "MBP", "AI", "E", "O", "U", "FV", "L", "etc", "open"}
    assert layout.list_characters() == ["rumi"]


def test_building_with_a_bundled_host_never_loads_scipy():
    """scipy is only for cutting; a fresh clone without the animative extra still builds."""
    import subprocess
    code = "import sys; import animate, animative.build, animative.voice; print('scipy' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                         cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    assert out.stdout.strip() == "False"

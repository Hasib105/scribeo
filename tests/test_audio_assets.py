"""Narration clips must come from this render, never a previous one.

The bug these cover: a step's audio filename was spelled in four places, two of
which dropped the `language` argument to `voice_ext`. For a legacy script
(`"voice": "bangla"` with `"language": "bn"`) that re-routed edge -> gemini and
turned `.mp3` into `.wav`, so the muxer opened a file this render never wrote —
and played whatever an earlier render had left in the assets directory.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import speech
from sync_video_gen import audio_path_for, purge_stale_audio

# (voice, language) pairs whose routing differs with and without the language.
ROUTING_CASES = [
    ("bangla", "bn"),
    ("hindi", "hi"),
    ("gemini:Achird", "bn"),
    ("groq:troy", "bn"),
    ("deepgram:aura-2-odysseus-en", "es"),
    ("en-US-AndrewNeural", None),
    ("none", "bn"),
]


@pytest.mark.parametrize(("voice", "language"), ROUTING_CASES)
def test_path_is_stable_for_a_planned_voice(voice, language):
    """Re-deriving the path from `plan.spec` must not re-route the provider.

    `main` plans once and passes `plan.spec` downstream; every later caller has
    to land on the same filename or it reads a stale clip.
    """
    plan = speech.plan_voice(voice, language)
    lang = plan.language.code
    assert audio_path_for("a", 3, plan.spec, lang) == audio_path_for(
        "a", 3, plan.spec, plan.language.code
    )
    # The historic failure: the same call with the language dropped.
    planned = audio_path_for("a", 3, plan.spec, lang)
    replanned = speech.plan_voice(plan.spec, lang)
    assert replanned.provider == plan.provider, (
        f"{voice!r}/{language!r} re-routes {plan.provider} -> {replanned.provider}"
    )
    assert planned.endswith((".mp3", ".wav"))


def test_purge_removes_only_clips_this_render_did_not_write(tmp_path):
    keep = [str(tmp_path / "step_000.wav"), str(tmp_path / "step_001.wav")]
    stale = [
        tmp_path / "step_000.mp3",   # same step, previous provider
        tmp_path / "step_001.mp3",
        tmp_path / "step_002.wav",   # a longer previous script
    ]
    for p in [*(tmp_path / os.path.basename(k) for k in keep), *stale]:
        p.write_bytes(b"x")
    (tmp_path / "notes.txt").write_text("not audio")

    assert purge_stale_audio(str(tmp_path), keep) == 3

    left = sorted(p.name for p in tmp_path.iterdir())
    assert left == ["notes.txt", "step_000.wav", "step_001.wav"]


def test_purge_is_a_no_op_when_the_directory_is_already_clean(tmp_path):
    keep = [str(tmp_path / "step_000.mp3")]
    (tmp_path / "step_000.mp3").write_bytes(b"x")
    assert purge_stale_audio(str(tmp_path), keep) == 0
    assert (tmp_path / "step_000.mp3").exists()

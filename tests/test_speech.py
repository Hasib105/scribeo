"""Guard the two contracts in `speech`: language routing and key rotation.

Both are the kind of logic that silently does the wrong thing rather than
crashing. A language that quietly resolves to English produces a whole course
narrated in the wrong voice, and a key ring that retries a malformed key burns
every quota in the pool to reproduce one failure. Neither shows up as an
exception, so they get tests.

No network and no real keys: `KeyRing.run` takes any callable, and the
environment readers take an explicit dict.

Run directly: `python tests/test_speech.py`.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import speech

#: `plan_voice` consults the environment (a provider with no key hands off to
#: edge_tts), so tests that exercise the *language* rules pass an env where
#: every provider is credentialed. Otherwise the result depends on whoever's
#: machine runs the suite.
KEYED = {
    "GEMINI_API_KEY": "test-gemini",
    "GROQ_API_KEY": "test-groq",
    "DEEPGRAM_API_KEY": "test-deepgram",
}

# ---------------------------------------------------------------------------
# Language resolution
# ---------------------------------------------------------------------------


def test_blank_and_missing_default_to_english():
    for value in (None, "", "   "):
        lang, note = speech.resolve_language(value)
        assert lang is speech.ENGLISH, f"{value!r} should default to English"
        assert note == "", "the default is not worth a note"


def test_codes_names_and_aliases_all_resolve():
    for value in ("bn", "BN", "bangla", "Bangla", "bengali"):
        lang, note = speech.resolve_language(value)
        assert lang.code == "bn", f"{value!r} -> {lang.code}"
        assert note == "", f"{value!r} should resolve cleanly, got {note!r}"


def test_unknown_language_falls_back_to_english_with_a_note():
    lang, note = speech.resolve_language("klingon")
    assert lang is speech.ENGLISH
    assert "klingon" in note and "English" in note, f"note should explain the fallback: {note!r}"


def test_regional_tag_falls_back_to_base_subtag():
    lang, note = speech.resolve_language("bn-BD")
    assert lang.code == "bn"
    lang, note = speech.resolve_language("pt-PT")
    assert lang.code == "pt", "an unlisted region should still find the language"
    assert note, "matching on the base subtag is worth saying"


def test_every_language_has_an_edge_voice():
    """edge_tts is the universal fallback, so a blank here breaks the backstop."""
    for lang in speech.LANGUAGES:
        assert lang.edge_voice, f"{lang.code} has no edge voice"


def test_language_codes_and_aliases_are_unique():
    """No spelling may point at two different languages.

    A language repeating its own name as an alias is harmless ("English" and
    "english"); two languages claiming one spelling makes lookup order decide
    which voice a script gets.
    """
    seen: dict[str, str] = {}
    for lang in speech.LANGUAGES:
        for key in (lang.code, lang.name.lower(), *lang.aliases):
            key = key.lower()
            clash = seen.get(key)
            assert clash in (None, lang.code), f"{key!r} claimed by both {clash} and {lang.code}"
            seen[key] = lang.code


# ---------------------------------------------------------------------------
# Voice planning
# ---------------------------------------------------------------------------


def test_default_is_english_edge():
    plan = speech.plan_voice("", None, env=KEYED)
    assert plan.provider == "edge"
    assert plan.language is speech.ENGLISH
    assert plan.voice == speech.ENGLISH.edge_voice


def test_silence_short_circuits():
    for value in ("none", "silent", "NO_AUDIO", "0"):
        assert speech.plan_voice(value, "bn", env=KEYED).is_silent, f"{value!r} should be silent"


def test_provider_without_the_language_hands_off_to_edge_in_that_language():
    """Groq is English-only; Bangla narration must not be read in English."""
    plan = speech.plan_voice("groq:troy", "bn", env=KEYED)
    assert plan.provider == "edge", "should not stay on a provider that cannot speak Bangla"
    assert plan.language.code == "bn", "the language must survive the handoff"
    assert plan.voice.startswith("bn-"), f"expected a Bangla edge voice, got {plan.voice!r}"
    assert "Bangla" in plan.note


def test_provider_without_a_key_hands_off_to_edge():
    """A missing credential should degrade to a usable render, not raise."""
    plan = speech.plan_voice("gemini:Achird", "bn", env={})
    assert plan.provider == "edge"
    assert plan.language.code == "bn", "the language must survive the handoff"
    assert "no API key" in plan.note


def test_local_provider_is_not_gated_on_a_key():
    """Kokoro runs locally. Absent keys must not push it to edge_tts."""
    plan = speech.plan_voice("kokoro:af_heart", "en", env={})
    assert plan.provider == "kokoro", f"kokoro needs no credential, got {plan.provider}"
    assert plan.note == "", f"nothing to report, got {plan.note!r}"


def test_every_keyed_provider_is_a_known_provider():
    for provider in speech.KEYED_PROVIDERS:
        assert provider in speech.PROVIDERS, f"{provider} is not a known provider"
    assert "kokoro" not in speech.KEYED_PROVIDERS, "kokoro is local, not keyed"


def test_gemini_serves_any_language_in_the_table():
    for lang in speech.LANGUAGES:
        assert lang.voice_for("gemini"), f"gemini should cover {lang.code}"


def test_unknown_language_with_a_provider_still_ends_up_english():
    plan = speech.plan_voice("gemini:Achird", "klingon", env=KEYED)
    assert plan.language is speech.ENGLISH
    assert "klingon" in plan.note


def test_fallback_voice_tracks_the_language_not_english():
    """The bug this replaced: every provider fallback was a hardcoded English voice."""
    plan = speech.plan_voice("gemini:Achird", "bn", env=KEYED)
    assert plan.fallback_voice.startswith("bn-"), (
        f"a Bangla script that loses Gemini must fall back to Bangla, got {plan.fallback_voice!r}"
    )


def test_legacy_bangla_voice_string_is_read_as_a_language():
    """Old scripts say `"voice": "bangla"` with no language field."""
    plan = speech.plan_voice("bangla", None, env=KEYED)
    assert plan.language.code == "bn"
    assert plan.fallback_voice.startswith("bn-")


def test_spec_round_trips():
    assert speech.plan_voice("gemini:Achird", "bn", env=KEYED).spec == "gemini:Achird"
    assert speech.plan_voice("en-US-AndrewNeural", None, env=KEYED).spec == "en-US-AndrewNeural"


def test_split_voice_ignores_unknown_prefixes():
    """A colon in an edge voice name must not read as a provider."""
    assert speech.split_voice("gemini:Achird") == ("gemini", "Achird")
    assert speech.split_voice("en-US-AndrewNeural") == ("edge", "en-US-AndrewNeural")
    assert speech.split_voice("nonsense:thing") == ("edge", "nonsense:thing")


# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------


def test_reads_a_single_key():
    assert speech.read_keys("gemini", {"GEMINI_API_KEY": "k1"}) == ["k1"]


def test_singular_var_takes_a_comma_separated_list():
    """The common case in practice: `GEMINI_API_KEY=key1,key2,key3`.

    The plural `_KEYS` spelling exists, but people reach for the name they
    already have, so the singular variable must accept a list too.
    """
    for raw in ("k1,k2,k3", "k1, k2, k3", " k1,k2,k3 ", "k1;k2;k3", "k1 k2 k3"):
        assert speech.read_keys("gemini", {"GEMINI_API_KEY": raw}) == ["k1", "k2", "k3"], raw


def test_reads_a_separated_list():
    for raw in ("k1,k2,k3", "k1;k2;k3", "k1 k2 k3", "k1,\nk2,\nk3"):
        assert speech.read_keys("gemini", {"GEMINI_API_KEYS": raw}) == ["k1", "k2", "k3"], raw


def test_repeated_key_in_one_list_is_collapsed():
    """A duplicate must not inflate the pool into false rotation headroom."""
    assert speech.read_keys("gemini", {"GEMINI_API_KEY": "k1,k2,k1,k2"}) == ["k1", "k2"]


def test_reads_numbered_keys():
    env = {"GEMINI_API_KEY_1": "k1", "GEMINI_API_KEY_2": "k2"}
    assert speech.read_keys("gemini", env) == ["k1", "k2"]


def test_overlapping_spellings_are_deduplicated():
    """One key written twice must not look like a pool of two.

    Order is the documented priority — `_KEYS`, then `_KEY`, then numbered —
    so the pool is predictable and the ring's rotation is reproducible.
    """
    env = {"GEMINI_API_KEY": "k1", "GEMINI_API_KEYS": "k1,k2", "GEMINI_API_KEY_1": "k3"}
    assert speech.read_keys("gemini", env) == ["k1", "k2", "k3"]


def test_no_keys_is_empty_not_an_error():
    assert speech.read_keys("gemini", {}) == []
    assert speech.has_keys("gemini", {}) is False


def test_mask_never_reveals_the_whole_key():
    key = "AIzaSyDsecretsecretsecret9fQ"
    masked = speech.mask(key)
    assert key not in masked
    assert masked.startswith("AIza") and masked.endswith("9fQ")
    assert speech.mask("short") == "*****", "a short key is fully masked"


def test_describe_leaks_nothing():
    ring = speech.KeyRing("gemini", ["AIzaSyDsecretsecretsecret9fQ", "AIzaSyDanothersecretkey123"])
    text = ring.describe()
    for key in ("AIzaSyDsecretsecretsecret9fQ", "AIzaSyDanothersecretkey123"):
        assert key not in text, "describe() must not print key material"
    assert "2 gemini key(s)" in text


def test_rate_limit_detection():
    assert speech.is_rate_limited(RuntimeError("429 Too Many Requests"))
    assert speech.is_rate_limited(RuntimeError("RESOURCE_EXHAUSTED"))
    assert speech.is_rate_limited(RuntimeError("quota exceeded for this project"))
    assert not speech.is_rate_limited(RuntimeError("400 INVALID_ARGUMENT"))
    assert not speech.is_rate_limited(RuntimeError("connection reset"))


def test_first_key_wins_when_it_works():
    ring = speech.KeyRing("gemini", ["k1", "k2"])
    used = []
    assert ring.run(lambda k: used.append(k) or "ok", sleep=lambda s: None) == "ok"
    assert used == ["k1"], "a working key should not rotate"


def test_rotates_past_a_rate_limited_key():
    ring = speech.KeyRing("gemini", ["k1", "k2", "k3"])
    used = []

    def call(key):
        used.append(key)
        if key != "k3":
            raise RuntimeError("429 RESOURCE_EXHAUSTED")
        return "audio"

    assert ring.run(call, sleep=lambda s: None) == "audio"
    assert used == ["k1", "k2", "k3"]


def test_non_quota_errors_raise_on_the_first_key():
    """Retrying a bad request on every key burns every quota for one failure."""
    ring = speech.KeyRing("gemini", ["k1", "k2", "k3"])
    used = []

    def call(key):
        used.append(key)
        raise RuntimeError("400 INVALID_ARGUMENT: bad voice name")

    try:
        ring.run(call, sleep=lambda s: None)
    except RuntimeError as exc:
        assert "INVALID_ARGUMENT" in str(exc)
    else:
        raise AssertionError("a non-quota error should propagate")
    assert used == ["k1"], f"should not have tried more keys, tried {used}"


def test_gives_up_after_two_full_passes():
    ring = speech.KeyRing("gemini", ["k1", "k2"])
    used = []

    def call(key):
        used.append(key)
        raise RuntimeError("429")

    try:
        ring.run(call, sleep=lambda s: None)
    except RuntimeError as exc:
        assert "rate-limited" in str(exc)
    else:
        raise AssertionError("exhausting every key should raise")
    assert len(used) == 4, f"2 keys x 2 passes, got {len(used)}"


def test_ring_position_persists_across_calls():
    """A long render should spread load, not hammer key #1 until it dies."""
    ring = speech.KeyRing("gemini", ["k1", "k2"])
    used = []

    def flaky(key):
        used.append(key)
        if key == "k1":
            raise RuntimeError("429")
        return "ok"

    ring.run(flaky, sleep=lambda s: None)
    used.clear()
    ring.run(flaky, sleep=lambda s: None)
    assert used == ["k2"], f"should resume on the key that worked, got {used}"


def test_waits_only_after_every_key_is_spent():
    ring = speech.KeyRing("gemini", ["k1", "k2", "k3"])
    waits = []

    def call(key):
        raise RuntimeError("429")

    try:
        ring.run(call, sleep=waits.append)
    except RuntimeError:
        pass
    # 3 keys, 6 attempts: one wait after the first full pass, none before.
    assert len(waits) == 1, f"expected a single backoff, got {waits}"
    assert waits[0] == ring.base_backoff


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"  ok   {name}")
            except AssertionError as exc:
                failures += 1
                print(f"  FAIL {name}: {exc}")
    print(f"\n{failures} failure(s).")
    raise SystemExit(1 if failures else 0)

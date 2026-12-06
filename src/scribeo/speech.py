"""Narration language and TTS credentials — the one place that decides *which
voice speaks* and *which API key pays for it*.

Two separate problems live here because both are about getting from a script's
declaration to a working TTS call, and both used to be hardcoded.

## Language

Narration defaults to English and stays English unless a script says otherwise
(`"language": "bn"`). An unrecognised name is not an error: it resolves back to
English with a note, because a typo in one field should not stop a render.

The subtlety is that a language is not the same thing as a *provider that can
speak it*. Gemini TTS is multilingual — its prebuilt voices infer the language
from the text — but Groq's Orpheus is English-only, Deepgram's Aura-2 voices
are English, and Kokoro ships a fixed set. When a script asks for a language
its chosen provider cannot serve, switching provider is better than switching
language: Bangla narration read in an English accent is worse than the same
Bangla read by edge_tts. So a known language keeps its language and moves to
`edge_tts`, which covers every language in the table below; only an *unknown*
language falls back to English.

`edge_voice` is therefore mandatory for every entry: it is the guaranteed
backstop when a paid provider is missing a key, rate-limited, or simply cannot
speak the language.

## Keys

Providers are metered, and a course of 52 scripts is thousands of TTS calls, so
one key routinely hits a quota mid-render. `KeyRing` reads however many keys the
environment offers and rotates through them on rate-limit errors only —
a bad request or a malformed key is raised immediately, because retrying it on
four more keys just burns four more quotas to produce the same failure.

Keys come from the environment and nowhere else. Nothing here writes a key to
disk or to a log: `KeyRing.describe()` reports positions and counts, never
material. See `.env.example` for the accepted variable names.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from functools import cache, lru_cache

from scribeo import paths

# ---------------------------------------------------------------------------
# Languages
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SpokenLanguage:
    """One narration language and the voice each provider has for it.

    An empty provider field means "this provider cannot speak this language",
    which is a routing fact, not a defect — `plan_voice` reads it and moves on.
    `edge_voice` is never empty; it is the universal fallback.
    """

    code: str
    name: str
    edge_voice: str
    aliases: tuple[str, ...] = ()
    deepgram_voice: str = ""
    kokoro_voice: str = ""
    groq_voice: str = ""

    def voice_for(self, provider: str) -> str:
        """The provider's voice for this language, or "" if it has none."""
        if provider == "gemini":
            # Multilingual: one prebuilt voice reads any language in the table,
            # so there is nothing per-language to pin here.
            return DEFAULT_GEMINI_VOICE
        if provider == "edge":
            return self.edge_voice
        return getattr(self, f"{provider}_voice", "")


#: Gemini's prebuilt voices are language-agnostic; this is just a pleasant default.
DEFAULT_GEMINI_VOICE = "Achird"

ENGLISH = SpokenLanguage(
    code="en",
    name="English",
    edge_voice="en-US-AndrewNeural",
    aliases=("eng", "english", "en-us", "en-gb"),
    deepgram_voice="aura-2-odysseus-en",
    kokoro_voice="am_puck",
    groq_voice="troy",
)

LANGUAGES: tuple[SpokenLanguage, ...] = (
    ENGLISH,
    SpokenLanguage("bn", "Bangla", "bn-IN-BashkarNeural", ("bangla", "bengali", "bn-bd", "bn-in")),
    SpokenLanguage("hi", "Hindi", "hi-IN-MadhurNeural", ("hindi",), kokoro_voice="hf_alpha"),
    SpokenLanguage("ur", "Urdu", "ur-PK-AsadNeural", ("urdu",)),
    SpokenLanguage("ar", "Arabic", "ar-EG-ShakirNeural", ("arabic",)),
    SpokenLanguage(
        "es", "Spanish", "es-ES-AlvaroNeural", ("spanish", "espanol"), kokoro_voice="ef_dora"
    ),
    SpokenLanguage(
        "fr", "French", "fr-FR-HenriNeural", ("french", "francais"), kokoro_voice="ff_siwis"
    ),
    SpokenLanguage("de", "German", "de-DE-ConradNeural", ("german", "deutsch")),
    SpokenLanguage(
        "it", "Italian", "it-IT-DiegoNeural", ("italian", "italiano"), kokoro_voice="if_sara"
    ),
    SpokenLanguage(
        "pt", "Portuguese", "pt-BR-AntonioNeural", ("portuguese", "pt-br"), kokoro_voice="pf_dora"
    ),
    SpokenLanguage("ru", "Russian", "ru-RU-DmitryNeural", ("russian",)),
    SpokenLanguage("ja", "Japanese", "ja-JP-KeitaNeural", ("japanese",), kokoro_voice="jf_alpha"),
    SpokenLanguage("ko", "Korean", "ko-KR-InJoonNeural", ("korean",)),
    SpokenLanguage(
        "zh",
        "Chinese",
        "zh-CN-YunxiNeural",
        ("chinese", "mandarin", "zh-cn"),
        kokoro_voice="zf_xiaobei",
    ),
    SpokenLanguage("id", "Indonesian", "id-ID-ArdiNeural", ("indonesian",)),
    SpokenLanguage("tr", "Turkish", "tr-TR-AhmetNeural", ("turkish",)),
)

#: Providers that speak through an explicit `provider:voice` spec.
PROVIDERS: tuple[str, ...] = ("gemini", "deepgram", "kokoro", "groq")

#: Of those, the ones that need a credential. Kokoro runs locally, so absent
#: keys must not push it to edge_tts the way a missing Gemini key does.
KEYED_PROVIDERS: tuple[str, ...] = ("gemini", "deepgram", "groq")

_SILENT = ("none", "silent", "no_audio", "null", "false", "0")


@cache
def _index() -> dict[str, SpokenLanguage]:
    table: dict[str, SpokenLanguage] = {}
    for lang in LANGUAGES:
        table[lang.code.lower()] = lang
        table[lang.name.lower()] = lang
        for alias in lang.aliases:
            table[alias.lower()] = lang
    return table


def resolve_language(name: str | None) -> tuple[SpokenLanguage, str]:
    """Look up a narration language. Unknown or blank resolves to English.

    Returns `(language, note)`, where `note` is "" when the request was honoured
    and a human-readable explanation when it was not. Callers surface the note;
    nothing here prints, so this stays usable from the validator.
    """
    raw = (name or "").strip()
    if not raw:
        return ENGLISH, ""
    key = raw.lower().replace("_", "-")
    found = _index().get(key)
    if found:
        return found, ""
    # `bn-BD` style tags: fall back to the base subtag before giving up.
    base = key.split("-", 1)[0]
    found = _index().get(base)
    if found:
        return found, f"language {raw!r} matched on its base subtag {found.code!r}"
    return ENGLISH, (
        f"language {raw!r} is not in the speech table — narrating in English. "
        f"Known: {', '.join(lang.code for lang in LANGUAGES)}"
    )


def split_voice(voice: str) -> tuple[str, str]:
    """`"gemini:Achird"` -> `("gemini", "Achird")`. A bare voice is an edge voice."""
    text = (voice or "").strip()
    if ":" in text:
        provider, _, name = text.partition(":")
        provider = provider.strip().lower()
        if provider in PROVIDERS:
            return provider, name.strip()
    return "edge", text


# ---------------------------------------------------------------------------
# Routing a (voice, language) pair to something that will actually speak
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class VoicePlan:
    """What to actually call, and what to fall back to when that call fails."""

    provider: str
    voice: str
    language: SpokenLanguage
    #: edge_tts voice for this language — used when `provider` errors out.
    fallback_voice: str
    #: why the plan differs from what was asked for; "" when it doesn't.
    note: str = ""

    @property
    def spec(self) -> str:
        """Round-trips to the `provider:voice` form scripts are written in.

        Silence is spelled `"none"`, not `"silent:"`: `main` plans once and
        passes this string on, and a downstream `plan_voice("silent:")` reads it
        as an *edge voice named "silent:"* — which loses the silence and then
        fails the render on a voice edge_tts has never heard of.
        """
        if self.provider == "silent":
            return "none"
        return self.voice if self.provider == "edge" else f"{self.provider}:{self.voice}"

    @property
    def is_silent(self) -> bool:
        return self.provider == "silent"


def plan_voice(
    voice: str | None,
    language: str | None = None,
    env: dict[str, str] | None = None,
) -> VoicePlan:
    """Decide which provider and voice will narrate, honouring the language.

    The rules, in order:

    1. Silence is silence — `"none"` and friends short-circuit everything.
    2. An unknown language becomes English (`resolve_language`).
    3. A provider that cannot speak the resolved language hands off to
       `edge_tts`, which can. Keeping the language matters more than keeping the
       provider: the narration text is already written in that language.
    4. A provider with no configured key also hands off to `edge_tts`, so a
       missing credential degrades to a usable render instead of an exception.
    """
    raw = (voice or "").strip()
    no_audio = (os.environ if env is None else env).get("SYNC_VIDEO_NO_AUDIO") == "1"
    if raw.lower() in _SILENT or no_audio:
        lang, _ = resolve_language(language)
        return VoicePlan("silent", "", lang, lang.edge_voice)

    lang, note = resolve_language(language)
    provider, name = split_voice(raw or lang.edge_voice)

    # A legacy script says `"voice": "bangla"` with no language field. Honour it
    # as a language request rather than looking for an edge voice by that name.
    if provider == "edge" and name and language is None:
        legacy, legacy_note = resolve_language(name)
        if not legacy_note and legacy is not ENGLISH:
            note = f"voice {name!r} read as language {legacy.code!r}"
            lang, provider, name = legacy, "gemini", DEFAULT_GEMINI_VOICE

    notes = [note] if note else []

    if provider != "edge":
        available = lang.voice_for(provider)
        if not available:
            notes.append(
                f"{provider} has no {lang.name} voice — narrating {lang.name} with edge_tts"
            )
            provider, name = "edge", lang.edge_voice
        elif provider in KEYED_PROVIDERS and not has_keys(provider, env):
            notes.append(f"no API key for {provider} — narrating with edge_tts")
            provider, name = "edge", lang.edge_voice
        elif not name:
            name = available

    if provider == "edge" and not name:
        name = lang.edge_voice

    return VoicePlan(provider, name, lang, lang.edge_voice, "; ".join(notes))


# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------

#: A retry on a different key only helps for quota/rate errors. Anything else
#: (bad request, revoked key, network down) fails the same way on every key.
_RATE_LIMITED = re.compile(
    r"\b429\b|\b403\b|RESOURCE_EXHAUSTED|PERMISSION_DENIED|rate.?limit|quota|too many requests|overloaded|denied access",
    re.IGNORECASE,
)

_SEPARATORS = re.compile(r"[,;\s]+")


def is_rate_limited(exc: BaseException) -> bool:
    """Whether `exc` looks like a quota error worth retrying on another key."""
    return bool(_RATE_LIMITED.search(str(exc)))


def _env_var(provider: str) -> str:
    return f"{provider.upper()}_API_KEY"


@lru_cache(maxsize=1)
def load_env_file() -> bool:
    """Load the repo-root `.env` into the environment, once.

    `python-dotenv` has been a declared dependency — and pyproject has told
    people "keys go in .env" — while nothing ever called it, so a key written
    to `.env` reached no provider and Gemini looked simply broken. Real
    environment variables win: `override=False` keeps an explicitly exported
    key ahead of a stale file.
    """
    try:
        from dotenv import load_dotenv
    except ImportError:  # the extra isn't installed; exported vars still work
        return False
    return bool(load_dotenv(paths.ROOT / ".env", override=False))


def read_keys(provider: str, env: dict[str, str] | None = None) -> list[str]:
    """Collect a provider's keys from the environment, in priority order.

    Three spellings are accepted, so one key needs no ceremony and many need no
    custom parsing:

    * `GEMINI_API_KEYS` — several keys separated by commas, semicolons or newlines
    * `GEMINI_API_KEY`  — the single-key case, which may itself hold a list
    * `GEMINI_API_KEY_1`, `..._2`, ... — numbered, for shells that dislike commas

    Order is preserved and duplicates are dropped, so overlapping spellings
    cannot make one key look like a pool of three.
    """
    if env is None:
        load_env_file()
    source = os.environ if env is None else env
    base = _env_var(provider)
    raw: list[str] = []
    for var in (f"{base}S", base):
        raw.extend(_SEPARATORS.split(source.get(var, "") or ""))
    for i in range(1, 33):
        raw.extend(_SEPARATORS.split(source.get(f"{base}_{i}", "") or ""))

    seen: set[str] = set()
    keys: list[str] = []
    for key in (k.strip() for k in raw):
        if key and key not in seen:
            seen.add(key)
            keys.append(key)
    return keys


def has_keys(provider: str, env: dict[str, str] | None = None) -> bool:
    return bool(read_keys(provider, env))


def mask(key: str) -> str:
    """A key fragment safe to print: `"AIza...9fQ"`. Never the whole key."""
    if len(key) <= 8:
        return "*" * len(key)
    return f"{key[:4]}...{key[-3:]}"


class KeyRing:
    """A provider's keys, rotated on rate-limit errors.

    The ring keeps its position across calls, so a long render spreads load
    instead of hammering key #1 until it dies and only then moving on. Rotation
    is per provider and per process; nothing is persisted.
    """

    #: seconds to wait after every key has been tried once, then doubled.
    base_backoff = 5.0
    #: never wait longer than this between attempts.
    max_backoff = 60.0

    def __init__(self, provider: str, keys: list[str]):
        self.provider = provider
        self._keys = list(keys)
        self._pos = 0

    @classmethod
    def from_env(cls, provider: str, env: dict[str, str] | None = None) -> KeyRing:
        keys = read_keys(provider, env)
        if not keys:
            raise RuntimeError(
                f"{_env_var(provider)} not set in environment "
                f"(or {_env_var(provider)}S / {_env_var(provider)}_1)"
            )
        return cls(provider, keys)

    def __len__(self) -> int:
        return len(self._keys)

    def describe(self) -> str:
        """Counts and masked fragments only — never whole keys."""
        return f"{len(self._keys)} {self.provider} key(s): " + ", ".join(
            mask(k) for k in self._keys
        )

    def run(self, call, *, sleep=time.sleep):
        """Call `call(api_key)`, rotating to the next key on quota errors.

        Every key gets tried; the ring then backs off and goes round again, up
        to two full passes. A non-quota exception propagates on the first key,
        because it would fail identically on the rest.
        """
        attempts = max(1, len(self._keys) * 2)
        backoff = self.base_backoff
        last: BaseException | None = None

        for attempt in range(attempts):
            key = self._keys[self._pos % len(self._keys)]
            try:
                return call(key)
            except Exception as exc:
                if not is_rate_limited(exc):
                    raise
                last = exc
                self._pos = (self._pos + 1) % len(self._keys)
                if attempt == attempts - 1:
                    break
                # A different key has its own quota, so try it at once. Only
                # once every key has been tried does waiting actually help.
                if (attempt + 1) % len(self._keys) == 0:
                    print(
                        f"  all {len(self._keys)} {self.provider} key(s) rate-limited — "
                        f"waiting {backoff:.0f}s"
                    )
                    sleep(backoff)
                    backoff = min(backoff * 2, self.max_backoff)

        raise RuntimeError(
            f"all {len(self._keys)} {self.provider} key(s) rate-limited after {attempts} attempts"
        ) from last


@cache
def key_ring(provider: str) -> KeyRing:
    """The process-wide ring for a provider, so rotation state is shared."""
    return KeyRing.from_env(provider)

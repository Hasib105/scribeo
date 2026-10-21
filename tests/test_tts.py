"""Test all TTS engines: Deepgram, Gemini, edge_tts.

Every test here reaches a hosted provider and needs that provider's key, so
they are all marked `network`. CI runs `-m "not network"`: a missing key or a
flaky provider must not read as "this pull request broke the renderer".

Run: python tests/test_tts.py, or `pytest -m network` with keys in .env.
"""

import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

load_dotenv()

TMP_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tmp")
os.makedirs(TMP_DIR, exist_ok=True)

TEST_TEXT = "Hello, this is a TTS test."


@pytest.mark.network
def test_deepgram():
    from deepgram import DeepgramClient

    api_key = os.environ.get("DEEPGRAM_API_KEY")
    assert api_key, "DEEPGRAM_API_KEY not set"

    out = os.path.join(TMP_DIR, "test_deepgram.mp3")
    deepgram = DeepgramClient(api_key=api_key)
    with open(out, "wb") as f:
        for chunk in deepgram.speak.v1.audio.generate(text=TEST_TEXT, model="aura-2-arcas-en"):
            f.write(chunk)

    size = os.path.getsize(out)
    assert size > 0, "Deepgram produced empty file"
    os.remove(out)
    print(f"  Deepgram: OK ({size} bytes)")


@pytest.mark.network
def test_gemini():
    import struct

    from google import genai
    from google.genai import types

    api_key = os.environ.get("GEMINI_API_KEY")
    assert api_key, "GEMINI_API_KEY not set"

    client = genai.Client(api_key=api_key)
    contents = [types.Content(role="user", parts=[types.Part.from_text(text=TEST_TEXT)])]
    config = types.GenerateContentConfig(
        temperature=1,
        response_modalities=["audio"],
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name="Charon")
            )
        ),
    )

    all_audio = b""
    for chunk in client.models.generate_content_stream(
        model="gemini-3.1-flash-tts-preview",
        contents=contents,  # pyright: ignore[reportArgumentType]  # genai stub excludes list[Content]
        config=config,
    ):
        if chunk.parts and chunk.parts[0].inline_data and chunk.parts[0].inline_data.data:
            all_audio += chunk.parts[0].inline_data.data

    assert all_audio, "Gemini returned no audio"

    sample_rate = 24000
    bits_per_sample = 16
    num_channels = 1
    data_size = len(all_audio)
    byte_rate = sample_rate * num_channels * bits_per_sample // 8
    block_align = num_channels * bits_per_sample // 8
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        num_channels,
        sample_rate,
        byte_rate,
        block_align,
        bits_per_sample,
        b"data",
        data_size,
    )

    out = os.path.join(TMP_DIR, "test_gemini.wav")
    with open(out, "wb") as f:
        f.write(header + all_audio)

    size = os.path.getsize(out)
    assert size > 0, "Gemini produced empty file"
    os.remove(out)
    print(f"  Gemini: OK ({size} bytes)")


@pytest.mark.network
def test_edge_tts():
    import edge_tts

    out = os.path.join(TMP_DIR, "test_edge.mp3")

    async def run():
        communicate = edge_tts.Communicate(TEST_TEXT, "en-US-AndrewNeural")
        await communicate.save(out)

    asyncio.run(run())

    size = os.path.getsize(out)
    assert size > 0, "edge_tts produced empty file"
    os.remove(out)
    print(f"  edge_tts: OK ({size} bytes)")


if __name__ == "__main__":
    print("Testing TTS engines...\n")

    tests = [
        ("Deepgram", test_deepgram),
        ("Gemini", test_gemini),
        ("edge_tts", test_edge_tts),
    ]

    passed = 0
    failed = 0
    for name, fn in tests:
        try:
            fn()
            passed += 1
        except Exception as e:
            print(f"  {name}: FAILED - {e}")
            failed += 1

    print(f"\nResults: {passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)

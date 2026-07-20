import asyncio
import json
import os
import textwrap
from functools import lru_cache

import edge_tts
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from moviepy.editor import (
    VideoClip,
    AudioFileClip,
    concatenate_videoclips,
    concatenate_audioclips,
)


WIDTH, HEIGHT = 1280, 720
FPS = 15
DEFAULT_VOICE = "en-US-AndrewNeural"


def load_font(size):
    candidates = [
        "C:/Windows/Fonts/consola.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
    return ImageFont.load_default()


def wrap_code(code, width=92):
    code = code.expandtabs(4)
    lines = []
    for raw_line in code.splitlines():
        if raw_line.strip() == "":
            lines.append("")
            continue
        wrapped = textwrap.wrap(raw_line, width=width, drop_whitespace=False)
        lines.extend(wrapped if wrapped else [""])
    return lines


def render_code_image(meta, code):
    bg = (17, 17, 26)
    panel = (30, 30, 46)
    text_color = (217, 224, 238)
    line_no_color = (108, 112, 134)
    accent = (137, 180, 250)

    img = Image.new("RGB", (WIDTH, HEIGHT), bg)
    draw = ImageDraw.Draw(img)

    title_font = load_font(26)
    code_font = load_font(22)

    title = meta.get("title", "AI Tutorial")
    file_name = meta.get("file", "main.py")

    draw.rectangle([(0, 0), (WIDTH, 55)], fill=panel)
    draw.text((20, 14), f"● ● ●   {file_name}", fill=accent, font=title_font)
    draw.text((WIDTH - 420, 14), title, fill=line_no_color, font=title_font)

    y = 80
    line_no = 1
    wrapped_lines = wrap_code(code) or [""]

    for line in wrapped_lines:
        if y > HEIGHT - 50:
            draw.text((70, y), "...", fill=text_color, font=code_font)
            break
        draw.text((20, y), f"{line_no:02d}", fill=line_no_color, font=code_font)
        draw.text((70, y), line if line else " ", fill=text_color, font=code_font)
        y += 30
        line_no += 1

    return img


# ponytail: cache rendered frames by exact code string. Held/repeated frames
# (typing done, cursor off) hit the cache instead of re-drawing 1280x720 each frame.
_META = {}


@lru_cache(maxsize=None)
def render_code_cached(code):
    return np.array(render_code_image(_META, code))


async def generate_voice(text, voice, out_path):
    communicate = edge_tts.Communicate(text, voice)
    await communicate.save(out_path)


def make_step_clip(base_code, add_code, audio_clip):
    duration = audio_clip.duration or 0.5
    new_len = len(add_code)

    def make_frame(t):
        progress = max(0.0, min(1.0, t / duration))
        if new_len == 0:
            chars = 0
        elif progress < 0.92:
            chars = int((progress / 0.92) * new_len)
        else:
            chars = new_len

        partial = add_code[:chars]
        if int(t * 2) % 2 == 0 and chars < new_len:
            partial += "_"

        return render_code_cached(base_code + partial)

    return VideoClip(make_frame, duration=duration).set_fps(FPS).set_audio(audio_clip)


def main():
    os.makedirs("assets", exist_ok=True)

    with open("script_sync.json", "r", encoding="utf-8") as f:
        data = json.load(f)

    _META["title"] = data.get("title", "AI Tutorial")
    _META["file"] = data.get("file", "main.py")

    voice = data.get("voice", DEFAULT_VOICE)
    current_code = data.get("initial_code", "")
    steps = data.get("steps", [])
    if not steps:
        raise SystemExit("script_sync.json has no steps.")

    video_clips = []
    audio_clips = []  # keep refs so clips aren't GC'd and audio can be concatenated

    for i, step in enumerate(steps):
        print(f"Processing step {i + 1}/{len(steps)}")
        audio_path = f"assets/step_{i:03d}.mp3"
        say = step.get("say", "").strip() or " "

        add_code = step.get("add", "")
        # ponytail: guarantee each typed chunk ends the line, else code accumulates
        # onto one line ("print('hi')name='Ab'"). Fixes it even for hand-written JSON.
        if add_code and not add_code.endswith("\n"):
            add_code += "\n"

        asyncio.run(generate_voice(say, voice, audio_path))
        audio = AudioFileClip(audio_path)
        audio_clips.append(audio)
        video_clips.append(make_step_clip(current_code, add_code, audio))
        current_code += add_code

    final_video = concatenate_videoclips(video_clips, method="compose")
    # Set the audio track explicitly from the concatenated per-step audio — relying
    # on per-clip set_audio + compose alone was dropping the sound in the output.
    final_video = final_video.set_audio(concatenate_audioclips(audio_clips))
    final_video.write_videofile(
        "output_sync.mp4",
        fps=FPS,
        codec="libx264",
        audio_codec="aac",
        temp_audiofile="temp-audio.m4a",
        remove_temp=True,
    )
    print("Done! output_sync.mp4 created.")


if __name__ == "__main__":
    main()

import json
import os
import sys

from groq import Groq
from pydantic import BaseModel
from dotenv import load_dotenv

load_dotenv()  # reads GROQ_API_KEY from a local .env (gitignored, never committed)


class Step(BaseModel):
    say: str   # English explanation (voice)
    add: str   # 1-2 lines of code to type this step


class Script(BaseModel):
    title: str
    file: str
    initial_code: str
    steps: list[Step]


topic = " ".join(sys.argv[1:]) or "Python basics: hello world, variable, print"

prompt = f"""Write a coding tutorial as micro-steps for topic: {topic}

Return ONLY a JSON object with this exact shape:
{{
  "title": "string",
  "file": "main.py",
  "initial_code": "",
  "steps": [
    {{"say": "English explanation of the code below", "add": "one or two lines of code\\n"}}
  ]
}}

Rules:
- Each step: `add` = 1-2 short lines of VALID code, and it MUST end with a newline (\\n).
- `say` = natural English explanation of that code, ~5-12 seconds when spoken. No markdown.
- Code accumulates across steps (don't repeat earlier lines in later `add`).
- Last step may have "add": "" (just a closing `say`).
- Pick a sensible `title` and `file` name for the topic."""

client = Groq(api_key=os.environ["GROQ_API_KEY"])
resp = client.chat.completions.create(
    model="llama-3.3-70b-versatile",
    temperature=0.4,
    response_format={"type": "json_object"},
    messages=[
        {"role": "system", "content": "You output only valid JSON. No markdown, no prose."},
        {"role": "user", "content": prompt},
    ],
)

data = json.loads(resp.choices[0].message.content)
Script(**data)  # validate shape; raises if the model returned something wrong

data["voice"] = "en-US-AndrewNeural"  # English voice for sync_video_gen.py
for s in data["steps"]:               # guarantee line breaks between accumulated code
    if s["add"] and not s["add"].endswith("\n"):
        s["add"] += "\n"

with open("script_sync.json", "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)

print(f"script_sync.json created: {data['title']} ({len(data['steps'])} steps)")

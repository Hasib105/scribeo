---
name: animative
description: Make a character-hosted explainer video (the animative content type) with animate.py - a 2D chibi host cut from generated sprite sheets, sourced public-domain and Creative Commons footage, generated stills and clips, an energetic directed voice-over, music, sound effects and kinetic captions, all moving all the time. Use when asked for an animated explainer, a character-hosted video, a documentary-style short on any topic, or anything built with animate.py or the animative/ package.
---

# Animative — character-hosted explainers

An animative video is a 16:9 explainer, 2 to 4 minutes long. Footage and stills move constantly
(pans, zooms, crops, cuts every 2 to 4 s), a 2D character hosts in cutaways and lip-syncs to the
voice, and every name, date and number on screen is a rendered graphic. The voice-over is
directed: shouts, screams and whispers are written into the script as tags.

Hojayfa built it on 2026-10-18 for a 3:10 video about combat drones. That whole video is bundled
as a worked example (`animative/examples/drone-war/`), and so is its host: **Hasib** himself, as a
chibi character (`animative/characters/hasib/`). Hasib ships ready to use: his parts are already
cut, so a fresh clone makes videos with him from minute 0. Any other host (another person, another
style, an animal, a mascot) can be made with the same recipe; see `references/characters.md`.
The recipe below is what actually worked, with the traps hit on the way. It has plenty of room to
improve; improve it when you find something.

Read `references/recipe.md` before building anything. It has every command, the defaults that
worked, and the traps. `references/edit-json.md` explains the edit file, and
`references/characters.md` covers making a new character.

## First run: ask which tools to use

Nobody has the same generators. Before the first video, and whenever `uv run animate.py doctor`
lists a capability as "not chosen yet", ask the person which option to use. Never assume one.

1. Run `uv run animate.py doctor`. It shows every capability, every option, and which CLIs and
   keys this machine actually has.
2. For each unchosen capability (`image`, `video`, `voice`, `music`, `sfx`), ask one question
   with the options from the doctor output. Mark what was found on this machine, and say plainly
   what an option cannot do: edge and Kokoro cannot shout, Flow downloads can stall.
3. Save each answer: `uv run animate.py providers set <capability> <option> [--key value]`.
   For example `providers set voice gemini-api --voice Fenrir`, or
   `providers set voice vertex --vertex_project <id>`.
4. Keep the alternatives. The choice lives in `.animative.json`, which is gitignored and local.
   Ask again only when the person wants to switch, or when a chosen tool stops working. Then
   offer the next option rather than failing.

How each mode works when you build:

| Mode | Who does it | How the file arrives |
|---|---|---|
| `cli` | `animate.py` calls the tool (agy stills, Gemini or Vertex voice) | written in place, with a sidecar |
| `agent` | you drive another CLI or API yourself (Codex, Lyria on Vertex, Freesound) | `animate.py import` |
| `browser` | you drive a logged-in tab with Playwriter (ChatGPT, Gemini, Flow, AI Studio) | download, then `animate.py import` |
| `manual` | you print the exact prompt and file name; the person makes it and drops it in `projects/<slug>/assets/inbox/` | `animate.py import` |
| `builtin` | animative itself (music bed, edge voice) | written in place |

A browser login that has expired is the person's to fix: say which site, wait, then continue.

## The approval gates

The person approves two things, and nothing is spent or rendered at full quality before them.

1. **The script and the shot plan.** Research the topic, write every claim with a source into
   `facts.json`, write the beats and the shot list, run `uv run animate.py plan <slug>`, and show the
   person the plan page (`projects/<slug>/build/plan.html`). Wait for approval or notes. Change
   the beats and the shots, never the page.
2. **The draft.** Build the draft, watch it yourself first (contact sheets, the check list in the
   recipe), fix what you find, then hand it over. When the person approves it, pin the takes the
   draft used (`animate.py pin <slug> --by <name> --via "<how they said it>"`) and build the
   final.

Before any paid generation (a Gemini or Vertex voice, Lyria), state the estimate
(`animate.py voice <slug> estimate`) and get a yes when it is over a dollar.

## House rules

- **No watermarks, stamps or "draft" labels on any frame, ever.** A draft is the final, smaller.
- **Anything a viewer reads is a graphic.** Never ask an image or video model for legible text.
- **Generated material is illustration, never evidence.** No generated clip may pose as real
  footage of a real event. No identifiable real people, no logos, no casualties.
- **Sourced media is public domain or Creative Commons**, credited (`animate.py credits`). Keep a
  license proof beside every file. No state propaganda outlets, no press kits, nothing showing
  people being hurt.
- **Every claim has a source** in `facts.json`. Soften a line rather than ship an unsourced one.
- **No picture holds longer than about 3.6 s.** Cut to another crop, another source or a graphic.
- Projects live under `projects/<slug>/` (gitignored). Engine changes stay green
  (ruff, pyright, pytest), as everywhere in this repo.

## Quick start

```bash
npm ci --prefix animative/kit                # HyperFrames + GSAP, exact versions
uv run animate.py doctor                     # then ask about providers, see above
uv run animate.py new my-video               # or --from drone-war to study the example
```

Hasib's model sheet, every pose with every feeling and a live lip-sync, is
`animative/characters/hasib/parts/index.html`: open it in a browser. For a different host:

```bash
uv sync --extra animative                    # scipy, only needed to cut a new character
uv run animate.py character new rumi         # then follow references/characters.md
```

Then follow `references/recipe.md` from step 1.

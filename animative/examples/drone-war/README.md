# Example · The Drone War

The first animative video, built by Hojayfa on 2026-10-18: a 3:10 explainer on combat and warfare
drones (who built each one, when, and what it is for), hosted by Hasib. Everything authored is
here, exactly as it shipped. Media is not: sources, voice takes, stills and the renders are
derived, and a fresh copy fetches and records its own.

```bash
uv run animate.py new drones --from drone-war    # a working copy under projects/drones/
uv run animate.py plan drones                    # the script and shot plan as one page
uv run animate.py draft drones                   # builds with whatever media is in assets/
```

| File | Holds |
|---|---|
| `beats/*.md` | every spoken word, with direction tags |
| `episode.json` | 38 shots: kind, camera, graphics, presenter cues, effects, source URL, license, credit |
| `edit.json` | the cut as built: files, in-points, word cues, impacts, effects, extra b-roll |
| `facts.json` | 16 claims, each checked, with a source |
| `generated.json` | prompts for the 10 illustration stills (made with agy) |
| `credits.md` | the description credits as they were written for this cut |

The file names in `edit.json` (`sources/s04-...jpg`, `generated/agy/...png`) are where a fresh
build expects each file under `assets/`. The URL and license for each one are on its shot in
`episode.json`.

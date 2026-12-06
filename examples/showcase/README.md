# Showcase

The six one-minute demos on the [README](../../README.md). Each is one JSON
script; render any of them yourself:

```bash
uv sync --extra tts-cloud --extra browser      # Deepgram voice, browser steps
SYNC_VIDEO_PROJECTS=examples uv run render.py showcase                     # all six
SYNC_VIDEO_PROJECTS=examples uv run render.py showcase/05_physics_projectile  # one
```

| Script | Shows | Needs |
| --- | --- | --- |
| `01_coding_python` | `create` / `type` / `run`, the `dracula` theme | — |
| `02_framework_fastapi` | a stack, `serve`, `request`, `stop` | network once, to install FastAPI |
| `03_frontend_react` | `browser` steps with real clicks, `github-light` | `--extra browser`, Chrome or Chromium, Node |
| `04_deploy_terraform` | a persistent workspace, `terraform init` / `apply` | `terraform` on PATH |
| `05_physics_projectile` | `slide`, `diagram` with icons, `math`, `plot`, the `chalkboard` board | — |
| `06_math_derivative` | `math`, `plot` and code together, the `blueprint` board | — |

The voice is Deepgram (`DEEPGRAM_API_KEY` in `.env`). Without a key the
narration falls back to a free Edge voice.

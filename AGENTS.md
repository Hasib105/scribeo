# Agent Instructions — shared by every agent

Read [CLAUDE.md](CLAUDE.md) first and treat it as binding. It is the single
source of truth for repo rules; this file adds nothing to it, it only routes
you there. In short, from CLAUDE.md:

- **Where files go** — the repo root holds engine modules only; scripts,
  videos, audio and scratch live under `projects/<slug>/`. `paths.py` owns the
  layout. Never pass an explicit `--out`.
- **Commands** — everything runs through `uv run …`; never `pip install` into
  `.venv`.
- **Validation gate** — `validate_script.py` must pass with 0 errors.
- **Output lines cap** — Keep cell / terminal output <= 15 lines whenever possible so full results remain visible without truncation. Use `"max_out_lines"` on the step or script root if longer output is genuinely required.
- **Engine changes stay green** — `ruff check .`, `pyright`, and
  `pytest -m "not network"` all pass on `main`; `tests/test_frame_golden.py`
  is a one-pixel gate, re-baseline only when pixels were meant to change.

## Authoring skills — canonical source

`.claude/skills/` is the canonical source of truth for authoring skills,
regardless of which agent is running:

- **Tutorial & masterclass authoring**: [.claude/skills/tutorial-video/SKILL.md](.claude/skills/tutorial-video/SKILL.md)
- **Shorts authoring**: [.claude/skills/shorts/SKILL.md](.claude/skills/shorts/SKILL.md)
- **Shape catalog reference**: [.claude/skills/tutorial-video/references/shapes.md](.claude/skills/tutorial-video/references/shapes.md)
- **Validator codes**: [.claude/skills/tutorial-video/references/validator-codes.md](.claude/skills/tutorial-video/references/validator-codes.md)
- **Masterclass template**: [.claude/skills/tutorial-video/references/masterclass-template.json](.claude/skills/tutorial-video/references/masterclass-template.json)

Read the relevant SKILL.md before authoring or editing any script under
`projects/<slug>/scripts/`.

## Per-agent entry points

Each agent reaches this same file through its own convention. The wrappers are
pointers only — never copy rules into them, or they drift:

| Agent | Reads | Wrapper |
| --- | --- | --- |
| Claude Code | `CLAUDE.md` + `.claude/skills/` | native |
| Codex | `AGENTS.md` + `.agents/skills/*/SKILL.md`; **never** `.claude/skills/` | this file + [.codex/config.toml](.codex/config.toml) |
| opencode | `AGENTS.md` + `.claude/skills/` *and* `.agents/skills/`, all natively; `CLAUDE.md` only via config | [.opencode/opencode.jsonc](.opencode/opencode.jsonc) |
| Antigravity | `AGENTS.md` | this file (plus [.antigravity/rules/inherit-agents.md](.antigravity/rules/inherit-agents.md)) |
| Cursor | `.cursor/rules/*.mdc` | [.cursor/rules/inherit-agents.mdc](.cursor/rules/inherit-agents.mdc) |

opencode discovers `AGENTS.md` and the skills in `.claude/skills/` on its own, so
[.opencode/opencode.jsonc](.opencode/opencode.jsonc) exists for one reason: opencode takes the **first**
instruction file it finds and stops, so a local `AGENTS.md` shadows `CLAUDE.md`
entirely. The `instructions` key merges `CLAUDE.md` back in. Skills are *not* listed
there on purpose — they load on demand, and globbing them into `instructions` would
force every skill into every context.

Every `SKILL.md` therefore needs YAML frontmatter with `name` (matching its folder)
and `description` — opencode skips a skill that lacks it.

Codex scans `.agents/skills/` walking up from the cwd to the repo root and does
not know about `.claude/skills/` at all, so `.agents/skills/<name>/SKILL.md` holds
a **pointer** to the canonical file — frontmatter (which Codex requires) plus a
link, never a copy. opencode reads that folder too, so one set of pointers serves
both. A new skill needs a new pointer beside it.

[.codex/config.toml](.codex/config.toml) adds `project_doc_fallback_filenames`
so `CLAUDE.md` is picked up alongside `AGENTS.md`, and raises
`project_doc_max_bytes` past the 32 KiB default. Codex loads a project `.codex/`
layer only once you have trusted the repo.

Adding another agent means adding one more pointer file that says "follow
AGENTS.md" — not another copy of the spec.

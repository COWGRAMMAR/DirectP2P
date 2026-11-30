# DirectP2P agent instructions

The skills used by this project are copied into `.agents/skills/`. Read the relevant file before starting work.

## Every code change

Read `.agents/skills/ponytail/SKILL.md` first. Make the smallest change that completes the task. Skip extra options, wrappers, and abstractions. Keep validation at trust boundaries and keep error handling that prevents data loss.

Run `python -m unittest discover -s tests -v` inside the `directp2p` conda env before committing.

## Comments

Read `.agents/skills/antislop-code/SKILL.md`. A comment explains why the code cannot show it. No banners, no step narration, no decorative emoji.

## Docs and prose

Read `.agents/skills/no-ai-slop/SKILL.md` and `.agents/skills/antislop/SKILL.md` before writing or editing Markdown. No em dashes, no intensifiers, no claims without a concrete detail. Each heading names what the section holds.

For copy and text, also read `.agents/skills/antislop-copywriting/SKILL.md`.

## UI work

Read `.agents/skills/antislop/SKILL.md`, then `.agents/skills/antislop-ui/SKILL.md`, `.agents/skills/antislop-human/SKILL.md`, and `.agents/skills/antislop-layoutmobile/SKILL.md`.

## Review and audit

Read `.agents/skills/ponytail-audit/SKILL.md` for a repo audit and `.agents/skills/ponytail-review/SKILL.md` for a change review. Every finding needs a concrete case. Prefer fixes that delete code.

## Branch workflow

Keep child branches local. Merge into `nisko/dev` and push only `nisko/dev`.

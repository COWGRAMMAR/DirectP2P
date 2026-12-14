# 6# Graphify Integration

Status: DRAFT. Handoff for the agent that will install and wire Graphify into this repo.
Branch: nisko/docs (local). Remote: origin = COWGRAMMAR/DirectP2P.
AGENTS.md: does not exist at root and is gitignored (.gitignore line 4).
No local .opencode/context/ standards files exist in this repo; global documentation.md
standards were referenced for this plan file.

## Goal

Install Graphify CLI (graphifyy), wire it into OpenCode via project-scoped install,
build a code graph of src/ Python code, and keep it fresh with git hooks. No README
edits (user will handle README separately). No commit or push unless explicitly asked.

## Verified read-only facts

- Python 3.15.2, conda env directp2p (environment.yml). Within Graphify's supported range.
- requirements.txt: textual, rich, psutil, pyinstaller. DirectP2P.spec present (PyInstaller).
- Source: src/app.py, cli.py, main.py, file_integrity.py, network/, storage/, transfer/.
- Tests: tests/ unittest suite; plan 4 reported 221 passing.
- .gitignore: AGENTS.md (line 4), .opencode (line 8), build/ (line 21), dist/ (line 22),
  __pycache__/ (line 12), .ruff_cache/ (line 223). Graphify output graphify-out/ is not ignored.
- Graphify not installed; no graphify-out/ present.
- Branch nisko/docs is local-only; not listed as tracked in .git/config.
- No AGENTS.md at root. No .opencode/context/ standards files locally.

## Steps for the agent

1. Prerequisites check (read-only): uv --version, python --version, graphify --version.
2. Install CLI: uv tool install graphifyy.
3. Project-scoped OpenCode wiring: graphify opencode install --project (from repo root).
   Writes .opencode/skills/graphify/, .opencode/plugins/graphify.js, and appends ## graphify
   to AGENTS.md (which does not exist yet, so it will be created).
4. Build graph: graphify extract . --code-only (local AST, no API key, no model calls).
5. Cluster: graphify cluster-only . --no-label.
6. Hooks: graphify hook install (post-commit/checkout/merge/rewrite background rebuild).
7. Verify: git status --porcelain; confirm graphify-out/graph.json exists; run python -m
   unittest discover -s tests -v to confirm no test breakage from wiring (wiring adds files,
   doesn't change code, so tests should be unaffected).

## Notes / caveats

- .gitignore ignores AGENTS.md and .opencode, so Graphify wiring stays local-only unless
  unignored or force-added. Decide with user before committing anything.
- graphify-out/ is NOT ignored; it will appear in git status. User decides whether to commit
  or add to .gitignore.
- Build artifacts build/ and dist/ are ignored; Graphify code-only extraction skips them.
- Do not run bare graphify install (targets Claude Code). Use graphify opencode install
  --project.
- Do not commit or push without explicit user request (AGENTS.md rule: plan commit first).

## Definition of done

- graphify command available on PATH.
- .opencode/skills/graphify/SKILL.md and .opencode/plugins/graphify.js exist.
- AGENTS.md has ## graphify section (created if absent).
- graphify-out/graph.json exists after extract + cluster-only.
- git status shows only expected new files (Graphify wiring + graphify-out/).
- unittest suite still passes.

## Not in scope

- README edits (user handles).
- Docs/PDFs/image semantic extraction (use --code-only only).
- Commit, push, or branch changes beyond local nisko/docs.

# 7# Build Patch

Status: DRAFT. Plan for branch `nisko/build-patch` (based on `samuel/engineer-3-cli-tui` at `3d2930a`).
Scope: documentation, launch scripts, and setup scripts.

## Verified facts

### Local (Windows, this machine)
- Current branch `nisko/build-patch` at `3d2930a`.
- `src/main.py:43-46` only starts TUI when `--tui` is in argv. Launchers do not pass it, so `.\launch.ps1` always starts CLI.
- `docs/build.md` "Menjalankan aplikasi" section shows only `.\launch.ps1` and plain `python -m src.main`. No `--tui` mention.
- `README.md:86-92` does document `python -m src.main --tui` (added by Engineer 3 branch).
- `docs/engineering-3-summary.md:90` documents it too.

### Fedora (abdul@fedora-server, via Tailscale SSH)
- Path: `/home/abdul/Documents_Unsynced/GitRepos/College/DirectP2P`
- Branch: `samuel/engineer-3-cli-tui`, clean before our changes.
- `setup.sh` and `launch.sh` were mode `640` (`-rw-r-----`), not executable. `chmod +X` (capital X) did nothing because capital X only sets execute on directories or files that already have some execute bit. Fixed with `chmod +x` (lowercase), now `755`.
- Running `. setup.sh` sourced the POSIX `sh` script into fish, causing "Missing end to balance this if statement". Must run `./setup.sh` or `sh setup.sh`.
- `./setup.sh` succeeded: conda env `directp2p` with Python 3.15.2, uv 0.13.15, 15 packages including Textual 8.2.8. `.env-active` = `conda`.
- `./launch.sh` under timeout starts the CLI (shows `>` prompt). Works.
- Tests: 343 total. Ephemeral TCP port collisions cause 1-7 flaky errors on Linux; not setup-related.

## Out of scope

The Linux TUI hang is a TUI/collaborator issue, not part of this patch. Do not investigate or fix it here.

## Items to patch

### A. Setup scripts (`setup.sh`, `setup.ps1`, `setup.bat`)
- `conda env create` fails if env exists. Make idempotent: check env first, use `conda env update -f environment.yml --prune` when present, `create` when absent.
- Ensure scripts work when invoked from repo root and from double-click (Windows).
- Keep `graphify-out/` and `.venv` ignores consistent across platforms.

### B. Launch scripts (`launch.sh`, `launch.ps1`, `launch.bat`)
- Run setup automatically before launching: `launch.sh` calls `setup.sh` once, then proceeds. Same for Windows launchers calling their setup counterparts. Remove the `Run setup first` failure path in favor of auto-setup.
- Add `--no-build` support: `./launch.sh --no-build` skips setup and launches immediately. Useful when the environment is already set up and speed matters. Combine with `--tui` as `./launch.sh --no-build --tui`.
- Add `--tui` support: `./launch.sh --tui` passes `--tui` to `python -m src.main`. Same for `launch.ps1` and `launch.bat`. Default remains CLI.
- Flags are parsed before dispatch; unknown flags print usage and exit 1. Flag order does not matter.
- Idempotent setup is therefore required (item A), since launch now runs it every time unless `--no-build` is passed.
- Do not commit executable-bit changes for `.sh` files. Keep modes as-is for safety. Instead, document that the user must run `chmod +x setup.sh launch.sh` (lowercase `x`, not capital `X`) before running the scripts on Linux.

### C. Documentation
- `docs/build.md`: add `--tui` and `--no-build` launch flags with examples, plus correct environment invocation.
- `docs/build.md`: add Linux notes (run `chmod +x setup.sh launch.sh` with lowercase `x` before first use; run `./script.sh`, do not source with `. script.sh` from fish).
- `README.md`: already documents `--tui`; keep but align wording with build.md.
- `docs/engineering-3-summary.md`: already documents `--tui`; no change needed.

### D. Test flakiness on Linux
- Document that ephemeral TCP ports can collide on Fedora; rerun before diagnosing as a code bug.
- If reproducible, separate issue from this patch.

## Definition of done

- `setup.*` idempotent on rerun.
- `launch.*` runs setup automatically before launch, starts CLI by default and TUI when `--tui` is passed, skips setup with `--no-build`, on Windows and Linux.
- `docs/build.md` documents CLI, TUI, and `--no-build` launch modes, plus the Linux `chmod +x` instruction and `./script.sh` execution note.
- No executable-bit changes committed for `.sh` files.
- `python -m unittest discover -s tests -v` passes (allowing for known ephemeral-port reruns).

## Constraints

- No commit or push unless explicitly requested.
- Work on `nisko/build-patch` only.
- Do not modify `main` or other branches.
- Keep private context files out of public docs.

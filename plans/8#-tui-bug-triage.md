# 8# TUI Bug Triage

Status: DRAFT. Branch: `nisko/build-patch`, updated from `origin/main` at `ae42afb` through signed merge commit `acca3fe`.

Scope: identify which reported bugs are already fixed by PR #9 (`fix/tui-critical-bugs`) and PR #10 (`fix/tui-responsive-layout`), and list only the remaining work. No product-code changes until clearance.

## Merge note

The merge produced conflicts in `README.md` and `docs/README.md`. Both were resolved by keeping TUI as the default mode, `--cli` as the opt-in, and the `DD-MM-YYYY` receive-folder name from `main`.

## Bug identification

### 1. Cancel (X) showed "No active transfer" during an outgoing transfer

Status: fixed in PR #9, needs regression proof.

Evidence:
- `src/app.py:926-952`: `cancel_transfer()` handles `incoming` and `outgoing`. For outgoing it sets `self._outgoing_cancel` instead of returning `False`.
- `src/app.py:1090`: the send worker creates `_outgoing_cancel` before running the sender.
- `src/tui/app.py:963-967`: `action_cancel()` writes `cancelled` when the application accepts the cancel.
- The screenshot showing `no active incoming transfer` came from the older code before this path existed.

Remaining check: add or locate a test that starts an outgoing transfer and asserts `cancel_transfer()` returns `True` and sets the event. If a test already exists, record its path and skip code changes.

### 2. Receive-folder name should be DD-MM-YYYY

Status: fixed in PR #9.

Evidence:
- `src/transfer/receiver.py:297-300`: `_next_session_dir()` now uses `%d-%m-%Y`.
- `README.md:45` and `docs/README.md` now describe `~/Downloads/DirectP2P/<DD-MM-YYYY>/`.
- `src/default_paths.py:66-67`: native Downloads folder is resolved per platform.

Remaining ambiguity: the request mentioned a timeout or removing the timestamp. The implemented name is date only with a numeric suffix for collisions. Confirm whether the user wants time included. If date only is acceptable, no code change.

### 3. Destination should be editable to avoid "no display name" in headless mode

Status: partially fixed.

Evidence:
- `src/tui/app.py:525-528`: destination is an `Input`, not a read-only `Static`.
- `src/tui/app.py:595-606`: submitting the input calls `application.set_receive_dir(path)` directly.
- `src/tui/app.py:608-616`: the `Change Folder` button still calls `_choose_destination()`, which uses `tkinter` in `src/picker.py:14-24`.

Remaining issue: typing a path works in headless mode, but pressing `Change Folder` still opens tkinter and can produce `no display name and no $DISPLAY`. Proposed fix: guard the picker on Linux when neither `DISPLAY` nor `WAYLAND_DISPLAY` is set, show a notification telling the user to type the path, and catch `TclError` with the same message.

### 4. Accept and Reject buttons must be pinned and spaced for many-file offers

Status: fixed in PR #9 and #10.

Evidence:
- `src/tui/app.py:107-119`: `Horizontal` with Accept and Reject is composed before `VerticalScroll`, so buttons stay above the scrolling list.
- `src/tui/app.py:1120-1131`: `.offer-actions` uses full width, `margin-bottom: 1`, and each button has `margin-right: 1`.
- `src/tui/app.py:1133-1137`: `#offer-scroll` owns the remaining height.

Remaining check: verify an existing TUI test asserts button order or that the offer dialog uses `VerticalScroll`. No code change unless a test gap is found.

### 5. More than 10 or 30 files made the receiver unusable

Status: partially fixed.

Evidence:
- `src/tui/app.py:114-117`: the offer summary now lives in `VerticalScroll`, so the dialog no longer grows past the screen.
- `src/tui/app.py:100-106`: the summary still builds one line for every file. At 30 files it scrolls; at much larger counts the Static content is still large.

Proposed improvement: cap the offer summary at the first 20 names, then append `... and N more`, matching the send-preview behaviour at `src/tui/app.py:234-236` and `268-270`. Add one test for an offer with more than 20 files. This prevents very long Static content without hiding the true file count.

### 6. Recursive folder send showed no file preview

Status: fixed in PR #9.

Evidence:
- `src/tui/app.py:239-270`: a single directory now calls `preview_folder` and renders file names, directory count, size, and warnings.
- `src/app.py:439-476`: `preview_folder()` uses `scan_folder()` and returns `files` as relative paths.
- `src/transfer/folder_scan.py:73-101`: `os.walk` collects regular files via `filenames`, then stores `ScannedFile` entries. The old symptom of scanning folders only is gone.

Remaining check: confirm `tests/test_tui.py` includes the folder-preview assertions added in PR #9. No code change unless the test is missing.

## Proposed remaining work

1. Add a regression test for outgoing cancel. Code only if the test fails.
2. Guard the headless folder picker and improve the error notification.
3. Cap the offer-summary file list at 20 entries with a count for the rest, plus a test.
4. Confirm the folder-preview test exists and passes.
5. Ask the user to confirm that DD-MM-YYYY without time is the wanted folder name.

## Constraints

- Work only on `nisko/build-patch`. Merge into `nisko/build-patch-pr` only after clearance.
- All commits must be signed.
- No changes to `main` or other branches.
- Keep documentation style consistent with `no-ai-slop`: Bahasa Indonesia, no em dashes, concrete file paths and line numbers.

# Developer Setup

DirectP2P targets Python 3.15.2, the latest stable release available in conda. The minimum is Python 3.11, since Anaconda stopped building new 3.10 packages on the `defaults` channel after October 2026. Use 3.14.7 only if a package has no wheel for 3.15.

One rule: never install into or run from the system Python. Pick one path below and stay on it.

## Setup script

Run one script from the repo root. It creates the environment, installs dependencies with uv, verifies the interpreter, and records the choice in `.env-active`.

```powershell
.\setup.ps1
```
```sh
./setup.sh
```

Windows users who prefer a double-click can run `setup.bat`. Then launch with `launch.ps1`, `launch.bat`, or `launch.sh`.

## Manual steps, with conda

```sh
conda env create -f environment.yml
conda activate directp2p
uv pip install -r requirements.txt
```

The env name is `directp2p`, pinned in `environment.yml`. `uv pip install` targets the active `CONDA_PREFIX`, so nothing lands in the base env.

## Manual steps, without conda

Create `.venv` in the repo root so the environment lives with the checkout. Pick the interpreter you actually want, for example `py -3.15 -m venv .venv` on Windows.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```
```sh
python3 -m venv .venv
. .venv/bin/activate
```

Then install with uv:

```sh
uv pip install -r requirements.txt
```

If uv is missing, install it once into the active env with `python -m pip install uv`, then use uv for everything after that. Plain `pip install` is a fallback, not the default.

`.venv` and `.env-active` are gitignored. Never commit them.

## Verify

Run this from the repo root after setup:

```sh
python --version
python -c "import sys, textual, psutil, rich; print(sys.prefix)"
```

The printed prefix must point at `directp2p` or `.venv`. If it points at a system path, the environment is not active, so stop and fix that before running the app.

## Troubleshooting

PowerShell blocks script activation: run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` once in that terminal.

`conda` is not found inside a plain `sh`: conda may not be initialized in non-interactive shells. Use the Windows setup script, or source the conda hook from `conda info --base` first.

`src/main.py` bootstraps `Application`, starts discovery plus the TCP listener, and runs the text CLI; `Ctrl+C` or `quit` shuts it down.

## Spec

Read `docs/DirectP2P-MVP-v4.md` for the agreed protocol and transfer rules before writing code.

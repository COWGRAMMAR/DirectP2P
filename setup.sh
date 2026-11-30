#!/usr/bin/env sh
set -eu

if command -v conda >/dev/null 2>&1; then
    conda env create -f environment.yml
    conda run -n directp2p python -m pip install uv
    conda run -n directp2p uv pip install -r requirements.txt
    conda run -n directp2p python -c "import sys, textual, psutil, rich; print(sys.prefix)"
    printf 'conda\n' > .env-active
else
    python3 -m venv .venv
    . .venv/bin/activate
    python -m pip install uv
    uv pip install -r requirements.txt
    python -c "import sys, textual, psutil, rich; print(sys.prefix)"
    printf 'venv\n' > .env-active
fi

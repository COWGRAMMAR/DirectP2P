#!/usr/bin/env sh
set -eu

if command -v conda >/dev/null 2>&1; then
    if ! conda env list --json | grep -q '"[^"]*/directp2p"'; then
        conda env create -f environment.yml
    fi
    conda run -n directp2p python -m pip install uv
    conda run -n directp2p uv pip install -r requirements.txt
    conda run -n directp2p python -c "import sys, textual, psutil, rich; print(sys.prefix)"
    printf 'conda\n' > .env-active
else
    if [ ! -x .venv/bin/python ]; then
        python3 -m venv .venv
    fi
    .venv/bin/python -m pip install uv
    .venv/bin/python -m uv pip install -r requirements.txt
    .venv/bin/python -c "import sys, textual, psutil, rich; print(sys.prefix)"
    printf 'venv\n' > .env-active
fi

echo "Env is ready. Run ./launch.sh to start."

#!/usr/bin/env sh
set -eu

if [ ! -f .env-active ]; then
    echo "Run setup first" >&2
    exit 1
fi

kind=$(cat .env-active)
case "$kind" in
    conda) conda run -n directp2p python -m src.main ;;
    venv) . .venv/bin/activate; python -m src.main ;;
    *) echo "Unknown env marker: $kind" >&2; exit 1 ;;
esac

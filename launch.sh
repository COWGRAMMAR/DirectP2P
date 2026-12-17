#!/usr/bin/env sh
set -eu

cd "$(dirname "$0")"

help() {
    cat <<'EOF'
Usage: ./launch.sh [options]

Options:
  --help       Show this help and exit.
  --cli        Start the interactive CLI instead of the TUI.
  --tui        Alias for the default TUI mode.
  --no-setup   Skip running setup before launch.

Examples:
  ./launch.sh
  ./launch.sh --cli
  ./launch.sh --cli --no-setup
EOF
}

cli=0
no_setup=0
for arg in "$@"; do
    case "$arg" in
        -h|--help) help; exit 0 ;;
        --cli) cli=1 ;;
        --tui) ;;
        --no-setup) no_setup=1 ;;
        *) echo "Unknown option: $arg" >&2; help >&2; exit 1 ;;
    esac
done

env_ok() {
    case "$1" in
        conda) conda env list --json | grep -q '"[^"]*/directp2p"' ;;
        venv) [ -x .venv/bin/python ] ;;
        *) return 1 ;;
    esac
}

if [ "$no_setup" -eq 0 ]; then
    sh ./setup.sh
fi

if [ ! -f .env-active ]; then
    echo "Environment marker missing. Run ./setup.sh once." >&2
    exit 1
fi

kind=$(cat .env-active)
if ! env_ok "$kind"; then
    if [ "$no_setup" -eq 1 ]; then
        echo "Environment '$kind' is missing. Run ./setup.sh once." >&2
        exit 1
    fi
    sh ./setup.sh
    kind=$(cat .env-active)
    if ! env_ok "$kind"; then
        echo "Environment '$kind' is still missing after setup." >&2
        exit 1
    fi
fi

if [ "$cli" -eq 1 ]; then
    case "$kind" in
        conda) exec conda run -n directp2p python -m src.main --cli ;;
        venv) exec .venv/bin/python -m src.main --cli ;;
    esac
else
    case "$kind" in
        conda) exec conda run -n directp2p python -m src.main ;;
        venv) exec .venv/bin/python -m src.main ;;
    esac
fi

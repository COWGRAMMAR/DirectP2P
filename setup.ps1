$ErrorActionPreference = 'Stop'

if (Get-Command conda -ErrorAction SilentlyContinue) {
    conda env create -f environment.yml
    conda run -n directp2p python -m pip install uv
    conda run -n directp2p uv pip install -r requirements.txt
    conda run -n directp2p python -c "import sys, textual, psutil, rich; print(sys.prefix)"
    Set-Content -Path .env-active -Value 'conda'
} else {
    python -m venv .venv
    . .\.venv\Scripts\Activate.ps1
    python -m pip install uv
    uv pip install -r requirements.txt
    python -c "import sys, textual, psutil, rich; print(sys.prefix)"
    Set-Content -Path .env-active -Value 'venv'
}

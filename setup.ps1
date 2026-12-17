$ErrorActionPreference = 'Stop'

if (Get-Command conda -ErrorAction SilentlyContinue) {
    $exists = conda env list | Where-Object { $_ -match '(^|\s)directp2p(\s|$)' }
    if (-not $exists) {
        conda env create -f environment.yml
    }
    conda run -n directp2p python -m pip install uv
    conda run -n directp2p uv pip install -r requirements.txt
    conda run -n directp2p python -c "import sys, textual, psutil, rich; print(sys.prefix)"
    Set-Content -Path .env-active -Value 'conda'
} else {
    if (-not (Test-Path .venv\Scripts\python.exe)) {
        python -m venv .venv
    }
    & .venv\Scripts\python.exe -m pip install uv
    & .venv\Scripts\python.exe -m uv pip install -r requirements.txt
    & .venv\Scripts\python.exe -c "import sys, textual, psutil, rich; print(sys.prefix)"
    Set-Content -Path .env-active -Value 'venv'
}

Write-Host 'Env is ready. Run .\launch.ps1 to start.'

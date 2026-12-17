$ErrorActionPreference = 'Stop'

if (Get-Command conda -ErrorAction SilentlyContinue) {
    conda run -n directp2p pyinstaller --onefile --noconfirm --name DirectP2P --paths . src\main.py
} else {
    if (-not (Test-Path .venv\Scripts\python.exe)) {
        Write-Error "No directp2p conda env and no .venv. Run .\setup.ps1 first."
        exit 1
    }
    & .venv\Scripts\python.exe -m PyInstaller --onefile --noconfirm --name DirectP2P --paths . src\main.py
}

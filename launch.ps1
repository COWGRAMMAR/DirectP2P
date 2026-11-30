if (-not (Test-Path .env-active)) {
    Write-Error 'Run setup first'
    exit 1
}

$kind = (Get-Content .env-active).Trim()
if ($kind -eq 'conda') {
    conda run -n directp2p python -m src.main
} elseif ($kind -eq 'venv') {
    . .\.venv\Scripts\Activate.ps1
    python -m src.main
} else {
    Write-Error "Unknown env marker: $kind"
    exit 1
}

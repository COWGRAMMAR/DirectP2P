param(
    [switch]$Help,
    [switch]$Cli,
    [switch]$Tui,
    [switch]$NoSetup,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Flags
)

Set-Location -Path $PSScriptRoot

function Show-Help {
    @"
Usage: .\launch.ps1 [options]

Options:
  -Help        Show this help and exit.
  -Cli         Start the interactive CLI instead of the TUI.
  -Tui         Alias for the default TUI mode.
  -NoSetup     Skip running setup before launch.

Examples:
  .\launch.ps1
  .\launch.ps1 -Cli
  .\launch.ps1 -Cli -NoSetup
"@
}

$cli = [bool]$Cli
$noSetup = [bool]$NoSetup
if ($Help) { Show-Help; exit 0 }
foreach ($flag in $Flags) {
    switch -Regex ($flag) {
        '^--?help$' { Show-Help; exit 0 }
        '^--?cli$' { $cli = $true }
        '^--?tui$' { }
        '^--?no-setup$' { $noSetup = $true }
        default { Write-Host "Unknown option: $flag"; Show-Help; exit 1 }
    }
}

function Test-Env {
    param($kind)
    if ($kind -eq 'conda') {
        $envs = conda env list | Where-Object { $_ -match '(^|\s)directp2p(\s|$)' }
        return [bool]$envs
    }
    if ($kind -eq 'venv') {
        return (Test-Path .venv\Scripts\python.exe)
    }
    return $false
}

if (-not $noSetup) {
    & .\setup.ps1
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

if (-not (Test-Path .env-active)) {
    Write-Error "Environment marker missing. Run .\setup.ps1 once."
    exit 1
}

$kind = (Get-Content .env-active).Trim()
if (-not (Test-Env $kind)) {
    if ($noSetup) {
        Write-Error "Environment '$kind' is missing. Run .\setup.ps1 once."
        exit 1
    }
    & .\setup.ps1
    $kind = (Get-Content .env-active).Trim()
    if (-not (Test-Env $kind)) {
        Write-Error "Environment '$kind' is still missing after setup."
        exit 1
    }
}

$extra = @()
if ($cli) { $extra += '--cli' }

if ($kind -eq 'conda') {
    (& conda shell.powershell hook) | Out-String | Invoke-Expression
    conda activate directp2p
    if (-not $?) { Write-Error "Failed to activate conda env directp2p"; exit 1 }
    $active = conda env list | Where-Object { $_ -match '\*' -and $_ -match 'directp2p' }
    if (-not $active) { Write-Error "Conda env directp2p is not active"; exit 1 }
    & python -m src.main @extra
} else {
    & .venv\Scripts\python.exe -m src.main @extra
}

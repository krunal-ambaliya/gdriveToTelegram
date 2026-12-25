$ErrorActionPreference = "Stop"

Write-Host "Installing Drive2Telegram..." -ForegroundColor Cyan

$pythonCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $pythonCmd) {
    $pythonCmd = Get-Command py -ErrorAction SilentlyContinue
}
if (-not $pythonCmd) {
    Write-Host "ERROR: Python 3.12+ was not found. Install it from https://www.python.org/downloads/ and re-run." -ForegroundColor Red
    exit 1
}

$versionOut = & $pythonCmd.Source -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
$parts = $versionOut.Split(".")
if ([int]$parts[0] -lt 3 -or ([int]$parts[0] -eq 3 -and [int]$parts[1] -lt 12)) {
    Write-Host "ERROR: Python 3.12+ is required (found $versionOut)." -ForegroundColor Red
    exit 1
}

& $pythonCmd.Source -m venv .venv
if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: Failed to create virtual environment." -ForegroundColor Red
    exit 1
}

.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: Dependency installation failed. Check internet connectivity and re-run." -ForegroundColor Red
    exit 1
}

Write-Host "Installation complete! Activate with: .venv\Scripts\Activate.ps1 and run: d2t" -ForegroundColor Green

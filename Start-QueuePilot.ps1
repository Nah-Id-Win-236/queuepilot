param([string]$PostgresBin = '')
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$pythonPath = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) {
    python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Python 3.11 or newer is required.' }
    & $pythonPath -m pip install -e .
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
}
if (-not (Test-Path -LiteralPath '.local/runtime.json')) {
    if (-not $PostgresBin) { throw 'First run: provide -PostgresBin with the path to PostgreSQL binaries.' }
    & $pythonPath -m queuepilot init --pg-bin $PostgresBin
    if ($LASTEXITCODE -ne 0) { throw 'Database initialisation failed.' }
}
& $pythonPath -m queuepilot start

# ArKon / Hermes workspace dev shell.
# Usage: . .\dev.ps1
# The official activate.ps1 re-runs PM and can block on GitHub downloads on this
# network; this launcher reuses the PM-built venv directly.

$root = $PSScriptRoot
$repo = Join-Path $root 'hermes-agent'
$tools = Join-Path $root '.tools'
$runtime = Join-Path $tools 'hermes-runtime'

$venvPython = Get-ChildItem (Join-Path $root '.hermes-dev\installs\*\environments\*\venv\Scripts\python.exe') -ErrorAction SilentlyContinue |
    Select-Object -First 1
if (-not $venvPython) {
    throw 'No PM venv found under .hermes-dev\installs. Run the PM install first.'
}

$env:PATH = @(
    (Join-Path $tools 'git\cmd'),
    (Join-Path $tools 'uv'),
    (Join-Path $runtime 'node-26.12.1-win32-x64'),
    $venvPython.Directory.FullName,
    $env:PATH
) -join ';'
$env:HERMES_HOME = Join-Path $root '.hermes-dev'
$env:HERMES_RUNTIME_DIR = $runtime
$env:UV_PYTHON_INSTALL_DIR = Join-Path $tools 'python'
$env:UV_CACHE_DIR = Join-Path $tools 'uv-cache'
$env:PYTHONPATH = $repo

function global:hermes {
    & $venvPython.FullName (Join-Path $repo 'hermes') @args
}

Write-Host "ArKon dev environment: $repo" -ForegroundColor Cyan
hermes --version

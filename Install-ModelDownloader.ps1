[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Root = $PSScriptRoot
$Venv = Join-Path $Root 'tools\model-download-venv'
$Python = Join-Path $Venv 'Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    python -m venv $Venv
    if ($LASTEXITCODE -ne 0) { throw 'Failed to create the model downloader venv' }
}
& $Python -m pip install --disable-pip-version-check --progress-bar on -r (Join-Path $Root 'requirements-model-download.txt')
if ($LASTEXITCODE -ne 0) { throw 'Failed to install model downloader dependencies' }
Add-Content -LiteralPath (Join-Path $Root '.agent_history.log') -Encoding UTF8 -Value "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')] [INSTALL] Model downloader runtime"

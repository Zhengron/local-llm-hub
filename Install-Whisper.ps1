[CmdletBinding()]
param([string]$Repository = 'Systran/faster-whisper-small')

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Root = $PSScriptRoot
$Venv = Join-Path $Root 'tools\faster-whisper-venv'
$Python = Join-Path $Venv 'Scripts\python.exe'
$ModelRoot = Join-Path $Root 'models\faster-whisper-small'
$Audit = Join-Path $Root '.agent_history.log'
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    python -m venv $Venv
    if ($LASTEXITCODE -ne 0) { throw 'Failed to create faster-whisper virtual environment' }
}
& $Python -m pip install --progress-bar on -r (Join-Path $Root 'requirements-whisper.txt')
if ($LASTEXITCODE -ne 0) { throw 'Failed to install faster-whisper dependencies' }
New-Item -ItemType Directory -Force -Path $ModelRoot | Out-Null
$env:HF_HOME = Join-Path $Root 'downloads\huggingface'
& $Python -c "from huggingface_hub import snapshot_download; snapshot_download(repo_id='$Repository', local_dir=r'$ModelRoot')"
if ($LASTEXITCODE -ne 0) { throw 'Failed to download faster-whisper model' }
if (-not (Test-Path -LiteralPath (Join-Path $ModelRoot 'model.bin') -PathType Leaf)) { throw 'Faster-Whisper snapshot is incomplete: model.bin is missing' }
$Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
Add-Content -LiteralPath $Audit -Encoding UTF8 -Value "[$Stamp] [INSTALL] Faster-Whisper runtime and $Repository snapshot ready"
[pscustomobject]@{status='ok';model=$Repository;path=$ModelRoot} | ConvertTo-Json

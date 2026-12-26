[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateSet('voxcpm2', 'cosyvoice3', 'all')]
    [string]$Model
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Root = $PSScriptRoot
$Python = Join-Path $Root 'tools\model-download-venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw 'Missing model downloader runtime; run Install-ModelDownloader.ps1 first'
}
Add-Content -LiteralPath (Join-Path $Root '.agent_history.log') -Encoding UTF8 -Value "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')] [DOWNLOAD] TTS model=$Model provider_order=ModelScope,hf-mirror,HuggingFace"
& $Python (Join-Path $Root 'lib\model_download.py') --root $Root --model $Model
if ($LASTEXITCODE -ne 0) { throw "TTS model download failed for $Model" }

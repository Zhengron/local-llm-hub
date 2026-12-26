[CmdletBinding()]
param(
    [ValidateRange(1024, 65535)][int]$Port = 9890,
    [ValidateSet('cuda', 'cpu')][string]$Device = 'cpu',
    [switch]$KeepModelLoaded
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Root = $PSScriptRoot
$Python = Join-Path $Root 'tools\faster-whisper-venv\Scripts\python.exe'
$Model = Join-Path $Root 'models\faster-whisper-small'
$Audit = Join-Path $Root '.agent_history.log'
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw 'Missing Faster-Whisper runtime; run Install-Whisper.ps1' }
if (-not (Test-Path -LiteralPath (Join-Path $Model 'model.bin') -PathType Leaf)) { throw 'Missing Faster-Whisper model; run Install-Whisper.ps1' }
if ($Device -eq 'cuda') {
    $CudaCount = [int](& $Python -c "import ctranslate2; print(ctranslate2.get_cuda_device_count())")
    if ($LASTEXITCODE -ne 0 -or $CudaCount -lt 1) { throw 'CTranslate2 CUDA device is unavailable' }
}
$env:FASTER_WHISPER_PORT = [string]$Port
$env:FASTER_WHISPER_MODEL_PATH = $Model
$env:FASTER_WHISPER_MODEL_ID = 'faster-whisper-small'
$env:FASTER_WHISPER_DEVICE = $Device
$env:FASTER_WHISPER_COMPUTE_TYPE = if ($Device -eq 'cuda') { 'float16' } else { 'int8' }
$env:FASTER_WHISPER_UNLOAD_AFTER_REQUEST = if ($KeepModelLoaded) { '0' } else { '1' }
$ControlRoot = Join-Path $Root 'data\services'
New-Item -ItemType Directory -Force -Path $ControlRoot | Out-Null
$env:FASTER_WHISPER_PID_FILE = Join-Path $ControlRoot 'faster-whisper.runtime.pid'
$env:FASTER_WHISPER_CONTROL_TOKEN = [guid]::NewGuid().ToString('N')
Set-Content -LiteralPath (Join-Path $ControlRoot 'faster-whisper.control-token') -Encoding ASCII -Value $env:FASTER_WHISPER_CONTROL_TOKEN
$Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
Add-Content -LiteralPath $Audit -Encoding UTF8 -Value "[$Stamp] [START] Faster-Whisper on 127.0.0.1:$Port device=$Device"
Set-Location -LiteralPath $Root
& $Python -m uvicorn services.whisper_server:app --host 127.0.0.1 --port $Port
if ($LASTEXITCODE -ne 0) { throw "Faster-Whisper exited with code $LASTEXITCODE" }

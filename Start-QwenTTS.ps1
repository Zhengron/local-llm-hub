param(
    [ValidateRange(1, 65535)]
    [int]$Port = 9880,
    [string]$ModelPath = "$PSScriptRoot\models\qwen3-tts\Qwen3-TTS-12Hz-1___7B-CustomVoice",
    [switch]$AllowCpuFallback,
    [switch]$KeepModelLoaded,
    [switch]$DisableWebUI
)
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Set-Location -LiteralPath $PSScriptRoot
if (-not (Test-Path -LiteralPath $ModelPath)) { throw "Qwen3-TTS model not found: $ModelPath" }
$python = Join-Path (Get-Location) "tools\qwen3-tts-venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) { throw "Missing tools\qwen3-tts-venv" }
$env:QWEN_TTS_MODEL_PATH = (Resolve-Path -LiteralPath $ModelPath).Path
$cuda = [string](& $python -c "import torch; print(torch.cuda.is_available())")
if ($LASTEXITCODE -ne 0) { throw "Failed to inspect the Qwen3-TTS PyTorch runtime" }
if ($cuda.Trim() -ne "True" -and -not $AllowCpuFallback) {
    throw "CUDA is unavailable in the Qwen3-TTS runtime. Run Install-QwenTTS.ps1 or pass -AllowCpuFallback explicitly."
}
$env:QWEN_TTS_DEVICE = if ($cuda.Trim() -eq "True") { "cuda" } else { "cpu" }
$env:QWEN_TTS_UNLOAD_AFTER_REQUEST = if ($KeepModelLoaded) { "0" } else { "1" }
$env:QWEN_TTS_ENABLE_WEBUI = if ($DisableWebUI) { "0" } else { "1" }
$dataRoot = Join-Path (Get-Location) "data\services"
New-Item -ItemType Directory -Force -Path $dataRoot | Out-Null
$env:QWEN_TTS_PID_FILE = Join-Path $dataRoot "qwen3-tts.runtime.pid"
$env:QWEN_TTS_CONTROL_TOKEN = [guid]::NewGuid().ToString('N')
Set-Content -LiteralPath (Join-Path $dataRoot 'qwen3-tts.control-token') -Encoding ASCII -Value $env:QWEN_TTS_CONTROL_TOKEN
Write-Host "Starting Qwen3-TTS device=$($env:QWEN_TTS_DEVICE) unload_after_request=$($env:QWEN_TTS_UNLOAD_AFTER_REQUEST) webui=$($env:QWEN_TTS_ENABLE_WEBUI) port=$Port"
Add-Content -LiteralPath (Join-Path (Get-Location) '.agent_history.log') -Encoding UTF8 -Value "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')] [START] Qwen3-TTS on 127.0.0.1:$Port"
& $python -m uvicorn services.qwen3_tts_server:app --host 127.0.0.1 --port $Port
if ($LASTEXITCODE -ne 0) { throw "Qwen3-TTS service exited with code $LASTEXITCODE" }

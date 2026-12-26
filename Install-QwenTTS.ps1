param([switch]$SkipDependencies)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$root = (Resolve-Path -LiteralPath $PSScriptRoot).Path
Set-Location -LiteralPath $root
$python = Join-Path $root "tools\qwen3-tts-venv\Scripts\python.exe"

if (-not $SkipDependencies) {
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
        python -m venv (Join-Path $root "tools\qwen3-tts-venv")
        if ($LASTEXITCODE -ne 0) { throw "Failed to create tools\qwen3-tts-venv" }
    }
    & $python -m pip install --progress-bar on -r (Join-Path $root "requirements-qwen3-tts.txt")
    if ($LASTEXITCODE -ne 0) { throw "TTS dependency installation failed" }
}

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "Missing tools\qwen3-tts-venv"
}
$runtime = & $python -c "import json, torch, torchaudio; print(json.dumps({'torch': torch.__version__, 'torchaudio': torchaudio.__version__, 'cuda_runtime': torch.version.cuda, 'cuda': torch.cuda.is_available(), 'device': torch.cuda.get_device_name(0) if torch.cuda.is_available() else None}))"
if ($LASTEXITCODE -ne 0) { throw "Failed to inspect the TTS runtime" }
$details = $runtime | ConvertFrom-Json
if (-not $details.cuda) {
    throw "CUDA is unavailable in the Qwen3-TTS runtime; verify the NVIDIA driver and requirements-qwen3-tts.txt installation"
}

Add-Content -LiteralPath (Join-Path $root ".agent_history.log") -Encoding UTF8 -Value "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')] [INSTALL] Qwen3-TTS CUDA runtime ready: torch=$($details.torch), cuda=$($details.cuda_runtime), device=$($details.device)"
$details | ConvertTo-Json

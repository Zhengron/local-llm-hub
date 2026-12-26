param(
    [ValidateRange(1, 65535)]
    [int]$Port = 7861,
    [ValidateNotNullOrEmpty()]
    [string]$ModelId = "stabilityai/sd-turbo",
    [switch]$DisableCpuOffload
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$root = (Resolve-Path -LiteralPath $PSScriptRoot).Path
Set-Location -LiteralPath $root
$python = Join-Path $root "tools\sd-turbo-venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "Image environment not found. Run Install-SDTurbo.ps1 first."
}
$env:IMAGE_PORT = [string]$Port
$env:IMAGE_MODEL_ID = $ModelId
$localModel = Join-Path $root "models\sd-turbo"
if (Test-Path -LiteralPath (Join-Path $localModel "model_index.json") -PathType Leaf) {
    $env:IMAGE_MODEL_PATH = $localModel
}
$env:IMAGE_CPU_OFFLOAD = if ($DisableCpuOffload) { "0" } else { "1" }
$env:HF_HOME = Join-Path $root "downloads\huggingface"
if ([string]::IsNullOrWhiteSpace($env:HF_ENDPOINT)) {
    $env:HF_ENDPOINT = "https://hf-mirror.com"
}
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = "1"
Write-Host "Starting local image service model=$ModelId port=$Port cpu_offload=$($env:IMAGE_CPU_OFFLOAD)"
Add-Content -LiteralPath (Join-Path $root '.agent_history.log') -Encoding UTF8 -Value "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')] [START] SD-Turbo on 127.0.0.1:$Port"
& $python (Join-Path $root "services\image_server.py")
if ($LASTEXITCODE -ne 0) {
    throw "Image service exited with code $LASTEXITCODE"
}

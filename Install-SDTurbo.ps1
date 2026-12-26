param(
    [string]$Mirror = "https://hf-mirror.com",
    [switch]$SkipDependencies
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$root = (Resolve-Path -LiteralPath $PSScriptRoot).Path
Set-Location -LiteralPath $root
$python = Join-Path $root "tools\sd-turbo-venv\Scripts\python.exe"
if (-not $SkipDependencies) {
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
        python -m venv (Join-Path $root "tools\sd-turbo-venv")
        if ($LASTEXITCODE -ne 0) { throw "Failed to create tools\sd-turbo-venv" }
    }
    & $python -m pip install --progress-bar on -r (Join-Path $root "requirements-sd-turbo.txt")
    if ($LASTEXITCODE -ne 0) { throw "Image dependency installation failed" }
}

$files = @(
    "model_index.json",
    "scheduler/scheduler_config.json",
    "text_encoder/config.json",
    "text_encoder/model.fp16.safetensors",
    "tokenizer/merges.txt",
    "tokenizer/special_tokens_map.json",
    "tokenizer/tokenizer_config.json",
    "tokenizer/vocab.json",
    "unet/config.json",
    "unet/diffusion_pytorch_model.fp16.safetensors",
    "vae/config.json",
    "vae/diffusion_pytorch_model.fp16.safetensors"
)
$modelRoot = Join-Path $root "models\sd-turbo"
New-Item -ItemType Directory -Force -Path $modelRoot | Out-Null
foreach ($file in $files) {
    $target = Join-Path $modelRoot ($file -replace "/", "\")
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $target) | Out-Null
    if ((Test-Path -LiteralPath $target -PathType Leaf) -and (Get-Item -LiteralPath $target).Length -gt 0) {
        Write-Host "[cached] $file"
        continue
    }
    $partial = "$target.part"
    Write-Host "[download] $file"
    curl.exe -L --fail --progress-bar -C - "$Mirror/stabilityai/sd-turbo/resolve/main/${file}?download=true" -o $partial
    if ($LASTEXITCODE -ne 0) { throw "Failed to download $file" }
    Move-Item -Force -LiteralPath $partial -Destination $target
}

$summary = Get-ChildItem -LiteralPath $modelRoot -Recurse -File | Measure-Object -Property Length -Sum
if ($summary.Count -ne $files.Count -or $summary.Sum -lt 2500000000) {
    throw "SD-Turbo snapshot is incomplete: files=$($summary.Count), bytes=$($summary.Sum)"
}
Add-Content -LiteralPath (Join-Path $root ".agent_history.log") -Encoding UTF8 -Value "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')] [INSTALL] SD-Turbo runtime ready: files=$($summary.Count), bytes=$($summary.Sum)"
[pscustomobject]@{ status = "ok"; model = "stabilityai/sd-turbo"; files = $summary.Count; bytes = $summary.Sum } | ConvertTo-Json

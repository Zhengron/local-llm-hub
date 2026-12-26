[CmdletBinding()]
param(
    [ValidateRange(1024, 65535)]
    [int]$Port = 8188,

    [ValidateRange(0.25, 8.0)]
    [double]$ReserveVramGiB = 1.0,

    [switch]$SkipModelCheck,

    [switch]$EnableH3Pdd = ($env:LOCAL_LLM_H3_PDD -eq '1')
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$ProjectRoot = $PSScriptRoot
$ComfyRoot = Join-Path $ProjectRoot 'tools\ComfyUI'
$Python = Join-Path $ComfyRoot '.venv\Scripts\python.exe'
$Main = Join-Path $ComfyRoot 'main.py'
$ModelConfig = Join-Path $ProjectRoot 'ComfyUI-Extra-Model-Paths.yaml'
$OutputDirectory = Join-Path $ProjectRoot 'outputs\comfyui'
$InputDirectory = Join-Path $ProjectRoot 'inputs\comfyui'
$TempDirectory = Join-Path $ProjectRoot 'temp\comfyui'
$UserDirectory = Join-Path $ProjectRoot 'data\comfyui-user'
$AuditPath = Join-Path $ProjectRoot '.agent_history.log'

foreach ($RequiredFile in @($Python, $Main, $ModelConfig)) {
    if (-not (Test-Path -LiteralPath $RequiredFile -PathType Leaf)) {
        throw "Required ComfyUI file is missing: $RequiredFile"
    }
}

if (-not $SkipModelCheck) {
    $RequiredModels = @(
        'models\z-image\diffusion_models\z_image_turbo_int8_convrot.safetensors',
        'models\z-image\text_encoders\qwen_3_4b_fp8_mixed.safetensors',
        'models\z-image\vae\ae.safetensors'
    )
    foreach ($RelativePath in $RequiredModels) {
        $ModelPath = Join-Path $ProjectRoot $RelativePath
        if (-not (Test-Path -LiteralPath $ModelPath -PathType Leaf)) {
            throw "Required Z-Image model is missing: $ModelPath. Run .\Download-Models.ps1 -Group ZImage first."
        }
    }
}

$ExistingListener = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue
if ($ExistingListener) {
    throw "Port $Port is already in use by PID $($ExistingListener[0].OwningProcess)."
}

foreach ($Directory in @($OutputDirectory, $InputDirectory, $TempDirectory, $UserDirectory)) {
    New-Item -ItemType Directory -Force -Path $Directory | Out-Null
}

$Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
Add-Content -LiteralPath $AuditPath -Encoding UTF8 -Value "[$Stamp] [START] ComfyUI 0.34.0 on http://127.0.0.1:$Port with shared Z-Image/MiniMax H3 paths"

$Arguments = @(
    $Main,
    '--listen', '127.0.0.1',
    '--port', $Port,
    '--extra-model-paths-config', $ModelConfig,
    '--output-directory', $OutputDirectory,
    '--input-directory', $InputDirectory,
    '--temp-directory', $TempDirectory,
    '--user-directory', $UserDirectory,
    '--reserve-vram', $ReserveVramGiB,
    '--preview-method', 'none',
    '--disable-api-nodes',
    '--disable-all-custom-nodes',
    '--disable-auto-launch'
)

Write-Host "[READY] ComfyUI Web: http://127.0.0.1:$Port"
if ($EnableH3Pdd) {
    $PddConfig = Join-Path $ProjectRoot 'H3Pdd-Extra-Model-Paths.yaml'
    $PddNode = Join-Path $ComfyRoot 'custom_nodes\ComfyUI-MiniMax-H3-PDD-Acc\nodes.py'
    if (-not (Test-Path -LiteralPath $PddConfig) -or -not (Test-Path -LiteralPath $PddNode)) {
        throw 'H3 PDD opt-in requires the reviewed node and model-path config.'
    }
    $Arguments += @('--whitelist-custom-nodes', 'ComfyUI-MiniMax-H3-PDD-Acc', '--extra-model-paths-config', $PddConfig)
    Add-Content -LiteralPath $AuditPath -Value "[$(Get-Date -Format o)] [H3-PDD] Explicit experimental opt-in; only pinned PDD node whitelisted"
}
& $Python @Arguments
exit $LASTEXITCODE

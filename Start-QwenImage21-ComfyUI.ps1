[CmdletBinding()]
param(
    [ValidateRange(1024, 65535)]
    [int]$Port = 8191,

    [ValidateRange(0.25, 8.0)]
    [double]$ReserveVramGiB = 1.0,

    [ValidateRange(1024, 65535)]
    [int]$ControlPort = 18191,

    [switch]$SkipModelCheck
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$ProjectRoot = $PSScriptRoot
$ComfyRoot = Join-Path $ProjectRoot 'tools\ComfyUI-Qwen21'
$Python = Join-Path $ComfyRoot '.venv\Scripts\python.exe'
$Main = Join-Path $ComfyRoot 'main.py'
$ModelConfig = Join-Path $ProjectRoot 'QwenImage21-Extra-Model-Paths.yaml'
$OutputDirectory = Join-Path $ProjectRoot 'outputs\qwen-image-2.1'
$InputDirectory = Join-Path $ProjectRoot 'inputs\qwen-image-2.1'
$TempDirectory = Join-Path $ProjectRoot 'temp\comfyui-qwen21'
$UserDirectory = Join-Path $ProjectRoot 'data\comfyui-qwen21-user'
$AuditPath = Join-Path $ProjectRoot '.agent_history.log'
$RuntimePidPath = Join-Path $ProjectRoot 'data\services\qwen-image-2-1.runtime.pid'
$ControlTokenPath = Join-Path $ProjectRoot 'data\services\qwen-image-2-1.control-token'
$RuntimeWrapper = Join-Path $ProjectRoot 'services\comfyui_runtime.py'

foreach ($RequiredFile in @($Python, $Main, $ModelConfig, $RuntimeWrapper)) {
    if (-not (Test-Path -LiteralPath $RequiredFile -PathType Leaf)) {
        throw "Required Qwen-Image ComfyUI file is missing: $RequiredFile"
    }
}

if (-not $SkipModelCheck) {
    $RequiredModels = @(
        'models\qwen-image-2.1\diffusion_models\qwen-image-2.1-Q4_K_M.gguf',
        'models\qwen-image-2.1\text_encoders\qwen3vl_8b_int8_convrot.safetensors',
        'models\qwen-image-2.1\vae\qwen_image_2.1_vae_bf16.safetensors'
    )
    foreach ($RelativePath in $RequiredModels) {
        $ModelPath = Join-Path $ProjectRoot $RelativePath
        if (-not (Test-Path -LiteralPath $ModelPath -PathType Leaf)) {
            throw "Required Qwen-Image 2.1 model is missing: $ModelPath. Run .\Download-Models.ps1 -Group QwenImage21 first."
        }
    }
}

foreach ($RequiredPort in @($Port, $ControlPort)) {
    $ExistingListener = Get-NetTCPConnection -State Listen -LocalPort $RequiredPort -ErrorAction SilentlyContinue
    if ($ExistingListener) {
        throw "Port $RequiredPort is already in use by PID $($ExistingListener[0].OwningProcess)."
    }
}

foreach ($Directory in @($OutputDirectory, $InputDirectory, $TempDirectory, $UserDirectory)) {
    New-Item -ItemType Directory -Force -Path $Directory | Out-Null
}

$Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
Add-Content -LiteralPath $AuditPath -Encoding UTF8 -Value "[$Stamp] [START] ComfyUI 0.37.0 for Qwen-Image 2.1 on http://127.0.0.1:$Port"

$Arguments = @(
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
    '--disable-auto-launch'
)

Write-Host "[READY] Qwen-Image 2.1 ComfyUI: http://127.0.0.1:$Port"
$ControlToken = [guid]::NewGuid().ToString('N')
Set-Content -LiteralPath $ControlTokenPath -Encoding ASCII -Value $ControlToken
$PreviousControlToken = [Environment]::GetEnvironmentVariable('LOCAL_COMFY_CONTROL_TOKEN', 'Process')
$env:LOCAL_COMFY_CONTROL_TOKEN = $ControlToken
try {
    & $Python $RuntimeWrapper `
        --main $Main `
        --runtime-pid-file $RuntimePidPath `
        --control-host '127.0.0.1' `
        --control-port $ControlPort `
        --service-id 'qwen-image-2-1' `
        @Arguments
    exit $LASTEXITCODE
} finally {
    if ($null -eq $PreviousControlToken) {
        Remove-Item Env:LOCAL_COMFY_CONTROL_TOKEN -ErrorAction SilentlyContinue
    } else {
        $env:LOCAL_COMFY_CONTROL_TOKEN = $PreviousControlToken
    }
    foreach ($OwnedPath in @($RuntimePidPath, $ControlTokenPath)) {
        if (Test-Path -LiteralPath $OwnedPath -PathType Leaf) {
            Remove-Item -LiteralPath $OwnedPath -Force
        }
    }
}

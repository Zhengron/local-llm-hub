[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [string]$TargetImage,

    [Parameter(Mandatory)]
    [string]$ReferenceHeadImage,

    [switch]$ConsentConfirmed,

    [string]$Prompt = 'head_swap: start with <image1> as the base image, keeping its body, pose, clothing, lighting, environment, and background. remove the head from <image1> completely and replace it with the head from <image2>, strictly preserving the identity, hair, eye color, nose structure, and visible facial features from <image2>. copy the direction of the eyes, head rotation, and micro expressions from <image1>. keep the edit localized to the head, photorealistic, natural skin texture, sharp details',

    [string]$NegativePrompt = 'body changes, clothing changes, background changes, duplicate face, distorted face, blurry face, plastic skin, text, watermark',

    [ValidateRange(256, 2048)]
    [int]$Width = 1024,

    [ValidateRange(256, 2048)]
    [int]$Height = 1024,

    [ValidateRange(1, 50)]
    [int]$Steps = 25,

    [ValidateRange(0.0, 2.0)]
    [double]$LoraStrength = 1.0,

    [ValidateSet('OfficialInt8', 'Q4KM')]
    [string]$Denoiser = 'OfficialInt8',

    [ValidateRange(-1, 2147483647)]
    [long]$Seed = -1,

    [ValidatePattern('^[A-Za-z0-9_-]+$')]
    [string]$FilenamePrefix = 'bfs-head-swap',

    [uri]$BaseUri = 'http://127.0.0.1:8191',

    [ValidateRange(30, 7200)]
    [int]$TimeoutSeconds = 1800
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

function Resolve-FaceSwapImage([string]$Path, [string]$Role) {
    if ([string]::IsNullOrWhiteSpace($Path)) {
        throw "$Role image path cannot be empty."
    }
    $Resolved = Resolve-Path -LiteralPath $Path -ErrorAction Stop
    if (-not (Test-Path -LiteralPath $Resolved.Path -PathType Leaf)) {
        throw "$Role image must be a file: $Path"
    }
    $Extension = [System.IO.Path]::GetExtension($Resolved.Path).ToLowerInvariant()
    if ($Extension -notin @('.png', '.jpg', '.jpeg', '.webp')) {
        throw "$Role image must be PNG, JPEG, or WebP."
    }
    return $Resolved.Path
}

if (-not $ConsentConfirmed) {
    throw 'ConsentConfirmed is required. Use only synthetic images or people who explicitly consented.'
}
if ([string]::IsNullOrWhiteSpace($Prompt)) {
    throw 'Prompt cannot be empty or whitespace.'
}
if (($Width % 32) -ne 0 -or ($Height % 32) -ne 0) {
    throw 'Width and height must both be multiples of 32.'
}
if ($BaseUri.Scheme -ne 'http' -or $BaseUri.Host -notin @('127.0.0.1', 'localhost', '::1')) {
    throw 'BaseUri must be a loopback HTTP address.'
}
if ($Seed -eq -1) {
    $Seed = Get-Random -Minimum 0 -Maximum 2147483647
}

$TargetPath = Resolve-FaceSwapImage -Path $TargetImage -Role 'Target'
$ReferencePath = Resolve-FaceSwapImage -Path $ReferenceHeadImage -Role 'Reference head'
$ProjectRoot = $PSScriptRoot
$WorkflowPath = Join-Path $ProjectRoot 'workflows\bfs-head-swap-qwen21-api.json'
$InputRoot = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot 'inputs\qwen-image-2.1'))
$OutputRoot = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot 'outputs\qwen-image-2.1'))
$AuditPath = Join-Path $ProjectRoot '.agent_history.log'
if (-not (Test-Path -LiteralPath $WorkflowPath -PathType Leaf)) {
    throw "Workflow is missing: $WorkflowPath"
}
$RequiredAssets = @(
    'models\qwen-image-2.1\loras\bfs_head_v1.1_qwen_2.1.safetensors',
    $(if ($Denoiser -eq 'OfficialInt8') {
        'models\qwen-image-2.1\diffusion_models\qwen_image_2.1_int8_convrot.safetensors'
    } else {
        'models\qwen-image-2.1\diffusion_models\qwen-image-2.1-Q4_K_M.gguf'
    })
)
foreach ($RequiredAsset in $RequiredAssets) {
    if (-not (Test-Path -LiteralPath (Join-Path $ProjectRoot $RequiredAsset) -PathType Leaf)) {
        throw "Required BFS asset is missing: $RequiredAsset. Run .\Download-Models.ps1 -Group BFSFaceSwap."
    }
}

$Base = $BaseUri.AbsoluteUri.TrimEnd('/')
try {
    Invoke-RestMethod -Uri "$Base/system_stats" -Method Get -TimeoutSec 10 | Out-Null
} catch {
    throw "Qwen-Image 2.1 ComfyUI is not reachable at $Base. Start it with .\Start-LocalModel.ps1 -Name qwen-image-2-1. $($_.Exception.Message)"
}

New-Item -ItemType Directory -Path $InputRoot -Force | Out-Null
$RunId = [guid]::NewGuid().ToString('N')
$TargetStagedName = "bfs-target-$RunId$([System.IO.Path]::GetExtension($TargetPath).ToLowerInvariant())"
$ReferenceStagedName = "bfs-reference-$RunId$([System.IO.Path]::GetExtension($ReferencePath).ToLowerInvariant())"
$TargetStagedPath = Join-Path $InputRoot $TargetStagedName
$ReferenceStagedPath = Join-Path $InputRoot $ReferenceStagedName

Copy-Item -LiteralPath $TargetPath -Destination $TargetStagedPath
Copy-Item -LiteralPath $ReferencePath -Destination $ReferenceStagedPath

try {
    $Workflow = Get-Content -LiteralPath $WorkflowPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($Denoiser -eq 'Q4KM') {
        $Workflow.'1'.class_type = 'UnetLoaderGGUF'
        $Workflow.'1'.inputs = [pscustomobject]@{unet_name = 'qwen-image-2.1-Q4_K_M.gguf'}
    }
    $Workflow.'2'.inputs.strength_model = $LoraStrength
    $Workflow.'6'.inputs.image = $TargetStagedName
    $Workflow.'7'.inputs.image = $ReferenceStagedName
    $Workflow.'8'.inputs.prompt = $Prompt
    $Workflow.'8'.inputs.negative_prompt = $NegativePrompt
    $Workflow.'8'.inputs.resolution = [Math]::Max($Width, $Height)
    $Workflow.'9'.inputs.seed = $Seed
    $Workflow.'9'.inputs.steps = $Steps
    $Workflow.'11'.inputs.filename_prefix = $FilenamePrefix
    $Workflow.'12'.inputs.width = $Width
    $Workflow.'12'.inputs.height = $Height

    $Body = @{client_id = [guid]::NewGuid().ToString(); prompt = $Workflow} | ConvertTo-Json -Depth 30
    $BodyBytes = [System.Text.Encoding]::UTF8.GetBytes($Body)
    $Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
    Add-Content -LiteralPath $AuditPath -Encoding UTF8 -Value "[$Stamp] [GENERATE] BFS head swap denoiser=$Denoiser, ${Width}x${Height}, steps=$Steps, strength=$LoraStrength, seed=$Seed, consent_confirmed=true"
    $Queued = Invoke-RestMethod -Uri "$Base/prompt" -Method Post -ContentType 'application/json; charset=utf-8' -Body $BodyBytes -TimeoutSec 30
    if (-not $Queued.prompt_id) {
        throw 'ComfyUI did not return a prompt_id.'
    }

    $Deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
    $Entry = $null
    do {
        Start-Sleep -Seconds 2
        $History = Invoke-RestMethod -Uri "$Base/history/$($Queued.prompt_id)" -Method Get -TimeoutSec 30
        $HistoryProperty = $History.PSObject.Properties[$Queued.prompt_id]
        $Entry = if ($null -eq $HistoryProperty) { $null } else { $HistoryProperty.Value }
        if ($null -ne $Entry) {
            if ($Entry.status.status_str -eq 'error') {
                $Messages = $Entry.status.messages | ConvertTo-Json -Depth 10 -Compress
                throw "ComfyUI head swap failed: $Messages"
            }
            if ($Entry.status.completed) {
                break
            }
        }
    } while ([DateTime]::UtcNow -lt $Deadline)

    if ($null -eq $Entry -or -not $Entry.status.completed) {
        throw "Timed out after $TimeoutSeconds seconds waiting for prompt $($Queued.prompt_id)."
    }
    $Images = @($Entry.outputs.'11'.images)
    if ($Images.Count -eq 0) {
        throw 'ComfyUI completed without returning a head-swap image.'
    }
    foreach ($Image in $Images) {
        $RelativePath = if ([string]::IsNullOrEmpty($Image.subfolder)) {$Image.filename} else {Join-Path $Image.subfolder $Image.filename}
        $FullPath = [System.IO.Path]::GetFullPath((Join-Path $OutputRoot $RelativePath))
        if (-not $FullPath.StartsWith($OutputRoot + [System.IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
            throw 'ComfyUI returned an output path outside the project.'
        }
        [pscustomobject]@{PromptId = $Queued.prompt_id; Seed = $Seed; Image = $FullPath}
    }
} finally {
    Remove-Item -LiteralPath $TargetStagedPath -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $ReferenceStagedPath -Force -ErrorAction SilentlyContinue
}

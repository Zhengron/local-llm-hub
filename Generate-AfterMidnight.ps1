[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateNotNullOrEmpty()]
    [string]$Prompt,

    [string]$Output = 'outputs\after-midnight.webm',
    [ValidateRange(128, 1280)]
    [int]$Width = 640,
    [ValidateRange(128, 1280)]
    [int]$Height = 384,
    [ValidateRange(5, 361)]
    [int]$VideoFrames = 53,
    [ValidateRange(1, 30)]
    [int]$Steps = 4,
    [int]$Seed = 11,
    [ValidateRange(0.0, 2.0)]
    [double]$LoraStrength = 1.0,
    [switch]$DisableLora,
    [string]$RefImage,
    [string]$RefVideo,
    [string]$RefAudio
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$ProjectRoot = [System.IO.Path]::GetFullPath($PSScriptRoot)
$CliPath = Join-Path $ProjectRoot 'tools\stable-diffusion.cpp\sd-cli.exe'
$BasePath = Join-Path $ProjectRoot 'models\minimax-h3-ref2va\minimax_h3_ref2va_pruned-Q2_K.gguf'
$ModelRoot = Join-Path $ProjectRoot 'models\minimax-h3'
$TextEncoderPath = Join-Path $ModelRoot 'qwen3vl_32b_minimax_h3-Q2_K_M.gguf'
$VideoVaePath = Join-Path $ModelRoot 'minimax_h3_video_vae_fp16.safetensors'
$AudioVaePath = Join-Path $ModelRoot 'minimax_h3_audio_vae_fp32.safetensors'
$LoraPath = Join-Path $ProjectRoot 'models\minimax-h3-aftermidnight\AfterMidnight_ref2va_h3_sexytime_rank64-v1.2.safetensors'
$AuditPath = Join-Path $ProjectRoot '.agent_history.log'

function Resolve-ContainedPath {
    param([string]$Value, [string]$Label, [switch]$MustExist)
    if ([string]::IsNullOrWhiteSpace($Value)) { return $null }
    $Path = if ([System.IO.Path]::IsPathRooted($Value)) {
        [System.IO.Path]::GetFullPath($Value)
    } else {
        [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot $Value))
    }
    $Prefix = $ProjectRoot.TrimEnd('\') + '\'
    if (-not $Path.StartsWith($Prefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "$Label must remain inside the project directory."
    }
    if ($MustExist -and -not (Test-Path -LiteralPath $Path)) {
        throw "$Label does not exist: $Path"
    }
    return $Path
}

if ([string]::IsNullOrWhiteSpace($Prompt)) { throw 'Prompt cannot be empty or whitespace.' }
foreach ($RequiredPath in @($CliPath, $BasePath, $TextEncoderPath, $VideoVaePath, $AudioVaePath)) {
    if (-not (Test-Path -LiteralPath $RequiredPath -PathType Leaf)) { throw "Required file is missing: $RequiredPath" }
}
if (-not $DisableLora -and -not (Test-Path -LiteralPath $LoraPath -PathType Leaf)) {
    throw "Required LoRA file is missing: $LoraPath"
}

$OutputPath = Resolve-ContainedPath -Value $Output -Label 'Output'
$OutputExtension = [System.IO.Path]::GetExtension($OutputPath).ToLowerInvariant()
if ($OutputExtension -notin @('.webm', '.avi', '.webp')) { throw 'Output must use .webm, .avi, or .webp.' }
$RefImagePath = Resolve-ContainedPath -Value $RefImage -Label 'RefImage' -MustExist
$RefVideoPath = Resolve-ContainedPath -Value $RefVideo -Label 'RefVideo' -MustExist
$RefAudioPath = Resolve-ContainedPath -Value $RefAudio -Label 'RefAudio' -MustExist
if ($RefVideoPath -and -not (Test-Path -LiteralPath $RefVideoPath -PathType Container)) { throw 'RefVideo must be a directory of frames.' }
if ($RefImagePath -and -not (Test-Path -LiteralPath $RefImagePath -PathType Leaf)) { throw 'RefImage must be a file.' }
if ($RefAudioPath -and -not (Test-Path -LiteralPath $RefAudioPath -PathType Leaf)) { throw 'RefAudio must be a file.' }

New-Item -ItemType Directory -Force -Path (Split-Path -Parent $OutputPath) | Out-Null
$PromptWithLora = $Prompt
$Arguments = @(
    '--mode', 'vid_gen',
    '--diffusion-model', $BasePath,
    '--llm', $TextEncoderPath,
    '--vae', $VideoVaePath,
    '--audio-vae', $AudioVaePath,
    '--prompt', $PromptWithLora,
    '--width', $Width,
    '--height', $Height,
    '--video-frames', $VideoFrames,
    '--fps', 24,
    '--steps', $Steps,
    '--cfg-scale', 1.0,
    '--seed', $Seed,
    '--sampling-method', 'euler',
    '--scheduler', 'beta',
    '--backend', 'te=cpu',
    '--offload-to-cpu',
    '--diffusion-fa',
    '--vae-tiling',
    '--temporal-tiling',
    '--output', $OutputPath
)
if (-not $DisableLora) {
    $LoraStem = [System.IO.Path]::GetFileNameWithoutExtension($LoraPath)
    $Arguments += @('--lora-model-dir', (Split-Path -Parent $LoraPath), '--lora-apply-mode', 'at_runtime')
    $Arguments[$Arguments.IndexOf('--prompt') + 1] = "$Prompt<lora:${LoraStem}:${LoraStrength}>"
}
if ($RefImagePath) { $Arguments += @('--ref-image', $RefImagePath) }
if ($RefVideoPath) { $Arguments += @('--ref-video', $RefVideoPath) }
if ($RefAudioPath) { $Arguments += @('--ref-audio', $RefAudioPath) }

$Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
Add-Content -LiteralPath $AuditPath -Encoding UTF8 -Value "[$Stamp] [EXEC] Generate AfterMidnight Ref2VA ${Width}x${Height}, frames=$VideoFrames, steps=$Steps, lora=$(-not $DisableLora)"
& $CliPath @Arguments
if ($LASTEXITCODE -ne 0) { throw "AfterMidnight generation failed with exit code $LASTEXITCODE." }
Get-Item -LiteralPath $OutputPath

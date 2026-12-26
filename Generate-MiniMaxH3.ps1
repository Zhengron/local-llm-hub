[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateNotNullOrEmpty()]
    [string]$Prompt,

    [string]$Output = 'outputs\minimax-h3.webm',

    [ValidateRange(128, 1280)]
    [int]$Width = 640,

    [ValidateRange(128, 1280)]
    [int]$Height = 384,

    [ValidateRange(5, 362)]
    [int]$VideoFrames = 124,

    [ValidateRange(1, 30)]
    [int]$Steps = 8,

    [int]$Seed = 11,

    [string]$FirstFrame = '',
    [string]$LastFrame = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$ProjectRoot = [System.IO.Path]::GetFullPath($PSScriptRoot)
$CliPath = Join-Path $ProjectRoot 'tools\stable-diffusion.cpp\sd-cli.exe'
$ModelRoot = Join-Path $ProjectRoot 'models\minimax-h3'
$DenoiserPath = Join-Path $ModelRoot 'minimax_h3_fl2va_pruned-UD-Q2_K_XL.gguf'
$TextEncoderPath = Join-Path $ModelRoot 'qwen3vl_32b_minimax_h3-Q2_K_M.gguf'
$VideoVaePath = Join-Path $ModelRoot 'minimax_h3_video_vae_fp16.safetensors'
$AudioVaePath = Join-Path $ModelRoot 'minimax_h3_audio_vae_fp32.safetensors'
$AuditPath = Join-Path $ProjectRoot '.agent_history.log'

if ([string]::IsNullOrWhiteSpace($Prompt)) {
    throw 'Prompt cannot be empty or whitespace.'
}
if ($Width % 32 -ne 0 -or $Height % 32 -ne 0) { throw 'Width and Height must be multiples of 32.' }
if ($VideoFrames % 17 -ne 5) { throw 'VideoFrames must equal 17*k+5 (22, 39, 56, 124, ..., 362).' }

foreach ($RequiredPath in @($CliPath, $DenoiserPath, $TextEncoderPath, $VideoVaePath, $AudioVaePath)) {
    if (-not (Test-Path -LiteralPath $RequiredPath -PathType Leaf)) {
        throw "Required file is missing: $RequiredPath"
    }
}

$OutputPath = if ([System.IO.Path]::IsPathRooted($Output)) {
    [System.IO.Path]::GetFullPath($Output)
} else {
    [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot $Output))
}

$RootPrefix = $ProjectRoot.TrimEnd('\') + '\'
if (-not $OutputPath.StartsWith($RootPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw 'Output must remain inside the project directory.'
}

$OutputExtension = [System.IO.Path]::GetExtension($OutputPath).ToLowerInvariant()
if ($OutputExtension -notin @('.webm', '.avi', '.webp')) {
    throw 'Output must use .webm, .avi, or .webp.'
}
if (Test-Path -LiteralPath $OutputPath) { throw 'Output already exists; choose a new filename.' }

$FrameArguments = @()
foreach ($Entry in @(@($FirstFrame, '--init-img'), @($LastFrame, '--end-img'))) {
    if ([string]::IsNullOrWhiteSpace($Entry[0])) { continue }
    $FramePath = if ([System.IO.Path]::IsPathRooted($Entry[0])) {
        [System.IO.Path]::GetFullPath($Entry[0])
    } else { [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot $Entry[0])) }
    if (-not $FramePath.StartsWith($RootPrefix, [System.StringComparison]::OrdinalIgnoreCase) -or
        -not (Test-Path -LiteralPath $FramePath -PathType Leaf)) { throw 'Frame must be an existing file inside the project directory.' }
    $FrameArguments += @($Entry[1], $FramePath)
}

$OutputDirectory = Split-Path -Parent $OutputPath
New-Item -ItemType Directory -Force -Path $OutputDirectory | Out-Null

$Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
Add-Content -LiteralPath $AuditPath -Encoding UTF8 -Value "[$Stamp] [EXEC] Generate MiniMax H3 video ${Width}x${Height}, frames=$VideoFrames, steps=$Steps"

& $CliPath `
    --mode vid_gen `
    --diffusion-model $DenoiserPath `
    --llm $TextEncoderPath `
    --vae $VideoVaePath `
    --audio-vae $AudioVaePath `
    --prompt $Prompt `
    --width $Width `
    --height $Height `
    --video-frames $VideoFrames `
    --fps 24 `
    --steps $Steps `
    --cfg-scale 1.0 `
    --seed $Seed `
    --backend 'te=cpu' `
    --offload-to-cpu `
    --diffusion-fa `
    --vae-tiling `
    --temporal-tiling `
    --output $OutputPath @FrameArguments

if ($LASTEXITCODE -ne 0) {
    throw "MiniMax H3 generation failed with exit code $LASTEXITCODE."
}
if (-not (Test-Path -LiteralPath $OutputPath -PathType Leaf) -or (Get-Item -LiteralPath $OutputPath).Length -eq 0) {
    throw 'MiniMax H3 exited without a nonempty video output.'
}

Get-Item -LiteralPath $OutputPath

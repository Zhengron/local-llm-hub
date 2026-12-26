[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateNotNullOrEmpty()]
    [string]$Prompt,
    [string]$Output = 'outputs\dasiwa-minimax-h3.webm',
    [ValidateRange(128, 1280)] [int]$Width = 640,
    [ValidateRange(128, 1280)] [int]$Height = 384,
    [ValidateRange(5, 361)] [int]$VideoFrames = 53,
    [ValidateRange(1, 40)] [int]$Steps = 20,
    [int]$Seed = 11,
    [string]$RefImage,
    [string]$RefVideo,
    [string]$RefAudio
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Root = [System.IO.Path]::GetFullPath($PSScriptRoot)
$Cli = Join-Path $Root 'tools\stable-diffusion.cpp\sd-cli.exe'
$Diffusion = Join-Path $Root 'models\dasiwa-minimax-h3\DasiwaMinimaxH3_dasiwaHybridV1.safetensors'
$ModelRoot = Join-Path $Root 'models\minimax-h3'
$TextEncoder = Join-Path $ModelRoot 'qwen3vl_32b_minimax_h3-Q2_K_M.gguf'
$VideoVae = Join-Path $ModelRoot 'minimax_h3_video_vae_fp16.safetensors'
$AudioVae = Join-Path $ModelRoot 'minimax_h3_audio_vae_fp32.safetensors'
$AuditPath = Join-Path $Root '.agent_history.log'

function Resolve-Contained {
    param([string]$Value, [string]$Label, [switch]$MustExist)
    if ([string]::IsNullOrWhiteSpace($Value)) { return $null }
    $Path = if ([IO.Path]::IsPathRooted($Value)) { [IO.Path]::GetFullPath($Value) } else { [IO.Path]::GetFullPath((Join-Path $Root $Value)) }
    $Prefix = $Root.TrimEnd('\') + '\'
    if (-not $Path.StartsWith($Prefix, [StringComparison]::OrdinalIgnoreCase)) { throw "$Label must remain inside the project directory." }
    if ($MustExist -and -not (Test-Path -LiteralPath $Path)) { throw "$Label does not exist: $Path" }
    return $Path
}

if ([string]::IsNullOrWhiteSpace($Prompt)) { throw 'Prompt cannot be empty or whitespace.' }
foreach ($Path in @($Cli, $Diffusion, $TextEncoder, $VideoVae, $AudioVae)) { if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { throw "Required file is missing: $Path" } }
$OutputPath = Resolve-Contained $Output 'Output'
if ([IO.Path]::GetExtension($OutputPath).ToLowerInvariant() -notin @('.webm', '.avi', '.webp')) { throw 'Output must use .webm, .avi, or .webp.' }
$RefImagePath = Resolve-Contained $RefImage 'RefImage' -MustExist
$RefVideoPath = Resolve-Contained $RefVideo 'RefVideo' -MustExist
$RefAudioPath = Resolve-Contained $RefAudio 'RefAudio' -MustExist
if ($RefImagePath -and -not (Test-Path -LiteralPath $RefImagePath -PathType Leaf)) { throw 'RefImage must be a file.' }
if ($RefVideoPath -and -not (Test-Path -LiteralPath $RefVideoPath -PathType Container)) { throw 'RefVideo must be a directory of frames.' }
if ($RefAudioPath -and -not (Test-Path -LiteralPath $RefAudioPath -PathType Leaf)) { throw 'RefAudio must be a file.' }
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $OutputPath) | Out-Null
$Args = @('--mode','vid_gen','--diffusion-model',$Diffusion,'--llm',$TextEncoder,'--vae',$VideoVae,'--audio-vae',$AudioVae,'--prompt',$Prompt,'--width',$Width,'--height',$Height,'--video-frames',$VideoFrames,'--fps',24,'--steps',$Steps,'--cfg-scale',1.0,'--seed',$Seed,'--sampling-method','euler','--scheduler','simple','--flow-shift',12,'--backend','te=cpu','--offload-to-cpu','--diffusion-fa','--vae-tiling','--temporal-tiling','--output',$OutputPath)
if ($RefImagePath) { $Args += @('--ref-image',$RefImagePath) }
if ($RefVideoPath) { $Args += @('--ref-video',$RefVideoPath) }
if ($RefAudioPath) { $Args += @('--ref-audio',$RefAudioPath) }
$Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
Add-Content -LiteralPath $AuditPath -Encoding UTF8 -Value "[$Stamp] [EXEC] Generate Dasiwa MiniMax H3 ${Width}x${Height}, frames=$VideoFrames, steps=$Steps"
& $Cli @Args
if ($LASTEXITCODE -ne 0) { throw "Dasiwa generation failed with exit code $LASTEXITCODE." }
Get-Item -LiteralPath $OutputPath

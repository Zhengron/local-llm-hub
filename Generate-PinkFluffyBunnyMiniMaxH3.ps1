[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateNotNullOrEmpty()][string]$Prompt,
    [string]$Output = 'outputs\pinkfluffy.webm',
    [ValidateRange(128, 1280)][int]$Width = 640,
    [ValidateRange(128, 1280)][int]$Height = 384,
    [ValidateRange(5, 361)][int]$VideoFrames = 53,
    [ValidateRange(1, 30)][int]$Steps = 4,
    [int]$Seed = 11,
    [ValidateRange(0.0, 2.0)][double]$LoraStrength = 0.5
)
Set-StrictMode -Version Latest; $ErrorActionPreference = 'Stop'; [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Root = [System.IO.Path]::GetFullPath($PSScriptRoot); $Cli = Join-Path $Root 'tools\stable-diffusion.cpp\sd-cli.exe'; $Base = Join-Path $Root 'models\minimax-h3\minimax_h3_fl2va_pruned-UD-Q2_K_XL.gguf'; $ModelRoot = Join-Path $Root 'models\minimax-h3'; $Lora = Join-Path $Root 'models\minimax-h3-pinkfluffy\PinkFluffyBunny-unpruned-fl2va-v2-rank128.safetensors'; $Audit = Join-Path $Root '.agent_history.log'
function Resolve-ContainedPath { param([string]$Value); $p = if ([IO.Path]::IsPathRooted($Value)) {[IO.Path]::GetFullPath($Value)} else {[IO.Path]::GetFullPath((Join-Path $Root $Value))}; if (-not $p.StartsWith($Root.TrimEnd('\')+'\',[StringComparison]::OrdinalIgnoreCase)) { throw 'Output must remain inside the project directory.' }; $p }
if ([string]::IsNullOrWhiteSpace($Prompt)) { throw 'Prompt cannot be empty or whitespace.' }
foreach ($p in @($Cli,$Base,(Join-Path $ModelRoot 'qwen3vl_32b_minimax_h3-Q2_K_M.gguf'),(Join-Path $ModelRoot 'minimax_h3_video_vae_fp16.safetensors'),(Join-Path $ModelRoot 'minimax_h3_audio_vae_fp32.safetensors'),$Lora)) { if (-not (Test-Path -LiteralPath $p -PathType Leaf)) { throw "Required file is missing: $p" } }
$OutputPath = Resolve-ContainedPath $Output; if ([IO.Path]::GetExtension($OutputPath).ToLowerInvariant() -notin @('.webm','.avi','.webp')) { throw 'Output must use .webm, .avi, or .webp.' }; New-Item -ItemType Directory -Force -Path (Split-Path -Parent $OutputPath) | Out-Null
$Stem = [IO.Path]::GetFileNameWithoutExtension($Lora); $Args = @('--mode','vid_gen','--diffusion-model',$Base,'--llm',(Join-Path $ModelRoot 'qwen3vl_32b_minimax_h3-Q2_K_M.gguf'),'--vae',(Join-Path $ModelRoot 'minimax_h3_video_vae_fp16.safetensors'),'--audio-vae',(Join-Path $ModelRoot 'minimax_h3_audio_vae_fp32.safetensors'),'--prompt',"$Prompt<lora:${Stem}:${LoraStrength}>",'--width',$Width,'--height',$Height,'--video-frames',$VideoFrames,'--fps',24,'--steps',$Steps,'--cfg-scale',1.0,'--seed',$Seed,'--sampling-method','euler','--scheduler','simple','--backend','te=cpu','--offload-to-cpu','--diffusion-fa','--vae-tiling','--temporal-tiling','--lora-model-dir',(Split-Path -Parent $Lora),'--lora-apply-mode','at_runtime','--output',$OutputPath)
Add-Content -LiteralPath $Audit -Encoding UTF8 -Value "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')] [EXEC] Generate PinkFluffyBunny MiniMax H3 $Width`x$Height frames=$VideoFrames steps=$Steps lora_strength=$LoraStrength"; & $Cli @Args; if ($LASTEXITCODE -ne 0) { throw "PinkFluffyBunny generation failed with exit code $LASTEXITCODE." }; Get-Item -LiteralPath $OutputPath

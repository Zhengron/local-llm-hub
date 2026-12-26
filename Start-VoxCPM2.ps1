[CmdletBinding()]
param(
    [ValidateRange(1024, 65535)][int]$Port = 9881,
    [ValidateRange(0, 100000000)][int]$Seed = 1986,
    [switch]$UnloadAfterRequest
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Root = $PSScriptRoot
. (Join-Path $Root 'lib\LocalModel.Common.ps1')
$Python = Join-Path $Root 'tools\voxcpm2-venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw 'Missing VoxCPM2 runtime in tools\voxcpm2-venv' }
$Model = Resolve-LocalModelActiveModelPath -Root $Root -ModelKey 'voxcpm2'
$Cuda = [string](& $Python -c "import torch; print(torch.cuda.is_available())")
if ($LASTEXITCODE -ne 0 -or $Cuda.Trim() -ne 'True') { throw 'CUDA is unavailable in the VoxCPM2 runtime' }
$ControlRoot = Join-Path $Root 'data\services'
New-Item -ItemType Directory -Force -Path $ControlRoot | Out-Null
$env:VOXCPM2_PORT = [string]$Port
$env:VOXCPM2_MODEL_PATH = $Model
$env:VOXCPM2_MODEL_ID = 'voxcpm2'
$env:VOXCPM2_SEED = [string]$Seed
$env:VOXCPM2_KEEP_MODEL_LOADED = if ($UnloadAfterRequest) { '0' } else { '1' }
$env:VOXCPM2_PID_FILE = Join-Path $ControlRoot 'voxcpm2.runtime.pid'
$env:VOXCPM2_CONTROL_TOKEN = [guid]::NewGuid().ToString('N')
Set-Content -LiteralPath (Join-Path $ControlRoot 'voxcpm2.control-token') -Encoding ASCII -Value $env:VOXCPM2_CONTROL_TOKEN
Add-Content -LiteralPath (Join-Path $Root '.agent_history.log') -Encoding UTF8 -Value "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')] [START] VoxCPM2 on 127.0.0.1:$Port"
Set-Location -LiteralPath $Root
& $Python -m uvicorn services.voxcpm2_server:app --host 127.0.0.1 --port $Port
if ($LASTEXITCODE -ne 0) { throw "VoxCPM2 exited with code $LASTEXITCODE" }

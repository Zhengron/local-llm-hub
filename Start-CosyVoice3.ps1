[CmdletBinding()]
param(
    [ValidateRange(1024, 65535)][int]$Port = 9882,
    [ValidateRange(0.5, 2.0)][double]$Speed = 1.08,
    [ValidateRange(0, 100000000)][int]$Seed = 1986,
    [ValidateNotNullOrEmpty()][string]$Distribution = 'Ubuntu',
    [switch]$UnloadAfterRequest
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Root = $PSScriptRoot
. (Join-Path $Root 'lib\LocalModel.Common.ps1')
$Model = Resolve-LocalModelActiveModelPath -Root $Root -ModelKey 'cosyvoice3'
$LinuxRoot = ConvertTo-LocalModelWslPath -WindowsPath $Root
$LinuxModel = ConvertTo-LocalModelWslPath -WindowsPath $Model
$LinuxPython = "$LinuxRoot/tools/cosyvoice3-wsl/.venv/bin/python"
$LinuxSource = "$LinuxRoot/tools/cosyvoice3-wsl/source"
$LinuxPrompt = "$LinuxSource/asset/zero_shot_prompt.wav"
$LinuxPidFile = "$LinuxRoot/data/services/cosyvoice3.runtime.pid"
& wsl.exe -d $Distribution -- test -x $LinuxPython
if ($LASTEXITCODE -ne 0) { throw "Missing CosyVoice3 WSL venv: $LinuxPython" }
& wsl.exe -d $Distribution -- test -f $LinuxPrompt
if ($LASTEXITCODE -ne 0) { throw "Missing CosyVoice3 prompt WAV: $LinuxPrompt" }
$Cuda = [string](& wsl.exe -d $Distribution -- $LinuxPython -c "import torch; print(torch.cuda.is_available())")
if ($LASTEXITCODE -ne 0 -or $Cuda.Trim() -ne 'True') { throw 'CUDA is unavailable in the CosyVoice3 WSL runtime' }
$ControlRoot = Join-Path $Root 'data\services'
New-Item -ItemType Directory -Force -Path $ControlRoot | Out-Null
$ControlToken = [guid]::NewGuid().ToString('N')
Set-Content -LiteralPath (Join-Path $ControlRoot 'cosyvoice3.control-token') -Encoding ASCII -Value $ControlToken
Add-Content -LiteralPath (Join-Path $Root '.agent_history.log') -Encoding UTF8 -Value "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')] [START] CosyVoice3 WSL2 distribution=$Distribution on 127.0.0.1:$Port"
Set-Location -LiteralPath $Root
$Environment = @(
    "COSYVOICE3_PORT=$Port",
    "COSYVOICE3_MODEL_PATH=$LinuxModel",
    'COSYVOICE3_MODEL_ID=cosyvoice3',
    "COSYVOICE3_SOURCE_PATH=$LinuxSource",
    "COSYVOICE3_PROMPT_WAV=$LinuxPrompt",
    "COSYVOICE3_SPEED=$Speed",
    "COSYVOICE3_SEED=$Seed",
    "COSYVOICE3_KEEP_MODEL_LOADED=$(if ($UnloadAfterRequest) { '0' } else { '1' })",
    "COSYVOICE3_PID_FILE=$LinuxPidFile",
    "COSYVOICE3_CONTROL_TOKEN=$ControlToken"
)
& wsl.exe -d $Distribution --cd $LinuxRoot -- env @Environment $LinuxPython -m uvicorn services.cosyvoice3_server:app --host 127.0.0.1 --port $Port
if ($LASTEXITCODE -ne 0) { throw "CosyVoice3 exited with code $LASTEXITCODE" }

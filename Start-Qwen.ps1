[CmdletBinding()]
param(
    [ValidateRange(1024, 131072)]
    [int]$ContextSize = 8192,

    [ValidateRange(1024, 65535)]
    [int]$Port = 8080,

    [ValidateRange(1024, 65535)]
    [int]$ControlPort = 18080,

    [ValidateRange(512, 8192)]
    [int]$FitTargetMiB = 2048
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$ProjectRoot = $PSScriptRoot
$ServerPath = Join-Path $ProjectRoot 'tools\llama.cpp\llama-server.exe'
$ModelPath = Join-Path $ProjectRoot 'models\qwen3.8\Qwen3.8-27B-Heretic-Ara-iq4_xs-3.0.gguf'
$AuditPath = Join-Path $ProjectRoot '.agent_history.log'
$Python = (Get-Command python.exe -ErrorAction Stop).Source
$Supervisor = Join-Path $ProjectRoot 'services\llama_server_supervisor.py'

foreach ($RequiredPath in @($ServerPath, $ModelPath, $Supervisor)) {
    if (-not (Test-Path -LiteralPath $RequiredPath -PathType Leaf)) {
        throw "Required file is missing: $RequiredPath"
    }
}

$Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
Add-Content -LiteralPath $AuditPath -Encoding UTF8 -Value "[$Stamp] [EXEC] Start Qwen3.8 server on 127.0.0.1:$Port with context $ContextSize"

# Runtime remains loopback-only: --host '127.0.0.1'
$RuntimeArguments = @(
    '--model', $ModelPath,
    '--host', '127.0.0.1',
    '--port', [string]$Port,
    '--cors-origins', "http://127.0.0.1:$Port,http://localhost:$Port",
    '--ctx-size', [string]$ContextSize,
    '--gpu-layers', 'auto',
    '--fit', 'on',
    '--fit-target', [string]$FitTargetMiB,
    '--fit-ctx', '4096',
    '--flash-attn', 'on',
    '--cache-type-k', 'q8_0',
    '--cache-type-v', 'q8_0',
    '--jinja'
)
$ControlRoot = Join-Path $ProjectRoot 'data\services'
$RuntimePidPath = Join-Path $ControlRoot 'qwen-text.runtime.pid'
$ControlTokenPath = Join-Path $ControlRoot 'qwen-text.control-token'
New-Item -ItemType Directory -Force -Path $ControlRoot | Out-Null
$ControlToken = [guid]::NewGuid().ToString('N')
Set-Content -LiteralPath $ControlTokenPath -Encoding ASCII -Value $ControlToken
$PreviousControlToken = [Environment]::GetEnvironmentVariable('LOCAL_LLAMA_CONTROL_TOKEN', 'Process')
$env:LOCAL_LLAMA_CONTROL_TOKEN = $ControlToken
$SupervisorArguments = @(
    $Supervisor,
    '--control-host', '127.0.0.1',
    '--control-port', [string]$ControlPort,
    '--runtime-pid-file', $RuntimePidPath,
    '--executable', $ServerPath,
    '--service-id', 'qwen-text',
    '--'
) + $RuntimeArguments
try {
    & $Python @SupervisorArguments
    if ($LASTEXITCODE -ne 0) {
        throw "llama-server supervisor exited with code $LASTEXITCODE"
    }
} finally {
    if ($null -eq $PreviousControlToken) {
        Remove-Item Env:LOCAL_LLAMA_CONTROL_TOKEN -ErrorAction SilentlyContinue
    } else {
        $env:LOCAL_LLAMA_CONTROL_TOKEN = $PreviousControlToken
    }
    foreach ($OwnedPath in @($RuntimePidPath, $ControlTokenPath)) {
        if (Test-Path -LiteralPath $OwnedPath -PathType Leaf) {
            Remove-Item -LiteralPath $OwnedPath -Force
        }
    }
}

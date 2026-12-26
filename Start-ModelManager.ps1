[CmdletBinding()]
param(
    [ValidateRange(1024, 65535)]
    [int]$Port = 8765,
    [ValidateRange(5, 60)]
    [int]$StartupTimeoutSeconds = 20
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$Root = $PSScriptRoot
$Python = (Get-Command python.exe -ErrorAction Stop).Source
$Server = Join-Path $Root 'services\model_manager_server.py'
if (-not (Test-Path -LiteralPath $Server -PathType Leaf)) { throw "Model manager server not found: $Server" }
$DataRoot = Join-Path $Root 'data'
$PidPath = Join-Path $DataRoot 'model-manager.pid'
$PortPath = Join-Path $DataRoot 'model-manager.port'
$TokenPath = Join-Path $DataRoot 'model-manager.control-token'
$ExecutablePath = Join-Path $DataRoot 'model-manager.executable'
$StartedAtPath = Join-Path $DataRoot 'model-manager.started-at'
$LockPath = Join-Path $DataRoot 'model-manager.lock'
$OutputRoot = Join-Path $Root 'outputs\services\model-manager'
$StdoutPath = Join-Path $OutputRoot 'manager.stdout.log'
$StderrPath = Join-Path $OutputRoot 'manager.stderr.log'
New-Item -ItemType Directory -Force -Path $DataRoot, $OutputRoot | Out-Null

function Test-ManagerReady([int]$TargetPort) {
    try {
        $Response = Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:$TargetPort/api/session" -TimeoutSec 2
        if (-not $Response.token -or -not (Test-Path -LiteralPath $TokenPath -PathType Leaf)) { return $false }
        $FileToken = (Get-Content -LiteralPath $TokenPath -Encoding UTF8 -Raw).Trim()
        return $Response.token -ceq $FileToken
    } catch {
        return $false
    }
}

if (Test-Path -LiteralPath $PidPath -PathType Leaf) {
    $ExistingId = Get-Content -LiteralPath $PidPath -Encoding ASCII
    $ExistingPort = if (Test-Path -LiteralPath $PortPath -PathType Leaf) {
        Get-Content -LiteralPath $PortPath -Encoding ASCII
    } else { $Port }
    if ($ExistingId -match '^\d+$' -and (Get-Process -Id ([int]$ExistingId) -ErrorAction SilentlyContinue)) {
        if ($ExistingPort -match '^\d+$' -and (Test-ManagerReady -TargetPort ([int]$ExistingPort))) {
            [pscustomobject]@{ status = 'already-running'; pid = [int]$ExistingId; url = "http://127.0.0.1:$ExistingPort" } | ConvertTo-Json
            exit 0
        }
        throw "Model manager state belongs to live PID $ExistingId but its control endpoint is unavailable; run Stop-ModelManager.ps1 with matching privileges"
    }
}

foreach ($StatePath in @($PidPath, $PortPath, $TokenPath, $ExecutablePath, $StartedAtPath, $LockPath)) {
    if (Test-Path -LiteralPath $StatePath -PathType Leaf) { Remove-Item -LiteralPath $StatePath -Force }
}

$Listener = @(Get-NetTCPConnection -LocalAddress '127.0.0.1' -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
if ($Listener.Count -gt 0) { throw "Port $Port is already in use" }

$Arguments = @($Server, '--port', "$Port")
$Process = Start-Process -FilePath $Python -ArgumentList $Arguments -WorkingDirectory $Root -WindowStyle Hidden -RedirectStandardOutput $StdoutPath -RedirectStandardError $StderrPath -PassThru
$Deadline = (Get-Date).AddSeconds($StartupTimeoutSeconds)
do {
    Start-Sleep -Milliseconds 250
    $Process.Refresh()
    $RecordedId = if (Test-Path -LiteralPath $PidPath -PathType Leaf) {
        Get-Content -LiteralPath $PidPath -Encoding ASCII
    } else { $null }
    if ($RecordedId -match '^\d+$' -and (Test-ManagerReady -TargetPort $Port)) {
        $stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
        Add-Content -LiteralPath (Join-Path $Root '.agent_history.log') -Encoding UTF8 -Value "[$stamp] [START] Model manager pid=$RecordedId url=http://127.0.0.1:$Port"
        [pscustomobject]@{ status = 'ok'; pid = [int]$RecordedId; url = "http://127.0.0.1:$Port" } | ConvertTo-Json
        exit 0
    }
} while ((Get-Date) -lt $Deadline)

if (Test-Path -LiteralPath $TokenPath -PathType Leaf) {
    try { & (Join-Path $Root 'Stop-ModelManager.ps1') } catch { Write-Verbose $_.Exception.Message }
}
if (-not $Process.HasExited) { & taskkill.exe /PID $Process.Id /T /F 2>$null | Out-Null }
foreach ($StatePath in @($PidPath, $PortPath, $TokenPath, $ExecutablePath, $StartedAtPath, $LockPath)) {
    if (Test-Path -LiteralPath $StatePath -PathType Leaf) { Remove-Item -LiteralPath $StatePath -Force }
}
$Detail = if (Test-Path -LiteralPath $StderrPath -PathType Leaf) { (Get-Content -LiteralPath $StderrPath -Tail 20) -join "`n" } else { '' }
throw "Model manager failed to become ready on port $Port. $Detail"

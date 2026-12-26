[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$Root = $PSScriptRoot
$PidPath = Join-Path $Root 'data\model-manager.pid'
$PortPath = Join-Path $Root 'data\model-manager.port'
$TokenPath = Join-Path $Root 'data\model-manager.control-token'
$ExecutablePath = Join-Path $Root 'data\model-manager.executable'
$StartedAtPath = Join-Path $Root 'data\model-manager.started-at'
$LockPath = Join-Path $Root 'data\model-manager.lock'
$ServerPath = [System.IO.Path]::GetFullPath((Join-Path $Root 'services\model_manager_server.py'))
$Id = if (Test-Path -LiteralPath $PidPath -PathType Leaf) { Get-Content -LiteralPath $PidPath -Encoding ASCII } else { $null }
$Port = if (Test-Path -LiteralPath $PortPath -PathType Leaf) { Get-Content -LiteralPath $PortPath -Encoding ASCII } else { $null }
$Token = if (Test-Path -LiteralPath $TokenPath -PathType Leaf) { Get-Content -LiteralPath $TokenPath -Encoding ASCII -Raw } else { $null }
$ExpectedExecutable = if (Test-Path -LiteralPath $ExecutablePath -PathType Leaf) { Get-Content -LiteralPath $ExecutablePath -Encoding UTF8 -Raw } else { $null }
$ExpectedStartedAt = if (Test-Path -LiteralPath $StartedAtPath -PathType Leaf) { Get-Content -LiteralPath $StartedAtPath -Encoding UTF8 -Raw } else { $null }

if (-not $Id -and -not $Port -and -not $Token) {
    Write-Host '[STOPPED] Model manager is not running'
    exit 0
}
if ($Id -and $Id -notmatch '^\d+$') { throw "Invalid model manager PID file: $PidPath" }
if ($Port -and $Port -notmatch '^\d+$') { throw "Invalid model manager port file: $PortPath" }

if ($Port -and $Token) {
    try {
        Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$Port/api/shutdown" -ContentType 'application/json' -Headers @{
            'X-Local-Model-Manager-Token' = $Token.Trim()
        } -Body '{}' -TimeoutSec 5 | Out-Null
    } catch {
        Write-Verbose "Controlled shutdown failed: $($_.Exception.Message)"
    }
}

if ($Id) {
    $Deadline = (Get-Date).AddSeconds(15)
    do {
        $Process = Get-Process -Id ([int]$Id) -ErrorAction SilentlyContinue
        if (-not $Process) { break }
        Start-Sleep -Milliseconds 250
    } while ((Get-Date) -lt $Deadline)

    $Process = Get-Process -Id ([int]$Id) -ErrorAction SilentlyContinue
    if ($Process) {
        $ProcessInfo = Get-CimInstance Win32_Process -Filter "ProcessId=$Id" -ErrorAction SilentlyContinue
        $CommandMatches = $ProcessInfo -and $ProcessInfo.CommandLine -and
            $ProcessInfo.CommandLine.IndexOf($ServerPath, [System.StringComparison]::OrdinalIgnoreCase) -ge 0
        $IdentityMatches = $false
        if ($ExpectedExecutable -and $ExpectedStartedAt) {
            $ParsedStart = [datetimeoffset]::MinValue
            if ([datetimeoffset]::TryParse($ExpectedStartedAt.Trim(), [ref]$ParsedStart)) {
                $IdentityMatches = [string]::Equals(
                    $Process.Path,
                    $ExpectedExecutable.Trim(),
                    [System.StringComparison]::OrdinalIgnoreCase
                ) -and [math]::Abs(($Process.StartTime - $ParsedStart.LocalDateTime).TotalSeconds) -lt 10
            }
        }
        if (-not $CommandMatches -and -not $IdentityMatches) {
            throw "Refusing to stop PID $Id because it is not the recorded model manager"
        }
        & taskkill.exe /PID $Id /T /F 2>$null | Out-Null
        Start-Sleep -Milliseconds 500
        if (Get-Process -Id ([int]$Id) -ErrorAction SilentlyContinue) {
            throw "Model manager PID $Id did not exit"
        }
    }
}

foreach ($StatePath in @($PidPath, $PortPath, $TokenPath, $ExecutablePath, $StartedAtPath, $LockPath)) {
    if (Test-Path -LiteralPath $StatePath -PathType Leaf) { Remove-Item -LiteralPath $StatePath -Force }
}
$stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
Add-Content -LiteralPath (Join-Path $Root '.agent_history.log') -Encoding UTF8 -Value "[$stamp] [STOP] Model manager pid=$Id port=$Port"
Write-Host '[STOPPED] Model manager'

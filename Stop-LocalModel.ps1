[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateNotNullOrEmpty()]
    [string]$Name
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$Root = $PSScriptRoot
. (Join-Path $Root 'lib\LocalModel.Common.ps1')
$Catalog = Read-LocalModelCatalog -Root $Root
$Service = Get-LocalModelService -Catalog $Catalog -Name $Name
if ($Service.access -ne 'http') {
    throw "Service '$Name' is CLI-only and has no persistent process to stop."
}

$PidPath = Resolve-LocalModelPath -Root $Root -RelativePath $Service.lifecycle.pid_file
$ExpectedExecutable = Resolve-LocalModelPath -Root $Root -RelativePath $Service.runtime.expected_executable
$PidWrittenAt = $null
$WrapperStopFailed = $false
$RuntimePidPath = $null
$RuntimePid = $null
$RuntimePidWrittenAt = $null
$ControlTokenPath = $null
$ShutdownUrl = $null
$ShutdownPort = $null
$ShutdownTimeoutSeconds = 10
$RuntimeHost = if ($Service.runtime.PSObject.Properties['host']) { [string]$Service.runtime.host } else { 'windows' }
$IsWsl2 = $RuntimeHost -eq 'wsl2'
$WslDistribution = if ($IsWsl2 -and $Service.runtime.PSObject.Properties['distribution']) { [string]$Service.runtime.distribution } else { $null }
$WslCommandMarker = if ($IsWsl2 -and $Service.runtime.PSObject.Properties['command_marker']) { [string]$Service.runtime.command_marker } else { $null }
$WslLinuxExecutable = if ($IsWsl2 -and $Service.runtime.PSObject.Properties['linux_executable']) { [string]$Service.runtime.linux_executable } else { $null }
$RuntimePidProperty = $Service.lifecycle.PSObject.Properties['runtime_pid_file']
if ($RuntimePidProperty -and $RuntimePidProperty.Value) {
    $RuntimePidPath = Resolve-LocalModelPath -Root $Root -RelativePath ([string]$RuntimePidProperty.Value)
    if (Test-Path -LiteralPath $RuntimePidPath -PathType Leaf) {
        $RuntimePidValue = Get-Content -LiteralPath $RuntimePidPath -Encoding ASCII -ErrorAction SilentlyContinue
        if ($RuntimePidValue -match '^\d+$') {
            $RuntimePid = [int]$RuntimePidValue
            $RuntimePidWrittenAt = (Get-Item -LiteralPath $RuntimePidPath).LastWriteTime
        }
    }
}
$ControlTokenProperty = $Service.lifecycle.PSObject.Properties['control_token_file']
$ShutdownUrlProperty = $Service.lifecycle.PSObject.Properties['shutdown_url']
if ($ControlTokenProperty -and $ControlTokenProperty.Value -and $ShutdownUrlProperty -and $ShutdownUrlProperty.Value) {
    $ControlTokenPath = Resolve-LocalModelPath -Root $Root -RelativePath ([string]$ControlTokenProperty.Value)
    $ShutdownUrl = [string]$ShutdownUrlProperty.Value
    if (-not (Test-LocalModelLoopbackUri -Value $ShutdownUrl)) {
        throw "Catalog shutdown URL must be loopback-only for '$Name'."
    }
    $ShutdownPort = ([uri]$ShutdownUrl).Port
    $ShutdownTimeoutProperty = $Service.lifecycle.PSObject.Properties['shutdown_timeout_seconds']
    if ($ShutdownTimeoutProperty -and $ShutdownTimeoutProperty.Value) {
        $ShutdownTimeoutSeconds = [Math]::Min(120, [Math]::Max(1, [int]$ShutdownTimeoutProperty.Value))
    }
}

function Test-RecordedRuntimeAlive {
    if (-not $RuntimePid -or -not $RuntimePidWrittenAt) { return $false }
    $RecordedRuntime = Get-Process -Id $RuntimePid -ErrorAction SilentlyContinue
    if (-not $RecordedRuntime) { return $false }
    try {
        return [math]::Abs(($RuntimePidWrittenAt - $RecordedRuntime.StartTime).TotalSeconds) -lt 60
    } catch {
        return $false
    }
}

function Stop-ProcessTree([int]$ProcessId) {
    # Native taskkill writes access failures to stderr; do not let PowerShell's
    # Stop preference turn that diagnostic into an unhandled script exception.
    $PreviousErrorActionPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $null = & taskkill.exe /PID $ProcessId /T /F 2>&1
        if ($LASTEXITCODE -eq 0) { return $true }
        Start-Sleep -Milliseconds 250
        return -not (Get-Process -Id $ProcessId -ErrorAction SilentlyContinue)
    } catch {
        return $false
    } finally {
        $ErrorActionPreference = $PreviousErrorActionPreference
    }
}

function Get-WslRuntimeCommandLine([int]$ProcessId) {
    if (-not $IsWsl2 -or -not $WslDistribution) { return $null }
    $CommandOutput = @(& wsl.exe -d $WslDistribution -- sh -c "if [ -r /proc/$ProcessId/cmdline ]; then tr '\000' ' ' < /proc/$ProcessId/cmdline; fi")
    if ($LASTEXITCODE -ne 0) { return $null }
    return (($CommandOutput | ForEach-Object { [string]$_ }) -join '').Trim()
}

function Test-WslOwnedRuntime([int]$ProcessId) {
    $Command = Get-WslRuntimeCommandLine -ProcessId $ProcessId
    if (-not $Command -or -not $WslCommandMarker) { return $false }
    if (-not $WslLinuxExecutable) { return $false }
    $WindowsLinuxExecutable = Resolve-LocalModelPath -Root $Root -RelativePath $WslLinuxExecutable
    $LinuxExpectedExecutable = ConvertTo-LocalModelWslPath -WindowsPath $WindowsLinuxExecutable
    return $Command.Contains($LinuxExpectedExecutable) -and $Command.Contains($WslCommandMarker)
}

function Stop-WslRuntime([int]$ProcessId) {
    if (-not (Test-WslOwnedRuntime -ProcessId $ProcessId)) { return $false }
    & wsl.exe -d $WslDistribution -- kill -TERM $ProcessId 2>$null
    $Deadline = (Get-Date).AddSeconds(5)
    while ((Get-Date) -lt $Deadline) {
        & wsl.exe -d $WslDistribution -- kill -0 $ProcessId 2>$null
        if ($LASTEXITCODE -ne 0) { return $true }
        Start-Sleep -Milliseconds 250
    }
    if (-not (Test-WslOwnedRuntime -ProcessId $ProcessId)) { return $true }
    & wsl.exe -d $WslDistribution -- kill -KILL $ProcessId 2>$null
    Start-Sleep -Milliseconds 250
    & wsl.exe -d $WslDistribution -- kill -0 $ProcessId 2>$null
    return $LASTEXITCODE -ne 0
}

if ($ControlTokenPath -and (Test-Path -LiteralPath $ControlTokenPath -PathType Leaf)) {
    $ControlToken = [string](Get-Content -LiteralPath $ControlTokenPath -Encoding ASCII -Raw)
    if ($ControlToken) {
        try {
            Invoke-WebRequest -UseBasicParsing -Method Post -Uri $ShutdownUrl -Headers @{
                'X-Local-Model-Control' = $ControlToken.Trim()
            } -TimeoutSec 5 | Out-Null
            $GracefulDeadline = (Get-Date).AddSeconds($ShutdownTimeoutSeconds)
            while ((Get-Date) -lt $GracefulDeadline) {
                $MainListenersRemain = @(Get-LocalModelListeners -Port $Service.endpoint.port).Count -gt 0
                $ControlListenersRemain = $ShutdownPort -and @(Get-LocalModelListeners -Port $ShutdownPort).Count -gt 0
                if (-not $MainListenersRemain -and -not $ControlListenersRemain -and -not (Test-RecordedRuntimeAlive)) {
                    break
                }
                Start-Sleep -Milliseconds 250
            }
        } catch {
            # Older service instances do not expose graceful shutdown; the
            # verified PID-tree fallback below remains authoritative.
        }
    }
}

if (Test-Path -LiteralPath $PidPath -PathType Leaf) {
    $WrapperId = Get-Content -LiteralPath $PidPath -Encoding ASCII -ErrorAction SilentlyContinue
    if ($WrapperId -match '^\d+$') {
        $Wrapper = Get-Process -Id ([int]$WrapperId) -ErrorAction SilentlyContinue
        $PidWrittenAt = (Get-Item -LiteralPath $PidPath).LastWriteTime
        if ($Wrapper) {
            $MatchesRecordedProcess = $Wrapper.ProcessName -eq 'powershell' -and
                [math]::Abs(($PidWrittenAt - $Wrapper.StartTime).TotalSeconds) -lt 60
            if ($MatchesRecordedProcess) {
                $WrapperStopFailed = -not (Stop-ProcessTree $Wrapper.Id)
            }
        }
    }
}

if ($IsWsl2) {
    if (-not $WslDistribution -or -not $WslCommandMarker -or -not $WslLinuxExecutable) {
        throw "Catalog WSL2 runtime identity is incomplete for '$Name'."
    }
    $ListenersRemain = @(Get-LocalModelListeners -Port $Service.endpoint.port).Count -gt 0
    if ($RuntimePid) {
        $OwnedRuntime = Test-WslOwnedRuntime -ProcessId $RuntimePid
        if ($OwnedRuntime -and -not (Stop-WslRuntime -ProcessId $RuntimePid)) {
            throw "Failed to stop verified WSL2 runtime PID $RuntimePid for '$Name'."
        }
        if (-not $OwnedRuntime -and $ListenersRemain) {
            throw "Refusing to stop WSL2 service '$Name': recorded Linux PID does not match the catalog command identity."
        }
    } elseif ($ListenersRemain) {
        throw "Refusing to stop WSL2 service '$Name': runtime PID file is missing."
    }
    $Deadline = (Get-Date).AddSeconds(10)
    while ((Get-Date) -lt $Deadline -and @(Get-LocalModelListeners -Port $Service.endpoint.port).Count -gt 0) {
        Start-Sleep -Milliseconds 250
    }
    if (@(Get-LocalModelListeners -Port $Service.endpoint.port).Count -gt 0) {
        throw "Service '$Name' still owns port $($Service.endpoint.port) after WSL2 cleanup."
    }
    foreach ($OwnedPidPath in @($PidPath, $RuntimePidPath, $ControlTokenPath)) {
        if ($OwnedPidPath -and (Test-Path -LiteralPath $OwnedPidPath -PathType Leaf)) {
            Remove-Item -LiteralPath $OwnedPidPath -Force
        }
    }
    $Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
    Add-Content -LiteralPath (Join-Path $Root '.agent_history.log') -Encoding UTF8 -Value "[$Stamp] [STOP] Catalog WSL2 service $Name port=$($Service.endpoint.port)"
    [pscustomobject]@{ status = 'stopped'; service = $Name; port = $Service.endpoint.port; runtime_host = 'wsl2' } | ConvertTo-Json
    exit 0
}

$RuntimeName = [System.IO.Path]::GetFileNameWithoutExtension($ExpectedExecutable)
if ($PidWrittenAt) {
    $RuntimeProcesses = @(
        Get-Process -Name $RuntimeName -ErrorAction SilentlyContinue |
            Where-Object {
                [string]::Equals($_.Path, $ExpectedExecutable, [System.StringComparison]::OrdinalIgnoreCase) -and
                [math]::Abs(($PidWrittenAt - $_.StartTime).TotalSeconds) -lt 60
            }
        if ($RuntimePid) {
            $RecordedRuntime = Get-Process -Id $RuntimePid -ErrorAction SilentlyContinue
            if ($RecordedRuntime -and
                [math]::Abs(($RuntimePidWrittenAt - $RecordedRuntime.StartTime).TotalSeconds) -lt 60) {
                $RecordedRuntime
            }
        }
    )
    foreach ($RuntimeProcess in @($RuntimeProcesses | Sort-Object Id -Unique)) {
        if (-not $RuntimeProcess.HasExited -and -not (Stop-ProcessTree $RuntimeProcess.Id)) {
            $WrapperStopFailed = $true
        }
    }
}

foreach ($Listener in @(Get-LocalModelListeners -Port $Service.endpoint.port)) {
    $Process = Get-Process -Id $Listener.OwningProcess -ErrorAction SilentlyContinue
    if (-not $Process) {
        throw "Unable to inspect PID $($Listener.OwningProcess) for '$Name'. Run the model manager as Administrator and retry."
    }
    $ActualExecutable = try { $Process.Path } catch { $null }
    $MatchesRuntimePid = $false
    if ($RuntimePid -eq $Listener.OwningProcess -and $RuntimePidWrittenAt) {
        $MatchesRuntimePid = try {
            [math]::Abs(($RuntimePidWrittenAt - $Process.StartTime).TotalSeconds) -lt 60
        } catch { $false }
    }
    $MatchesExpectedExecutable = $ActualExecutable -and
        [string]::Equals($ActualExecutable, $ExpectedExecutable, [System.StringComparison]::OrdinalIgnoreCase)
    if (-not $MatchesExpectedExecutable -and -not $MatchesRuntimePid) {
        throw "Refusing to stop PID $($Listener.OwningProcess): executable does not match catalog runtime for '$Name'."
    }
    if (-not (Stop-ProcessTree $Process.Id)) {
        $WrapperStopFailed = $true
    }
}

$Deadline = (Get-Date).AddSeconds($ShutdownTimeoutSeconds)
do {
    $Remaining = @(Get-LocalModelListeners -Port $Service.endpoint.port)
    $RemainingControl = @(if ($ShutdownPort) { Get-LocalModelListeners -Port $ShutdownPort })
    $RemainingRuntime = @(
        if ($PidWrittenAt) {
            Get-Process -Name $RuntimeName -ErrorAction SilentlyContinue |
                Where-Object {
                    -not $_.HasExited -and
                    [string]::Equals($_.Path, $ExpectedExecutable, [System.StringComparison]::OrdinalIgnoreCase) -and
                    [math]::Abs(($PidWrittenAt - $_.StartTime).TotalSeconds) -lt 60
                }
        }
        if ($RuntimePid -and $RuntimePidWrittenAt) {
            $RecordedRuntime = Get-Process -Id $RuntimePid -ErrorAction SilentlyContinue
            if ($RecordedRuntime -and
                [math]::Abs(($RuntimePidWrittenAt - $RecordedRuntime.StartTime).TotalSeconds) -lt 60) {
                $RecordedRuntime
            }
        }
    )
    if ($Remaining.Count -eq 0 -and $RemainingControl.Count -eq 0 -and $RemainingRuntime.Count -eq 0) { break }
    Start-Sleep -Milliseconds 250
} while ((Get-Date) -lt $Deadline)
if ($Remaining.Count -gt 0 -or $RemainingControl.Count -gt 0 -or $RemainingRuntime.Count -gt 0) {
    $Hint = if ($WrapperStopFailed) { ' The process may be elevated; run the model manager as Administrator and retry.' } else { '' }
    throw "Service '$Name' still has a listener or owned runtime after cleanup.$Hint"
}

foreach ($OwnedPidPath in @($PidPath, $RuntimePidPath, $ControlTokenPath)) {
    if ($OwnedPidPath -and (Test-Path -LiteralPath $OwnedPidPath -PathType Leaf)) {
        Remove-Item -LiteralPath $OwnedPidPath -Force
    }
}

$Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
Add-Content -LiteralPath (Join-Path $Root '.agent_history.log') -Encoding UTF8 -Value "[$Stamp] [STOP] Catalog service $Name port=$($Service.endpoint.port)"
[pscustomobject]@{ status = 'stopped'; service = $Name; port = $Service.endpoint.port } | ConvertTo-Json

[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateNotNullOrEmpty()]
    [string]$Name,
    [ValidateRange(5, 600)]
    [int]$StartupTimeoutSeconds = 0
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$Root = $PSScriptRoot
. (Join-Path $Root 'lib\LocalModel.Common.ps1')
$Catalog = Read-LocalModelCatalog -Root $Root
$Service = Get-LocalModelService -Catalog $Catalog -Name $Name
if ($Service.access -ne 'http') {
    throw "Service '$Name' is CLI-only. Use $($Service.lifecycle.command_script)."
}

if (Test-LocalModelHealth -Uri $Service.endpoint.health_url) {
    [pscustomobject]@{ status = 'already-running'; service = $Name; endpoint = $Service.endpoint.base_url } | ConvertTo-Json
    exit 0
}
if (@(Get-LocalModelListeners -Port $Service.endpoint.port).Count -gt 0) {
    throw "Port $($Service.endpoint.port) is occupied by an unhealthy or unmanaged process."
}

foreach ($ConflictId in @($Service.runtime.conflicts_with)) {
    $Conflict = Get-LocalModelService -Catalog $Catalog -Name $ConflictId
    if ($Conflict.access -eq 'http' -and @(Get-LocalModelListeners -Port $Conflict.endpoint.port).Count -gt 0) {
        throw "Service '$Name' conflicts with active service '$ConflictId' on GPU $($Service.runtime.gpu)."
    }
}

$StartScript = Resolve-LocalModelPath -Root $Root -RelativePath $Service.lifecycle.start_script
if (-not (Test-Path -LiteralPath $StartScript -PathType Leaf)) {
    throw "Start script not found: $StartScript"
}
$Executable = Resolve-LocalModelPath -Root $Root -RelativePath $Service.runtime.expected_executable
if (-not (Test-Path -LiteralPath $Executable -PathType Leaf)) {
    throw "Runtime executable not found: $Executable"
}

$PidPath = Resolve-LocalModelPath -Root $Root -RelativePath $Service.lifecycle.pid_file
$LogRoot = Join-Path $Root "outputs\services\$Name"
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $PidPath), $LogRoot | Out-Null
$PidPreflightValue = "preflight-$([guid]::NewGuid().ToString('N'))"
Set-Content -LiteralPath $PidPath -Encoding ASCII -Value $PidPreflightValue
if ((Get-Content -LiteralPath $PidPath -Encoding ASCII -Raw).Trim() -ne $PidPreflightValue) {
    throw "Unable to verify PID file write access: $PidPath"
}
Remove-Item -LiteralPath $PidPath -Force
$StderrPath = Join-Path $LogRoot 'stderr.log'
$Shell = (Get-Process -Id $PID).Path
$Launcher = Join-Path $Root 'lib\Invoke-LocalModelService.ps1'
$Arguments = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $Launcher, '-Name', $Name)
Repair-LocalModelProcessPathEnvironment
$QuotedArguments = $Arguments | ForEach-Object {
    if ($_ -match '[\s"]') { '"' + ($_ -replace '"', '\"') + '"' } else { [string]$_ }
}
$StartInfo = New-Object System.Diagnostics.ProcessStartInfo
$StartInfo.FileName = $Shell
$StartInfo.Arguments = $QuotedArguments -join ' '
$StartInfo.WorkingDirectory = $Root
$StartInfo.UseShellExecute = $true
$StartInfo.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
$Process = [System.Diagnostics.Process]::Start($StartInfo)
if (-not $Process) { throw "Failed to start service wrapper for '$Name'." }
Set-Content -LiteralPath $PidPath -Encoding ASCII -Value $Process.Id

$Timeout = if ($StartupTimeoutSeconds -gt 0) { $StartupTimeoutSeconds } else { [int]$Service.lifecycle.startup_timeout_seconds }
$Deadline = (Get-Date).AddSeconds($Timeout)
try {
    while ((Get-Date) -lt $Deadline -and -not (Test-LocalModelHealth -Uri $Service.endpoint.health_url)) {
        if ($Process.HasExited) {
            throw "Service '$Name' exited during startup with code $($Process.ExitCode). See $StderrPath"
        }
        Start-Sleep -Milliseconds 500
    }
    if (-not (Test-LocalModelHealth -Uri $Service.endpoint.health_url)) {
        throw "Service '$Name' did not become healthy within $Timeout seconds. See $StderrPath"
    }
} catch {
    if (-not $Process.HasExited) {
        & taskkill.exe /PID $Process.Id /T /F 2>$null | Out-Null
    }
    if (@(Get-LocalModelListeners -Port $Service.endpoint.port).Count -eq 0) {
        foreach ($PropertyName in @('pid_file', 'runtime_pid_file', 'control_token_file')) {
            $Property = $Service.lifecycle.PSObject.Properties[$PropertyName]
            if ($Property -and $Property.Value) {
                $OwnedPath = Resolve-LocalModelPath -Root $Root -RelativePath ([string]$Property.Value)
                if (Test-Path -LiteralPath $OwnedPath -PathType Leaf) {
                    Remove-Item -LiteralPath $OwnedPath -Force
                }
            }
        }
    }
    throw
}

$Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
Add-Content -LiteralPath (Join-Path $Root '.agent_history.log') -Encoding UTF8 -Value "[$Stamp] [START] Catalog service $Name wrapper_pid=$($Process.Id) endpoint=$($Service.endpoint.base_url)"
[pscustomobject]@{
    status = 'ok'
    service = $Name
    endpoint = $Service.endpoint.base_url
    health = $Service.endpoint.health_url
    wrapper_pid = $Process.Id
} | ConvertTo-Json

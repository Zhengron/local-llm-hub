[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$ProjectRoot = $PSScriptRoot
$AuditPath = Join-Path $ProjectRoot '.agent_history.log'
$StopManager = Join-Path $ProjectRoot 'Stop-LocalModel.ps1'
$ServiceNames = @('faster-whisper', 'qwen3-tts', 'sd-turbo', 'qwen-text')
$Stopped = [System.Collections.Generic.List[string]]::new()
$Failures = [System.Collections.Generic.List[string]]::new()

foreach ($Name in $ServiceNames) {
    try {
        & $StopManager -Name $Name
        $Stopped.Add($Name)
    } catch {
        $Failures.Add("$Name`: $($_.Exception.Message)")
    }
}

$Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
Add-Content -LiteralPath $AuditPath -Encoding UTF8 -Value "[$Stamp] [STOP] Central service stack stopped=$($Stopped -join ',') failed=$($Failures.Count)"
if ($Failures.Count -gt 0) {
    throw "Service stack stop completed with failures: $($Failures -join ' | ')"
}
Write-Host '[STOPPED] Central model services'

[CmdletBinding()]
param(
    [switch]$Restart
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$ProjectRoot = $PSScriptRoot
$CatalogPath = Join-Path $ProjectRoot 'SERVICE_CATALOG.json'
$AuditPath = Join-Path $ProjectRoot '.agent_history.log'
$StartManager = Join-Path $ProjectRoot 'Start-LocalModel.ps1'
$StopManager = Join-Path $ProjectRoot 'Stop-LocalModel.ps1'
$ServiceNames = @('qwen-text', 'sd-turbo', 'qwen3-tts', 'faster-whisper')

function Test-ServiceHealth([string]$Uri) {
    try {
        $Response = Invoke-WebRequest -UseBasicParsing -Uri $Uri -TimeoutSec 3
        return $Response.StatusCode -ge 200 -and $Response.StatusCode -lt 400
    } catch {
        return $false
    }
}

$Catalog = Get-Content -LiteralPath $CatalogPath -Raw -Encoding UTF8 | ConvertFrom-Json
$ById = @{}
foreach ($Service in $Catalog.services) { $ById[$Service.id] = $Service }
foreach ($Name in $ServiceNames) {
    if (-not $ById.ContainsKey($Name) -or $ById[$Name].access -ne 'http') {
        throw "Stack service '$Name' is missing from the HTTP service catalog"
    }
}

if ($Restart) { & (Join-Path $ProjectRoot 'Stop-ServiceStack.ps1') }

$Started = [System.Collections.Generic.List[string]]::new()
try {
    foreach ($Name in $ServiceNames) {
        $Service = $ById[$Name]
        if (Test-ServiceHealth -Uri $Service.endpoint.health_url) {
            Write-Host "[READY] $Name $($Service.endpoint.health_url)"
            continue
        }
        & $StartManager -Name $Name
        $Started.Add($Name)
        if (-not (Test-ServiceHealth -Uri $Service.endpoint.health_url)) {
            throw "Service '$Name' did not pass its catalog health check after startup"
        }
        Write-Host "[READY] $Name $($Service.endpoint.health_url)"
    }
} catch {
    for ($Index = $Started.Count - 1; $Index -ge 0; $Index--) {
        try { & $StopManager -Name $Started[$Index] } catch { Write-Warning $_.Exception.Message }
    }
    throw
}

$Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
Add-Content -LiteralPath $AuditPath -Encoding UTF8 -Value "[$Stamp] [START] Central service stack healthy: $($ServiceNames -join ',')"
[pscustomobject]@{
    status = 'ok'
    services = @($ServiceNames | ForEach-Object {
        [pscustomobject]@{ id = $_; endpoint = $ById[$_].endpoint.base_url }
    })
} | ConvertTo-Json -Depth 4

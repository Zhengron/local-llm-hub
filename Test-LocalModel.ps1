[CmdletBinding()]
param(
    [string]$Name,
    [switch]$Online,
    [switch]$SkipAssetCheck
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$Root = $PSScriptRoot
. (Join-Path $Root 'lib\LocalModel.Common.ps1')
$Catalog = Read-LocalModelCatalog -Root $Root
$Services = if ([string]::IsNullOrWhiteSpace($Name)) {
    @($Catalog.services)
} else {
    @(Get-LocalModelService -Catalog $Catalog -Name $Name)
}
$Results = New-Object System.Collections.Generic.List[object]

function Add-Check([string]$Service, [string]$Check, [bool]$Passed, [string]$Detail) {
    $Results.Add([pscustomobject]@{
        service = $Service
        check = $Check
        passed = $Passed
        detail = $Detail
    })
}

$ActualRoot = [System.IO.Path]::GetFullPath($Root).TrimEnd('\')
$DeclaredRoot = [System.IO.Path]::GetFullPath([string]$Catalog.root).TrimEnd('\')
Add-Check -Service 'catalog' -Check 'root' -Passed ([string]::Equals($ActualRoot, $DeclaredRoot, [System.StringComparison]::OrdinalIgnoreCase)) -Detail $DeclaredRoot
Add-Check -Service 'catalog' -Check 'schema' -Passed (Test-Path -LiteralPath (Join-Path $Root 'SERVICE_CATALOG.schema.json') -PathType Leaf) -Detail 'SERVICE_CATALOG.schema.json'

$Ids = @($Catalog.services | Select-Object -ExpandProperty id)
$Ports = @($Catalog.services | Where-Object { $null -ne $_.endpoint } | ForEach-Object { [int]$_.endpoint.port })
Add-Check -Service 'catalog' -Check 'unique-service-ids' -Passed (($Ids | Select-Object -Unique).Count -eq $Ids.Count) -Detail ($Ids -join ',')
Add-Check -Service 'catalog' -Check 'unique-ports' -Passed (($Ports | Select-Object -Unique).Count -eq $Ports.Count) -Detail ($Ports -join ',')

foreach ($Service in $Services) {
    if ($Service.access -eq 'http') {
        $Loopback = (Test-LocalModelLoopbackUri -Value $Service.endpoint.base_url) -and
            (Test-LocalModelLoopbackUri -Value $Service.endpoint.health_url)
        Add-Check -Service $Service.id -Check 'loopback-endpoint' -Passed $Loopback -Detail $Service.endpoint.base_url
        $StartScript = Resolve-LocalModelPath -Root $Root -RelativePath $Service.lifecycle.start_script
        Add-Check -Service $Service.id -Check 'start-script' -Passed (Test-Path -LiteralPath $StartScript -PathType Leaf) -Detail $Service.lifecycle.start_script
    } else {
        $CommandScript = Resolve-LocalModelPath -Root $Root -RelativePath $Service.lifecycle.command_script
        Add-Check -Service $Service.id -Check 'command-script' -Passed (Test-Path -LiteralPath $CommandScript -PathType Leaf) -Detail $Service.lifecycle.command_script
    }

    $Executable = Resolve-LocalModelPath -Root $Root -RelativePath $Service.runtime.expected_executable
    Add-Check -Service $Service.id -Check 'runtime' -Passed ($SkipAssetCheck -or (Test-Path -LiteralPath $Executable -PathType Leaf)) -Detail $Service.runtime.expected_executable

    foreach ($Kind in @('models', 'runtimes', 'workflows')) {
        if (-not $Service.paths.PSObject.Properties.Name.Contains($Kind)) { continue }
        foreach ($RelativePath in @($Service.paths.$Kind)) {
            $ManagedPath = Resolve-LocalModelPath -Root $Root -RelativePath $RelativePath
            Add-Check -Service $Service.id -Check $Kind -Passed ($SkipAssetCheck -or (Test-Path -LiteralPath $ManagedPath)) -Detail $RelativePath
        }
    }

    foreach ($Conflict in @($Service.runtime.conflicts_with)) {
        Add-Check -Service $Service.id -Check 'conflict-reference' -Passed ($Conflict -in $Ids) -Detail $Conflict
    }

    if ($Online -and $Service.access -eq 'http') {
        Add-Check -Service $Service.id -Check 'online-health' -Passed (Test-LocalModelHealth -Uri $Service.endpoint.health_url -TimeoutSeconds 5) -Detail $Service.endpoint.health_url
    }
}

$Results | Format-Table -AutoSize
$Failed = @($Results | Where-Object { -not $_.passed })
if ($Failed.Count -gt 0) {
    throw "$($Failed.Count) local model catalog check(s) failed."
}

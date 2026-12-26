[CmdletBinding()]
param(
    [string]$Name,
    [switch]$AsJson
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$Root = $PSScriptRoot
. (Join-Path $Root 'lib\LocalModel.Common.ps1')
$Catalog = Read-LocalModelCatalog -Root $Root
$Selection = if ([string]::IsNullOrWhiteSpace($Name)) {
    @($Catalog.services)
} else {
    @(Get-LocalModelService -Catalog $Catalog -Name $Name)
}

if ($AsJson) {
    if ([string]::IsNullOrWhiteSpace($Name)) {
        $Catalog | ConvertTo-Json -Depth 12
    } else {
        $Selection[0] | ConvertTo-Json -Depth 12
    }
    exit 0
}

$Selection | ForEach-Object {
    [pscustomobject]@{
        Name = $_.id
        Access = $_.access
        Protocol = $_.protocol
        Capabilities = $_.capabilities -join ','
        Endpoint = if ($null -eq $_.endpoint) { '-' } else { $_.endpoint.base_url }
        GpuMode = $_.runtime.gpu_mode
    }
} | Format-Table -AutoSize

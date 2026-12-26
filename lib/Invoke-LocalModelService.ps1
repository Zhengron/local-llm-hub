[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateNotNullOrEmpty()]
    [string]$Name
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$Root = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot 'LocalModel.Common.ps1')
$Catalog = Read-LocalModelCatalog -Root $Root
$Service = Get-LocalModelService -Catalog $Catalog -Name $Name
if ($Service.access -ne 'http') {
    throw "Service '$Name' is not an HTTP daemon."
}

$StartScript = Resolve-LocalModelPath -Root $Root -RelativePath $Service.lifecycle.start_script
$LogRoot = Join-Path $Root "outputs\services\$Name"
New-Item -ItemType Directory -Force -Path $LogRoot | Out-Null
$StdoutPath = Join-Path $LogRoot 'stdout.log'
$StderrPath = Join-Path $LogRoot 'stderr.log'
$StartParameters = @{}
foreach ($Property in $Service.lifecycle.start_parameters.PSObject.Properties) {
    $StartParameters[$Property.Name] = $Property.Value
}
Set-Content -LiteralPath $StdoutPath -Encoding UTF8 -Value ''
Set-Content -LiteralPath $StderrPath -Encoding UTF8 -Value ''

try {
    Start-Transcript -LiteralPath $StdoutPath -Force | Out-Null
    & $StartScript @StartParameters
    exit $LASTEXITCODE
} catch {
    $_ | Out-String | Add-Content -LiteralPath $StderrPath -Encoding UTF8
    exit 1
} finally {
    try { Stop-Transcript | Out-Null } catch { }
}

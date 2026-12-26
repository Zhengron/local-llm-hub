[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [string]$Prompt,

    [string]$NegativePrompt = '',

    [ValidateRange(256, 2048)]
    [int]$Width = 1024,

    [ValidateRange(256, 2048)]
    [int]$Height = 1024,

    [ValidateRange(1, 50)]
    [int]$Steps = 25,

    [ValidateRange(-1, 2147483647)]
    [long]$Seed = -1,

    [ValidatePattern('^[A-Za-z0-9_-]+$')]
    [string]$FilenamePrefix = 'qwen-image-2.1',

    [uri]$BaseUri = 'http://127.0.0.1:8191',

    [ValidateRange(30, 7200)]
    [int]$TimeoutSeconds = 1800
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

if ([string]::IsNullOrWhiteSpace($Prompt)) {
    throw 'Prompt cannot be empty or whitespace.'
}
if (($Width % 32) -ne 0 -or ($Height % 32) -ne 0) {
    throw 'Width and height must both be multiples of 32.'
}
if ($BaseUri.Scheme -ne 'http' -or $BaseUri.Host -notin @('127.0.0.1', 'localhost', '::1')) {
    throw 'BaseUri must be a loopback HTTP address.'
}
if ($Seed -eq -1) {
    $Seed = Get-Random -Minimum 0 -Maximum 2147483647
}

$ProjectRoot = $PSScriptRoot
$WorkflowPath = Join-Path $ProjectRoot 'workflows\qwen-image-2.1-t2i-api.json'
$OutputRoot = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot 'outputs\qwen-image-2.1'))
$AuditPath = Join-Path $ProjectRoot '.agent_history.log'
if (-not (Test-Path -LiteralPath $WorkflowPath -PathType Leaf)) {
    throw "Workflow is missing: $WorkflowPath"
}

$Base = $BaseUri.AbsoluteUri.TrimEnd('/')
try {
    Invoke-RestMethod -Uri "$Base/system_stats" -Method Get -TimeoutSec 10 | Out-Null
} catch {
    throw "Qwen-Image 2.1 ComfyUI is not reachable at $Base. Start it with .\Start-QwenImage21-ComfyUI.ps1. $($_.Exception.Message)"
}

$Workflow = Get-Content -LiteralPath $WorkflowPath -Raw -Encoding UTF8 | ConvertFrom-Json
$Workflow.'4'.inputs.prompt = $Prompt
$Workflow.'4'.inputs.negative_prompt = $NegativePrompt
$Workflow.'4'.inputs.resolution = [Math]::Max($Width, $Height)
$Workflow.'5'.inputs.width = $Width
$Workflow.'5'.inputs.height = $Height
$Workflow.'6'.inputs.seed = $Seed
$Workflow.'6'.inputs.steps = $Steps
$Workflow.'8'.inputs.filename_prefix = $FilenamePrefix

$Body = @{
    client_id = [guid]::NewGuid().ToString()
    prompt = $Workflow
} | ConvertTo-Json -Depth 20
$BodyBytes = [System.Text.Encoding]::UTF8.GetBytes($Body)

$Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
Add-Content -LiteralPath $AuditPath -Encoding UTF8 -Value "[$Stamp] [GENERATE] Qwen-Image 2.1 ${Width}x${Height}, steps=$Steps, seed=$Seed"
$Queued = Invoke-RestMethod -Uri "$Base/prompt" -Method Post -ContentType 'application/json; charset=utf-8' -Body $BodyBytes -TimeoutSec 30
if (-not $Queued.prompt_id) {
    throw 'ComfyUI did not return a prompt_id.'
}

$Deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
$Entry = $null
do {
    Start-Sleep -Seconds 2
    $History = Invoke-RestMethod -Uri "$Base/history/$($Queued.prompt_id)" -Method Get -TimeoutSec 30
    $HistoryProperty = $History.PSObject.Properties[$Queued.prompt_id]
    $Entry = if ($null -eq $HistoryProperty) { $null } else { $HistoryProperty.Value }
    if ($null -ne $Entry) {
        if ($Entry.status.status_str -eq 'error') {
            $Messages = $Entry.status.messages | ConvertTo-Json -Depth 10 -Compress
            throw "ComfyUI generation failed: $Messages"
        }
        if ($Entry.status.completed) {
            break
        }
    }
} while ([DateTime]::UtcNow -lt $Deadline)

if ($null -eq $Entry -or -not $Entry.status.completed) {
    throw "Timed out after $TimeoutSeconds seconds waiting for prompt $($Queued.prompt_id)."
}

$Images = @($Entry.outputs.'8'.images)
if ($Images.Count -eq 0) {
    throw 'ComfyUI completed without returning an image.'
}

foreach ($Image in $Images) {
    $RelativePath = if ([string]::IsNullOrEmpty($Image.subfolder)) {
        $Image.filename
    } else {
        Join-Path $Image.subfolder $Image.filename
    }
    $FullPath = [System.IO.Path]::GetFullPath((Join-Path $OutputRoot $RelativePath))
    if (-not $FullPath.StartsWith($OutputRoot + [System.IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'ComfyUI returned an output path outside the project.'
    }
    [pscustomobject]@{
        PromptId = $Queued.prompt_id
        Seed = $Seed
        Image = $FullPath
    }
}

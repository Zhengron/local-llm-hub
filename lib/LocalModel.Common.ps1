function Read-LocalModelCatalog {
    param([Parameter(Mandatory)][string]$Root)

    $CatalogPath = Join-Path $Root 'SERVICE_CATALOG.json'
    if (-not (Test-Path -LiteralPath $CatalogPath -PathType Leaf)) {
        throw "Service catalog not found: $CatalogPath"
    }
    return Get-Content -LiteralPath $CatalogPath -Encoding UTF8 -Raw | ConvertFrom-Json
}

function Get-LocalModelService {
    param(
        [Parameter(Mandatory)]$Catalog,
        [Parameter(Mandatory)][string]$Name
    )

    $Matches = @($Catalog.services | Where-Object { $_.id -eq $Name })
    if ($Matches.Count -ne 1) {
        $Known = @($Catalog.services | Select-Object -ExpandProperty id) -join ', '
        throw "Unknown local model service '$Name'. Known services: $Known"
    }
    return $Matches[0]
}

function Resolve-LocalModelPath {
    param(
        [Parameter(Mandatory)][string]$Root,
        [Parameter(Mandatory)][string]$RelativePath
    )

    if ([System.IO.Path]::IsPathRooted($RelativePath)) {
        throw "Catalog path must be relative: $RelativePath"
    }
    $RootPath = [System.IO.Path]::GetFullPath($Root).TrimEnd('\')
    $Resolved = [System.IO.Path]::GetFullPath((Join-Path $RootPath $RelativePath))
    $Prefix = $RootPath + [System.IO.Path]::DirectorySeparatorChar
    if (-not $Resolved.StartsWith($Prefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Catalog path escapes local-llm: $RelativePath"
    }
    return $Resolved
}

function Test-LocalModelLoopbackUri {
    param([Parameter(Mandatory)][string]$Value)

    try { $Uri = [uri]$Value } catch { return $false }
    return $Uri.Scheme -eq 'http' -and $Uri.Host -in @('127.0.0.1', 'localhost', '::1')
}

function Test-LocalModelHealth {
    param(
        [Parameter(Mandatory)][string]$Uri,
        [int]$TimeoutSeconds = 3
    )

    try {
        $Response = Invoke-WebRequest -UseBasicParsing -Uri $Uri -TimeoutSec $TimeoutSeconds
        return $Response.StatusCode -ge 200 -and $Response.StatusCode -lt 400
    } catch {
        return $false
    }
}

function Get-LocalModelListeners {
    param([Parameter(Mandatory)][int]$Port)

    try {
        return @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop)
    } catch {
        # Get-NetTCPConnection requires elevated CIM access on some Windows
        # installations. netstat still exposes the owning PID without elevation.
        $PreviousErrorActionPreference = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try {
            $Lines = @(& netstat.exe -ano -p tcp 2>$null)
            if ($LASTEXITCODE -ne 0) {
                throw "Unable to enumerate TCP listeners for port $Port."
            }
        } finally {
            $ErrorActionPreference = $PreviousErrorActionPreference
        }

        return @(
            foreach ($Line in $Lines) {
                if ($Line -match '^\s*TCP\s+\S+:(?<Port>\d+)\s+\S+\s+LISTENING\s+(?<Pid>\d+)\s*$' -and
                    [int]$Matches.Port -eq $Port) {
                    [pscustomobject]@{
                        LocalPort = $Port
                        OwningProcess = [int]$Matches.Pid
                    }
                }
            }
        )
    }
}

function Repair-LocalModelProcessPathEnvironment {
    $ProcessEnvironment = [System.Environment]::GetEnvironmentVariables()
    $PathKeys = @(
        $ProcessEnvironment.Keys | Where-Object {
            [string]::Equals([string]$_, 'PATH', [System.StringComparison]::OrdinalIgnoreCase)
        }
    )
    if ($PathKeys.Count -le 1) { return }

    $Segments = New-Object System.Collections.Generic.List[string]
    $SeenSegments = @{}
    foreach ($PathKey in $PathKeys) {
        foreach ($Segment in ([string]$ProcessEnvironment[$PathKey] -split ';')) {
            $Trimmed = $Segment.Trim()
            if (-not $Trimmed) { continue }
            $Normalized = $Trimmed.ToUpperInvariant()
            if (-not $SeenSegments.ContainsKey($Normalized)) {
                $SeenSegments[$Normalized] = $true
                $Segments.Add($Trimmed)
            }
        }
        [System.Environment]::SetEnvironmentVariable([string]$PathKey, $null, 'Process')
    }
    [System.Environment]::SetEnvironmentVariable('Path', ($Segments -join ';'), 'Process')
}

function Resolve-LocalModelActiveModelPath {
    param(
        [Parameter(Mandatory)][string]$Root,
        [Parameter(Mandatory)][string]$ModelKey
    )

    $ActivePath = Join-Path $Root "models\$ModelKey\active.json"
    if (-not (Test-Path -LiteralPath $ActivePath -PathType Leaf)) {
        throw "Missing active model metadata: $ActivePath"
    }
    $Active = Get-Content -LiteralPath $ActivePath -Raw -Encoding UTF8 | ConvertFrom-Json
    if (-not $Active.path -or -not $Active.provider -or -not $Active.model_id) {
        throw "Invalid active model metadata: $ActivePath"
    }
    $Resolved = Resolve-LocalModelPath -Root $Root -RelativePath ([string]$Active.path)
    if (-not (Test-Path -LiteralPath $Resolved -PathType Container)) {
        throw "Active model directory not found: $Resolved"
    }
    return $Resolved
}

function ConvertTo-LocalModelWslPath {
    param([Parameter(Mandatory)][string]$WindowsPath)

    $FullPath = [System.IO.Path]::GetFullPath($WindowsPath)
    if ($FullPath -notmatch '^(?<Drive>[A-Za-z]):\\(?<Rest>.*)$') {
        throw "Only local drive paths can be mapped into WSL: $FullPath"
    }
    $Drive = $Matches.Drive.ToLowerInvariant()
    $Rest = $Matches.Rest.Replace('\', '/')
    return "/mnt/$Drive/$Rest"
}

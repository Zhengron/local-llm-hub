[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$Root = [System.IO.Path]::GetFullPath($PSScriptRoot)
$Destination = Join-Path $Root 'models\dasiwa-minimax-h3\DasiwaMinimaxH3_dasiwaHybridV1.safetensors'
$PartPath = "$Destination.part"
$ExpectedHash = '2255091D505CB9205148F1AB5C9A6D2AC397226112E1882650B1451D12F74F25'
$Uri = 'https://civitai.com/api/download/models/3251526?fileId=3156811'
$Token = [Environment]::GetEnvironmentVariable('CIVITAI_TOKEN', 'Process')
$AuditPath = Join-Path $Root '.agent_history.log'

if ([string]::IsNullOrWhiteSpace($Token) -and (Test-Path -LiteralPath (Join-Path $Root '.env') -PathType Leaf)) {
    foreach ($Line in Get-Content -LiteralPath (Join-Path $Root '.env') -Encoding UTF8) {
        if ($Line -match '^\s*CIVITAI_TOKEN\s*=\s*(.+?)\s*$') {
            $Token = $Matches[1].Trim().Trim('"').Trim("'")
            break
        }
    }
}
if ([string]::IsNullOrWhiteSpace($Token)) {
    throw 'CIVITAI_TOKEN is required in the process environment or an existing .env file; it is never written to disk or command logs.'
}
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Destination) | Out-Null
if (Test-Path -LiteralPath $Destination -PathType Leaf) {
    $Hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $Destination).Hash
    if ($Hash -eq $ExpectedHash) { Write-Host '[SKIP] Dasiwa Hybrid v1 already verified'; return }
    throw "Existing Dasiwa file hash mismatch: $Hash"
}

Add-Type -AssemblyName System.Net.Http
$Handler = [System.Net.Http.HttpClientHandler]::new()
$Handler.AllowAutoRedirect = $true
$Client = [System.Net.Http.HttpClient]::new($Handler)
$Client.Timeout = [System.Threading.Timeout]::InfiniteTimeSpan
$Start = if (Test-Path -LiteralPath $PartPath) { (Get-Item -LiteralPath $PartPath).Length } else { 0 }
$Request = [System.Net.Http.HttpRequestMessage]::new([System.Net.Http.HttpMethod]::Get, $Uri)
$Request.Headers.Authorization = [System.Net.Http.Headers.AuthenticationHeaderValue]::new('Bearer', $Token)
if ($Start -gt 0) { $Request.Headers.Range = [System.Net.Http.Headers.RangeHeaderValue]::new($Start, $null) }
$Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
Add-Content -LiteralPath $AuditPath -Encoding UTF8 -Value "[$Stamp] [DOWNLOAD] Start Civitai Dasiwa Hybrid v1 with process-scoped token and Range resume"
$Response = $Client.SendAsync($Request, [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead).GetAwaiter().GetResult()
if (-not $Response.IsSuccessStatusCode) { throw "Civitai download failed with HTTP $([int]$Response.StatusCode). Sign in or refresh CIVITAI_TOKEN." }
$Append = ($Start -gt 0 -and $Response.StatusCode -eq [System.Net.HttpStatusCode]::PartialContent)
if (-not $Append) { $Start = 0 }
$Mode = if ($Append) { [IO.FileMode]::Append } else { [IO.FileMode]::Create }
$Stream = $Response.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
$File = [IO.FileStream]::new($PartPath, $Mode, [IO.FileAccess]::Write, [IO.FileShare]::None, 1048576, $false)
$Buffer = New-Object byte[] 1048576
$Total = $Start
$Next = $Start + 134217728
try {
    while (($Read = $Stream.Read($Buffer, 0, $Buffer.Length)) -gt 0) {
        $File.Write($Buffer, 0, $Read)
        $Total += $Read
        if ($Total -ge $Next) { Write-Host "[PROGRESS] $([math]::Round($Total/1GB,2)) GiB"; $Next += 134217728 }
    }
} finally {
    $File.Dispose(); $Stream.Dispose(); $Response.Dispose(); $Request.Dispose(); $Client.Dispose(); $Handler.Dispose()
}
Move-Item -LiteralPath $PartPath -Destination $Destination -Force
$Hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $Destination).Hash
if ($Hash -ne $ExpectedHash) { throw "Dasiwa file hash mismatch after download: $Hash" }
$Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
Add-Content -LiteralPath $AuditPath -Encoding UTF8 -Value "[$Stamp] [SUCCESS] Civitai Dasiwa Hybrid v1 downloaded and SHA-256 verified"
Get-Item -LiteralPath $Destination

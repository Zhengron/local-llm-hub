[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Root = [System.IO.Path]::GetFullPath($PSScriptRoot)
$Destination = Join-Path $Root 'models\minimax-h3-pinkfluffy\PinkFluffyBunny-unpruned-fl2va-v2-rank128.safetensors'
$PartPath = "$Destination.part"
$Uri = 'https://huggingface.co/SexGod1979/PinkFluffyBunny-MiniMax-H3/resolve/main/PinkFluffyBunny-unpruned-fl2va-v2-rank128.safetensors?download=true'
$ExpectedBytes = [int64]1121253992
$AuditPath = Join-Path $Root '.agent_history.log'
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Destination) | Out-Null
if (Test-Path -LiteralPath $Destination -PathType Leaf) {
    $Length = (Get-Item -LiteralPath $Destination).Length
    if ($Length -eq $ExpectedBytes) { Write-Host "[SKIP] PinkFluffyBunny LoRA already verified by size ($Length bytes)"; return }
    throw "Existing PinkFluffyBunny file has unexpected size: $Length (expected $ExpectedBytes)."
}
Add-Type -AssemblyName System.Net.Http
$Handler = [System.Net.Http.HttpClientHandler]::new(); $Handler.AllowAutoRedirect = $true
$Client = [System.Net.Http.HttpClient]::new($Handler); $Client.Timeout = [System.Threading.Timeout]::InfiniteTimeSpan
$Start = if (Test-Path -LiteralPath $PartPath) { (Get-Item -LiteralPath $PartPath).Length } else { 0 }
$Request = [System.Net.Http.HttpRequestMessage]::new([System.Net.Http.HttpMethod]::Get, $Uri)
if ($Start -gt 0) { $Request.Headers.Range = [System.Net.Http.Headers.RangeHeaderValue]::new($Start, $null) }
Add-Content -LiteralPath $AuditPath -Encoding UTF8 -Value "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')] [DOWNLOAD] Start PinkFluffyBunny MiniMax H3 LoRA with Range resume"
$Response = $Client.SendAsync($Request, [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead).GetAwaiter().GetResult()
if (-not $Response.IsSuccessStatusCode) { throw "PinkFluffyBunny download failed with HTTP $([int]$Response.StatusCode)." }
$Append = ($Start -gt 0 -and $Response.StatusCode -eq [System.Net.HttpStatusCode]::PartialContent); if (-not $Append) { $Start = 0 }
$Mode = if ($Append) { [IO.FileMode]::Append } else { [IO.FileMode]::Create }
$Stream = $Response.Content.ReadAsStreamAsync().GetAwaiter().GetResult(); $File = [IO.FileStream]::new($PartPath, $Mode, [IO.FileAccess]::Write, [IO.FileShare]::None, 1048576, $false)
$Buffer = New-Object byte[] 1048576; $Total = $Start; $Next = $Start + 134217728
try { while (($Read = $Stream.Read($Buffer, 0, $Buffer.Length)) -gt 0) { $File.Write($Buffer, 0, $Read); $Total += $Read; if ($Total -ge $Next) { Write-Host "[PROGRESS] $([math]::Round($Total/1GB,2)) GiB"; $Next += 134217728 } } }
finally { $File.Dispose(); $Stream.Dispose(); $Response.Dispose(); $Request.Dispose(); $Client.Dispose(); $Handler.Dispose() }
if ((Get-Item -LiteralPath $PartPath).Length -ne $ExpectedBytes) { throw "PinkFluffyBunny size mismatch: $((Get-Item -LiteralPath $PartPath).Length) (expected $ExpectedBytes)." }
Move-Item -LiteralPath $PartPath -Destination $Destination -Force
$Hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $Destination).Hash
Add-Content -LiteralPath $AuditPath -Encoding UTF8 -Value "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')] [SUCCESS] PinkFluffyBunny LoRA downloaded; bytes=$ExpectedBytes sha256=$Hash"
Write-Host "[SUCCESS] PinkFluffyBunny LoRA downloaded; SHA-256 $Hash"
Get-Item -LiteralPath $Destination

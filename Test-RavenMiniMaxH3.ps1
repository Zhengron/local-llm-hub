[CmdletBinding()]
param(
    [switch]$MetadataOnly
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$Root = [System.IO.Path]::GetFullPath($PSScriptRoot)
$Adapter = Join-Path $Root 'models\minimax-h3-raven\minimax_h3_raven_streaming_lora_4nfe_preview.safetensors'
$ExpectedBytes = [int64]5057484112
if (-not (Test-Path -LiteralPath $Adapter -PathType Leaf)) { throw "RAVEN adapter is missing: $Adapter" }
$Length = (Get-Item -LiteralPath $Adapter).Length
if ($Length -ne $ExpectedBytes) { throw "RAVEN adapter size mismatch: $Length (expected $ExpectedBytes)" }

$File = [IO.File]::OpenRead($Adapter)
try {
    $Prefix = New-Object byte[] 8
    if ($File.Read($Prefix, 0, 8) -ne 8) { throw 'RAVEN adapter is truncated before the safetensors header.' }
    $HeaderLength = [BitConverter]::ToUInt64($Prefix, 0)
    if ($HeaderLength -lt 2 -or $HeaderLength -gt 100MB) { throw "Invalid safetensors header length: $HeaderLength" }
    $HeaderBytes = New-Object byte[] ([int]$HeaderLength)
    if ($File.Read($HeaderBytes, 0, $HeaderBytes.Length) -ne $HeaderBytes.Length) { throw 'RAVEN safetensors header is truncated.' }
    $Header = [Text.Encoding]::UTF8.GetString($HeaderBytes) | ConvertFrom-Json
} finally { $File.Dispose() }
$Names = @($Header.PSObject.Properties.Name | Where-Object { $_ -ne '__metadata__' })
if ($Names.Count -eq 0) { throw 'RAVEN safetensors contains no tensors.' }
$LoraNames = @($Names | Where-Object { $_ -match 'lora|adapter|peft' })
if ($LoraNames.Count -eq 0) { throw 'RAVEN file does not look like a PEFT/LoRA adapter.' }
$Sha256 = [Security.Cryptography.SHA256]::Create()
$HashStream = [IO.File]::OpenRead($Adapter)
try {
    $HashBytes = $Sha256.ComputeHash($HashStream)
    $Hash = ([BitConverter]::ToString($HashBytes)).Replace('-', '')
} finally {
    $HashStream.Dispose()
    $Sha256.Dispose()
}
Write-Host "[SUCCESS] RAVEN metadata valid; tensors=$($Names.Count), lora_keys=$($LoraNames.Count), bytes=$Length, sha256=$Hash"

if ($MetadataOnly) { return }
throw 'RAVEN is not deployable through stable-diffusion.cpp: the adapter requires the upstream Linux RAVEN runtime or its ComfyUI nodes. This Windows 16GB host cannot claim a local generation smoke test.'

[CmdletBinding()]
param(
    [ValidateSet('Base','Reference','All')][string]$Group = 'All',
    [ValidateRange(1, 100)][int]$MaxAttempts = 20
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Revision = 'a98869194787969724c7425d95d0ed73ce9202af'
$Items = @(
    @('Base', 'diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors', 20970379616L, 'e889202c41dafb67b10d67b97f0d8541508036a6090af23425a5c2615d03c47a'),
    @('Base', 'text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors', 15687142551L, '35a88d51044231fe332301d7a62aa81e3f2cba62febeb446e2c1e3e0ef76f2c6'),
    @('Reference', 'diffusion_models/minimax_h3_ref2va_pruned_int8_convrot.safetensors', 20970379616L, '9255f52b6677845ad238f20dfaafa94727053694127ab7f255c048f0f9365779')
)
foreach ($Item in $Items) {
    if ($Group -ne 'All' -and $Item[0] -ne $Group) { continue }
    $Target = Join-Path $PSScriptRoot ('models/minimax-h3-comfyui/' + $Item[1])
    $Partial = $Target + '.part'
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Target) | Out-Null
    Add-Content -LiteralPath (Join-Path $PSScriptRoot '.agent_history.log') -Encoding UTF8 -Value "[$(Get-Date -Format o)] [DOWNLOAD] Verify/download pinned Comfy H3 $($Item[1])"
    if (-not (Test-Path -LiteralPath $Target)) {
        $Url = "https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/$Revision/$($Item[1])"
        $Downloaded = $false
        for ($Attempt = 1; $Attempt -le $MaxAttempts; $Attempt++) {
            Write-Host "[EXEC] Download attempt $Attempt/$MaxAttempts for $($Item[1])"
            & curl.exe --location --fail --retry 5 --retry-all-errors --connect-timeout 30 --continue-at - --output $Partial $Url
            if ($LASTEXITCODE -eq 0) {
                $Downloaded = $true
                break
            }
            if ($Attempt -lt $MaxAttempts) {
                Start-Sleep -Seconds ([Math]::Min(60, 5 * $Attempt))
            }
        }
        if (-not $Downloaded) { throw "Download failed after $MaxAttempts attempts; resumable partial retained: $Partial" }
        if ((Get-Item -LiteralPath $Partial).Length -ne $Item[2]) { throw "Size mismatch: $Partial" }
        Write-Host "[EXEC] SHA256 $($Item[1])"
        if ((Get-FileHash -LiteralPath $Partial -Algorithm SHA256).Hash.ToLowerInvariant() -ne $Item[3]) { throw "SHA256 mismatch: $Partial" }
        Move-Item -LiteralPath $Partial -Destination $Target
    } elseif ((Get-Item -LiteralPath $Target).Length -ne $Item[2] -or
        (Get-FileHash -LiteralPath $Target -Algorithm SHA256).Hash.ToLowerInvariant() -ne $Item[3]) {
        throw "Existing file mismatch; not overwritten: $Target"
    }
    Write-Host "[SUCCESS] Verified $Target"
}

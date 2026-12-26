[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Root = $PSScriptRoot
$File = 'MiniMax-H3-FL2VA-Acc-8Step.safetensors'
$ExpectedSize = 1372450680L
$ExpectedHash = '0b29be7042d883970eb0c20774a9ba03d95669ed80a721bb4d21be8ea0d0a196'
$ModelRoot = Join-Path $Root 'models/minimax-h3-pdd'
$Providers = @(
    @{ Name='modelscope'; Model='PAI/MiniMax-H3-Acc-LoRAs'; Revision='9f787f06de8325473dc2379830a964b0215d6d0d'; Endpoint='https://modelscope.cn' },
    @{ Name='hf-mirror'; Model='alibaba-pai/MiniMax-H3-Acc-LoRAs'; Endpoint='https://hf-mirror.com' },
    @{ Name='huggingface'; Model='alibaba-pai/MiniMax-H3-Acc-LoRAs'; Endpoint='https://huggingface.co' }
)
foreach ($Provider in $Providers) {
    $TargetRoot = Join-Path $ModelRoot $Provider.Name
    New-Item -ItemType Directory -Force -Path $TargetRoot | Out-Null
    $Target = Join-Path $TargetRoot $File
    try {
        if ($Provider.Name -ne 'modelscope') {
            $Info = Invoke-RestMethod -Uri "$($Provider.Endpoint)/api/models/$($Provider.Model)" -TimeoutSec 30
            $Provider.Revision = $Info.sha
            if ($Provider.Revision -notmatch '^[a-f0-9]{40}$') { throw 'Invalid source revision' }
        }
        $Url = if ($Provider.Name -eq 'modelscope') { "$($Provider.Endpoint)/models/$($Provider.Model)/resolve/$($Provider.Revision)/$File" } else { "$($Provider.Endpoint)/$($Provider.Model)/resolve/$($Provider.Revision)/$File" }
        Add-Content -LiteralPath (Join-Path $Root '.agent_history.log') -Value "[$(Get-Date -Format o)] [H3-PDD-DOWNLOAD] provider=$($Provider.Name) revision=$($Provider.Revision) file=$File"
        if (-not (Test-Path -LiteralPath $Target)) {
            & curl.exe --location --fail --retry 2 --connect-timeout 20 --max-time 900 --continue-at - --progress-bar --output "$Target.part" $Url
            if ($LASTEXITCODE -ne 0) { throw "curl failed: $LASTEXITCODE" }
            if ((Get-Item -LiteralPath "$Target.part").Length -ne $ExpectedSize) { throw 'Size mismatch' }
            if ((Get-FileHash -LiteralPath "$Target.part" -Algorithm SHA256).Hash.ToLowerInvariant() -ne $ExpectedHash) { throw 'Hash mismatch' }
            Move-Item -LiteralPath "$Target.part" -Destination $Target
        }
        if ((Get-Item -LiteralPath $Target).Length -ne $ExpectedSize -or (Get-FileHash -LiteralPath $Target).Hash.ToLowerInvariant() -ne $ExpectedHash) { throw 'Existing file failed verification; not overwritten' }
        $Active = @{model_key='minimax-h3-pdd';provider=$Provider.Name;model_id=$Provider.Model;revision=$Provider.Revision;path="models/minimax-h3-pdd/$($Provider.Name)";file=$File;sha256=$ExpectedHash;bytes=$ExpectedSize;downloaded_at=(Get-Date -Format o);status='experimental-until-benchmark-passes'}
        $Active | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $ModelRoot 'active.json.tmp') -Encoding UTF8
        Move-Item -LiteralPath (Join-Path $ModelRoot 'active.json.tmp') -Destination (Join-Path $ModelRoot 'active.json') -Force
        $Active | ConvertTo-Json
        exit 0
    } catch { Write-Warning "$($Provider.Name): $($_.Exception.Message)" }
}
throw 'All providers failed; partial files preserved by provider'

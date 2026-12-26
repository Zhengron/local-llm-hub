[CmdletBinding()]
param(
    [ValidateSet('All', 'Qwen', 'MiniMax', 'AfterMidnight', 'ZImage', 'QwenImage21', 'BFSFaceSwap')]
    [string]$Group = 'All'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$ProjectRoot = $PSScriptRoot
$AuditPath = Join-Path $ProjectRoot '.agent_history.log'

$Downloads = @(
    @{
        Name = 'qwen38'
        Group = 'Qwen'
        Source = 'https://huggingface.co/Bucoid/Qwen3.8-27B-Heretic-Ara-16GB-VRAM-IQ4-XS-MTP-GGUF/resolve/main/Qwen3.8-27B-Heretic-Ara-iq4_xs-3.0.gguf?download=true'
        Destination = 'models\qwen3.8\Qwen3.8-27B-Heretic-Ara-iq4_xs-3.0.gguf'
    },
    @{
        Name = 'minimax-denoiser'
        Group = 'MiniMax'
        Source = 'https://huggingface.co/unsloth/MiniMax-H3-GGUF/resolve/main/minimax_h3_fl2va_pruned-UD-Q2_K_XL.gguf?download=true'
        Destination = 'models\minimax-h3\minimax_h3_fl2va_pruned-UD-Q2_K_XL.gguf'
    },
    @{
        Name = 'minimax-text'
        Group = 'MiniMax'
        Source = 'https://huggingface.co/unsloth/MiniMax-H3-GGUF/resolve/main/qwen3vl_32b_minimax_h3-Q2_K_M.gguf?download=true'
        Destination = 'models\minimax-h3\qwen3vl_32b_minimax_h3-Q2_K_M.gguf'
    },
    @{
        Name = 'minimax-video-vae'
        Group = 'MiniMax'
        Source = 'https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/vae/minimax_h3_video_vae_fp16.safetensors?download=true'
        Destination = 'models\minimax-h3\minimax_h3_video_vae_fp16.safetensors'
    },
    @{
        Name = 'minimax-audio-vae'
        Group = 'MiniMax'
        Source = 'https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/vae/minimax_h3_audio_vae_fp32.safetensors?download=true'
        Destination = 'models\minimax-h3\minimax_h3_audio_vae_fp32.safetensors'
    },
    @{
        Name = 'minimax-ref2va-base'
        Group = 'AfterMidnight'
        Source = 'https://huggingface.co/unsloth/MiniMax-H3-GGUF/resolve/main/minimax_h3_ref2va_pruned-Q2_K.gguf?download=true'
        Destination = 'models\minimax-h3-ref2va\minimax_h3_ref2va_pruned-Q2_K.gguf'
    },
    @{
        Name = 'aftermidnight-lora-v1.2'
        Group = 'AfterMidnight'
        Source = 'https://huggingface.co/SexGod1979/AfterMidnight-MiniMax-H3-NSFW/resolve/main/AfterMidnight_ref2va_h3_sexytime_rank64-v1.2.safetensors?download=true'
        Destination = 'models\minimax-h3-aftermidnight\AfterMidnight_ref2va_h3_sexytime_rank64-v1.2.safetensors'
    },
    @{
        Name = 'z-image-denoiser-int8'
        Group = 'ZImage'
        Source = 'https://huggingface.co/Comfy-Org/z_image_turbo/resolve/main/split_files/diffusion_models/z_image_turbo_int8_convrot.safetensors?download=true'
        Destination = 'models\z-image\diffusion_models\z_image_turbo_int8_convrot.safetensors'
    },
    @{
        Name = 'z-image-text-encoder-fp8'
        Group = 'ZImage'
        Source = 'https://huggingface.co/Comfy-Org/z_image_turbo/resolve/main/split_files/text_encoders/qwen_3_4b_fp8_mixed.safetensors?download=true'
        Destination = 'models\z-image\text_encoders\qwen_3_4b_fp8_mixed.safetensors'
    },
    @{
        Name = 'z-image-vae'
        Group = 'ZImage'
        Source = 'https://huggingface.co/Comfy-Org/z_image_turbo/resolve/main/split_files/vae/ae.safetensors?download=true'
        Destination = 'models\z-image\vae\ae.safetensors'
    },
    @{
        Name = 'qwen-image-2.1-denoiser-q4-k-m'
        Group = 'QwenImage21'
        Source = 'https://huggingface.co/abenzerps/Qwen-Image-2.1-GGUF/resolve/main/qwen-image-2.1-Q4_K_M.gguf?download=true'
        Destination = 'models\qwen-image-2.1\diffusion_models\qwen-image-2.1-Q4_K_M.gguf'
        Sha256 = '833439e91bc1152d28f37aa198c7f6f4218b7de95754c2f7a318a2422ab4b2f8'
    },
    @{
        Name = 'qwen-image-2.1-text-encoder-int8'
        Group = 'QwenImage21'
        Source = 'https://huggingface.co/Comfy-Org/Qwen3-VL/resolve/main/text_encoders/qwen3vl_8b_int8_convrot.safetensors?download=true'
        Destination = 'models\qwen-image-2.1\text_encoders\qwen3vl_8b_int8_convrot.safetensors'
        Sha256 = '8bfd0f6e12abf2d2d697ecc888e5e90b0d6741d6708f05799f53afa560452e8f'
    },
    @{
        Name = 'qwen-image-2.1-vae-bf16'
        Group = 'QwenImage21'
        Source = 'https://huggingface.co/Comfy-Org/Qwen-Image-2.1/resolve/main/vae/qwen_image_2.1_vae_bf16.safetensors?download=true'
        Destination = 'models\qwen-image-2.1\vae\qwen_image_2.1_vae_bf16.safetensors'
        Sha256 = 'bb21f7473051e1ac368515dd3f2e15cd44d7a11748ee8823e1ddca3e4876b7c9'
    },
    @{
        Name = 'qwen-image-2.1-denoiser-int8-bfs'
        Group = 'BFSFaceSwap'
        Source = 'https://huggingface.co/Comfy-Org/Qwen-Image-2.1/resolve/9a44dbdb47cefd046be9c0a13476192f34c8db8e/diffusion_models/qwen_image_2.1_int8_convrot.safetensors?download=true'
        Destination = 'models\qwen-image-2.1\diffusion_models\qwen_image_2.1_int8_convrot.safetensors'
        Sha256 = 'cb74113cb03faecd79611b01fd7fd642f0aa60d6f0b95086abee214d75eaa57d'
    },
    @{
        Name = 'bfs-head-v1.1-qwen-image-2.1'
        Group = 'BFSFaceSwap'
        Source = 'https://huggingface.co/Alissonerdx/BFS-Best-Face-Swap/resolve/d956935e63f3bdcbfbb3ed60c6fc042c8458d99a/bfs_head_v1.1_qwen_2.1.safetensors?download=true'
        Destination = 'models\qwen-image-2.1\loras\bfs_head_v1.1_qwen_2.1.safetensors'
        Sha256 = 'd1d748d5601077f3b6d05766f6823510e901970d916afa404a97e85dc92fa88e'
    }
)

if ($Group -ne 'All') {
    $Downloads = @($Downloads | Where-Object Group -eq $Group)
}

function Assert-DownloadHash([string]$Path, [hashtable]$Item) {
    if (-not $Item.ContainsKey('Sha256')) { return }
    $ActualHash = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
    if ($ActualHash -ine $Item.Sha256) {
        throw "File hash mismatch for $($Item.Name): expected $($Item.Sha256), got $ActualHash"
    }
}

$UseBits = $true
try {
    Get-BitsTransfer -ErrorAction Stop | Out-Null
} catch {
    $UseBits = $false
    Write-Host '[FALLBACK] BITS is unavailable; using curl.exe with resume support.'
}

if (-not $UseBits) {
    $Curl = Get-Command curl.exe -ErrorAction Stop
    $Python = Join-Path $ProjectRoot 'tools\ComfyUI-Qwen21\.venv\Scripts\python.exe'
    $PythonDownloader = Join-Path $ProjectRoot 'lib\download_file.py'
    foreach ($Item in $Downloads) {
        $DestinationPath = Join-Path $ProjectRoot $Item.Destination
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $DestinationPath) | Out-Null
        if (Test-Path -LiteralPath $DestinationPath -PathType Leaf) {
            Assert-DownloadHash -Path $DestinationPath -Item $Item
            Write-Host "[SKIP] $($Item.Name) already exists and passed integrity checks"
            continue
        }

        $PartialPath = "$DestinationPath.part"
        Write-Host "[DOWNLOAD] $($Item.Name)"
        & $Curl.Source `
            --location `
            --fail `
            --retry 10 `
            --retry-all-errors `
            --continue-at - `
            --output $PartialPath `
            $Item.Source
        if ($LASTEXITCODE -ne 0) {
            if (-not $Item.ContainsKey('Sha256')) {
                throw "curl download failed for $($Item.Name) with exit code $LASTEXITCODE. Partial file retained for resume: $PartialPath"
            }
            Write-Host "[FALLBACK] curl failed; switching to Python HTTPS downloader."
            & $Python $PythonDownloader --url $Item.Source --destination $DestinationPath --sha256 $Item.Sha256 --retries 20
            if ($LASTEXITCODE -ne 0) {
                throw "Python download failed for $($Item.Name) with exit code $LASTEXITCODE."
            }
            continue
        }
        Move-Item -LiteralPath $PartialPath -Destination $DestinationPath
        Assert-DownloadHash -Path $DestinationPath -Item $Item
        Write-Host "[DONE] $($Item.Name)"
    }

    $Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
    Add-Content -LiteralPath $AuditPath -Encoding UTF8 -Value "[$Stamp] [DOWNLOAD] Download-Models.ps1 completed curl downloads for group $Group"
    return
}

$Jobs = @()
foreach ($Item in $Downloads) {
    $DestinationPath = Join-Path $ProjectRoot $Item.Destination
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $DestinationPath) | Out-Null
    if (Test-Path -LiteralPath $DestinationPath -PathType Leaf) {
        Assert-DownloadHash -Path $DestinationPath -Item $Item
        Write-Host "[SKIP] $($Item.Name) already exists and passed integrity checks"
        continue
    }

    $DisplayName = "local-llm-$($Item.Name)"
    $ExistingJob = Get-BitsTransfer -Name $DisplayName -ErrorAction SilentlyContinue
    if ($ExistingJob) {
        $Jobs += $ExistingJob
        continue
    }

    $Jobs += Start-BitsTransfer `
        -Source $Item.Source `
        -Destination $DestinationPath `
        -DisplayName $DisplayName `
        -Description $Item.Name `
        -Priority Foreground `
        -Asynchronous
}

$Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
Add-Content -LiteralPath $AuditPath -Encoding UTF8 -Value "[$Stamp] [DOWNLOAD] Download-Models.ps1 monitoring $($Jobs.Count) BITS jobs"

while ($Jobs.Count -gt 0) {
    $PendingJobs = @()
    foreach ($TrackedJob in $Jobs) {
        $Job = Get-BitsTransfer -Id $TrackedJob.JobId
        switch ($Job.JobState) {
            'Transferred' {
                $CompletedName = $Job.DisplayName
                Complete-BitsTransfer -BitsJob $Job
                $CompletedItem = $Downloads | Where-Object { "local-llm-$($_.Name)" -eq $CompletedName } | Select-Object -First 1
                if ($CompletedItem) {
                    Assert-DownloadHash -Path (Join-Path $ProjectRoot $CompletedItem.Destination) -Item $CompletedItem
                }
                Write-Host "[DONE] $CompletedName"
            }
            'Error' {
                throw "BITS download failed for $($Job.DisplayName): $($Job.ErrorDescription)"
            }
            'TransientError' {
                Resume-BitsTransfer -BitsJob $Job -Asynchronous
                $PendingJobs += $Job
            }
            default {
                $Percent = if ($Job.BytesTotal -gt 0) {
                    [math]::Round(($Job.BytesTransferred / $Job.BytesTotal) * 100, 1)
                } else {
                    0
                }
                Write-Host "[WAIT] $($Job.DisplayName) $Percent% ($($Job.JobState))"
                $PendingJobs += $Job
            }
        }
    }
    $Jobs = $PendingJobs
    if ($Jobs.Count -gt 0) {
        Start-Sleep -Seconds 30
    }
}

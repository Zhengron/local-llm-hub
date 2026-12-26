[CmdletBinding()]
param(
    [switch]$Qwen,
    [switch]$MiniMax,
    [switch]$ComfyUI,
    [ValidateRange(1024, 65535)]
    [int]$Port = 18080
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

if (-not $Qwen -and -not $MiniMax -and -not $ComfyUI) {
    $Qwen = $true
}

$ProjectRoot = $PSScriptRoot
$AuditPath = Join-Path $ProjectRoot '.agent_history.log'

function Repair-ProcessPathEnvironment {
    $ProcessEnvironment = [System.Environment]::GetEnvironmentVariables()
    $PathKeys = @(
        $ProcessEnvironment.Keys | Where-Object {
            [string]::Equals([string]$_, 'PATH', [System.StringComparison]::OrdinalIgnoreCase)
        }
    )
    if ($PathKeys.Count -le 1) {
        return
    }

    $Segments = New-Object System.Collections.Generic.List[string]
    $SeenSegments = @{}
    foreach ($PathKey in $PathKeys) {
        foreach ($Segment in ([string]$ProcessEnvironment[$PathKey] -split ';')) {
            $TrimmedSegment = $Segment.Trim()
            if (-not $TrimmedSegment) {
                continue
            }
            $NormalizedSegment = $TrimmedSegment.ToUpperInvariant()
            if (-not $SeenSegments.ContainsKey($NormalizedSegment)) {
                $SeenSegments[$NormalizedSegment] = $true
                $Segments.Add($TrimmedSegment)
            }
        }
        [System.Environment]::SetEnvironmentVariable([string]$PathKey, $null, 'Process')
    }
    [System.Environment]::SetEnvironmentVariable('Path', ($Segments -join ';'), 'Process')
}

if ($Qwen) {
    Repair-ProcessPathEnvironment

    $ServerPath = Join-Path $ProjectRoot 'tools\llama.cpp\llama-server.exe'
    $ModelPath = Join-Path $ProjectRoot 'models\qwen3.8\Qwen3.8-27B-Heretic-Ara-iq4_xs-3.0.gguf'
    $StdoutPath = Join-Path $ProjectRoot 'outputs\qwen-smoke.stdout.log'
    $StderrPath = Join-Path $ProjectRoot 'outputs\qwen-smoke.stderr.log'
    New-Item -ItemType Directory -Force -Path (Join-Path $ProjectRoot 'outputs') | Out-Null

    $Arguments = @(
        '--model', $ModelPath,
        '--host', '127.0.0.1',
        '--port', $Port,
        '--cors-origins', "http://127.0.0.1:$Port,http://localhost:$Port",
        '--ctx-size', '4096',
        '--gpu-layers', 'auto',
        '--fit', 'on',
        '--fit-target', '2048',
        '--flash-attn', 'on',
        '--cache-type-k', 'q8_0',
        '--cache-type-v', 'q8_0',
        '--jinja'
    )

    $Process = Start-Process -FilePath $ServerPath -ArgumentList $Arguments -PassThru -WindowStyle Hidden -RedirectStandardOutput $StdoutPath -RedirectStandardError $StderrPath
    $Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
    Add-Content -LiteralPath $AuditPath -Encoding UTF8 -Value "[$Stamp] [TEST] Started Qwen smoke server PID=$($Process.Id) on port $Port"

    try {
        $Ready = $false
        $Deadline = (Get-Date).AddMinutes(5)
        while ((Get-Date) -lt $Deadline) {
            if ($Process.HasExited) {
                throw "Qwen server exited early with code $($Process.ExitCode). See $StderrPath"
            }
            try {
                $Health = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/health" -UseBasicParsing -TimeoutSec 5
                if ($Health.StatusCode -eq 200) {
                    $Ready = $true
                    break
                }
            } catch {
                Start-Sleep -Seconds 2
            }
        }
        if (-not $Ready) {
            throw 'Qwen server did not become healthy within 5 minutes.'
        }

        $Body = @{
            model = 'qwen3.8-local'
            messages = @(@{ role = 'user'; content = "/no_think`nReply with exactly: LOCAL_OK" })
            max_tokens = 128
            temperature = 0
        } | ConvertTo-Json -Depth 5
        $Response = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/v1/chat/completions" -Method Post -ContentType 'application/json' -Body $Body -TimeoutSec 120
        if (-not $Response.choices[0].message.content) {
            throw 'Qwen API returned an empty response.'
        }
        Write-Host "[PASS] Qwen API: $($Response.choices[0].message.content)"
    } finally {
        if (-not $Process.HasExited) {
            $SavedErrorActionPreference = $ErrorActionPreference
            $ErrorActionPreference = 'Continue'
            $CleanupOutput = (& taskkill.exe /PID $Process.Id /T /F 2>&1 | Out-String).Trim()
            $CleanupExitCode = $LASTEXITCODE
            $ErrorActionPreference = $SavedErrorActionPreference
            if ($CleanupExitCode -ne 0) {
                $Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
                Add-Content -LiteralPath $AuditPath -Encoding UTF8 -Value "[$Stamp] [ERROR] Failed to stop Qwen smoke server PID=$($Process.Id): $CleanupOutput"
                throw "Failed to stop Qwen smoke server PID=$($Process.Id): $CleanupOutput"
            }
            if (-not $Process.WaitForExit(10000)) {
                $Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
                Add-Content -LiteralPath $AuditPath -Encoding UTF8 -Value "[$Stamp] [ERROR] Qwen smoke server PID=$($Process.Id) remained alive after taskkill"
                throw "Qwen smoke server PID=$($Process.Id) remained alive after taskkill."
            }
        }
        $Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
        Add-Content -LiteralPath $AuditPath -Encoding UTF8 -Value "[$Stamp] [TEST] Stopped Qwen smoke server PID=$($Process.Id)"
    }
}

if ($MiniMax) {
    $OutputPath = Join-Path $ProjectRoot 'outputs\minimax-h3-smoke.webm'
    & (Join-Path $ProjectRoot 'Generate-MiniMaxH3.ps1') `
        -Prompt 'A red cube rotating slowly on a white table, studio light' `
        -Output $OutputPath `
        -Width 320 `
        -Height 192 `
        -VideoFrames 22 `
        -Steps 1 `
        -Seed 11
    if (-not (Test-Path -LiteralPath $OutputPath -PathType Leaf)) {
        throw 'MiniMax H3 smoke output was not created.'
    }
    if ((Get-Item -LiteralPath $OutputPath).Length -le 0) {
        throw 'MiniMax H3 smoke output is empty.'
    }
    Write-Host "[PASS] MiniMax H3 output: $OutputPath"
}

if ($ComfyUI) {
    Repair-ProcessPathEnvironment

    $ComfyRoot = Join-Path $ProjectRoot 'tools\ComfyUI'
    $Python = Join-Path $ComfyRoot '.venv\Scripts\python.exe'
    $Main = Join-Path $ComfyRoot 'main.py'
    $ModelConfig = Join-Path $ProjectRoot 'ComfyUI-Extra-Model-Paths.yaml'
    $OutputDirectory = Join-Path $ProjectRoot 'outputs\comfyui'
    $TempDirectory = Join-Path $ProjectRoot 'temp\comfyui-smoke'
    $UserDirectory = Join-Path $ProjectRoot 'temp\comfyui-smoke-user'
    $InputDirectory = Join-Path $ProjectRoot 'temp\comfyui-smoke-input'
    $StdoutPath = Join-Path $ProjectRoot 'outputs\comfyui-smoke.stdout.log'
    $StderrPath = Join-Path $ProjectRoot 'outputs\comfyui-smoke.stderr.log'

    foreach ($RequiredFile in @($Python, $Main, $ModelConfig)) {
        if (-not (Test-Path -LiteralPath $RequiredFile -PathType Leaf)) {
            throw "Required ComfyUI file is missing: $RequiredFile"
        }
    }
    if (Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue) {
        throw "ComfyUI smoke port $Port is already in use."
    }
    foreach ($Directory in @($OutputDirectory, $TempDirectory, $UserDirectory, $InputDirectory)) {
        New-Item -ItemType Directory -Force -Path $Directory | Out-Null
    }

    $Arguments = @(
        $Main,
        '--listen', '127.0.0.1',
        '--port', $Port,
        '--extra-model-paths-config', $ModelConfig,
        '--output-directory', $OutputDirectory,
        '--temp-directory', $TempDirectory,
        '--input-directory', $InputDirectory,
        '--user-directory', $UserDirectory,
        '--reserve-vram', '1.0',
        '--preview-method', 'none',
        '--disable-api-nodes',
        '--disable-all-custom-nodes',
        '--disable-auto-launch'
    )

    $Process = Start-Process -FilePath $Python -ArgumentList $Arguments -PassThru -WindowStyle Hidden -RedirectStandardOutput $StdoutPath -RedirectStandardError $StderrPath
    $Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
    Add-Content -LiteralPath $AuditPath -Encoding UTF8 -Value "[$Stamp] [TEST] Started ComfyUI smoke server PID=$($Process.Id) on port $Port"

    try {
        $Ready = $false
        $Deadline = (Get-Date).AddMinutes(5)
        while ((Get-Date) -lt $Deadline) {
            if ($Process.HasExited) {
                throw "ComfyUI exited early with code $($Process.ExitCode). See $StderrPath"
            }
            try {
                $Health = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/system_stats" -UseBasicParsing -TimeoutSec 5
                if ($Health.StatusCode -eq 200) {
                    $Ready = $true
                    break
                }
            } catch {
                Start-Sleep -Seconds 2
            }
        }
        if (-not $Ready) {
            throw 'ComfyUI did not become healthy within 5 minutes.'
        }

        $Result = & (Join-Path $ProjectRoot 'Generate-ZImage.ps1') `
            -Prompt 'A red cube on a clean white table, studio product photography' `
            -Width 512 `
            -Height 512 `
            -Steps 8 `
            -Seed 11 `
            -FilenamePrefix 'z-image-smoke' `
            -BaseUri "http://127.0.0.1:$Port" `
            -TimeoutSeconds 900
        if (-not $Result.Image -or -not (Test-Path -LiteralPath $Result.Image -PathType Leaf)) {
            throw 'ComfyUI smoke output was not created.'
        }
        if ((Get-Item -LiteralPath $Result.Image).Length -le 0) {
            throw 'ComfyUI smoke output is empty.'
        }
        Write-Host "[PASS] ComfyUI Z-Image output: $($Result.Image)"
    } finally {
        if (-not $Process.HasExited) {
            $SavedErrorActionPreference = $ErrorActionPreference
            $ErrorActionPreference = 'Continue'
            $CleanupOutput = (& taskkill.exe /PID $Process.Id /T /F 2>&1 | Out-String).Trim()
            $CleanupExitCode = $LASTEXITCODE
            $ErrorActionPreference = $SavedErrorActionPreference
            if ($CleanupExitCode -ne 0) {
                $Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
                Add-Content -LiteralPath $AuditPath -Encoding UTF8 -Value "[$Stamp] [ERROR] Failed to stop ComfyUI smoke server PID=$($Process.Id): $CleanupOutput"
                throw "Failed to stop ComfyUI smoke server PID=$($Process.Id): $CleanupOutput"
            }
            if (-not $Process.WaitForExit(10000)) {
                throw "ComfyUI smoke server PID=$($Process.Id) remained alive after taskkill."
            }
        }
        $PortReleaseDeadline = (Get-Date).AddSeconds(10)
        do {
            $RemainingListener = netstat.exe -ano -p tcp | Select-String "^\s*TCP\s+\S+:$Port\s+\S+\s+LISTENING\s+"
            if (-not $RemainingListener) {
                break
            }
            Start-Sleep -Seconds 1
        } while ((Get-Date) -lt $PortReleaseDeadline)
        if ($RemainingListener) {
            throw "ComfyUI smoke port $Port is still in use after cleanup."
        }
        $Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'
        Add-Content -LiteralPath $AuditPath -Encoding UTF8 -Value "[$Stamp] [TEST] Stopped ComfyUI smoke server PID=$($Process.Id)"
    }
}

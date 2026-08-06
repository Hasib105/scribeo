<#
.SYNOPSIS
  Renders the Basic Python tutorial series (python_tutorial/*.json) into MP4s,
  writing every output and its per-step TTS assets back into python_tutorial/.

.PARAMETER Only
  Optional. Render a single script by filename (with or without .json), e.g.
  -Only 01_variables_and_data_types  or  -Only 03_strings.json

.EXAMPLE
  .\generate_python_tutorial_videos.ps1
  Renders all 10 scripts in order.

.EXAMPLE
  .\generate_python_tutorial_videos.ps1 -Only 05_loops
  Renders just python_tutorial/05_loops.json.
#>
param(
    [string]$Only
)

$ErrorActionPreference = "Stop"
$repoRoot = $PSScriptRoot
$tutorialDir = Join-Path $repoRoot "python_tutorial"
$python = Join-Path $repoRoot ".venv\Scripts\python.exe"

if (-not (Test-Path $python)) {
    throw "Python venv not found at $python — run from the repo root with .venv set up."
}

$scripts = Get-ChildItem -Path $tutorialDir -Filter "*.json" | Sort-Object Name

if ($Only) {
    $wantName = if ($Only -match '\.json$') { $Only } else { "$Only.json" }
    $scripts = $scripts | Where-Object { $_.Name -eq $wantName }
    if (-not $scripts) {
        throw "No script named '$wantName' found in $tutorialDir"
    }
}

foreach ($script in $scripts) {
    $stem = [System.IO.Path]::GetFileNameWithoutExtension($script.Name)
    $outFile = Join-Path $tutorialDir "$stem.mp4"
    $assetsDir = Join-Path $tutorialDir "assets_$stem"

    Write-Host ""
    Write-Host "=== Rendering $($script.Name) -> $outFile ===" -ForegroundColor Cyan

    $env:SYNC_VIDEO_SCRIPT = $script.FullName
    $env:SYNC_VIDEO_OUT = $outFile
    $env:SYNC_VIDEO_ASSETS = $assetsDir

    & $python (Join-Path $repoRoot "sync_video_gen.py")
    if ($LASTEXITCODE -ne 0) {
        Write-Host "FAILED: $($script.Name) (exit $LASTEXITCODE)" -ForegroundColor Red
        exit $LASTEXITCODE
    }
}

Remove-Item Env:\SYNC_VIDEO_SCRIPT, Env:\SYNC_VIDEO_OUT, Env:\SYNC_VIDEO_ASSETS -ErrorAction SilentlyContinue
Write-Host ""
Write-Host "Done. MP4s and assets_* folders are in $tutorialDir" -ForegroundColor Green

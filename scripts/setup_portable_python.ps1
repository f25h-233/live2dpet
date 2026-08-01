#!/usr/bin/env pwsh
<#
.SYNOPSIS
    Live2D Pet - Portable Python Build Script
.DESCRIPTION
    Downloads a portable (embeddable) Python, bootstraps pip, and pre-installs
    all dependencies EXCEPT large packages (PyTorch etc.) into the release
    distribution directory.

    Supports mirror sites (Tsinghua) for faster downloads in China.

.PARAMETER PythonVersion
    Python version to embed (default: 3.11.9).
.PARAMETER Arch
    Architecture: amd64 (default) or win32.
.PARAMETER ReleaseDir
    Path to the release directory (e.g. dist\Live2DPet-v4.8.15).
    If omitted, uses the latest directory in dist/.
.PARAMETER Exclude
    Comma-separated pip package names to skip. Default: torch,torchvision,torchaudio.
.PARAMETER SkipClean
    If set, do NOT delete existing runtime/ before rebuilding.
.PARAMETER NoVerify
    If set, skip post-install import verification.
.PARAMETER Mirror
    Mirror: "tsinghua" for Tsinghua mirror (China). Default: "" (official).
.PARAMETER PipIndex
    Custom pip index URL. Overrides -Mirror.
.EXAMPLE
    .\scripts\setup_portable_python.ps1 -Mirror tsinghua
#>

param(
    [string]$PythonVersion = "3.11.9",
    [string]$Arch = "amd64",
    [string]$ReleaseDir = "",
    [string]$Exclude = "torch,torchvision,torchaudio",
    [switch]$SkipClean,
    [switch]$NoVerify,
    [string]$Mirror = "",
    [string]$PipIndex = ""
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$excludeList = $Exclude -split "," | ForEach-Object { $_.Trim() } | Where-Object { $_ }

# ---- Resolve mirrors ----
$tsinghuaPythonMirror = "https://mirrors.tuna.tsinghua.edu.cn/python"
$tsinghuaPipIndex = "https://pypi.tuna.tsinghua.edu.cn/simple"

switch ($Mirror.ToLower()) {
    "tsinghua" {
        $pythonDownloadBase = $tsinghuaPythonMirror
        if (-not $PipIndex) { $PipIndex = $tsinghuaPipIndex }
        Write-Host "  [Mirror] Using Tsinghua mirror" -ForegroundColor Cyan
    }
    default {
        $pythonDownloadBase = "https://www.python.org/ftp/python"
        if (-not $PipIndex) { $PipIndex = "" }
    }
}

$pythonUrl = "$pythonDownloadBase/$PythonVersion/python-$PythonVersion-embed-$Arch.zip"
$getPipUrl = "https://bootstrap.pypa.io/get-pip.py"

# ---- Resolve release directory ----
if (-not $ReleaseDir) {
    $rootDir = Split-Path -Parent $PSScriptRoot
    $distDir = Join-Path $rootDir "dist"
    if (-not (Test-Path $distDir)) {
        Write-Error "No dist/ directory. Run build_release.py first."
        exit 1
    }
    $dirs = @(Get-ChildItem $distDir -Directory | Sort-Object Name -Descending)
    if ($dirs.Count -eq 0) {
        Write-Error "dist/ is empty."
        exit 1
    }
    $ReleaseDir = $dirs[0].FullName
    Write-Host "  Using: $ReleaseDir" -ForegroundColor Gray
}

$releaseName = Split-Path -Leaf $ReleaseDir
$RuntimeDir = Join-Path $ReleaseDir "runtime"
$zipCache = Join-Path $env:TEMP "python-$PythonVersion-embed-$Arch.zip"
$getPipCache = Join-Path $env:TEMP "get-pip.py"

Write-Host ""
Write-Host "  ================================================" -ForegroundColor Cyan
Write-Host "   Live2D Pet - Portable Python Setup" -ForegroundColor Cyan
Write-Host "  ================================================" -ForegroundColor Cyan
Write-Host ""
Write-Host "  Release:    $releaseName"
Write-Host "  Python:     $PythonVersion ($Arch)"
Write-Host "  Mirror:     $(if ($Mirror) { $Mirror } else { 'official' })"
if ($PipIndex) { Write-Host "  Pip index:  $PipIndex" }
Write-Host "  Exclude:    $(if ($excludeList.Count -gt 0) { $excludeList -join ', ' } else { 'none' })"
Write-Host ""

# ---- Helper: download with retry ----
function Download-File {
    param([string]$Url, [string]$OutFile, [int]$TimeoutSec = 120)
    $maxRetries = 3
    $retryDelay = 3
    for ($attempt = 1; $attempt -le $maxRetries; $attempt++) {
        try {
            Write-Host "        Downloading: $Url"
            Invoke-WebRequest -Uri $Url -OutFile $OutFile -TimeoutSec $TimeoutSec
            return $true
        }
        catch {
            if ($attempt -lt $maxRetries) {
                Write-Warning "        Attempt $attempt failed, retrying in ${retryDelay}s..."
                Start-Sleep $retryDelay
                $retryDelay *= 2
            }
            else { throw $_ }
        }
    }
    return $false
}

# ---- 1. Clean existing runtime ----
if (-not $SkipClean -and (Test-Path $RuntimeDir)) {
    Write-Host "  [1/7] Removing existing runtime/..." -ForegroundColor Yellow
    Remove-Item -Recurse -Force $RuntimeDir
}
else {
    Write-Host "  [1/7] Skipped (runtime clean or -SkipClean)." -ForegroundColor Gray
}

# ---- 2. Download & extract embeddable Python ----
Write-Host "  [2/7] Downloading embeddable Python..." -ForegroundColor Yellow
try {
    if (-not (Test-Path $zipCache)) {
        Download-File -Url $pythonUrl -OutFile $zipCache -TimeoutSec 180
    }
    else { Write-Host "        Using cached: $zipCache" }
}
catch {
    Write-Error "Failed to download Python:`n  $pythonUrl"
    Write-Error "  $_"
    Write-Host "  Tip: .\scripts\setup_portable_python.ps1 -Mirror tsinghua" -ForegroundColor Cyan
    exit 1
}

Write-Host "        Extracting..."
try {
    Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction Stop
    [System.IO.Compression.ZipFile]::ExtractToDirectory($zipCache, $RuntimeDir)
}
catch {
    Write-Host "        Falling back to Expand-Archive..."
    Expand-Archive -Path $zipCache -DestinationPath $RuntimeDir -Force
}
Write-Host "        Done."

# ---- 3. Configure python311._pth ----
# Python 3.11 embeddable uses "python311._pth".
# In embedded mode, Py_IgnoreEnvironmentFlag prevents `import site`
# from adding site-packages automatically, so we must add it explicitly.
#
# IMPORTANT: entries in a ._pth file are resolved relative to the directory
# of python.exe (runtime/), NOT the current working directory. The project
# packages (monitor_backend/, llm_backend/, ...) live in the release root,
# one level above runtime/ — without a ".." entry, `python -m <pkg>.main`
# fails with "No module named 'monitor_backend'". PYTHONPATH is ignored
# while a ._pth file exists, so this line is the only way to reach them.
Write-Host "  [3/7] Configuring python311._pth ..." -ForegroundColor Yellow

$pthPath = Join-Path $RuntimeDir "python311._pth"
$pthFile = Get-ChildItem $RuntimeDir -Filter "*.pth" | Select-Object -First 1

if ($pthFile -and $pthFile.Name -ne "python311._pth") {
    Rename-Item $pthFile.FullName "python311._pth" -Force
    $pthPath = Join-Path $RuntimeDir "python311._pth"
}

if (Test-Path $pthPath) {
    $pthContent = Get-Content $pthPath -Raw
    Write-Host "        Found python311._pth, editing..."
}
else {
    Write-Host "        Creating python311._pth ..."
    $pyVer = ($PythonVersion -split '\.')[0..1] -join ''
    $pthContent = "python${pyVer}.zip`r`n.`r`n`r`n#import site"
}

# Rebuild the path list line-by-line (a bare TrimEnd + append glues two
# entries together when the file has no trailing newline).
$pthLines = @($pthContent -split "\r?\n" | ForEach-Object { $_.Trim() } | Where-Object { $_ })
if ($pthLines -notcontains "..") { $pthLines += ".." }
if ($pthLines -notcontains "Lib\site-packages") { $pthLines += "Lib\site-packages" }
for ($i = 0; $i -lt $pthLines.Count; $i++) {
    if ($pthLines[$i] -match '^#?\s*import site$') { $pthLines[$i] = "import site" }
}
$pthContent = ($pthLines -join "`r`n") + "`r`n"

Set-Content $pthPath -Value $pthContent -NoNewline -Encoding ASCII
Write-Host "        python311._pth includes Lib\site-packages + import site"

# Ensure the directory exists
$null = New-Item -ItemType Directory -Path (Join-Path $RuntimeDir "Lib\site-packages") -Force
Write-Host "        Done."

# ---- 4. Bootstrap pip ----
Write-Host "  [4/7] Bootstrapping pip..." -ForegroundColor Yellow
$pythonExe = Join-Path $RuntimeDir "python.exe"
if (-not (Test-Path $pythonExe)) {
    Write-Error "python.exe not found!"
    exit 1
}

try {
    if (-not (Test-Path $getPipCache)) {
        Download-File -Url $getPipUrl -OutFile $getPipCache -TimeoutSec 60
    }
}
catch {
    Write-Error "Failed to download get-pip.py"
    exit 1
}

& $pythonExe $getPipCache --quiet --no-warn-script-location
if ($LASTEXITCODE -ne 0) {
    Write-Error "get-pip.py failed"
    exit 1
}
Write-Host "        get-pip.py completed."

# Verify pip works
$pipVer = & $pythonExe -m pip --version 2>&1
if ($LASTEXITCODE -ne 0) {
    Write-Host "        pip not found via -m - debugging..." -ForegroundColor Yellow
    $sp = & $pythonExe -c "import sys; print('\n'.join(sys.path))" 2>&1
    Write-Host "        sys.path:"
    $sp -split "`n" | ForEach-Object { Write-Host "          $_" }

    # Check where get-pip.py installed things
    $pipDir = Join-Path $RuntimeDir "Lib\site-packages\pip"
    if (Test-Path $pipDir) {
        Write-Host "        pip IS in Lib\site-packages - fixing _pth..."
        # Force _pth to include site-packages
        $pthContent = Get-Content $pthPath -Raw
        if ($pthContent -notmatch "Lib") {
            $pthContent = $pthContent.TrimEnd() + "`r`nLib\site-packages"
            Set-Content $pthPath -Value $pthContent -NoNewline -Encoding ASCII
        }
        $pipVer = & $pythonExe -m pip --version 2>&1
        if ($LASTEXITCODE -eq 0) {
            Write-Host "        pip now works: $pipVer" -ForegroundColor Green
        }
        else {
            Write-Host "        Still broken. Trying Scripts\pip.exe..." -ForegroundColor Yellow
        }
    }
    else {
        Write-Host "        pip not found in Lib\site-packages!" -ForegroundColor Red
        Write-Host "        Checking Scripts\..."
        Get-ChildItem (Join-Path $RuntimeDir "Scripts") -ErrorAction SilentlyContinue |
            ForEach-Object { Write-Host "          $($_.Name)" }
    }
}
else {
    Write-Host "        pip works: $pipVer" -ForegroundColor Green
}

# Upgrade pip
$pipVer = & $pythonExe -m pip --version 2>&1
if ($LASTEXITCODE -eq 0) {
    if ($PipIndex) {
        & $pythonExe -m pip install --upgrade pip --quiet --index-url $PipIndex
    }
    else {
        & $pythonExe -m pip install --upgrade pip --quiet
    }
    Write-Host "        pip upgraded to latest."
}

# ---- 5. Install dependencies ----
Write-Host "  [5/7] Installing dependencies..." -ForegroundColor Yellow
$requirements = Join-Path $ReleaseDir "requirements.txt"

$pipArgs = @("install", "--quiet", "--no-warn-script-location", "--progress-bar", "off")
$pipArgs += "--only-binary", ":all:"
if ($PipIndex) {
    $pipArgs += "--index-url", $PipIndex
    $pipArgs += "--trusted-host", ([System.Uri]$PipIndex).Host
}

if (Test-Path $requirements) {
    $packages = Get-Content $requirements |
        Where-Object { $_ -match '\S' -and -not $_.TrimStart().StartsWith('#') } |
        ForEach-Object { ($_ -replace '#.*$', '').Trim() } |
        Where-Object { $_ -match '\S' }

    $filtered = @()
    $skipped = @()
    foreach ($pkg in $packages) {
        $pkgName = ($pkg -split '>=|==|<=|~=|!=|>|<')[0].Trim()
        $isExcluded = $false
        foreach ($ex in $excludeList) {
            if ($pkgName -eq $ex) { $isExcluded = $true; break }
        }
        if ($isExcluded) { $skipped += $pkgName }
        else { $filtered += $pkg }
    }

    if ($skipped.Count -gt 0) {
        Write-Host "        Skipped: $($skipped -join ', ')" -ForegroundColor Yellow
    }
    if ($filtered.Count -gt 0) {
        Write-Host "        Installing $($filtered.Count) packages (PySide6 ~100MB)..."
        $pipArgs += $filtered
        & $pythonExe -m pip @pipArgs
    }
}

# Install dev/test deps
if ($PipIndex) {
    & $pythonExe -m pip install pytest pytest-asyncio --quiet --no-warn-script-location --index-url $PipIndex
}
else {
    & $pythonExe -m pip install pytest pytest-asyncio --quiet --no-warn-script-location
}

# ---- 6. Verify imports ----
if (-not $NoVerify) {
    Write-Host "  [6/7] Verifying imports..." -ForegroundColor Yellow
    # Verify every package actually installed (single source of truth:
    # requirements.txt). Map pip package names -> import module names.
    $moduleMap = @{
        "pyside6"   = "PySide6"
        "pyopengl"  = "OpenGL"
        "live2d-py" = "live2d"
        "pyzmq"     = "zmq"
        "pyyaml"    = "yaml"
        "pillow"    = "PIL"
    }
    $verifyModules = @()
    foreach ($pkg in $filtered) {
        $pkgName = ($pkg -split '>=|==|<=|~=|!=|>|<')[0].Trim()
        $mod = $moduleMap[$pkgName]
        if (-not $mod) { $mod = $pkgName }
        $verifyModules += $mod
    }
    # Extra critical transitive dep (pulled in by live2d-py)
    $verifyModules += "numpy"
    $failed = @()
    foreach ($mod in $verifyModules) {
        # NOTE: use 2>&1 | Out-Null, not 2>$null — PS 5.1 wraps native stderr
        # into NativeCommandError records, and $ErrorActionPreference="Stop"
        # turns those into a terminating error that aborts the whole script.
        & $pythonExe -c "import $mod" 2>&1 | Out-Null
        if ($LASTEXITCODE -ne 0) { $failed += $mod }
    }
    if ($failed) {
        Write-Host "        WARNING: Failed: $($failed -join ', ')" -ForegroundColor Yellow
    }
    else {
        Write-Host "        All OK!" -ForegroundColor Green
    }
}

# ---- 7. Clean up ----
Write-Host "  [7/7] Final cleanup..." -ForegroundColor Yellow
& $pythonExe -m pip cache purge 2>&1 | Out-Null
$g = Join-Path $RuntimeDir "get-pip.py"
if (Test-Path $g) { Remove-Item $g -Force }

$size = (Get-ChildItem -Recurse $RuntimeDir | Measure-Object -Property Length -Sum).Sum
$sizeMB = [math]::Round($size / 1MB, 1)

Write-Host ""
Write-Host "  ================================================" -ForegroundColor Green
Write-Host "   Portable Python Setup Complete!" -ForegroundColor Green
Write-Host "  ================================================" -ForegroundColor Green
Write-Host ""
Write-Host "  Runtime:   $RuntimeDir"
Write-Host "  Size:      $sizeMB MB"
Write-Host "  Python:    $pythonExe"
Write-Host ""
Write-Host "  Next steps:"
Write-Host "    1. (Optional) install_extra_pkgs.bat for PyTorch"
Write-Host "    2. Edit config.yaml (API keys, GSV paths)"
Write-Host "    3. start_pet.bat to launch!"
Write-Host ""

<#
.SYNOPSIS
    Compiles native\ultra_boost_dsp.dll (64-bit standalone VST2 DSP plugin) using MinGW g++.
#>

$ErrorActionPreference = "Stop"

$NativeDir = $PSScriptRoot
$Source = Join-Path $NativeDir "ultra_boost_dsp.cpp"
$Output = Join-Path $NativeDir "ultra_boost_dsp.dll"

$Gxx = (Get-Command g++.exe -ErrorAction SilentlyContinue).Source
if (-not $Gxx) {
    $Fallback = "C:\Program Files\CodeBlocks\MinGW\bin\g++.exe"
    if (Test-Path $Fallback) {
        $Gxx = $Fallback
    } else {
        throw "g++.exe (MinGW-W64 x64) not found on PATH."
    }
}

& $Gxx -shared -O3 -std=c++17 -Wall -Wextra -static -static-libgcc -static-libstdc++ "-Wl,--kill-at" -o $Output $Source
if ($LASTEXITCODE -ne 0) {
    throw "Compilation failed with exit code $LASTEXITCODE"
}

Write-Host "[OK] Built $Output"

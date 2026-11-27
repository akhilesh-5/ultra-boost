<#
.SYNOPSIS
    Installs Desktop and Start Menu shortcuts for Ultra Boost (no Startup auto-run).
#>

$ErrorActionPreference = "Stop"

$RepoRoot = $PSScriptRoot
$AppScript = Join-Path $RepoRoot "src\ultra_boost.pyw"
$IconPath = Join-Path $RepoRoot "assets\ultra_boost.ico"
$IconGen = Join-Path $RepoRoot "assets\generate_icon.py"
$DspDll = Join-Path $RepoRoot "native\ultra_boost_dsp.dll"
$BuildDsp = Join-Path $RepoRoot "native\build.ps1"

if (-not (Test-Path $AppScript)) {
    throw "Could not find application entrypoint: $AppScript"
}

$PythonwCmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
if (-not $PythonwCmd) {
    $FallbackPythonw = Join-Path $env:LOCALAPPDATA "Microsoft\WindowsApps\pythonw.exe"
    if (Test-Path $FallbackPythonw) {
        $PythonwPath = $FallbackPythonw
    } else {
        throw "pythonw.exe was not found on PATH. Please install Python 3.10+ with Tkinter."
    }
} else {
    $PythonwPath = $PythonwCmd.Source
}

$PythonCmd = Get-Command python.exe -ErrorAction SilentlyContinue
if ($PythonCmd) {
    & $PythonCmd.Source -c "import tkinter" 2>$null
    if ($LASTEXITCODE -ne 0) {
        throw "Python Tkinter module is missing. Please reinstall Python with tcl/tk enabled."
    }
}

if (-not (Test-Path $IconPath) -and (Test-Path $IconGen) -and $PythonCmd) {
    try {
        & $PythonCmd.Source $IconGen | Out-Null
    } catch {
        Write-Warning "Could not regenerate icon asset; continuing without custom icon."
    }
}

if (-not (Test-Path $DspDll) -and (Test-Path $BuildDsp)) {
    try {
        & $BuildDsp | Out-Null
    } catch {
        Write-Warning "Could not compile native DSP DLL; continuing in standard/fallback mode."
    }
}

$WshShell = New-Object -ComObject WScript.Shell
$Shortcuts = @(
    (Join-Path ([Environment]::GetFolderPath("Desktop")) "Ultra Boost.lnk"),
    (Join-Path ([Environment]::GetFolderPath("Programs")) "Ultra Boost.lnk")
)

foreach ($LinkPath in $Shortcuts) {
    $Sc = $WshShell.CreateShortcut($LinkPath)
    $Sc.TargetPath = $PythonwPath
    $Sc.Arguments = "`"$AppScript`""
    $Sc.WorkingDirectory = $RepoRoot
    $Sc.Description = "Ultra Boost - 0-100% Independent Speaker-Safe Audio Booster"
    if (Test-Path $IconPath) {
        $Sc.IconLocation = "$IconPath,0"
    }
    $Sc.Save()
    Write-Host "[OK] Created shortcut: $LinkPath"
}

$ApoReady = (Test-Path "C:\Program Files\EqualizerAPO\EqualizerAPO.dll") -and (Test-Path "C:\Program Files\EqualizerAPO\VSTPlugins\ultra_boost_dsp.dll")
Write-Host ""
Write-Host "Installation complete!"
Write-Host "Ultra Boost runs only when you launch it (not added to Windows Startup)."
if (-not $ApoReady) {
    Write-Host ""
    Write-Host "[NOTE] For system-wide 0-100% (+18 dB) boost + lookahead speaker limiter:"
    Write-Host "       Launch Ultra Boost and click 'Enable Boost Engine', or run setup_apo.ps1."
}

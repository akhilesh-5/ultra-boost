<#
.SYNOPSIS
    Installs/configures Equalizer APO (SHA-256 verified) and deploys Ultra Boost's native DSP VST2 plugin.
#>

param(
    [switch]$NoPause
)

$ErrorActionPreference = "Stop"

# Ensure elevated Administrator privileges
$Identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$Principal = New-Object Security.Principal.WindowsPrincipal($Identity)
if (-not $Principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "[INFO] Requesting Administrator permission (UAC) for system audio APO setup..."
    $ArgList = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    if ($NoPause) { $ArgList += " -NoPause" }
    Start-Process -FilePath "powershell.exe" -ArgumentList $ArgList -Verb RunAs -Wait
    exit 0
}

try {
    $RepoRoot = $PSScriptRoot
    $LocalDspDll = Join-Path $RepoRoot "native\ultra_boost_dsp.dll"
    $BuildScript = Join-Path $RepoRoot "native\build.ps1"

    if (-not (Test-Path $LocalDspDll)) {
        if (Test-Path $BuildScript) {
            Write-Host "[STEP] Compiling native\ultra_boost_dsp.dll..."
            & $BuildScript
        } else {
            throw "Missing native\ultra_boost_dsp.dll and native\build.ps1."
        }
    }

    $ApoInstallDir = $null
    try {
        $RegVal = (Get-ItemProperty "HKLM:\SOFTWARE\EqualizerAPO" -Name "InstallPath" -ErrorAction SilentlyContinue).InstallPath
        if ($RegVal) { $ApoInstallDir = $RegVal }
    } catch {}
    if (-not $ApoInstallDir) {
        $ApoInstallDir = "C:\Program Files\EqualizerAPO"
    }

    $ApoDll = Join-Path $ApoInstallDir "EqualizerAPO.dll"
    if (-not (Test-Path $ApoDll)) {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $InstallerUrl = "https://sourceforge.net/projects/equalizerapo/files/1.4.2/EqualizerAPO-x64-1.4.2.exe/download"
        $ExpectedSha256 = "7403BE7427BBE1936A40DDED082829B6E217FC4F5990FEE5CBA501F0AE055AFA"
        $InstallerPath = Join-Path $env:TEMP "EqualizerAPO-x64-1.4.2.exe"

        $NeedDownload = $true
        if (Test-Path $InstallerPath) {
            $CachedHash = (Get-FileHash -Path $InstallerPath -Algorithm SHA256).Hash.ToUpperInvariant()
            if ($CachedHash -eq $ExpectedSha256) {
                Write-Host "[OK] Using verified cached Equalizer APO 1.4.2 installer."
                $NeedDownload = $false
            } else {
                Remove-Item -LiteralPath $InstallerPath -Force -ErrorAction SilentlyContinue
            }
        }

        if ($NeedDownload) {
            Write-Host "[STEP] Downloading official Equalizer APO 1.4.2 x64 installer (~11.4 MB)..."
            $CurlCmd = Get-Command curl.exe -ErrorAction SilentlyContinue
            if ($CurlCmd) {
                & $CurlCmd.Source -L --fail --progress-bar -A "curl/8.4.0" -o $InstallerPath $InstallerUrl
                if ($LASTEXITCODE -ne 0) {
                    throw "curl.exe download failed with exit code $LASTEXITCODE"
                }
            } else {
                Invoke-WebRequest -UseBasicParsing -Uri $InstallerUrl -OutFile $InstallerPath -UserAgent "Wget/1.21.4"
            }

            $ActualSha256 = (Get-FileHash -Path $InstallerPath -Algorithm SHA256).Hash.ToUpperInvariant()
            if ($ActualSha256 -ne $ExpectedSha256) {
                Remove-Item -LiteralPath $InstallerPath -Force -ErrorAction SilentlyContinue
                throw "SHA-256 verification failed for EqualizerAPO installer ($ActualSha256 != $ExpectedSha256)."
            }
            Write-Host "[OK] SHA-256 verified ($ActualSha256)."
        }

        Write-Host "[STEP] Running Equalizer APO silent install (/S)..."
        $Proc = Start-Process -FilePath $InstallerPath -ArgumentList "/S" -Wait -PassThru
        if ($Proc.ExitCode -ne 0) {
            throw "Equalizer APO installer exited with code $($Proc.ExitCode)."
        }

        try {
            $RegVal = (Get-ItemProperty "HKLM:\SOFTWARE\EqualizerAPO" -Name "InstallPath" -ErrorAction SilentlyContinue).InstallPath
            if ($RegVal) { $ApoInstallDir = $RegVal }
        } catch {}
    }

    $VstDir = Join-Path $ApoInstallDir "VSTPlugins"
    $ConfigDir = Join-Path $ApoInstallDir "config"
    New-Item -ItemType Directory -Force -Path $VstDir | Out-Null
    New-Item -ItemType Directory -Force -Path $ConfigDir | Out-Null

    $TargetDspDll = Join-Path $VstDir "ultra_boost_dsp.dll"
    Copy-Item -LiteralPath $LocalDspDll -Destination $TargetDspDll -Force
    Write-Host "[OK] Deployed speaker-safe DSP engine to $TargetDspDll"

    # Ensure built-in Users can update config\ultra_boost.txt without ongoing UAC prompts
    & icacls.exe $ConfigDir /grant "*S-1-5-32-545:(OI)(CI)M" /T | Out-Null
    Write-Host "[OK] Granted config directory write permission for smooth non-admin control."

    $UbConfigPath = Join-Path $ConfigDir "ultra_boost.txt"
    if (-not (Test-Path $UbConfigPath)) {
        $InitialContent = @"
# Managed automatically by Ultra Boost — do not edit manually
VSTPlugin: Library "ultra_boost_dsp.dll" Boost 0.0000 Smart 1.0000 SafeEQ 1.0000 BassGrd 1.0000 Ceiling 0.8000 Bypass 1.0000
"@
        Set-Content -LiteralPath $UbConfigPath -Value $InitialContent -Encoding UTF8
    }

    $MainConfigPath = Join-Path $ConfigDir "config.txt"
    if (-not (Test-Path $MainConfigPath)) {
        Set-Content -LiteralPath $MainConfigPath -Value "# Equalizer APO Config`nInclude: ultra_boost.txt`n" -Encoding UTF8
    } else {
        $Lines = Get-Content -LiteralPath $MainConfigPath -ErrorAction SilentlyContinue
        $NewLines = @()
        $Modified = $false
        $HasInclude = $false
        foreach ($L in $Lines) {
            if ($L.Trim() -ieq "Preamp: -6 dB") {
                $NewLines += "# Preamp: -6 dB  # neutralized by Ultra Boost so 100% stays true 0 dB"
                $Modified = $true
            } else {
                $NewLines += $L
                if ($L.Trim().Replace(" ", "") -ieq "Include:ultra_boost.txt") {
                    $HasInclude = $true
                }
            }
        }
        if (-not $HasInclude) {
            $NewLines += ""
            $NewLines += "# Ultra Boost Speaker-Safe Audio Engine"
            $NewLines += "Include: ultra_boost.txt"
            $Modified = $true
        }
        if ($Modified) {
            Set-Content -LiteralPath $MainConfigPath -Value $NewLines -Encoding UTF8
        }
    }
    Write-Host "[OK] Linked Include: ultra_boost.txt in $MainConfigPath"

    $HasHookedDevice = $false
    if (Test-Path "HKLM:\SOFTWARE\EqualizerAPO\Child APOs") {
        $Children = Get-ChildItem "HKLM:\SOFTWARE\EqualizerAPO\Child APOs" -ErrorAction SilentlyContinue
        if ($Children -and $Children.Count -gt 0) {
            $HasHookedDevice = $true
        }
    }

    if (-not $HasHookedDevice) {
        $Selector = Join-Path $ApoInstallDir "DeviceSelector.exe"
        if (-not (Test-Path $Selector)) {
            $Selector = Join-Path $ApoInstallDir "Configurator.exe"
        }
        if (Test-Path $Selector) {
            Write-Host ""
            Write-Host "[ACTION NEEDED] Opening Equalizer APO Device Selector..."
            Write-Host "  1. Check the box next to 'Speakers (Realtek(R) Audio)' (your main speakers)."
            Write-Host "  2. Click OK / Close and reboot Windows once if prompted."
            Start-Process -FilePath $Selector -Wait
        }
    } else {
        Write-Host "[OK] Playback endpoint already hooked to Equalizer APO."
    }

    Write-Host ""
    Write-Host "System 200% Speaker-Safe Audio Engine setup complete!"
    if (-not $NoPause) {
        Read-Host "Press Enter to finish"
    }
} catch {
    Write-Host ""
    Write-Host "[ERROR] Setup failed: $($_.Exception.Message)" -ForegroundColor Red
    if (-not $NoPause) {
        Read-Host "Press Enter to close"
    }
    exit 1
}

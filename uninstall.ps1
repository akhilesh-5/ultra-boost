<#
.SYNOPSIS
    Stops any running Ultra Boost process, resets APO filter bypass, and removes shortcuts.
#>

$ErrorActionPreference = "SilentlyContinue"

$Running = Get-CimInstance Win32_Process | Where-Object {
    $_.CommandLine -and ($_.CommandLine -match "ultra_boost\.pyw" -or $_.CommandLine -match "UltraBoost\.pyw")
}
foreach ($Proc in $Running) {
    Stop-Process -Id $Proc.ProcessId -Force
    Write-Host "[OK] Stopped running Ultra Boost process (PID $($Proc.ProcessId))."
}

$UbCfg = "C:\Program Files\EqualizerAPO\config\ultra_boost.txt"
if (Test-Path $UbCfg) {
    Remove-Item -LiteralPath $UbCfg -Force
    Write-Host "[OK] Cleared $UbCfg"
}

$MainCfg = "C:\Program Files\EqualizerAPO\config\config.txt"
if (Test-Path $MainCfg) {
    $Filtered = Get-Content -LiteralPath $MainCfg | Where-Object {
        $_.Trim().Replace(" ", "") -ine "Include:ultra_boost.txt" -and $_.Trim() -ne "# Ultra Boost Speaker-Safe Audio Engine"
    }
    Set-Content -LiteralPath $MainCfg -Value $Filtered -Encoding UTF8
    Write-Host "[OK] Cleaned Include directive from $MainCfg"
}

$Paths = @(
    (Join-Path ([Environment]::GetFolderPath("Desktop")) "Ultra Boost.lnk"),
    (Join-Path ([Environment]::GetFolderPath("Programs")) "Ultra Boost.lnk"),
    (Join-Path ([Environment]::GetFolderPath("Startup")) "Ultra Boost.lnk")
)

foreach ($Path in $Paths) {
    if (Test-Path $Path) {
        Remove-Item -LiteralPath $Path -Force
        Write-Host "[OK] Removed shortcut: $Path"
    }
}

Write-Host ""
Write-Host "Ultra Boost uninstalled cleanly."

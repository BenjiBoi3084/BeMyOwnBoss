$projectDir = if ($PSScriptRoot) { $PSScriptRoot } else { (Get-Location).Path }
$targetPath = Join-Path $projectDir 'launch_dashboard.bat'
$iconPath = (Join-Path $projectDir 'dashboard_icon.ico') + ',0'

$wsh = New-Object -ComObject WScript.Shell

# Always create a ready-to-use shortcut in the project folder
$localShortcutPath = Join-Path $projectDir 'Be My Own Boss Dashboard.lnk'
$localShortcut = $wsh.CreateShortcut($localShortcutPath)
$localShortcut.TargetPath = $targetPath
$localShortcut.WorkingDirectory = $projectDir
$localShortcut.IconLocation = $iconPath
$localShortcut.Description = 'Launch Be My Own Boss Dashboard'
$localShortcut.Save()
Write-Output "Created project shortcut: $localShortcutPath"

# If Desktop is accessible, also place a copy there
$desktop = [Environment]::GetFolderPath('Desktop')
if (-not [string]::IsNullOrWhiteSpace($desktop)) {
    $desktopShortcutPath = Join-Path $desktop 'Be My Own Boss Dashboard.lnk'
    Copy-Item -Path $localShortcutPath -Destination $desktopShortcutPath -Force
    Write-Output "Created desktop shortcut: $desktopShortcutPath"
} else {
    Write-Output "Desktop path not accessible from this environment; run this script locally or drag the .lnk to your Desktop."
}

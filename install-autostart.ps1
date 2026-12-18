#requires -Version 5.1
<#
Register a per-user Startup entry for the WeChat Wingman watcher.
No administrator rights are required. Remove it with uninstall-autostart.ps1.
#>

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$watcher = Join-Path $root 'start-local-ai-chat.ps1'
if (-not (Test-Path -LiteralPath $watcher)) {
    throw "Watcher script not found: $watcher"
}
$runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$command = 'powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + $watcher + '"'
New-Item -Path $runKey -Force | Out-Null
Set-ItemProperty -Path $runKey -Name 'WeChatWingmanAutoStart' -Value $command -Type String
# Remove the name used by pre-rename builds so both watchers cannot start.
Remove-ItemProperty -Path $runKey -Name 'LocalAIChatAutoStart' -ErrorAction SilentlyContinue

Write-Host 'Autostart registered: HKCU\Software\Microsoft\Windows\CurrentVersion\Run\WeChatWingmanAutoStart'
Write-Host 'It starts at Windows sign-in and keeps the assistant running while WeChat is open.'
Write-Host 'Disable it with uninstall-autostart.ps1.'

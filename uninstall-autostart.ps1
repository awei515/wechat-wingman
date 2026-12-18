#requires -Version 5.1
<#
Remove the per-user Startup entry created by install-autostart.ps1.
Running instances and all locally stored chat history are left untouched.
#>

$runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$removed = $false
foreach ($name in @('WeChatWingmanAutoStart', 'LocalAIChatAutoStart')) {
    if (Get-ItemProperty -Path $runKey -Name $name -ErrorAction SilentlyContinue) {
        Remove-ItemProperty -Path $runKey -Name $name -ErrorAction SilentlyContinue
        Write-Host "Removed Startup entry: $name"
        $removed = $true
    }
}
if (-not $removed) {
    Write-Host 'No WeChat Wingman Startup entry was registered.'
}
Write-Host 'A running watcher is not stopped by this script. Close it from Task Manager if needed.'

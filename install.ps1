#requires -Version 5.1
<#
Install WeChat Wingman dependencies into a private virtual environment.

The venv lives under %LOCALAPPDATA%\WeChatWingman\venv by default. Some
Windows security products block programs on other drives from injecting input
into WeChat, so keeping the interpreter on the system drive avoids that.

Usage:
  powershell -ExecutionPolicy Bypass -File .\install.ps1
  powershell -ExecutionPolicy Bypass -File .\install.ps1 -Autostart
#>
param([switch]$Autostart)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$venvRoot = if ($env:WECHAT_WINGMAN_VENV) { $env:WECHAT_WINGMAN_VENV } else {
    Join-Path $env:LOCALAPPDATA 'WeChatWingman\venv'
}
$python = Join-Path $venvRoot 'Scripts\python.exe'

function Resolve-BasePython {
    $candidates = @(
        @{ Exe = 'py.exe'; Args = @('-3.12') },
        @{ Exe = 'py.exe'; Args = @('-3.11') },
        @{ Exe = 'py.exe'; Args = @('-3.10') },
        @{ Exe = 'python.exe'; Args = @() }
    )
    foreach ($candidate in $candidates) {
        $cmd = Get-Command $candidate.Exe -ErrorAction SilentlyContinue
        if (-not $cmd) { continue }
        try {
            $version = & $cmd.Source @($candidate.Args) -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
            if ($LASTEXITCODE -ne 0) { continue }
            $parts = ($version | Select-Object -Last 1).Trim().Split('.')
            if ($parts.Count -eq 2 -and [int]$parts[0] -eq 3 -and [int]$parts[1] -ge 10 -and [int]$parts[1] -le 12) {
                return @{ Exe = $cmd.Source; Args = $candidate.Args }
            }
        }
        catch { }
    }
    return $null
}

Write-Host 'WeChat Wingman installer'
Write-Host "Project: $root"
Write-Host "Venv:    $venvRoot"

if (Test-Path -LiteralPath $python) {
    Write-Host 'Existing virtual environment found; it will be reused.'
}
else {
    $base = Resolve-BasePython
    if (-not $base) {
        throw 'Python 3.10, 3.11 or 3.12 was not found. Install 64-bit Python 3.12 from python.org (tick "Add python.exe to PATH"), then run install.ps1 again.'
    }
    New-Item -ItemType Directory -Path (Split-Path -Parent $venvRoot) -Force | Out-Null
    Write-Host "Creating virtual environment with $($base.Exe) $($base.Args -join ' ') ..."
    & $base.Exe @($base.Args) -m venv $venvRoot
    if ($LASTEXITCODE -ne 0) { throw 'Failed to create the virtual environment.' }
}

Write-Host 'Installing Python dependencies (this can take a few minutes)...'
& $python -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw 'pip upgrade failed.' }
& $python -m pip install -r (Join-Path $root 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }

Write-Host ''
Write-Host 'Core installation complete.'
Write-Host 'Optional full history and Moments: install Node.js 22.13+, then run:'
Write-Host '  npm install -g weflow-cli'
Write-Host '  weflow-cli setup'
Write-Host '  weflow-cli init'
Write-Host '  weflow-cli dbkey --scan --save'
Write-Host 'Then set the model/API key, whitelist and relations from the app settings page.'
Write-Host ''
Write-Host 'Start the watcher (keeps the assistant running while WeChat is open):'
Write-Host "  powershell -ExecutionPolicy Bypass -File `"$root\start-local-ai-chat.ps1`""

if ($Autostart) {
    & (Join-Path $root 'install-autostart.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'Autostart registration failed.' }
}

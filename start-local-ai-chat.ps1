#requires -Version 5.1
# Keep WeChat Wingman available whenever WeChat is running.
# No console window is shown when started by the Startup entry; see logs\watcher.log.

$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
# Prefer the venv installed by install.ps1 under LOCALAPPDATA; a project .venv
# remains a supported fallback. The app only writes input and sends Enter when
# the user enables per-chat auto-reply and WeChat is already in the foreground.
$venvCandidates = @()
if ($env:WECHAT_WINGMAN_VENV) { $venvCandidates += $env:WECHAT_WINGMAN_VENV }
if ($env:LOCALAPPDATA) { $venvCandidates += (Join-Path $env:LOCALAPPDATA 'WeChatWingman\venv') }
$venvCandidates += (Join-Path $root '.venv')
$venvRoot = $venvCandidates | Where-Object { $_ -and (Test-Path -LiteralPath (Join-Path $_ 'Scripts\pythonw.exe')) } | Select-Object -First 1
if (-not $venvRoot) { $venvRoot = $venvCandidates[0] }
$pythonw = Join-Path $venvRoot 'Scripts\pythonw.exe'
$python = Join-Path $venvRoot 'Scripts\python.exe'
$main = Join-Path $root 'main.py'
$logDir = Join-Path $root 'logs'
$logPath = Join-Path $logDir 'watcher.log'
if (-not (Test-Path -LiteralPath $logDir)) {
    New-Item -ItemType Directory -Path $logDir -Force | Out-Null
}

function Write-WatcherLog {
    param([string]$Message)
    $line = '{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message
    Add-Content -LiteralPath $logPath -Value $line -Encoding UTF8 -ErrorAction SilentlyContinue
}

function Get-WeChatProcesses {
    @(Get-Process -Name 'Weixin', 'WeChat' -ErrorAction SilentlyContinue)
}

function Get-WeChatWindowProcess {
    Get-WeChatProcesses |
        Where-Object { $_.MainWindowHandle -ne 0 } |
        Select-Object -First 1
}

function Get-LocalAppProcessIds {
    # Match this checkout's absolute main.py path, so renaming the project
    # directory does not confuse the watcher or allow duplicate instances.
    try {
        @(Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe'" -ErrorAction Stop |
            Where-Object {
                $_.CommandLine -and
                $_.CommandLine -like ('*' + $main + '*')
            } |
            Select-Object -ExpandProperty ProcessId)
    }
    catch {
        @()
    }
}

function Stop-ProcessTree {
    param([int[]]$ProcessIds)
    foreach ($procId in $ProcessIds) {
        if ($procId -and $procId -ne $PID) {
            & taskkill.exe /PID $procId /T /F *> $null
        }
    }
}

function Start-LocalApp {
    $exe = if (Test-Path -LiteralPath $pythonw) { $pythonw } else { $python }
    if (-not (Test-Path -LiteralPath $exe)) {
        Write-WatcherLog "ERROR python executable missing: $exe (run install.ps1 first, or set WECHAT_WINGMAN_VENV)"
        return $null
    }
    # Use CreateProcess (UseShellExecute=false) so Windows never shows the
    # "Open File - Security Warning" prompt for the unsiged pythonw launcher.
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $exe
    $psi.Arguments = '"' + $main + '"'
    $psi.WorkingDirectory = $root
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
    try {
        $proc = [System.Diagnostics.Process]::Start($psi)
    }
    catch {
        Write-WatcherLog ("ERROR starting WeChat Wingman: " + $_.Exception.Message)
        return $null
    }
    if ($proc) {
        Write-WatcherLog "started WeChat Wingman pid=$($proc.Id)"
    }
    return $proc
}

$createdNew = $false
$watcherMutex = $null
try {
    $watcherMutex = [System.Threading.Mutex]::new($true, 'Local\WeChatWingmanAutoStartWatcher', [ref]$createdNew)
    if (-not $createdNew) {
        exit 0
    }
    Write-WatcherLog "watcher started pid=$PID"

    $ourApp = $null
    while ($true) {
        if (-not (Get-WeChatWindowProcess)) {
            if ($ourApp) {
                Write-WatcherLog "WeChat window unavailable; stopping app pid=$($ourApp.Id)"
                Stop-ProcessTree @([int]$ourApp.Id)
                $ourApp = $null
            }
            Start-Sleep -Milliseconds 700
            continue
        }

        # Let WeChat finish opening its main window before the reader starts.
        Start-Sleep -Seconds 3
        if (-not (Get-WeChatWindowProcess)) {
            continue
        }

        # Only one app instance should own the read-only worker.
        $existing = Get-LocalAppProcessIds
        if ($existing.Count -gt 0) {
            Write-WatcherLog "stopping pre-existing WeChat Wingman instance(s): $($existing -join ',')"
            Stop-ProcessTree $existing
            Start-Sleep -Seconds 1
        }

        $ourApp = Start-LocalApp
        $restartCount = 0
        $appClosedByUser = $false

        while (@(Get-WeChatProcesses).Count -gt 0) {
            if ($ourApp) {
                $ourApp.Refresh()
                if ($ourApp.HasExited) {
                    $exitCode = $ourApp.ExitCode
                    if ($exitCode -eq 0) {
                        Write-WatcherLog "app exited cleanly; not restarting until WeChat exits"
                        $appClosedByUser = $true
                    }
                    elseif ($restartCount -lt 3) {
                        $restartCount ++
                        Write-WatcherLog "app exited with code=$exitCode; restart attempt=$restartCount"
                        Start-Sleep -Seconds 4
                        $ourApp = Start-LocalApp
                        continue
                    }
                    else {
                        Write-WatcherLog "app exited repeatedly (code=$exitCode); waiting for WeChat exit"
                        $appClosedByUser = $true
                    }
                }
            }
            if ($appClosedByUser) {
                break
            }
            Start-Sleep -Milliseconds 1500
        }

        # A cleanly closed app should stay closed until WeChat itself restarts.
        if ($appClosedByUser) {
            while (@(Get-WeChatProcesses).Count -gt 0) {
                Start-Sleep -Milliseconds 1500
            }
        }

        if ($ourApp) {
            $ourApp.Refresh()
            if (-not $ourApp.HasExited) {
                Write-WatcherLog "WeChat exited; stopping app pid=$($ourApp.Id)"
                Stop-ProcessTree @([int]$ourApp.Id)
            }
        }
        # Also clear a possibly orphaned read-only worker.
        $leftovers = Get-LocalAppProcessIds
        if ($leftovers.Count -gt 0) {
            Stop-ProcessTree $leftovers
        }
        $ourApp = $null
        Write-WatcherLog "WeChat exited; waiting for the next WeChat session"
    }
}
catch {
    Write-WatcherLog ("watcher error: " + $_.Exception.Message)
    exit 1
}
finally {
    if ($watcherMutex) {
        try { $watcherMutex.ReleaseMutex() } catch { }
        $watcherMutex.Dispose()
    }
}

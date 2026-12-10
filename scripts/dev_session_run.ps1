param(
    [Parameter(Mandatory = $true)][string]$Script,
    [Parameter(Mandatory = $true)][string]$LogPath,
    [int]$WaitSeconds = 15,
    [string]$TaskName = "dev_session_run"
)

$ErrorActionPreference = "Stop"

$user = (Get-CimInstance Win32_ComputerSystem).UserName
if (-not $user) {
    throw "No interactive user is logged on; this helper needs a desktop session."
}

$logDir = Split-Path -Parent $LogPath
if ($logDir) {
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
}

$wrapper = Join-Path $logDir (".session_run_" + [guid]::NewGuid().ToString("N") + ".ps1")
$wrapperText = "& '" + $Script + "' *> '" + $LogPath + "'"
[IO.File]::WriteAllText($wrapper, $wrapperText, [Text.UTF8Encoding]::new($false))

$svc = New-Object -ComObject Schedule.Service
$svc.Connect()
$root = $svc.GetFolder("\")
try { $root.DeleteTask($TaskName, 0) } catch {}

$task = $svc.NewTask(0)
$task.Settings.ExecutionTimeLimit = "PT10M"
$task.Settings.AllowDemandStart = $true
$task.Settings.StartWhenAvailable = $true
$task.Principal.UserId = $user
$task.Principal.LogonType = 3
$task.Principal.RunLevel = 1

$action = $task.Actions.Create(0)
$action.Path = "powershell.exe"
$action.Arguments = '-NoProfile -ExecutionPolicy Bypass -File "' + $wrapper + '"'

$registered = $root.RegisterTaskDefinition($TaskName, $task, 6, $user, $null, 3)
$registered.Run($null)

Write-Output ("started task=" + $TaskName + " user=" + $user + " log=" + $LogPath)
Start-Sleep -Seconds $WaitSeconds

if (Test-Path $LogPath) {
    Get-Content $LogPath -Encoding UTF8 -ErrorAction SilentlyContinue
}

try { $root.DeleteTask($TaskName, 0) } catch {}
Remove-Item $wrapper -ErrorAction SilentlyContinue
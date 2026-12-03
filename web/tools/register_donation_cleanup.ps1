# Registers a Windows scheduled task that runs `manage.py close_stale_donations`
# every 15 minutes, so donation attempts abandoned on the FreedomPay page are
# checked with FreedomPay and closed. Run once on the machine that hosts the site,
# under the account that runs the site (it reads web\.env):
#   powershell -ExecutionPolicy Bypass -File tools\register_donation_cleanup.ps1
# If Windows refuses (access denied), run it from an elevated PowerShell.
# Check:   Get-ScheduledTaskInfo -TaskName 'NaviSense donation cleanup'   (LastTaskResult 0 = ok)
# Remove:  Unregister-ScheduledTask -TaskName 'NaviSense donation cleanup' -Confirm:$false
param(
    [string]$TaskName = 'NaviSense donation cleanup',
    [ValidateRange(5, 1440)][int]$EveryMinutes = 15
)
$ErrorActionPreference = 'Stop'
$web = Split-Path -Parent $PSScriptRoot
$python = Join-Path $web '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw "Python environment not found: $python" }

# Fail now, not silently every 15 minutes, if the command cannot start.
& $python (Join-Path $web 'manage.py') close_stale_donations --help | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'manage.py close_stale_donations does not start; check web\.env and the database.' }

$action = New-ScheduledTaskAction -Execute $python -Argument 'manage.py close_stale_donations' -WorkingDirectory $web
# Without -RepetitionDuration the repetition never ends.
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes $EveryMinutes)
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30)
# S4U: runs whether or not the user is logged on, without storing a password.
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) `
    -LogonType S4U -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Principal $principal -Force `
    -Description 'Closes NaviSense donation attempts abandoned on the FreedomPay page (web\donations\cleanup.py).' | Out-Null
Write-Output "Registered '$TaskName': every $EveryMinutes min, first run at $((Get-Date).AddMinutes(1).ToString('HH:mm'))."

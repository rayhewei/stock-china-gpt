$ErrorActionPreference = 'Stop'
$base = Split-Path -Parent $PSScriptRoot
$python = Join-Path $HOME '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\pythonw.exe'
if (!(Test-Path -LiteralPath $python)) { $python = (Get-Command pythonw.exe).Source }
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$action = New-ScheduledTaskAction -Execute $python -Argument '-m collaboration.dashboard' -WorkingDirectory $base
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$name = 'StockChinaGPT-V1-Board'
Register-ScheduledTask -Force -TaskName $name -Action $action -Settings $settings -Trigger $trigger -Principal $principal -Description 'Read-only V1 research board on http://127.0.0.1:8765/' | Out-Null
Start-ScheduledTask -TaskName $name

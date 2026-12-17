$ErrorActionPreference = 'Stop'
$action = New-ScheduledTaskAction -Execute (Get-Command pwsh.exe).Source -Argument ('-NoLogo -NoProfile -NonInteractive -WindowStyle Hidden -File "' + $PSScriptRoot + '\nightly.ps1"') -WorkingDirectory $PSScriptRoot
$trigger = foreach ($time in '08:30','12:30','16:30','20:30') { New-ScheduledTaskTrigger -Daily -At $time }
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 75) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -Force -TaskName StockChinaGPT-V1-Research -Trigger $trigger -Action $action -Settings $settings -Principal $principal -Description 'Seven GPT-6.3 Codex sessions for local V1 research and prospective evaluation'

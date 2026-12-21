$ErrorActionPreference = 'Stop'
$launcher = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$command = 'Get-AppxPackage OpenAI.CodexPrimaryRuntime* | Sort-Object Version -Descending | ForEach-Object {Join-Path $_.InstallLocation dependencies\native\powershell\pwsh.exe} | Where-Object {Test-Path -LiteralPath $_} | Select-Object -First 1'
$command = '$shell = ' + $command + '; if (!$shell) {exit 2}; & $shell -NoLogo -NoProfile -NonInteractive -File .\nightly.ps1; exit $LASTEXITCODE'
$action = New-ScheduledTaskAction -Execute $launcher -Argument ('-NoLogo -NoProfile -NonInteractive -WindowStyle Hidden -Command "' + $command + '"') -WorkingDirectory $PSScriptRoot
$trigger = foreach ($time in '08:30','12:30','16:30','20:30') { New-ScheduledTaskTrigger -Daily -At $time }
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 75) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -Force -TaskName StockChinaGPT-V1-Research -Trigger $trigger -Action $action -Settings $settings -Principal $principal -Description 'V1 GPU and GPT-6.3 research for local V1 research and prospective evaluation'

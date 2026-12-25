param([switch]$ManagementOnly)
$ErrorActionPreference = 'Stop'
$launcher = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$command = 'Get-AppxPackage OpenAI.CodexPrimaryRuntime* | Sort-Object Version -Descending | ForEach-Object {Join-Path $_.InstallLocation dependencies\native\powershell\pwsh.exe} | Where-Object {Test-Path -LiteralPath $_} | Select-Object -First 1'
$command = '$shell = ' + $command + '; if (!$shell) {exit 2}; & $shell -NoLogo -NoProfile -NonInteractive -File .\nightly.ps1; exit $LASTEXITCODE'
$action = New-ScheduledTaskAction -Execute $launcher -Argument ('-NoLogo -NoProfile -NonInteractive -WindowStyle Hidden -Command "' + $command + '"') -WorkingDirectory $PSScriptRoot
$trigger = foreach ($time in '08:30','12:30','16:30','20:30') { New-ScheduledTaskTrigger -Daily -At $time }
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 75) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
if (-not $ManagementOnly) {
    Register-ScheduledTask -Force -TaskName StockChinaGPT-V1-Research -Trigger $trigger -Action $action -Settings $settings -Principal $principal -Description 'V1 GPU and GPT-6.3 research for local V1 research and prospective evaluation'
}

# Keep the short health check separate from long model calls and GPU work.
foreach ($job in @(
    @{Name='Supervisor'; Script='supervise.ps1'; Offset=3; Limit=5},
    @{Name='Management'; Script='supervise.ps1 -Manage'; Offset=5; Limit=60}
)) {
    $launch = $command.Replace('nightly.ps1',$job.Script)
    $managedAction = New-ScheduledTaskAction -Execute $launcher -Argument ('-NoLogo -NoProfile -NonInteractive -WindowStyle Hidden -Command "' + $launch + '"') -WorkingDirectory $PSScriptRoot
    $start = (Get-Date).Date.AddMinutes($job.Offset)
    while ($start -le (Get-Date)) { $start = $start.AddMinutes(15) }
    $repeat = New-ScheduledTaskTrigger -Once -At $start -RepetitionInterval (New-TimeSpan -Minutes 15)
    $options = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes $job.Limit) -MultipleInstances IgnoreNew
    Register-ScheduledTask -Force -TaskName ('StockChinaGPT-V1-' + $job.Name) -Trigger $repeat -Action $managedAction -Settings $options -Principal $principal -Description 'V1 local research supervision and bounded recovery'
}

if (-not $ManagementOnly) { & (Join-Path $PSScriptRoot 'collaboration\install.ps1') }
if (-not $ManagementOnly) { & (Join-Path $PSScriptRoot 'install_ticker_ml.ps1') }

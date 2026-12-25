param([switch]$Manage)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$env:OPENBLAS_NUM_THREADS = '1'
$env:PYTHONUTF8 = '1'
$package = Get-AppxPackage OpenAI.Codex | Select-Object -First 1
if ($package) {
    $bin = Join-Path $package.InstallLocation 'app\resources'
    $env:Path = "$bin;$env:Path"
}
$python = Join-Path $HOME '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
if (-not (Test-Path -LiteralPath $python)) { $python = 'python.exe' }
$research = 'StockChinaGPT-V1-Research'
$flags = @()
if ((Get-ScheduledTask -TaskName $research).State -in 'Running','Queued') { $flags += '--running' }
$folder = Join-Path $PSScriptRoot 'state\supervisor'
New-Item -ItemType Directory -Force $folder | Out-Null
if ($Manage) {
    $log = Join-Path $folder ("manager-" + (Get-Date -Format yyyy-MM-dd) + ".log")
    & $python -u supervisor.py --manage @flags *>> $log
    $code = $LASTEXITCODE
    $hour = (Get-Date).Hour
    if (($hour -ge 21 -or $hour -lt 6) -and (Get-ScheduledTask -TaskName $research).State -eq 'Ready') {
        & $python -u managed_gpu.py *>> $log
        if ($LASTEXITCODE -ne 0) { $code = 1 }
    }
    exit $code
}
$ml = 'StockChinaGPT-V1-TickerML'
$task = Get-ScheduledTask -TaskName $ml -ErrorAction SilentlyContinue
if ($task -and $task.State -eq 'Ready') { $flags += '--ml-ready' }
& $python -u supervisor.py @flags *> (Join-Path $folder 'watchdog.log')
$code = $LASTEXITCODE
if ($code -in 0,1,10 -and $task -and $task.State -eq 'Ready') {
    $health = Get-Content -LiteralPath (Join-Path $folder 'health.json') -Raw | ConvertFrom-Json
    $age = (Get-Date) - [datetime]$health.time
    if ($health.ml_worker.restart -and $age.TotalSeconds -ge 0 -and $age.TotalSeconds -lt 120 -and
        !(Test-Path -LiteralPath (Join-Path $PSScriptRoot 'state\ticker_ml\PAUSE')) -and
        (Get-ScheduledTask -TaskName $ml).State -eq 'Ready') {
        Start-ScheduledTask -TaskName $ml
    }
}
if ($code -eq 10 -and (Get-ScheduledTask -TaskName $research).State -eq 'Ready') {
    Start-ScheduledTask -TaskName $research
    exit 0
}
exit $code

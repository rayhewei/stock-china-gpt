# Local CPU training runs separately from GitHub monitoring and GPU studies.
$ErrorActionPreference = 'Stop'
$python = Join-Path $HOME '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
if (!(Test-Path -LiteralPath $python)) { $python = (Get-Command python.exe).Source }
$pythonw = Join-Path (Split-Path -Parent $python) 'pythonw.exe'
if (!(Test-Path -LiteralPath $pythonw)) { throw 'Missing pythonw.exe for the hidden ML worker' }
$packages = Join-Path $PSScriptRoot 'state\ticker_ml\packages'
$requirements = Join-Path $PSScriptRoot 'requirements-ticker-ml.txt'
$verify = @'
import pathlib, sys
from importlib.metadata import distributions
installed = {p.name.lower():p.version for p in distributions(path=[sys.argv[1]])}
for line in pathlib.Path(sys.argv[2]).read_text().splitlines():
    name, version = line.split("==")
    if installed.get(name)!=version:
        sys.exit(1)
'@
& $python -c $verify $packages $requirements
if ($LASTEXITCODE -ne 0) {
    & $python -m pip install --disable-pip-version-check --upgrade --only-binary=:all: --target $packages -r $requirements
    if ($LASTEXITCODE -ne 0) { throw 'Failed to provision CPU model libraries' }
}
$action = New-ScheduledTaskAction -Execute $pythonw -Argument '-B ticker_ml.py' -WorkingDirectory $PSScriptRoot
$start = (Get-Date).Date.AddMinutes(9)
while ($start -le (Get-Date)) { $start = $start.AddMinutes(15) }
$trigger = New-ScheduledTaskTrigger -Once -At $start -RepetitionInterval (New-TimeSpan -Minutes 15)
$options = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 13) -MultipleInstances IgnoreNew -Priority 7
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -Force -TaskName 'StockChinaGPT-V1-TickerML' -Trigger $trigger -Action $action -Settings $options -Principal $principal -Description 'Ticker-specific offline CPU experiments and prospective evaluation. No alert authority.'

param([switch]$CheckOnly)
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
if ($CheckOnly) {
    & $python -c "import shutil, gpu_transformer as gpu; assert shutil.which('codex'); print(gpu.require_gpu())"
    exit $LASTEXITCODE
}
New-Item -ItemType Directory -Force memory | Out-Null
$log = Join-Path $PSScriptRoot ("memory\nightly-" + (Get-Date -Format yyyy-MM-dd-HHmm) + ".log")
& $python -u agents.py --refresh *> $log
exit $LASTEXITCODE

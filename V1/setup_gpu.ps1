# Install CUDA PyTorch only within V1. The CPU runtime and the system driver are left intact.
$ErrorActionPreference = 'Stop'
$python = Join-Path $HOME '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
if (-not (Test-Path -LiteralPath $python)) { $python = 'python.exe' }
$dest = Join-Path $PSScriptRoot 'state\cu118'
if (-not (Test-Path -LiteralPath (Join-Path $dest 'torch\__init__.py'))) {
    $wheel = 'https://download.pytorch.org/whl/cu118/torch-2.6.0%2Bcu118-cp312-cp312-win_amd64.whl#sha256=6c040e4181c5dae73b965b61394ec431c93b2018165e2be8f15fc68d44444cb3'
    & $python -m pip install --no-cache-dir --target $dest $wheel
    if ($LASTEXITCODE) { throw 'CUDA package installation failed' }
}
Push-Location $PSScriptRoot
try {
    & $python -c "import gpu_transformer as g; print(g.require_gpu()); print(g.benchmark(g.FinancialTransformer().cuda().eval()))"
    if ($LASTEXITCODE) { throw 'RTX 3060 execution check failed' }
} finally {
    Pop-Location
}

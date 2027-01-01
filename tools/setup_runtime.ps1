# Windows PowerShell 5.1. Spúšťa sa samostatne z inštalátora.
$ErrorActionPreference = 'Stop'
$OutputEncoding = [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$root = Split-Path -Parent $PSScriptRoot
$uv = Join-Path $root 'uv.exe'
$python = Join-Path $root '.venv\Scripts\python.exe'

function Write-RuntimeStep([int]$Number, [string]$Message) {
    [Console]::WriteLine("STEP|$Number|$Message")
}

function Get-PlatesRuntime {
    if ($env:PLATESMANIA_RUNTIME -in 'cpu', 'cuda', 'directml') {
        return $env:PLATESMANIA_RUNTIME.ToLowerInvariant()
    }
    if ($env:PROCESSOR_ARCHITECTURE -ne 'AMD64' -and $env:PROCESSOR_ARCHITEW6432 -ne 'AMD64') {
        return 'cpu'
    }

    $smi = Get-Command nvidia-smi.exe -CommandType Application -ErrorAction SilentlyContinue
    if ($smi) {
        try {
            $info = & $smi.Source 2>$null
            if ($LASTEXITCODE -eq 0 -and $info -match 'CUDA.*Version:\s*(1[3-9]|[2-9][0-9])\.') {
                return 'cuda'
            }
        } catch {
            # Pri nefunkčnom ovládači NVIDIA môže fungovať DirectML.
        }
    }
    $adapters = Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue
    if ($adapters.Name -match 'Intel|AMD|Radeon|NVIDIA') {
        return 'directml'
    }
    return 'cpu'
}

function Install-PlatesRuntime([string]$Runtime, [int]$CheckStep) {
    # Jediná skupina bráni tomu, aby si varianty ONNX prepísali spoločné DLL.
    & $uv sync --project $root --locked --managed-python --python 3.12 --no-default-groups --group $Runtime --no-progress --quiet
    if ($LASTEXITCODE -ne 0) { return $false }

    Write-RuntimeStep $CheckStep "Kontrolujem ONNX Runtime pre $($labels[$Runtime])…"
    $probe = "import sys, onnxruntime as ort; raise SystemExit(0 if sys.argv[1] in ort.get_available_providers() else 1)"
    & $python -I -B -c $probe $providers[$Runtime]
    return ($LASTEXITCODE -eq 0)
}

try {
    Write-RuntimeStep 20 'Zisťujem dostupný grafický procesor…'
    foreach ($file in 'uv.exe', 'pyproject.toml', 'uv.lock') {
        if (-not (Test-Path -LiteralPath (Join-Path $root $file) -PathType Leaf)) {
            throw "V inštalačnom balíku chýba $file."
        }
    }
    # Premenné patria iba tomuto procesu a jeho potomkom.
    $env:UV_PROJECT_ENVIRONMENT = Join-Path $root '.venv'
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $root '.python-runtime'
    $env:UV_PYTHON_INSTALL_REGISTRY = '0'
    $env:UV_PYTHON_INSTALL_BIN = '0'
    $providers = @{cpu='CPUExecutionProvider'; cuda='CUDAExecutionProvider'; directml='DmlExecutionProvider'}
    $labels = @{cpu='CPU'; cuda='NVIDIA CUDA'; directml='DirectML'}
    $runtime = Get-PlatesRuntime
    Write-RuntimeStep 24 "Pripravujem Python a knižnice pre $($labels[$runtime])…"
    $ready = Install-PlatesRuntime $runtime 37
    if (-not $ready -and $runtime -ne 'cpu') {
        Write-RuntimeStep 39 'Verzia pre grafickú kartu nie je dostupná. Pripravujem verziu pre CPU…'
        $runtime = 'cpu'
        $ready = Install-PlatesRuntime $runtime 42
    }
    if (-not $ready) {
        throw 'Inštalácia knižníc zlyhala. Skontrolujte pripojenie a miesto na disku.'
    }
    Write-RuntimeStep 44 "Prostredie pre $($labels[$runtime]) je pripravené."
    exit 0
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}

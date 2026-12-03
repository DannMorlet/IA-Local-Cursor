param(
    [ValidateSet("morlet", "retro")]
    [string]$Perfil = "retro"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$config = Join-Path $root "matick.local.json"
$example = Join-Path $root "matick.local.example.json"

if (-not (Test-Path -LiteralPath $config)) {
    Copy-Item -LiteralPath $example -Destination $config
    Write-Host "Creé matick.local.json con rutas relativas a ..\Matick-Local."
}

$settings = Get-Content -LiteralPath $config -Raw | ConvertFrom-Json
function Resolve-LocalPath([string]$path) {
    if ([IO.Path]::IsPathRooted($path)) { return [IO.Path]::GetFullPath($path) }
    return [IO.Path]::GetFullPath((Join-Path $root $path))
}

$python = Resolve-LocalPath $settings.python
if (-not (Test-Path -LiteralPath $python)) {
    $pythonHome = Split-Path -Parent $python
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if (-not $launcher) {
        throw "No encontré Python 3.14 en $python ni el lanzador py.exe. Instala Python 3.14 de 64 bits y vuelve a ejecutar este archivo."
    }
    New-Item -ItemType Directory -Path (Split-Path -Parent $pythonHome) -Force | Out-Null
    & $launcher.Source -3.14 -m venv $pythonHome
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $python)) {
        throw "No pude crear el entorno local. Comprueba que Python 3.14 de 64 bits está instalado."
    }
}

& $python -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw "No pude preparar pip en el entorno local." }

& $python -m pip install -r (Join-Path $root "requirements-common.txt")
if ($LASTEXITCODE -ne 0) { throw "Falló la instalación de dependencias comunes." }

if ($Perfil -eq "morlet") {
    & $python -m pip install -r (Join-Path $root "requirements-nvidia.txt")
    if ($LASTEXITCODE -ne 0) { throw "Falló la instalación del perfil NVIDIA/CUDA." }
} else {
    & $python -c "import torch, onnx" 2>$null
    if ($LASTEXITCODE -ne 0) {
        & $python -m pip install -r (Join-Path $root "requirements-export-cpu.txt")
        if ($LASTEXITCODE -ne 0) { throw "Falló la instalación de PyTorch CPU y ONNX para preparar Tal." }
    } else {
        & $python -m pip install onnx
        if ($LASTEXITCODE -ne 0) { throw "Falló la instalación de ONNX para preparar Tal." }
    }

    $directml = Resolve-LocalPath $settings.directMLSitePackages
    New-Item -ItemType Directory -Path $directml -Force | Out-Null
    & $python -m pip install --target $directml --upgrade --no-deps -r (Join-Path $root "requirements-retro.txt")
    if ($LASTEXITCODE -ne 0) { throw "Falló la instalación separada de ONNX Runtime DirectML." }
}

Write-Host "Dependencias instaladas fuera del código del proyecto para el perfil '$Perfil'."

param(
    [string]$Destino = (Join-Path (Split-Path -Parent $PSScriptRoot) "Matick-Local\instaladores"),
    [string]$InnoCompiler = "",
    [string]$AppVersion = "0.2.9"
)

$ErrorActionPreference = "Stop"
$root = [IO.Path]::GetFullPath($PSScriptRoot)
$localRoot = Join-Path (Split-Path -Parent $root) "Matick-Local"
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$buildRoot = Join-Path (Join-Path $localRoot "build") "installer-$stamp"
$publishDir = Join-Path $buildRoot "publish"
$payloadDir = Join-Path $buildRoot "payload"
$outputDir = [IO.Path]::GetFullPath($Destino)
$project = Join-Path $root "src\Matick.csproj"
$iss = Join-Path $root "Matick-Setup.iss"

if (-not (Test-Path -LiteralPath $project)) { throw "No encontré el proyecto de Matick: $project" }
if (-not (Test-Path -LiteralPath $iss)) { throw "No encontré el archivo de configuración del instalador: $iss" }

if ([string]::IsNullOrWhiteSpace($InnoCompiler)) {
    $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($cmd) { $InnoCompiler = $cmd.Source }
    elseif (Test-Path -LiteralPath "C:\IA\Matick Studio LM\tools\inno\app\ISCC.exe") {
        $InnoCompiler = "C:\IA\Matick Studio LM\tools\inno\app\ISCC.exe"
    }
}
if (-not (Test-Path -LiteralPath $InnoCompiler)) {
    throw "No encontré Inno Setup Compiler. Instala Inno Setup o pasa -InnoCompiler con la ruta a ISCC.exe."
}

$dotnetCandidates = @()
$dotnet = Get-Command dotnet.exe -ErrorAction SilentlyContinue
if ($dotnet) { $dotnetCandidates += $dotnet.Source }
if (Test-Path -LiteralPath "C:\IA\Matick Studio LM\tools\dotnet\dotnet.exe") {
    $dotnetCandidates += "C:\IA\Matick Studio LM\tools\dotnet\dotnet.exe"
}
$dotnetPath = $null
foreach ($candidate in ($dotnetCandidates | Select-Object -Unique)) {
    $sdkList = & $candidate --list-sdks 2>$null | Out-String
    if ($sdkList -match '(^|\r?\n)8\.\d') { $dotnetPath = $candidate; break }
}
if (-not $dotnetPath) {
    throw "No encontré un SDK .NET 8. Instálalo o pasa la ruta a dotnet.exe por PATH."
}

New-Item -ItemType Directory -Path $publishDir,$payloadDir,$outputDir -Force | Out-Null
& $dotnetPath publish $project --configuration Release --runtime win-x64 --self-contained true `
    --output $publishDir -p:PublishReadyToRun=true -p:IncludeNativeLibrariesForSelfExtract=true
if ($LASTEXITCODE -ne 0) { throw "Falló la compilación publicable de Matick." }

Copy-Item -Path (Join-Path $publishDir "*") -Destination $payloadDir -Recurse -Force
foreach ($relative in @("web", "assets")) {
    Copy-Item -LiteralPath (Join-Path $root $relative) -Destination (Join-Path $payloadDir $relative) -Recurse -Force
}
foreach ($relative in @("docs\instalacion.md", "docs\arquitectura.md", "docs\GUIA-PRINCIPIANTES-ENTRENAR-TAL.md")) {
    $source = Join-Path $root $relative
    $target = Join-Path $payloadDir $relative
    New-Item -ItemType Directory -Path (Split-Path -Parent $target) -Force | Out-Null
    Copy-Item -LiteralPath $source -Destination $target -Force
}
foreach ($relative in @(
    "motor_tal_worker.py", "servidor_interfaz.py", "Abrir Matick.cmd", "README.md",
    "CONTRIBUTING.md", "Instalar-Dependencias.ps1", "requirements-common.txt",
    "requirements-nvidia.txt", "requirements-export-cpu.txt", "requirements-retro.txt",
    "matick.local.example.json"
)) {
    Copy-Item -LiteralPath (Join-Path $root $relative) -Destination $payloadDir -Force
}

$motorSource = Get-ChildItem -LiteralPath (Join-Path $root "motor") -File -Recurse | Where-Object {
    $_.FullName -notmatch "[\\/](__pycache__|cache_buki|bin|obj|build)[\\/]" -and $_.Extension -notin @(".pyc", ".pyo")
}
foreach ($file in $motorSource) {
    $relative = [IO.Path]::GetRelativePath((Join-Path $root "motor"), $file.FullName)
    $target = Join-Path (Join-Path $payloadDir "motor") $relative
    New-Item -ItemType Directory -Path (Split-Path -Parent $target) -Force | Out-Null
    Copy-Item -LiteralPath $file.FullName -Destination $target -Force
}

& $InnoCompiler "/DAppVersion=$AppVersion" "/DPayloadDir=$payloadDir" "/DOutputDir=$outputDir" $iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup no pudo crear el instalador." }

$setup = Join-Path $outputDir "Matick-Setup-$AppVersion.exe"
if (-not (Test-Path -LiteralPath $setup) -or (Get-Item -LiteralPath $setup).Length -lt 1MB) {
    throw "No se generó el instalador esperado o el archivo quedó incompleto: $setup"
}
Write-Host "Instalador listo: $setup"
Write-Host ("Tamaño: {0:N1} MB" -f ((Get-Item -LiteralPath $setup).Length / 1MB))

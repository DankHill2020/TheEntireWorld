
param(
    [ValidateSet("core", "official-tools", "combined", "reasoning-runtime", "full-tools")]
    [string]$Tier = "core",

    [ValidateSet("stage", "freeze", "beta-installer", "installer")]
    [string]$Mode = "freeze",

    [string]$Version = "",
    [string]$Python = "auto",
    [string]$DistRoot = "dist\windows",
    [string]$BuildVenvPath = "",
    [string]$SigningCertificateThumbprint = "",
    [string]$TimestampUrl = "http://timestamp.digicert.com",
    [switch]$RequireCodeSigning,
    [switch]$BetaCandidate,
    [switch]$DesktopOnlyBeta,
    [switch]$WindowsEvaluation,
    [switch]$NoClean,
    [switch]$SkipDependencyInstall
)

$ErrorActionPreference = "Stop"
if ($DesktopOnlyBeta -and (-not $BetaCandidate -or $Mode -notin @("freeze", "beta-installer"))) {
    throw "DesktopOnlyBeta requires BetaCandidate and is limited to freeze or beta-installer mode."
}

if ($WindowsEvaluation -and ($Mode -ne "beta-installer" -or -not $DesktopOnlyBeta -or
    -not $BetaCandidate -or $Tier -ne "combined" -or $RequireCodeSigning)) {
    throw "Windows evaluation is restricted to the unsigned combined desktop beta."
}

function Sign-ReleaseFile {
    param([Parameter(Mandatory = $true)][string]$Path)
    if (-not $SigningCertificateThumbprint) {
        if ($RequireCodeSigning) {
            throw "Code signing is required but no -SigningCertificateThumbprint was supplied."
        }
        return
    }
    $thumbprint = $SigningCertificateThumbprint.Replace(" ", "")
    $certificate = Get-Item -LiteralPath "Cert:\CurrentUser\My\$thumbprint" -ErrorAction SilentlyContinue
    if (-not $certificate) {
        throw "Code-signing certificate was not found in Cert:\CurrentUser\My: $thumbprint"
    }
    $signature = Set-AuthenticodeSignature `
        -LiteralPath $Path `
        -Certificate $certificate `
        -HashAlgorithm SHA256 `
        -TimestampServer $TimestampUrl
    if ($signature.Status -ne "Valid") {
        throw "Authenticode signing failed for '$Path': $($signature.StatusMessage)"
    }
}

function Write-Sha256Sidecar {
    param([Parameter(Mandatory = $true)][string]$Path)
    $resolved = (Resolve-Path -LiteralPath $Path).Path
    $digest = (Get-FileHash -LiteralPath $resolved -Algorithm SHA256).Hash.ToLowerInvariant()
    $sidecar = "$resolved.sha256"
    "$digest  $([System.IO.Path]::GetFileName($resolved))" | Set-Content -LiteralPath $sidecar -Encoding ASCII
    return $sidecar
}

function Resolve-RepoRoot {
    $scriptPath = Split-Path -Parent $PSCommandPath
    return (Resolve-Path (Join-Path $scriptPath "..\..\..")).Path
}

function Invoke-Python {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Args)
    $parts = $Python -split " "
    $exe = if (Test-Path -LiteralPath $Python) { $Python } else { $parts[0] }
    $baseArgs = @()
    if ($exe -ne $Python -and $parts.Length -gt 1) {
        $baseArgs = $parts[1..($parts.Length - 1)]
    }
    & $exe @baseArgs @Args
    if ($LASTEXITCODE -ne 0) {
        throw "Python command failed: $Python $($Args -join ' ')"
    }
}

function Get-PythonInfo {
    param([string]$Command)
    $parts = $Command -split " "
    $exe = if (Test-Path -LiteralPath $Command) { $Command } else { $parts[0] }
    $baseArgs = @()
    if ($exe -ne $Command -and $parts.Length -gt 1) {
        $baseArgs = $parts[1..($parts.Length - 1)]
    }
    $payload = & $exe @baseArgs -c "import json, platform, struct, sys; print(json.dumps({'major': sys.version_info.major, 'minor': sys.version_info.minor, 'micro': sys.version_info.micro, 'implementation': platform.python_implementation(), 'bits': struct.calcsize('P') * 8, 'executable': sys.executable}))"
    if ($LASTEXITCODE -ne 0 -or -not $payload) {
        throw "Could not run release Python: $Command"
    }
    return ($payload | ConvertFrom-Json)
}

function Resolve-ReleasePython {
    param([string]$Requested)
    if ($Requested -and $Requested -ne "auto") {
        return $Requested
    }
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python314\python.exe"),
        (Join-Path $env:ProgramFiles "Python314\python.exe")
    )
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate) { return $candidate }
    }
    return "py -3.14"
}

function Assert-ReleasePython {
    param($Info)
    if ($Info.implementation -ne "CPython" -or $Info.major -ne 3 -or $Info.minor -ne 14 -or $Info.bits -ne 64) {
        throw "Release builds require 64-bit CPython 3.14.x. Found $($Info.implementation) $($Info.major).$($Info.minor).$($Info.micro) ($($Info.bits)-bit) at $($Info.executable)."
    }
}

function Read-AppVersion {
    param([string]$RepoRoot)
    $constants = Join-Path $RepoRoot "tech_connector\models\constants.py"
    $match = Select-String -LiteralPath $constants -Pattern 'APP_VERSION\s*=\s*"([^"]+)"' | Select-Object -First 1
    if ($match -and $match.Matches.Count -gt 0) {
        return $match.Matches[0].Groups[1].Value.TrimStart("v")
    }
    return "0.0.0"
}

function Find-InnoCompiler {
    $candidates = @(
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate)) {
            return $candidate
        }
    }
    $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($cmd) {
        return $cmd.Source
    }
    return ""
}

function Build-NativeGraphRuntime {
    param([string]$RepoRoot, [string]$OutputRoot, [string]$StageDir, [switch]$SkipTests)
    $cmake = Get-Command cmake.exe -ErrorAction SilentlyContinue
    if (-not $cmake) {
        throw "CMake is required to build the TC native graph runtime."
    }
    $source = Join-Path $RepoRoot "tech_connector\game_engine\native"
    $build = Join-Path $OutputRoot "native\graph-runtime"
    $testSetting = if ($SkipTests) { "OFF" } else { "ON" }
    & $cmake.Source -S $source -B $build -A x64 "-DTC_GRAPH_BUILD_TESTS=$testSetting" | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Native graph runtime configure failed." }
    & $cmake.Source --build $build --config Release --parallel | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Native graph runtime build failed." }
    if (-not $SkipTests) {
        & $cmake.Source --build $build --config Release --target tc_graph_runtime_tests | Out-Host
        if ($LASTEXITCODE -ne 0) { throw "Native graph runtime test target failed to build." }
        $ctest = Join-Path (Split-Path -Parent $cmake.Source) "ctest.exe"
        & $ctest --test-dir $build -C Release --output-on-failure | Out-Host
        if ($LASTEXITCODE -ne 0) { throw "Native graph runtime tests failed." }
    }
    $dll = Get-ChildItem -LiteralPath $build -Filter tc_graph_runtime.dll -Recurse | Select-Object -First 1
    if (-not $dll) { throw "Native graph runtime DLL was not produced." }
    $player = Get-ChildItem -LiteralPath $build -Filter tc_player.exe -Recurse | Select-Object -First 1
    if (-not $player) { throw "Native TC player executable was not produced." }
    $shaderCompiler = Join-Path $player.DirectoryName "tc_bake_shaders.exe"
    if (-not (Test-Path -LiteralPath $shaderCompiler -PathType Leaf)) {
        throw "Native shader compiler was not produced alongside tc_player.exe."
    }
    $destination = Join-Path $StageDir "tech_connector\game_engine\native\bin"
    New-Item -ItemType Directory -Force -Path $destination | Out-Null
    Copy-Item -LiteralPath $dll.FullName -Destination (Join-Path $destination $dll.Name) -Force
    Copy-Item -LiteralPath $player.FullName -Destination (Join-Path $destination $player.Name) -Force
    Copy-Item -LiteralPath $shaderCompiler -Destination (Join-Path $destination "tc_bake_shaders.exe") -Force
    # Keep the native DLL in the search path used by gas and particle simulation.
    $computeDir = Join-Path $StageDir "tech_connector\game_engine\native\.tech_connector"
    New-Item -ItemType Directory -Force -Path $computeDir | Out-Null
    Copy-Item -LiteralPath (Join-Path $player.DirectoryName "tc_gpu_compute.dll") -Destination $computeDir -Force
    return (Join-Path $destination $dll.Name)
}

$repoRoot = Resolve-RepoRoot
Set-Location $repoRoot

$canonicalTier = switch ($Tier) {
    "reasoning-runtime" { "core" }
    "full-tools" { "combined" }
    default { $Tier }
}

if ($canonicalTier -eq "official-tools" -and $Mode -ne "stage") {
    throw "The Official Tools Bundle is a content package. Use -Mode stage, then archive/sign the staged inventory; it is not a standalone executable."
}

if (-not $Version) {
    $Version = Read-AppVersion $repoRoot
}

$distRootAbs = if ([System.IO.Path]::IsPathRooted($DistRoot)) {
    [System.IO.Path]::GetFullPath($DistRoot)
} else {
    [System.IO.Path]::GetFullPath((Join-Path $repoRoot $DistRoot))
}
$stageRoot = Join-Path $distRootAbs "staged"
$stageDir = Join-Path $stageRoot $Tier
$buildRoot = Join-Path $distRootAbs "build\$Tier"
$freezeRoot = Join-Path $distRootAbs "frozen\$Tier"
$installerRoot = Join-Path $distRootAbs "installer"
$zipRoot = Join-Path $distRootAbs "portable"
$appName = if ($canonicalTier -eq "core") { "TechConnectorCore" } else { "TechConnectorCombined" }
$productName = if ($canonicalTier -eq "core") { "Tech Connector Core" } else { "Tech Connector + Official Tools Bundle" }
$exeName = "TechConnector"

Write-Host "Repo: $repoRoot"
Write-Host "Tier: $Tier"
Write-Host "Mode: $Mode"
Write-Host "Version: $Version"

$Python = Resolve-ReleasePython $Python
$pythonInfo = Get-PythonInfo $Python
Assert-ReleasePython $pythonInfo
Write-Host "Python: $($pythonInfo.implementation) $($pythonInfo.major).$($pythonInfo.minor).$($pythonInfo.micro) ($($pythonInfo.bits)-bit)"

if ($Mode -in @("beta-installer", "installer")) {
    $scorecardReport = Join-Path $distRootAbs "qualification\release-scorecard-guard.json"
    $scorecardArgs = @(
        "tech_connector\scripts\check_release_scorecard_regression.py",
        "--source-root", $repoRoot,
        "--baseline", (Join-Path $repoRoot "tech_connector\packaging\release_scorecard_baseline.json"),
        "--output", $scorecardReport
    )
    if ($WindowsEvaluation) {
        if ($Version -ne (Read-AppVersion $repoRoot)) { throw "Evaluation version does not match Core." }
        $scorecardArgs += @("--windows-evaluation", $Version)
    }
    Invoke-Python @scorecardArgs
}

if ($Mode -eq "installer") {
    if ($BetaCandidate) {
        throw "BetaCandidate cannot be used for a signed installer or production release."
    }
    if (-not $SigningCertificateThumbprint) {
        throw "Installer releases require -SigningCertificateThumbprint."
    }
    $RequireCodeSigning = $true
    Invoke-Python tech_connector\packaging\release_gate.py --source-root $repoRoot --production
}
if ($Mode -eq "beta-installer" -and (-not $BetaCandidate -or -not $DesktopOnlyBeta)) {
    throw "beta-installer mode requires both -BetaCandidate and -DesktopOnlyBeta."
}

$stageArgs = @("tech_connector\packaging\stage_package.py", $Tier, "--out", $stageRoot)
if ($NoClean) {
    $stageArgs += "--no-clean"
}
if ($DesktopOnlyBeta) { $stageArgs += "--desktop-only-beta" }
Invoke-Python @stageArgs

if ($Mode -eq "stage") {
    Write-Host "Staged package: $stageDir"
    exit 0
}

if ($BetaCandidate) {
    Write-Warning "BETA CANDIDATE: Native C++ test sources are absent; this unsigned freeze is not release-qualified."
}
$nativeGraphDll = Build-NativeGraphRuntime $repoRoot $buildRoot $stageDir -SkipTests:$BetaCandidate
$nativePlayerExe = Join-Path (Split-Path -Parent $nativeGraphDll) "tc_player.exe"
$nativeShaderCompiler = Join-Path (Split-Path -Parent $nativeGraphDll) "tc_bake_shaders.exe"

# Native runtime outputs are generated after staging. Refresh the inventory so
# every file shipped from the staged tree remains integrity-bound and the
# package smoke test can reject later additions or tampering.
Invoke-Python tech_connector\packaging\stage_package.py $Tier --out $stageRoot --refresh-manifest

Invoke-Python tech_connector\packaging\smoke_test_package.py $stageDir

$venvDir = if ($BuildVenvPath) { [System.IO.Path]::GetFullPath($BuildVenvPath) } else { Join-Path $distRootAbs ".venv-build" }
if ($BuildVenvPath -and -not $SkipDependencyInstall) {
    throw "An external build environment requires -SkipDependencyInstall to avoid modifying it."
}
$venvPython = Join-Path $venvDir "Scripts\python.exe"
if (Test-Path -LiteralPath $venvPython) {
    $venvInfo = Get-PythonInfo $venvPython
    if ($venvInfo.major -ne 3 -or $venvInfo.minor -ne 14 -or $venvInfo.bits -ne 64) {
        Write-Host "Replacing stale build environment created with Python $($venvInfo.major).$($venvInfo.minor)."
        if ($BuildVenvPath) { throw "The external build environment must use 64-bit Python 3.14." }
        Remove-Item -LiteralPath $venvDir -Recurse -Force
    }
}
if (-not (Test-Path -LiteralPath $venvPython)) {
    if ($BuildVenvPath) { throw "External build environment does not exist: $venvDir" }
    Invoke-Python -m venv $venvDir
}

if (-not $SkipDependencyInstall) {
    & $venvPython -m pip install --upgrade pip wheel setuptools
    & $venvPython -m pip install -r tech_connector\packaging\requirements-build.txt
    & $venvPython -m pip install -r tech_connector\packaging\requirements-runtime.txt
}

# PySide6 and shiboken6 are a matched binary pair. A mixed pair can freeze
# successfully but fail before QApplication exists with "DLL load failed while
# importing QtCore: The specified procedure could not be found."
& $venvPython -c "import PySide6, shiboken6; assert PySide6.__version__ == shiboken6.__version__, 'PySide6/shiboken6 binary version mismatch: %s != %s' % (PySide6.__version__, shiboken6.__version__); from PySide6 import QtCore; print('Qt runtime', PySide6.__version__, QtCore.qVersion())"
if ($LASTEXITCODE -ne 0) { throw "The build environment does not contain a loadable matched PySide6/shiboken6 runtime." }

$launcherDir = Join-Path $buildRoot "launcher"
New-Item -ItemType Directory -Force -Path $launcherDir | Out-Null
$launcherPath = Join-Path $launcherDir "tech_connector_frozen_entry.py"
@"
import os
import sys
from pathlib import Path

root = Path(__file__).resolve().parent
os.environ.setdefault("AI_STUDIO_TOOLS_ROOT", str(root))
if str(root) not in sys.path:
    sys.path.insert(0, str(root))

# Keep the frozen Qt runtime ahead of Autodesk/Epic/Blender Qt DLLs that may
# be present in a studio PATH. Retain add_dll_directory handles for the full
# process lifetime; releasing them removes the directory from DLL resolution.
_tc_dll_directories = []
for candidate in (root, root / "PySide6", root / "shiboken6"):
    if candidate.is_dir():
        os.environ["PATH"] = str(candidate) + os.pathsep + os.environ.get("PATH", "")
        if hasattr(os, "add_dll_directory"):
            _tc_dll_directories.append(os.add_dll_directory(str(candidate)))

if __name__ == "__main__":
    from tech_connector.services.frozen_worker_service import run_requested_frozen_worker

    worker_exit_code = run_requested_frozen_worker()
    if worker_exit_code is not None:
        raise SystemExit(worker_exit_code)

    from tech_connector.installers.project_registration import handle_installer_command

    result = handle_installer_command(sys.argv)
    if result is None:
        from tech_connector.app.application import run_application

        run_application()
    else:
        raise SystemExit(result)
"@ | Set-Content -LiteralPath $launcherPath -Encoding ASCII

if (-not $NoClean) {
    Remove-Item -LiteralPath $freezeRoot -Recurse -Force -ErrorAction SilentlyContinue
}
New-Item -ItemType Directory -Force -Path $freezeRoot | Out-Null

# Subprocesses and AST-based discovery require source files on disk.
$runtimeSources = @(
    "tech_connector\game_engine\assets\editor_python_api.py",
    "tech_connector\game_engine\assets\blender_character_lod_worker.py",
    "tech_connector\game_engine\integration\blender_usd_compose.py",
    "tech_connector\game_engine\integration\blender_mesh_lod_generate.py",
    "tech_connector\game_engine\integration\blender_fbx_extract.py",
    "tech_connector\game_engine\integration\maya_offline_scene_extract.py",
    "tech_connector\scripts\mediapipe_hand_worker.py"
)
$pyiArgs = @(
    "--noconfirm",
    "--windowed",
    "--onedir",
    "--contents-directory", "bin",
    "--name", $exeName,
    "--distpath", $freezeRoot,
    "--workpath", (Join-Path $buildRoot "pyinstaller-work"),
    "--specpath", (Join-Path $buildRoot "spec"),
    "--paths", $stageDir,
    "--collect-submodules", "tech_connector",
    "--collect-submodules", "reasoning_runtime",
    "--add-binary", "$nativeGraphDll;tech_connector\game_engine\native\bin",
    "--add-binary", "$stageDir\tech_connector\game_engine\native\.tech_connector\tc_gpu_compute.dll;tech_connector\game_engine\native\.tech_connector",
    "--add-binary", "$nativePlayerExe;tech_connector\game_engine\native\bin",
    "--add-binary", "$nativeShaderCompiler;tech_connector\game_engine\native\bin",
    "--add-data", "$stageDir\tech_connector\game_engine\runtime\shaders\*.comp.qsb;tech_connector\game_engine\runtime\shaders",
    $launcherPath
)
foreach ($relativeSource in $runtimeSources) {
    $path = Join-Path $stageDir $relativeSource
    $pyiArgs += @("--add-data", "$path;$(Split-Path -Parent $relativeSource)")
}
if (-not $NoClean) {
    $pyiArgs += "--clean"
}
# PyInstaller's Qt hooks collect the plugins and transitive binaries required
# by these modules. Collecting all of PySide6 added thousands of unrelated
# tools, SQL drivers, WebEngine resources, and QML plugins, which made Windows
# scan the onedir bundle for tens of seconds before Python could start.
foreach ($qtModule in @(
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuick3D",
    "PySide6.QtQuickWidgets",
    "PySide6.QtSvg"
)) {
    $pyiArgs += @("--hidden-import", $qtModule)
}
# PyInstaller imports resolve __file__ under bin. The editable tools mirror
# may be installed separately and cannot stand in for these runtime inputs.
$runtimeData = @(
    "tech_connector\game_engine\assets\builtin",
    "tech_connector\game_engine\assets\starter_template_art",
    "tech_connector\game_engine\assets\starter_template_audio",
    "tech_connector\game_engine\assets\starter_template_effects",
    "tech_connector\installers",
    "tech_connector\ui\dcc_viewer\qml",
    "tech_connector\ui\qml"
)
foreach ($relativeData in $runtimeData + @(
    "tech_connector\assets",
    "tech_connector\bridges\godot",
    "tech_connector\config",
    "tech_connector\data",
    "tech_connector\docs",
    "tech_connector\knowledge",
    "tech_connector\mobile_app",
    "tech_connector\mobile_apk",
    "tech_connector\plugins",
    "workflows"
)) {
    $sourceData = Join-Path $stageDir $relativeData
    if (Test-Path -LiteralPath $sourceData) {
        $pyiArgs += @("--add-data", "$sourceData;$relativeData")
    }
}

& $venvPython -m PyInstaller @pyiArgs
if ($LASTEXITCODE -ne 0) { throw "PyInstaller freeze failed with exit code $LASTEXITCODE." }

$frozenAppDir = Join-Path $freezeRoot $exeName
$frozenExe = Join-Path $frozenAppDir "$exeName.exe"
if (-not (Test-Path -LiteralPath $frozenExe)) {
    throw "Frozen executable was not created: $frozenExe"
}
if ($canonicalTier -eq "combined") {
    # Keep one clean, user-visible mirror of the curated staged product beside
    # the executable. This is the source used when the installer merges Tech
    # Connector and Official Tools into a selected project/tools directory.
    $installedToolsRoot = Join-Path $frozenAppDir "tools"
    Remove-Item -LiteralPath $installedToolsRoot -Recurse -Force -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Force -Path $installedToolsRoot | Out-Null
    Get-ChildItem -LiteralPath $stageDir -Force | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination $installedToolsRoot -Recurse -Force
    }
}
# PyInstaller can resolve Qt6Core's unversioned Windows ICU dependency to an
# unrelated third-party ICU runtime found elsewhere on the build machine.
# PySide6 6.11 uses the Windows ICU compatibility DLL on supported Windows
# releases. Keeping the unrelated DLL ahead of System32 makes QtCore fail with
# "procedure could not be found" before QApplication exists.
$frozenBinDir = Join-Path $frozenAppDir "bin"
if (-not (Test-Path -LiteralPath $frozenBinDir -PathType Container)) {
    throw "Frozen app is missing its private runtime folder: bin"
}
if (Test-Path -LiteralPath (Join-Path $frozenAppDir "_internal")) {
    throw "Frozen app still contains the obsolete _internal runtime folder."
}
$foreignIcu = Join-Path $frozenBinDir "icuuc.dll"
if (Test-Path -LiteralPath $foreignIcu -PathType Leaf) {
    Remove-Item -LiteralPath $foreignIcu -Force
    Get-ChildItem -LiteralPath $frozenBinDir -File -Filter "icudt*.dll" | ForEach-Object {
        Remove-Item -LiteralPath $_.FullName -Force
    }
}
foreach ($relativeSource in $runtimeSources) {
    if (-not (Test-Path -LiteralPath (Join-Path $frozenBinDir $relativeSource) -PathType Leaf)) {
        throw "Missing runtime source file: $relativeSource"
    }
}
foreach ($relativeData in $runtimeData) {
    $dataRoot = Join-Path $stageDir $relativeData
    $inputs = @(Get-ChildItem -LiteralPath $dataRoot -Recurse -File -ErrorAction Stop)
    if (-not $inputs.Count) { throw "Empty runtime data directory: $relativeData" }
    foreach ($inputFile in $inputs) {
        $relativePath = $inputFile.FullName.Substring($stageDir.Length + 1)
        $frozenFile = Join-Path $frozenBinDir $relativePath
        if (-not (Test-Path -LiteralPath $frozenFile -PathType Leaf) -or
            (Get-FileHash -LiteralPath $frozenFile).Hash -ne (Get-FileHash -LiteralPath $inputFile.FullName).Hash) {
            throw "Frozen data missing or changed: $relativePath"
        }
    }
}
foreach ($requiredFile in @(
    "bin\PySide6\QtCore.pyd",
    "bin\PySide6\Qt6Core.dll",
    "bin\tech_connector\config\licensing.json",
    "bin\tech_connector\docs\ui\README.md",
    "bin\tech_connector\game_engine\native\bin\tc_graph_runtime.dll",
    "bin\tech_connector\game_engine\native\bin\tc_player.exe",
    "bin\tech_connector\game_engine\native\bin\tc_bake_shaders.exe",
    "bin\tech_connector\game_engine\native\.tech_connector\tc_gpu_compute.dll",
    "bin\tech_connector\game_engine\runtime\shaders\tc_material_mask.comp.qsb",
    "bin\tech_connector\game_engine\runtime\shaders\tc_particle_integrate.comp.qsb",
    "bin\tech_connector\mobile_app\index.html"
    "bin\tech_connector\bridges\godot\plugin.cfg"
    "bin\tech_connector\bridges\godot\tech_connector_bridge.gd"
    "bin\tech_connector\installers\Install_Godot_AI_Studio_Bridge.bat"
    "bin\tech_connector\plugins\plugin_registry.json"
)) {
    $requiredPath = Join-Path $frozenAppDir $requiredFile
    if (-not (Test-Path -LiteralPath $requiredPath -PathType Leaf)) {
        throw "Frozen app is missing required runtime file: $requiredFile"
    }
}
if ($canonicalTier -eq "combined") {
    foreach ($requiredInstalledToolPath in @(
        "tools\PACKAGE_MANIFEST.json",
        "tools\official_tools_bundle.json",
        "tools\tech_connector",
        "tools\blender_tools",
        "tools\houdini_tools",
        "tools\max_tools",
        "tools\maya_tools",
        "tools\motionbuilder_tools",
        "tools\substance_painter_tools",
        "tools\unreal_tools",
        "tools\utilities",
        "tools\plugins",
        "tools\custom_qt",
        "tools\external_tools",
        "tools\workflows"
    )) {
        $requiredInstalledTool = Join-Path $frozenAppDir $requiredInstalledToolPath
        if (-not (Test-Path -LiteralPath $requiredInstalledTool)) {
            throw "Combined install is missing curated tools content: $requiredInstalledToolPath"
        }
    }
    foreach ($duplicatedToolPath in @(
        "bin\official_tools_bundle.json",
        "bin\blender_tools",
        "bin\houdini_tools",
        "bin\max_tools",
        "bin\maya_tools",
        "bin\motionbuilder_tools",
        "bin\substance_painter_tools",
        "bin\unreal_tools",
        "bin\utilities",
        "bin\plugins",
        "bin\custom_qt"
    )) {
        if (Test-Path -LiteralPath (Join-Path $frozenAppDir $duplicatedToolPath)) {
            throw "Curated tools were duplicated into the private runtime: $duplicatedToolPath"
        }
    }
}

# Keep PyInstaller's native runtime private. Product-owned binaries inside the
# visible tools mirror are intentional tool payloads; generated DLL/PYD files
# must otherwise remain under bin.
Get-ChildItem -LiteralPath $frozenAppDir -Recurse -File | Where-Object {
    $_.Extension -in @(".dll", ".pyd") -and
    -not $_.FullName.StartsWith($frozenBinDir + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase) -and
    -not $_.FullName.StartsWith((Join-Path $frozenAppDir "tools") + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)
} | ForEach-Object {
    throw "Frozen runtime binary escaped the private bin folder: $($_.FullName)"
}

# Verify that the frozen executable dispatches the background indexer without
# opening a second desktop window. The help request must exit on its own; the
# old behavior launched the full UI here and timed out.
$previousSmokeAppDir = $env:AI_STUDIO_APP_DIR
$smokeAppDir = Join-Path $buildRoot "smoke-app-data"
Remove-Item -LiteralPath $smokeAppDir -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $smokeAppDir | Out-Null
$env:AI_STUDIO_APP_DIR = $smokeAppDir
$workerSmoke = Start-Process -FilePath $frozenExe -ArgumentList @(
    "--tech-connector-worker",
    "tech_connector.knowledge.build_knowledge_index_v2",
    "--",
    "--help"
) -PassThru -WindowStyle Hidden
if (-not $workerSmoke.WaitForExit(30000)) {
    Stop-Process -Id $workerSmoke.Id -Force -ErrorAction SilentlyContinue
    throw "Frozen background-worker smoke test opened the UI or timed out."
}
if ($workerSmoke.ExitCode -ne 0) {
    throw "Frozen background-worker smoke test failed with exit code $($workerSmoke.ExitCode)."
}

# Execute the exact frozen binary before signing or publishing. This catches
# missing/wrong Qt DLLs and failures while constructing the real main window
# instead of shipping an installer that only fails on the user's desktop.
$previousSmoke = $env:TECH_CONNECTOR_SMOKE_TEST
$env:TECH_CONNECTOR_SMOKE_TEST = "ui"
try {
    $smokeProcess = Start-Process -FilePath $frozenExe -PassThru -WindowStyle Hidden
    if (-not $smokeProcess.WaitForExit(30000)) {
        Stop-Process -Id $smokeProcess.Id -Force -ErrorAction SilentlyContinue
        throw "Frozen application smoke test timed out before Qt startup completed."
    }
    if ($smokeProcess.ExitCode -ne 0) {
        throw "Frozen application smoke test failed with exit code $($smokeProcess.ExitCode)."
    }
} finally {
    $env:TECH_CONNECTOR_SMOKE_TEST = $previousSmoke
    $env:AI_STUDIO_APP_DIR = $previousSmokeAppDir
}

if (-not $DesktopOnlyBeta -and -not (Test-Path -LiteralPath (Join-Path $frozenAppDir "bin\tech_connector\mobile_apk\TechConnector-Mobile.apk"))) {
    throw "Frozen app is missing the required release-signed mobile APK."
}
if ($DesktopOnlyBeta) {
    Copy-Item -LiteralPath (Join-Path $stageDir "DESKTOP_ONLY_BETA.txt") -Destination $frozenAppDir
}

@"
CPython $($pythonInfo.major).$($pythonInfo.minor).$($pythonInfo.micro)
$($pythonInfo.bits)-bit
Built from: $($pythonInfo.executable)
"@ | Set-Content -LiteralPath (Join-Path $frozenAppDir "PYTHON_RUNTIME.txt") -Encoding ASCII

if ($SigningCertificateThumbprint -or $RequireCodeSigning) {
    Get-ChildItem -LiteralPath $frozenAppDir -Recurse -File | Where-Object {
        $_.Extension -in @(".exe", ".dll")
    } | ForEach-Object {
        Sign-ReleaseFile $_.FullName
    }
}

New-Item -ItemType Directory -Force -Path $zipRoot | Out-Null
$zipPath = Join-Path $zipRoot "$appName-$Version-win64-portable.zip"
Remove-Item -LiteralPath $zipPath -Force -ErrorAction SilentlyContinue
Push-Location $frozenAppDir
try {
    & tar.exe -a -c -f $zipPath *
    if ($LASTEXITCODE -ne 0) { throw "Portable ZIP creation failed." }
} finally {
    Pop-Location
}
Write-Host "Portable zip: $zipPath"
$zipChecksum = Write-Sha256Sidecar $zipPath
Write-Host "Portable checksum: $zipChecksum"

if ($Mode -eq "freeze") {
    Write-Host "Frozen app: $frozenAppDir"
    exit 0
}

$iscc = Find-InnoCompiler
if (-not $iscc) {
    throw "Inno Setup compiler (ISCC.exe) was not found; installer mode cannot complete."
}

New-Item -ItemType Directory -Force -Path $installerRoot | Out-Null
$iss = Join-Path $repoRoot "tech_connector\packaging\windows\tech_connector_installer.iss"
$isBetaInstaller = $Mode -eq "beta-installer"
$installerSuffix = if ($isBetaInstaller) { "win64-beta-setup" } else { "win64-setup" }
$installerInfoName = if ($isBetaInstaller) { "installer_info_beta.txt" } else { "installer_info.txt" }
& $iscc `
    "/DAppName=$productName" `
    "/DAppVersion=$Version" `
    "/DAppPublisher=The Entire World" `
    "/DSourceDir=$frozenAppDir" `
    "/DOutputDir=$installerRoot" `
    "/DOutputBaseFilename=$appName-$Version-$installerSuffix" `
    "/DExeName=$exeName.exe" `
    "/DPackageTier=$canonicalTier" `
    "/DLicenseFile=$(Join-Path $repoRoot 'tech_connector\LICENSE.md')" `
    "/DInfoBeforeFile=$(Join-Path $repoRoot "tech_connector\packaging\windows\$installerInfoName")" `
    $iss

if ($LASTEXITCODE -ne 0) {
    throw "Inno Setup failed with exit code $LASTEXITCODE."
}

$installer = Join-Path $installerRoot "$appName-$Version-$installerSuffix.exe"
if (-not (Test-Path -LiteralPath $installer)) {
    throw "Installer was not created: $installer"
}
if (-not $isBetaInstaller) {
    Sign-ReleaseFile $installer
}
Write-Host "Installer: $installer"
$installerChecksum = Write-Sha256Sidecar $installer
Write-Host "Installer checksum: $installerChecksum"

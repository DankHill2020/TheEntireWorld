# Windows Packaging Quickstart

This folder contains the local build loop for website-ready Tech Connector
packages. Release freezes require 64-bit CPython 3.14. The default `auto`
setting checks normal per-user and system install paths before trying
`py -3.14`. PyInstaller bundles that interpreter, so installed users do not
need Python on their machine.

Run the convenience wrapper from the repository root:

```powershell
powershell -ExecutionPolicy Bypass -File tech_connector\packaging\windows\Build_TechConnector_Windows_Package.ps1 -Tier core -Mode freeze
```

## Package Tiers

- `core`: the Tech Connector application without the Official Tools Bundle.
- `official-tools`: the separately downloadable content bundle (`stage` only).
- `combined`: Core plus the complete Official Tools Bundle.

`reasoning-runtime` and `full-tools` remain compatibility aliases for `core`
and `combined`.

## Build Modes

Stage package contents without freezing:

```powershell
powershell -ExecutionPolicy Bypass -File tech_connector\packaging\windows\build_windows_package.ps1 -Tier core -Mode stage
```

Create the installed app and portable ZIP:

```powershell
powershell -ExecutionPolicy Bypass -File tech_connector\packaging\windows\build_windows_package.ps1 -Tier core -Mode freeze
```

Create the Inno Setup installer EXE:

```powershell
powershell -ExecutionPolicy Bypass -File tech_connector\packaging\windows\build_windows_package.ps1 -Tier core -Mode installer -SigningCertificateThumbprint <thumbprint>
```

Create a clearly labeled unsigned desktop beta installer:

```powershell
powershell -ExecutionPolicy Bypass -File tech_connector\packaging\windows\Build_TechConnector_Windows_Package.ps1 -Tier core -Mode beta-installer -BetaCandidate -DesktopOnlyBeta
```

Both installer modes show the application destination page. Users can install
to another drive and may optionally connect an existing project. Project
connection stores the path in local settings; application files remain in the
chosen installation directory.

The same self-service installer serves Community, Community Plus, Indie
Annual, and Indie Perpetual members. The signed-in account and issued license
select the member's entitlement; separate binaries are not required. Enterprise
deployments remain managed and do not use this public installer workflow.

Use `-Tier combined` for the combined package. Use `-Tier official-tools -Mode
stage` for the separately downloadable bundle. Installer mode fails closed
unless Inno Setup 6, production HTTPS licensing endpoints, entitlement public
keys, and a current-user Authenticode code-signing certificate are configured.
Local `stage` and `freeze` modes remain available for unsigned iteration.

For a clearly labeled, unsigned portable beta candidate, `-BetaCandidate`
allows a freeze while the five C++ graph-runtime test source files referenced
by CMake are absent. It disables only those native tests and cannot be used
with installer mode. This does not satisfy the production release gate. Use
`-BuildVenvPath <path> -SkipDependencyInstall` only when a populated 64-bit
Python 3.14 build environment is already available; the external environment
is not modified by the script.

When the signed Android companion is not yet available, build the explicitly
desktop-only beta through the convenience wrapper:

```powershell
powershell -ExecutionPolicy Bypass -File tech_connector\packaging\windows\Build_TechConnector_Windows_Package.ps1 -Tier core -Mode freeze -BetaCandidate -DesktopOnlyBeta
```

The protected signing workflow uses the separate signing-candidate readiness
state because the final production gate cannot truthfully pass until a signed
installer already exists. A candidate remains a private workflow artifact, not
a public release. After signing, it verifies the frozen inventory and installer,
runs Microsoft Defender, performs silent install/repair/launch/uninstall on the
clean runner, writes post-signing checksums and provenance, and uploads the
candidate for review. Final production approval still requires upgrade testing
from the previous supported release plus recording the candidate evidence under
the `signed_installers` control.

## Outputs

```text
dist\windows\staged\<tier>
dist\windows\frozen\<tier>\TechConnector\TechConnector.exe
dist\windows\portable\<package>-<version>-win64-portable.zip
dist\windows\installer\<package>-<version>-win64-setup.exe
```

The freeze builds and tests the C++ graph runtime, packages its DLL, and writes
`PYTHON_RUNTIME.txt` beside the application with the exact bundled interpreter.

## Smoke Tests

```powershell
python -m unittest tech_connector.benchmarks.tests.test_license_file_import tech_connector.benchmarks.tests.test_license_notice_gate
Get-FileHash dist\windows\portable\TechConnectorCore-<version>-win64-portable.zip -Algorithm SHA256
tar.exe -tf dist\windows\portable\TechConnectorCore-<version>-win64-portable.zip
```

The frozen package check in the build script requires the licensing JSON and
native graph DLL/player to be present. Headless content checks do not validate
graphical startup or gameplay; those require separately scheduled acceptance.

## Iteration Notes

- Install the current Python release first with the official Python installer.
- `-Python auto` is the default. An explicit path must still point to 64-bit
  CPython 3.14.
- Use `-Mode stage` for package-content changes and `-Mode freeze` for
  PyInstaller changes.
- Add `-SkipDependencyInstall` only after the build environment is populated.
- User settings remain in local app data; they are not written to Program Files.
- DCC bridge setup remains an opt-in action inside the app.

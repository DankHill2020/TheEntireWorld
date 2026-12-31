# This test runs unattended on disposable Windows runners. It is never part of application startup.
[CmdletBinding(DefaultParameterSetName='Signed')]
param(
    [Parameter(Mandatory)][string]$Installer,
    [Parameter(ParameterSetName='Signed')][ValidateNotNullOrEmpty()][string]$ExpectedPublisher = 'The Entire World',
    [Parameter(ParameterSetName='Evaluation',Mandatory)][ValidatePattern('^[a-fA-F0-9]{64}$')][string]$BetaSha256,
    [Parameter(ParameterSetName='Evaluation',Mandatory)][ValidatePattern('^\d+\.\d+(\.\d+)?-beta\.\d+$')][string]$BetaVersion
)
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or
    $env:RUNNER_OS -ne 'Windows' -or !$env:RUNNER_TEMP) {
    throw 'Use a disposable GitHub-hosted Windows runner. Setup changes per-user registration.'
}
$setup = (Get-Item -LiteralPath $Installer).FullName
$version = (Get-Item -LiteralPath $setup).VersionInfo.ProductVersion.TrimEnd(' ')
if ($PSCmdlet.ParameterSetName -eq 'Evaluation') {
    if ($version -ne $BetaVersion -or (Get-FileHash -LiteralPath $setup).Hash -ne $BetaSha256) {
        throw 'Wrong beta version or digest.'
    }
} else {
    & "$PSScriptRoot/verify_windows_signatures.ps1" -Path $setup -ExpectedPublisher $ExpectedPublisher
}
$key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{2A5F5744-164F-48D7-A73E-6C4BEA3D27E1}_is1'
if ((Test-Path -LiteralPath $key) -or (Get-Process TechConnector -ErrorAction SilentlyContinue) -or
    (Test-Path -LiteralPath "$env:LOCALAPPDATA\Programs\The Entire World") -or
    (Test-Path -LiteralPath "$env:LOCALAPPDATA\TheEntireWorld\TechConnector")) {
    throw 'Existing Tech Connector state found. Refusing to install.'
}
$work = Join-Path $env:RUNNER_TEMP ("TC install " + [guid]::NewGuid().ToString('N'))
$app = Join-Path $work 'Tech Connector'
$exe = Join-Path $app 'TechConnector.exe'
$env:AI_STUDIO_APP_DIR = Join-Path $work 'profile'
$env:TECH_CONNECTOR_TEMP_DIR = Join-Path $work 'temp'
$env:TECH_CONNECTOR_SMOKE_TEST = $null
$env:TECH_CONNECTOR_DEV_LICENSE_BYPASS = $null
$env:PYTHONPATH = $null
$env:QT_QPA_PLATFORM = $null
New-Item -ItemType Directory -Path $work | Out-Null

function Invoke-SetupStep([string]$File, [string[]]$Options) {
    $proc = Start-Process -FilePath $File -ArgumentList $Options -PassThru -WindowStyle Hidden
    if (!$proc.WaitForExit(300000)) { throw 'Installer timed out.' }
    if ($proc.ExitCode -ne 0) { throw "Setup failed with exit code $($proc.ExitCode)." }
}

function Confirm-InstalledFiles {
    $installed = Get-ItemProperty -LiteralPath $key
    if (!$installed.DisplayVersion -or $installed.DisplayVersion -ne $version -or
        $installed.InstallLocation.TrimEnd('\') -ne $app) { throw 'Wrong installation registration.' }
    foreach ($file in 'TechConnector.exe','bin\tech_connector\config\licensing.json',
             'bin\tech_connector\game_engine\native\bin\tc_player.exe','unins000.exe') {
        if (!(Test-Path -LiteralPath "$app\$file" -PathType Leaf)) { throw "Missing $file" }
    }
    if ([IO.Path]::GetFileName($setup) -match 'Combined' -or $BetaVersion) {
        $tools = "$app\tools"
        $settings = Get-Content "$env:AI_STUDIO_APP_DIR\settings.json" -Raw | ConvertFrom-Json
        if ($settings.tool_bundle_dirs -notcontains $tools -or $settings.active_project) {
            throw 'Bundled tools were not registered independently of project selection.'
        }
        $inventory = Get-Content "$tools\PACKAGE_MANIFEST.json" -Raw | ConvertFrom-Json
        if (!$inventory.files.Count -or !(Test-Path "$tools\official_tools_bundle.json")) {
            throw 'No bundled tool inventory.'
        }
        foreach ($entry in $inventory.files) {
            $file = [IO.Path]::GetFullPath((Join-Path $tools $entry.path))
            if (!$file.StartsWith("$tools\",[StringComparison]::OrdinalIgnoreCase) -or
                (Get-Item -LiteralPath $file).Length -ne $entry.size -or
                (Get-FileHash -LiteralPath $file).Hash -ne $entry.sha256) {
                throw "Installed content differs from the package inventory at $($entry.path)."
            }
        }
        Write-Host "Verified tool registration and hashes of $($inventory.files.Count) installed files."
    }
}

$quiet = @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART')
$install = $quiet + @('/NOCLOSEAPPLICATIONS','/NOICONS','/TASKS=""',("/DIR=`"$app`""))
Invoke-SetupStep $setup $install
Confirm-InstalledFiles
Write-Host "Installed version $version in a clean profile."
$sample = "$app\bin\tech_connector\config\licensing.json"
$original = (Get-FileHash -LiteralPath $sample).Hash
Move-Item -LiteralPath $sample -Destination (Join-Path $work 'held.json')
Invoke-SetupStep $setup $install
if ((Get-FileHash -LiteralPath $sample).Hash -ne $original) { throw 'Repair did not restore the missing file.' }
Confirm-InstalledFiles
Write-Host 'Reinstallation restored the missing licensing configuration.'
# Modal Qt windows can be owned/hidden and therefore absent from Process.MainWindowTitle.
Add-Type @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
public static class TestWindows {
    delegate bool Visit(IntPtr h, IntPtr p);
    [DllImport("user32")] static extern bool EnumWindows(Visit v, IntPtr p);
    [DllImport("user32")] static extern int GetWindowThreadProcessId(IntPtr h, out int p);
    [DllImport("user32",CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr h,StringBuilder text,int n);
    [DllImport("user32")] static extern bool IsHungAppWindow(IntPtr h);
    public static string[] ResponsiveTitles(int pid) {
        var titles = new List<string>();
        EnumWindows((h,p)=> {
            int owner;
            GetWindowThreadProcessId(h,out owner);
            if(owner==pid && !IsHungAppWindow(h)){
                var title = new StringBuilder(256);
                if(GetWindowText(h,title,256)>0) titles.Add(title.ToString());
            }
            return true;
        }, IntPtr.Zero);
        return titles.ToArray();
    }
}
'@
$ui = Start-Process -FilePath $exe -WorkingDirectory $app -PassThru -WindowStyle Hidden
try {
    $timer = [Diagnostics.Stopwatch]::StartNew()
    do {
        Start-Sleep -Milliseconds 300
        $ui.Refresh()
        if ($ui.HasExited) { throw "Exited before account activation. Code $($ui.ExitCode)." }
        $titles = @(Get-Process TechConnector | Where-Object Path -EQ $exe | ForEach-Object { [TestWindows]::ResponsiveTitles($_.Id) })
        if ($titles -contains 'Activate Tech Connector') { break }
    } while ($timer.Elapsed.TotalSeconds -lt 75)
    if ($titles -notcontains 'Activate Tech Connector') {
        throw "Expected a responsive activation window, got '$($titles -join ', ')'."
    }
    Write-Host "Reached the actual activation dialog in $($timer.ElapsedMilliseconds) ms. No login attempted."
} finally {
    if (!$ui.HasExited -and $ui.Path -eq $exe) {
        Stop-Process -Id $ui.Id -Force
        $ui.WaitForExit()
    }
}
Invoke-SetupStep "$app\unins000.exe" $quiet
if ((Test-Path -LiteralPath $exe) -or (Test-Path -LiteralPath $key) -or (Test-Path -LiteralPath $sample)) {
    throw 'Uninstaller left an application or registration behind.'
}
Write-Host 'Verified removal of the installed executable, licensing configuration and uninstall registration.'


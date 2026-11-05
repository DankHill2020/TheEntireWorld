param(
    [ValidateSet("Debug", "Release")]
    [string]$Configuration = "Debug",
    [switch]$Offline
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$connectorRoot = Split-Path -Parent $projectRoot
$gradleUserHome = Join-Path $connectorRoot ".gradle-release-cache"
$sdkRoot = if ($env:ANDROID_HOME) { $env:ANDROID_HOME } else { Join-Path $env:LOCALAPPDATA "Android\Sdk" }
$gradle = Join-Path $env:USERPROFILE ".gradle\wrapper\dists\gradle-8.14.3-all\10utluxaxniiv4wxiphsi49nj\gradle-8.14.3\bin\gradle.bat"

if (-not (Test-Path -LiteralPath $sdkRoot)) { throw "Android SDK not found at $sdkRoot" }
if (-not (Test-Path -LiteralPath $gradle)) { throw "Gradle 8.14.3 is not installed." }

if ($Configuration -eq "Release") {
    $localSigningDir = Join-Path $connectorRoot ".release-signing"
    $localKeystore = Join-Path $localSigningDir "tech-connector-mobile.jks"
    $localCredential = Join-Path $localSigningDir "android-signing.credential.xml"
    $machineCredential = Join-Path $localSigningDir "android-signing.credential"
    if (-not (Test-Path -LiteralPath $localCredential -PathType Leaf) -and
        (Test-Path -LiteralPath $machineCredential -PathType Leaf)) {
        $protectedCredential = [IO.File]::ReadAllBytes($machineCredential)
        $credentialBytes = [Security.Cryptography.ProtectedData]::Unprotect(
            $protectedCredential,
            $null,
            [Security.Cryptography.DataProtectionScope]::LocalMachine
        )
        $machineValue = [Text.Encoding]::UTF8.GetString($credentialBytes) | ConvertFrom-Json
        $securePassword = ConvertTo-SecureString $machineValue.password -AsPlainText -Force
        [PSCredential]::new($machineValue.alias, $securePassword) | Export-Clixml -LiteralPath $localCredential
        Remove-Item -LiteralPath $machineCredential -Force
    }
    if ([string]::IsNullOrWhiteSpace($env:TC_ANDROID_KEYSTORE) -and
        (Test-Path -LiteralPath $localKeystore -PathType Leaf) -and
        (Test-Path -LiteralPath $localCredential -PathType Leaf)) {
        $credential = Import-Clixml -LiteralPath $localCredential
        $env:TC_ANDROID_KEYSTORE = $localKeystore
        $env:TC_ANDROID_KEY_ALIAS = $credential.UserName
        $plainSigningPassword = $credential.GetNetworkCredential().Password
        $env:TC_ANDROID_KEYSTORE_PASSWORD = $plainSigningPassword
        $env:TC_ANDROID_KEY_PASSWORD = $plainSigningPassword
    }
    $requiredSigningEnvironment = @(
        "TC_ANDROID_KEYSTORE",
        "TC_ANDROID_KEY_ALIAS",
        "TC_ANDROID_KEYSTORE_PASSWORD",
        "TC_ANDROID_KEY_PASSWORD"
    )
    $missingSigningEnvironment = @(
        $requiredSigningEnvironment | Where-Object {
            [string]::IsNullOrWhiteSpace([Environment]::GetEnvironmentVariable($_))
        }
    )
    if ($missingSigningEnvironment.Count -gt 0) {
        throw "Official APK signing is not configured. Missing: $($missingSigningEnvironment -join ', ')"
    }
    if (-not (Test-Path -LiteralPath $env:TC_ANDROID_KEYSTORE -PathType Leaf)) {
        throw "Official Android keystore was not found: $env:TC_ANDROID_KEYSTORE"
    }
}

$localProperties = Join-Path $projectRoot "local.properties"
$escapedSdk = $sdkRoot.Replace("\", "\\")
Set-Content -LiteralPath $localProperties -Value "sdk.dir=$escapedSdk" -Encoding ASCII

$task = if ($Configuration -eq "Release") { "assembleRelease" } else { "assembleDebug" }
$gradleArguments = @("--no-daemon", "--stacktrace", "--gradle-user-home", $gradleUserHome)
if ($Offline) { $gradleArguments += "--offline" }
$gradleArguments += @($task, "-p", $projectRoot)
& $gradle @gradleArguments
if ($LASTEXITCODE -ne 0) { throw "Android build failed with exit code $LASTEXITCODE" }

$variant = $Configuration.ToLowerInvariant()
$sourceApk = Join-Path $projectRoot "app\build\outputs\apk\$variant\app-$variant.apk"
if (-not (Test-Path -LiteralPath $sourceApk)) { throw "APK was not produced at $sourceApk" }

$outputDir = Join-Path $connectorRoot "dist\mobile"
New-Item -ItemType Directory -Force -Path $outputDir | Out-Null
$suffix = if ($Configuration -eq "Debug") { "debug" } else { "release" }
$outputApk = Join-Path $outputDir "TechConnector-Mobile-1.1.5-$suffix.apk"
Copy-Item -LiteralPath $sourceApk -Destination $outputApk -Force

$apksigner = Join-Path $sdkRoot "build-tools\36.1.0\apksigner.bat"
if (-not (Test-Path -LiteralPath $apksigner)) { throw "apksigner was not found." }
$certificateOutput = & $apksigner verify --verbose --print-certs $outputApk 2>&1
if ($LASTEXITCODE -ne 0) { throw "APK signature verification failed." }
if ($Configuration -eq "Release" -and ($certificateOutput -join "`n") -match "Android Debug") {
    throw "Official APK was signed with the Android debug certificate. Refusing release."
}

if ($Configuration -eq "Release") {
    $officialDir = Join-Path $connectorRoot "mobile_apk"
    New-Item -ItemType Directory -Force -Path $officialDir | Out-Null
    $officialApk = Join-Path $officialDir "TechConnector-Mobile.apk"
    Copy-Item -LiteralPath $outputApk -Destination $officialApk -Force
    $officialHash = (Get-FileHash -LiteralPath $officialApk -Algorithm SHA256).Hash.ToLowerInvariant()
    "$officialHash  TechConnector-Mobile.apk" | Set-Content -LiteralPath "$officialApk.sha256" -Encoding ASCII
}

$hash = (Get-FileHash -LiteralPath $outputApk -Algorithm SHA256).Hash
Write-Output "APK=$outputApk"
Write-Output "SHA256=$hash"

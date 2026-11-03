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
    [switch]$NoClean,
    [switch]$SkipDependencyInstall
)

$script = Join-Path $PSScriptRoot "build_windows_package.ps1"
$argsList = @(
    "-ExecutionPolicy", "Bypass",
    "-File", $script,
    "-Tier", $Tier,
    "-Mode", $Mode,
    "-Python", $Python,
    "-DistRoot", $DistRoot,
    "-TimestampUrl", $TimestampUrl
)
if ($Version) {
    $argsList += @("-Version", $Version)
}
if ($BuildVenvPath) {
    $argsList += @("-BuildVenvPath", $BuildVenvPath)
}
if ($SigningCertificateThumbprint) {
    $argsList += @("-SigningCertificateThumbprint", $SigningCertificateThumbprint)
}
if ($RequireCodeSigning) {
    $argsList += "-RequireCodeSigning"
}
if ($BetaCandidate) {
    $argsList += "-BetaCandidate"
}
if ($DesktopOnlyBeta) {
    $argsList += "-DesktopOnlyBeta"
}
if ($NoClean) {
    $argsList += "-NoClean"
}
if ($SkipDependencyInstall) {
    $argsList += "-SkipDependencyInstall"
}

& powershell @argsList

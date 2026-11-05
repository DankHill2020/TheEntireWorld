param(
    [string]$KeyAlias = "tech-connector-mobile",
    [string]$DistinguishedName = "CN=Tech Connector Mobile, O=The Entire World, C=US"
)

$ErrorActionPreference = "Stop"
$connectorRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$signingDir = Join-Path $connectorRoot ".release-signing"
$keystorePath = Join-Path $signingDir "tech-connector-mobile.jks"
$credentialPath = Join-Path $signingDir "android-signing.credential.xml"

if ((Test-Path -LiteralPath $keystorePath) -or (Test-Path -LiteralPath $credentialPath)) {
    throw "Release signing is already configured at $signingDir. Refusing to replace the Android update identity."
}

$keytool = (Get-Command keytool.exe -ErrorAction SilentlyContinue).Source
if (-not $keytool) {
    $androidStudioKeytool = Join-Path $env:ProgramFiles "Android\Android Studio\jbr\bin\keytool.exe"
    if (Test-Path -LiteralPath $androidStudioKeytool) {
        $keytool = $androidStudioKeytool
    }
}
if (-not $keytool) { throw "keytool.exe was not found. Install a JDK or Android Studio first." }

New-Item -ItemType Directory -Force -Path $signingDir | Out-Null
$passwordBytes = New-Object byte[] 32
[Security.Cryptography.RandomNumberGenerator]::Fill($passwordBytes)
$password = [Convert]::ToBase64String($passwordBytes)

try {
    & $keytool -genkeypair -v -keystore $keystorePath -storetype PKCS12 `
        -storepass $password -keypass $password -alias $KeyAlias -keyalg RSA -keysize 4096 `
        -validity 9125 -dname $DistinguishedName
    if ($LASTEXITCODE -ne 0) { throw "keytool failed with exit code $LASTEXITCODE" }

    $securePassword = ConvertTo-SecureString $password -AsPlainText -Force
    [PSCredential]::new($KeyAlias, $securePassword) | Export-Clixml -LiteralPath $credentialPath
    Write-Output "KEYSTORE=$keystorePath"
    Write-Output "CREDENTIAL=$credentialPath"
    Write-Output "Release signing created. Back up the entire .release-signing directory before distribution."
}
catch {
    Remove-Item -LiteralPath $keystorePath, $credentialPath -Force -ErrorAction SilentlyContinue
    throw
}
finally {
    $password = $null
    $securePassword = $null
    [Array]::Clear($passwordBytes, 0, $passwordBytes.Length)
}

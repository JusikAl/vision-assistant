param([string]$SigningDirectory = (Join-Path ([Environment]::GetFolderPath('UserProfile')) '.android\ai-navigation-assistant-beta'))
$ErrorActionPreference = 'Stop'
$propertiesPath = Join-Path $SigningDirectory 'signing.properties'
$keyPath = Join-Path $SigningDirectory 'beta-release.p12'
if ((Test-Path -LiteralPath $keyPath) -or (Test-Path -LiteralPath $propertiesPath)) {
    if ((Test-Path -LiteralPath $keyPath) -and (Test-Path -LiteralPath $propertiesPath)) {
        Write-Output 'Existing beta signing material retained.'
        exit 0
    }
    throw 'Incomplete signing material exists. Restore its backup; do not replace the existing key.'
}
New-Item -ItemType Directory -Force -Path $SigningDirectory | Out-Null
# Restrict the directory before writing any private material.
$owner = [Security.Principal.WindowsIdentity]::GetCurrent().Name
& icacls.exe $SigningDirectory /inheritance:r /grant:r "${owner}:(OI)(CI)F" | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Could not restrict access to signing directory.' }
$randomBytes = New-Object byte[] 32
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
try { $rng.GetBytes($randomBytes) } finally { $rng.Dispose() }
$secret = [Convert]::ToBase64String($randomBytes)
$keytool = Join-Path $env:JAVA_HOME 'bin\keytool.exe'
if (-not (Test-Path -LiteralPath $keytool)) { $keytool = (Get-Command keytool.exe).Source }
$env:AI_NAV_TEMP_KEY_PASSWORD = $secret
try {
    # Persist credentials first so an interrupted keytool cannot orphan a new key.
    $content = "storeFile=$($keyPath.Replace('\','/'))`nstorePassword=$secret`nkeyAlias=beta-release`nkeyPassword=$secret`n"
    [IO.File]::WriteAllText($propertiesPath, $content, (New-Object Text.UTF8Encoding($false)))
    $previousErrorAction = $ErrorActionPreference
    $ErrorActionPreference = 'Continue' # keytool emits its success message on stderr
    & $keytool -genkeypair -keystore $keyPath -storetype PKCS12 -alias beta-release `
        -storepass:env AI_NAV_TEMP_KEY_PASSWORD -keypass:env AI_NAV_TEMP_KEY_PASSWORD `
        -keyalg RSA -keysize 4096 -validity 10000 -dname 'CN=AI Navigation Assistant Beta,O=AI Navigation Assistant' -noprompt 2>&1 | Out-Null
    $keytoolExit = $LASTEXITCODE
    $ErrorActionPreference = $previousErrorAction
    if ($keytoolExit -ne 0) { throw 'Key generation failed; credentials retained for recovery.' }
    Write-Output 'Permanent beta key created outside the repository. Back up the signing directory securely.'
} finally {
    Remove-Item Env:AI_NAV_TEMP_KEY_PASSWORD -ErrorAction SilentlyContinue
    $secret = $null
}

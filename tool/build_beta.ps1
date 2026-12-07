# Offline beta APK. The version comes from pubspec.yaml (`version: <name>+<code>`):
# raise it there before every build that goes to testers.
param([string]$Destination = '')
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath (Join-Path $PSScriptRoot '..')
try {
$versionLine = Select-String -LiteralPath 'pubspec.yaml' -Pattern '^version:\s*([^+\s]+)\+(\d+)\s*$' | Select-Object -First 1
if (-not $versionLine) { throw 'pubspec.yaml has no "version: <name>+<code>" line.' }
$versionName = $versionLine.Matches[0].Groups[1].Value
$versionCode = $versionLine.Matches[0].Groups[2].Value
if (-not $Destination) { $Destination = "release/v$versionName" }
Write-Output "Building $versionName (versionCode $versionCode) into $Destination"
New-Item -ItemType Directory -Force -Path '.codex-tmp/tz11', $Destination | Out-Null
$previousErrorAction = $ErrorActionPreference
$ErrorActionPreference = 'Continue' # Flutter/Gradle write informational messages to stderr.
& flutter build apk --release --target-platform android-arm64 -t lib/main.dart `
    --dart-define=OFFLINE_ONLY=true --dart-define=OWW_ENABLED=true --dart-define=OWW_ACTIONS_ENABLED=true
$buildExit = $LASTEXITCODE
$ErrorActionPreference = $previousErrorAction
if ($buildExit -ne 0) { throw 'Beta release build failed.' }
$sdk = if ($env:ANDROID_SDK_ROOT) { $env:ANDROID_SDK_ROOT } else { Join-Path $env:LOCALAPPDATA 'Android/sdk' }
$tools = Get-ChildItem (Join-Path $sdk 'build-tools') -Directory | Sort-Object { [version]$_.Name } -Descending | Select-Object -First 1
$apk = Join-Path $Destination "ai-navigation-assistant-v$versionName.apk"
Copy-Item -LiteralPath 'build/app/outputs/flutter-apk/app-release.apk' -Destination $apk
& (Join-Path $tools.FullName 'apksigner.bat') verify --print-certs $apk > '.codex-tmp/tz11/beta-certificate.txt'
if ($LASTEXITCODE -ne 0) { throw 'APK signature verification failed.' }
& (Join-Path $tools.FullName 'aapt.exe') dump badging $apk > '.codex-tmp/tz11/beta-badging.txt'
if ($LASTEXITCODE -ne 0) { throw 'APK badging inspection failed.' }
$ErrorActionPreference = 'Continue'
# Also fails when the APK's versionName/versionCode differ from pubspec.yaml.
& '.venv/Scripts/python.exe' tool/verify_beta_apk.py --apk $apk `
    --certificate .codex-tmp/tz11/beta-certificate.txt --badging .codex-tmp/tz11/beta-badging.txt `
    --output (Join-Path $Destination 'BUILD_INFO.json')
$inspectExit = $LASTEXITCODE
$ErrorActionPreference = $previousErrorAction
if ($inspectExit -ne 0) { throw 'Beta APK inspection failed.' }
Write-Output 'Beta bundle created. No device data was removed or uploaded.'
} finally {
    Pop-Location
}

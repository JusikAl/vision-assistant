param([string]$Destination = 'release/beta-v0.1.0')
$ErrorActionPreference = 'Stop'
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
$apk = Join-Path $Destination 'ai-navigation-assistant-beta-v0.1.0.apk'
Copy-Item -LiteralPath 'build/app/outputs/flutter-apk/app-release.apk' -Destination $apk
& (Join-Path $tools.FullName 'apksigner.bat') verify --print-certs $apk > '.codex-tmp/tz11/beta-certificate.txt'
if ($LASTEXITCODE -ne 0) { throw 'APK signature verification failed.' }
& (Join-Path $tools.FullName 'aapt.exe') dump badging $apk > '.codex-tmp/tz11/beta-badging.txt'
if ($LASTEXITCODE -ne 0) { throw 'APK badging inspection failed.' }
$ErrorActionPreference = 'Continue'
& '.venv/Scripts/python.exe' tool/verify_beta_apk.py --apk $apk `
    --certificate .codex-tmp/tz11/beta-certificate.txt --badging .codex-tmp/tz11/beta-badging.txt `
    --output (Join-Path $Destination 'BUILD_INFO.json')
$inspectExit = $LASTEXITCODE
$ErrorActionPreference = $previousErrorAction
if ($inspectExit -ne 0) { throw 'Beta APK inspection failed.' }
Write-Output 'Beta bundle created. No device data was removed or uploaded.'

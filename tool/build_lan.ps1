# -CloudUrl https://.../ : website address for map zones, cloud description and routes
# (NAVI_CLOUD_URL; https only). Without it the geo-context mode gets no map data.
param([string]$Destination = 'release/lan', [string]$CloudUrl = '')
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath (Join-Path $PSScriptRoot '..')
try {
$ErrorActionPreference = 'Continue' # Native tools also write informational messages to stderr.
if ($CloudUrl -and -not $CloudUrl.StartsWith('https://')) { throw 'CloudUrl must start with https://' }
$cloudDefine = if ($CloudUrl) { @("--dart-define=NAVI_CLOUD_URL=$CloudUrl") } else { @() }
& flutter build apk --release --target-platform android-arm64 -t lib/main.dart `
    --dart-define=OFFLINE_ONLY=false --dart-define=SERVER_DETECTION=false `
    --dart-define=OWW_ENABLED=true --dart-define=OWW_ACTIONS_ENABLED=true @cloudDefine
$buildExit = $LASTEXITCODE
$ErrorActionPreference = 'Stop'
if ($buildExit -ne 0) { throw 'LAN release build failed.' }
New-Item -ItemType Directory -Force -Path $Destination | Out-Null
Copy-Item -LiteralPath 'build/app/outputs/flutter-apk/app-release.apk' `
    -Destination (Join-Path $Destination 'ai-navigation-assistant-lan.apk')
$apkPath = Join-Path $Destination 'ai-navigation-assistant-lan.apk'
$sdkPath = if ($env:ANDROID_SDK_ROOT) { $env:ANDROID_SDK_ROOT } else { Join-Path $env:LOCALAPPDATA 'Android/sdk' }
$buildTools = Get-ChildItem (Join-Path $sdkPath 'build-tools') -Directory | Sort-Object { [version]$_.Name } -Descending | Select-Object -First 1
& (Join-Path $buildTools.FullName 'apksigner.bat') verify --print-certs $apkPath | Set-Content -Encoding UTF8 (Join-Path $Destination 'certificate.txt')
if ($LASTEXITCODE -ne 0) { throw 'APK signature verification failed.' }
& (Join-Path $buildTools.FullName 'aapt.exe') dump badging $apkPath | Set-Content -Encoding UTF8 (Join-Path $Destination 'badging.txt')
if ($LASTEXITCODE -ne 0) { throw 'APK inspection failed.' }
$pythonPath = if (Test-Path -LiteralPath '.venv/Scripts/python.exe') { '.venv/Scripts/python.exe' } else { 'python' }
& $pythonPath tool/verify_beta_apk.py --lan --apk $apkPath `
    --certificate (Join-Path $Destination 'certificate.txt') --badging (Join-Path $Destination 'badging.txt') `
    --output (Join-Path $Destination 'BUILD_INFO.json')
if ($LASTEXITCODE -ne 0) { throw 'LAN APK model verification failed.' }
Get-FileHash -LiteralPath $apkPath -Algorithm SHA256
} finally {
    Pop-Location
}

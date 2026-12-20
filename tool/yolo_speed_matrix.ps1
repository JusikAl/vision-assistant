<#
.SYNOPSIS
Runs tool/yolo_camera_smoke.dart on a phone once per detector configuration
and summarises the runs with tool/yolo_speed_summary.py.

.DESCRIPTION
Each configuration is a set of --dart-define flags (lib/services/
yolo_acceleration.dart). For every one the script records the thermal
status and battery temperature, clears logcat, runs the real camera page
for -Sessions Start/Stop cycles of -Seconds each, saves the flutter output
to <OutDir>/<config>.log and the TFLite log (delegated node counts) to
<config>.tflite.log and stops the app. The next run starts after at least
-CooldownSeconds; building its APK counts towards that time.

Keep the phone unlocked with the screen on and point the camera at a
normal street or room scene. The smoke build updates the installed app
in place and keeps its data; the script stops if the phone refuses the update
and never uninstalls anything. Afterwards put the normal app back with
`adb install -r <beta APK>`.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File tool/yolo_speed_matrix.ps1 -Device d162aebf

.EXAMPLE
# Same flags with the old 320 FP32 model pushed to the phone:
powershell -ExecutionPolicy Bypass -File tool/yolo_speed_matrix.ps1 -Device d162aebf -Tag m320 -Configs base,pin,fp16,pin_fp16 -ModelFile build/model_variants/rod320_fp32_shipped.tflite
#>
param(
    [Parameter(Mandatory = $true)][string]$Device,
    [string[]]$Configs = @('base', 'threads2', 'threads3', 'pin', 'pin_threads3', 'fp16', 'pin_fp16', 'gpu16', 'gpu32', 'no_wake', 'base_again'),
    [string]$ModelFile = '',
    [string]$Tag = '',
    [int]$Sessions = 3,
    [int]$Seconds = 20,
    [int]$CooldownSeconds = 60,
    [int]$TimeoutSeconds = 900,
    [string]$OutDir = 'build/speed_matrix'
)

$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

# base_again repeats base last: a drift between the two is heat or
# background load, not a flag.
$known = @{
    'base'         = @()
    'base_again'   = @()
    'threads2'     = @('YOLO_THREADS=2', 'YOLO_PIN_BIG=false')
    'threads3'     = @('YOLO_THREADS=3', 'YOLO_PIN_BIG=false')
    'threads4'     = @('YOLO_THREADS=4', 'YOLO_PIN_BIG=false')
    'pin'          = @('YOLO_PIN_BIG=true', 'YOLO_THREADS=4')
    'pin_threads3' = @('YOLO_PIN_BIG=true', 'YOLO_THREADS=3')
    'fp16'         = @('YOLO_FP16=true', 'YOLO_THREADS=4', 'YOLO_PIN_BIG=false')
    'pin_fp16'     = @('YOLO_PIN_BIG=true', 'YOLO_THREADS=4', 'YOLO_FP16=true')
    'gpu16'        = @('YOLO_GPU=fp16')
    'gpu32'        = @('YOLO_GPU=fp32')
    'no_wake'      = @('OWW_ENABLED=false')
}
foreach ($name in $Configs) {
    if (-not $known.ContainsKey($name)) {
        throw "Unknown config '$name'. Known: $(($known.Keys | Sort-Object) -join ', ')"
    }
}

# adb is often not on PATH; Android Studio puts it in the user's SDK.
$adb = (Get-Command adb -ErrorAction SilentlyContinue).Source
if (-not $adb) {
    $adb = @("$env:ANDROID_HOME\platform-tools\adb.exe", "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe") |
        Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $adb) { throw 'adb not found: add platform-tools to PATH or set ANDROID_HOME' }

$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) { $python = 'python' }
$apk = 'build/app/outputs/flutter-apk/app-profile.apk'
$apkMetadata = 'build/app/outputs/apk/profile/output-metadata.json'
$package = 'kz.navisense.app'
# Not the app's own files folder: until the app creates it, adb makes it as the
# shell user and the app is then refused the file.
$devicePath = '/data/local/tmp/navi_yolo_model.tflite'
if ($ModelFile) {
    if (-not (Test-Path $ModelFile)) { throw "Model file not found: $ModelFile" }
    $expectedSha = (Get-FileHash -Algorithm SHA256 $ModelFile).Hash.ToLower()
} else {
    $expectedSha = (Get-FileHash -Algorithm SHA256 'assets/models/yolo11n_rod.tflite').Hash.ToLower()
}
# ReadAllText refuses a file another process is still writing, so the end of a
# run would never be seen.
function Read-GrowingLog([string]$Path) {
    $stream = [IO.File]::Open($Path, 'Open', 'Read', 'ReadWrite')
    try { (New-Object IO.StreamReader($stream)).ReadToEnd() } finally { $stream.Dispose() }
}
New-Item -ItemType Directory -Force $OutDir | Out-Null
$lastStop = $null

foreach ($name in $Configs) {
    $label = if ($Tag) { "${Tag}_$name" } else { $name }
    $log = Join-Path $OutDir "$label.log"
    $defines = @(
        'OFFLINE_ONLY=true',
        'YOLO_AUTO_GPU=false', # one engine per run, the one the flags name
        "CAMERA_SMOKE_SESSIONS=$Sessions",
        "CAMERA_SMOKE_SECONDS=$Seconds",
        "CAMERA_SMOKE_LAST_SECONDS=$Seconds"
    ) + $known[$name]
    if ($ModelFile) { $defines += "YOLO_MODEL_FILE=$devicePath" }

    # Built before touching the phone, so the phone cools down meanwhile.
    Write-Host "[$label] building: $($defines -join ' ')"
    $build = @('build', 'apk', '--profile', '-t', 'tool/yolo_camera_smoke.dart') +
        ($defines | ForEach-Object { "--dart-define=$_" })
    & cmd.exe /c "flutter $($build -join ' ') > `"$OutDir\$label.build.txt`" 2>&1"
    if ($LASTEXITCODE -ne 0) { throw "Build failed, see $OutDir/$label.build.txt" }
    $built = (Get-Content $apkMetadata -Raw | ConvertFrom-Json).applicationId
    if ($built -ne $package) {
        throw "The APK is '$built', not '$package'. Not installed: it would be a second app."
    }
    if ($lastStop) {
        $left = $CooldownSeconds - [int]((Get-Date) - $lastStop).TotalSeconds
        if ($left -gt 0) { Write-Host "Cooling down $left s more"; Start-Sleep -Seconds $left }
    }
    # `flutter run` uninstalls the app, data included, when an update is refused.
    # Plain adb only reports the refusal, so the update goes through it first.
    $install = (& $adb -s $Device install -r -t $apk) -join ' '
    if ($install -notmatch 'Success') { throw "The phone refused the update, nothing was changed: $install" }
    if ($ModelFile) {
        # The summary flags a run whose model SHA differs.
        & $adb -s $Device push $ModelFile $devicePath | Out-Null
        & $adb -s $Device shell chmod 644 $devicePath | Out-Null
    }

    $state = @("config: $label", "defines: $($defines -join ' ')", "expected_model_sha256: $expectedSha")
    $state += (& $adb -s $Device shell dumpsys thermalservice) | Select-String 'Thermal Status:' | ForEach-Object { "$_".Trim() }
    $state += (& $adb -s $Device shell dumpsys battery) | Select-String 'temperature:' | ForEach-Object { "$_".Trim() }
    $state | Set-Content -Encoding utf8 (Join-Path $OutDir "$label.device.txt")
    & $adb -s $Device logcat -c | Out-Null

    $arguments = @('/c', 'flutter', 'run', '--profile', '-d', $Device, "--use-application-binary=$apk")
    Write-Host "[$label] flutter $($arguments[2..($arguments.Length - 1)] -join ' ')"
    $process = Start-Process -FilePath 'cmd.exe' -ArgumentList $arguments -NoNewWindow -PassThru `
        -RedirectStandardOutput $log -RedirectStandardError "$log.err"
    $watch = [Diagnostics.Stopwatch]::StartNew()
    $outcome = 'timeout'
    while ($watch.Elapsed.TotalSeconds -lt $TimeoutSeconds) {
        Start-Sleep -Seconds 2
        $text = ''
        try { $text = Read-GrowingLog (Resolve-Path $log) } catch { }
        if ($text -match 'CAMERA SMOKE COMPLETE') { $outcome = 'complete'; break }
        if ($text -match 'CAMERA SMOKE ERROR') { $outcome = 'error'; break }
        if ($process.HasExited) { $outcome = 'flutter exited'; break }
    }
    & taskkill /T /F /PID $process.Id 2>$null | Out-Null
    (& $adb -s $Device logcat -d -s tflite) | Set-Content -Encoding utf8 (Join-Path $OutDir "$label.tflite.log")
    & $adb -s $Device shell am force-stop $package | Out-Null
    Write-Host "[$label] $outcome after $([int]$watch.Elapsed.TotalSeconds) s"
    $lastStop = Get-Date
}

& $python tool/yolo_speed_summary.py $OutDir --out (Join-Path $OutDir 'summary')
Write-Host "Summary: $(Join-Path $OutDir 'summary.md')"

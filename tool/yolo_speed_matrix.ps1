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
<config>.tflite.log, stops the app and waits -CooldownSeconds.

Keep the phone unlocked with the screen on and point the camera at a
normal street or room scene. The smoke build replaces the installed app;
afterwards run `flutter run --profile -d <device>` or install the beta APK.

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
    'threads2'     = @('YOLO_THREADS=2')
    'threads3'     = @('YOLO_THREADS=3')
    'pin'          = @('YOLO_PIN_BIG=true')
    'pin_threads3' = @('YOLO_PIN_BIG=true', 'YOLO_THREADS=3')
    'fp16'         = @('YOLO_FP16=true')
    'pin_fp16'     = @('YOLO_PIN_BIG=true', 'YOLO_FP16=true')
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
$deviceDir = '/sdcard/Android/data/kz.navisense.app/files'
$devicePath = "$deviceDir/yolo_model.tflite"
if ($ModelFile) {
    if (-not (Test-Path $ModelFile)) { throw "Model file not found: $ModelFile" }
    $expectedSha = (Get-FileHash -Algorithm SHA256 $ModelFile).Hash.ToLower()
} else {
    $expectedSha = (Get-FileHash -Algorithm SHA256 'assets/models/yolo11n_rod.tflite').Hash.ToLower()
}
New-Item -ItemType Directory -Force $OutDir | Out-Null

foreach ($name in $Configs) {
    $label = if ($Tag) { "${Tag}_$name" } else { $name }
    $log = Join-Path $OutDir "$label.log"
    $defines = @(
        'OFFLINE_ONLY=true',
        "CAMERA_SMOKE_SESSIONS=$Sessions",
        "CAMERA_SMOKE_SECONDS=$Seconds",
        "CAMERA_SMOKE_LAST_SECONDS=$Seconds"
    ) + $known[$name]
    if ($ModelFile) {
        # Pushed before every run: a reinstall with another signature wipes
        # the app's files. The summary flags a run whose model SHA differs.
        & $adb -s $Device shell mkdir -p $deviceDir | Out-Null
        & $adb -s $Device push $ModelFile $devicePath | Out-Null
        $defines += "YOLO_MODEL_FILE=$devicePath"
    }

    $state = @("config: $label", "defines: $($defines -join ' ')", "expected_model_sha256: $expectedSha")
    $state += (& $adb -s $Device shell dumpsys thermalservice) | Select-String 'Thermal Status:' | ForEach-Object { "$_".Trim() }
    $state += (& $adb -s $Device shell dumpsys battery) | Select-String 'temperature:' | ForEach-Object { "$_".Trim() }
    $state | Set-Content -Encoding utf8 (Join-Path $OutDir "$label.device.txt")
    & $adb -s $Device logcat -c | Out-Null

    $arguments = @('/c', 'flutter', 'run', '--profile', '-d', $Device, '-t', 'tool/yolo_camera_smoke.dart') +
        ($defines | ForEach-Object { "--dart-define=$_" })
    Write-Host "[$label] flutter $($arguments[2..($arguments.Length - 1)] -join ' ')"
    $process = Start-Process -FilePath 'cmd.exe' -ArgumentList $arguments -NoNewWindow -PassThru `
        -RedirectStandardOutput $log -RedirectStandardError "$log.err"
    $watch = [Diagnostics.Stopwatch]::StartNew()
    $outcome = 'timeout'
    while ($watch.Elapsed.TotalSeconds -lt $TimeoutSeconds) {
        Start-Sleep -Seconds 2
        $text = ''
        try { $text = [IO.File]::ReadAllText((Resolve-Path $log)) } catch { }
        if ($text -match 'CAMERA SMOKE COMPLETE') { $outcome = 'complete'; break }
        if ($text -match 'CAMERA SMOKE ERROR') { $outcome = 'error'; break }
        if ($process.HasExited) { $outcome = 'flutter exited'; break }
    }
    & taskkill /T /F /PID $process.Id 2>$null | Out-Null
    (& $adb -s $Device logcat -d -s tflite) | Set-Content -Encoding utf8 (Join-Path $OutDir "$label.tflite.log")
    & $adb -s $Device shell am force-stop kz.navisense.app | Out-Null
    Write-Host "[$label] $outcome after $([int]$watch.Elapsed.TotalSeconds) s"

    if ($CooldownSeconds -gt 0 -and $name -ne $Configs[-1]) {
        Write-Host "Cooling down $CooldownSeconds s"
        Start-Sleep -Seconds $CooldownSeconds
    }
}

& $python tool/yolo_speed_summary.py $OutDir --out (Join-Path $OutDir 'summary')
Write-Host "Summary: $(Join-Path $OutDir 'summary.md')"

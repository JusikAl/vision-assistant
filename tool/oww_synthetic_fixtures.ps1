# Windows PowerShell 5: invoke with explicit UTF-8, for example:
# & ([scriptblock]::Create((Get-Content -Encoding UTF8 tool/oww_synthetic_fixtures.ps1 -Raw)))
# Engineering fixtures only. Never counted as live human acceptance.
Add-Type -AssemblyName System.Speech
$taskRepository = if ($PSScriptRoot) { Split-Path $PSScriptRoot -Parent } else { (Get-Location).Path }
$fixtureDirectory = Join-Path $taskRepository '.codex-tmp\tz10\synthetic-fixtures'
New-Item -ItemType Directory -Force -Path $fixtureDirectory | Out-Null
$phrases = @{
    'positive' = 'Эй, Нави, опиши окружение'
    'near-nadya' = 'Эй, Надя, опиши окружение'
    'near-navigator' = 'Эй, навигатор, что впереди'
    'ordinary' = 'Сегодня хорошая погода. Начало фильма.'
}
$format = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
foreach ($key in $phrases.Keys) {
    $speaker = New-Object System.Speech.Synthesis.SpeechSynthesizer
    try {
        $speaker.SelectVoice('Microsoft Irina Desktop')
        $speaker.SetOutputToWaveFile((Join-Path $fixtureDirectory "$key.wav"), $format)
        $speaker.Speak($phrases[$key])
    } finally { $speaker.Dispose() }
}

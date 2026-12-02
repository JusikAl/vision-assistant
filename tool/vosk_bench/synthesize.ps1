# Offline synthetic speech for the Vosk command benchmark (no network).
# Uses the Windows SAPI voice "Microsoft Irina Desktop" (ru-RU) and writes
# PCM16 / 16 kHz / mono WAV files plus manifest.csv into the output folder.
# Synthetic speech is a proxy: it checks the decoder configuration
# (grammar, endpointer, audio loss), not real users' voices.
param(
    [string]$Out = "$PSScriptRoot\..\..\build\vosk_bench\audio"
)
Add-Type -AssemblyName System.Speech
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force $Out | Out-Null

$commands = @(
    'начать', 'начни', 'запусти', 'закончить', 'останови', 'стоп',
    'что впереди', 'что передо мной', 'опиши окружение', 'опиши обстановку', 'что вокруг'
)
# Must never become an action (negations / questions / ordinary speech).
$negatives = @(
    'не начинай', 'не останавливай', 'как остановить', 'не надо',
    'сегодня хорошая погода', 'позвони маме', 'который час'
)
$rates = @(-3, -1, 0, 2)

$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voice.SelectVoice('Microsoft Irina Desktop')
$format = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,
    [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,
    [System.Speech.AudioFormat.AudioChannel]::Mono)

$rows = @('file,text,kind,rate')
$i = 0
foreach ($kind in 'command', 'negative') {
    $list = if ($kind -eq 'command') { $commands } else { $negatives }
    foreach ($text in $list) {
        foreach ($rate in $rates) {
            $name = ('{0:D3}.wav' -f $i++)
            $voice.Rate = $rate
            $voice.SetOutputToWaveFile((Join-Path $Out $name), $format)
            $voice.Speak($text)
            $voice.SetOutputToNull()
            $rows += "$name,$text,$kind,$rate"
        }
    }
}
# Words spoken separately so a pause can be inserted inside a phrase.
foreach ($text in $commands | Where-Object { $_ -match ' ' }) {
    $words = $text -split ' '
    for ($w = 0; $w -lt $words.Count; $w++) {
        $name = ('word_{0}_{1}.wav' -f ($commands.IndexOf($text)), $w)
        $voice.Rate = 0
        $voice.SetOutputToWaveFile((Join-Path $Out $name), $format)
        $voice.Speak($words[$w])
        $voice.SetOutputToNull()
        $rows += "$name,$($words[$w]),word:$text,0"
    }
}
# Wake phrase for the openWakeWord path (synthetic voice, see wake_bench.py).
foreach ($wake in 'Эй, Нави', 'Эй, Нави!', 'Эй Нави') {
    foreach ($rate in $rates) {
        $name = ('wake_{0:D3}.wav' -f $i++)
        $voice.Rate = $rate
        $voice.SetOutputToWaveFile((Join-Path $Out $name), $format)
        $voice.Speak($wake)
        $voice.SetOutputToNull()
        $rows += "$name,$($wake -replace ',', ''),wake,$rate"
    }
}
$voice.Dispose()
[System.IO.File]::WriteAllLines((Join-Path $Out 'manifest.csv'), $rows,
    (New-Object System.Text.UTF8Encoding($false)))
Write-Output "wrote $($rows.Count - 1) files to $Out"

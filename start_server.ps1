param(
    [ValidateRange(1, 65535)][int]$Port = 8000,
    [string]$TrustedClientIp = '',
    [switch]$ConfigureFirewall,
    [switch]$CheckOnly,
    [switch]$NoTls
)
$ErrorActionPreference = 'Stop'
if ($CheckOnly -and $ConfigureFirewall) { throw 'CheckOnly cannot be combined with ConfigureFirewall.' }
$repoPath = $PSScriptRoot
$pythonPath = Join-Path $repoPath '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) {
    $pythonPath = (Get-Command python -ErrorAction Stop).Source
}
& $pythonPath -c 'import fastapi, uvicorn, httpx, multipart, PIL, torch, ultralytics'
if ($LASTEXITCODE -ne 0) { throw 'Missing backend dependencies. Use the existing Python environment and backend/requirements-vlm.txt.' }

# TLS: a self-signed certificate pinned by the app (fingerprint is announced via
# LAN discovery). Created once in backend/certs and reused so pins stay valid.
$tlsArgs = @()
$env:VLM_TLS_SHA256 = ''
if (-not $NoTls) {
    & $pythonPath -c 'import cryptography'
    if ($LASTEXITCODE -ne 0) { throw 'TLS needs the cryptography package: pip install -r backend/requirements.txt (or run with -NoTls).' }
    $certDir = Join-Path $repoPath 'backend/certs'
    $fingerprint = (& $pythonPath (Join-Path $repoPath 'backend/tls_cert.py') $certDir | Select-Object -Last 1).Trim()
    if ($LASTEXITCODE -ne 0 -or $fingerprint -notmatch '^[a-f0-9]{64}$') { throw 'Could not create the TLS certificate.' }
    $env:VLM_TLS_SHA256 = $fingerprint
    $tlsArgs = @('--ssl-keyfile', (Join-Path $certDir 'server.key'), '--ssl-certfile', (Join-Path $certDir 'server.crt'))
}
$scheme = if ($NoTls) { 'http' } else { 'https' }

$lanAddresses = @(Get-NetIPAddress -AddressFamily IPv4 | Where-Object {
    $_.AddressState -eq 'Preferred' -and ($_.IPAddress -match '^10\.' -or
    $_.IPAddress -match '^192\.168\.' -or $_.IPAddress -match '^172\.(1[6-9]|2[0-9]|3[01])\.')
})
if ($lanAddresses.Count -eq 0) { throw 'No private LAN IPv4 found. Connect the laptop to Wi-Fi.' }
if (@(Get-NetConnectionProfile | Where-Object { $_.NetworkCategory -eq 'Public' }).Count -gt 0) {
    Write-Warning 'A Windows network profile is Public. For phone access, mark only your trusted Wi-Fi as Private in Windows Settings; firewall rules are Private-only.'
}
$trustedNetworks = @('127.0.0.0/8', '::1/128')
if ($TrustedClientIp) {
    $clientAddress = [System.Net.IPAddress]::Parse($TrustedClientIp)
    if ($clientAddress.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork -or
        -not ($TrustedClientIp -match '^10\.|^192\.168\.|^172\.(1[6-9]|2[0-9]|3[01])\.')) {
        throw 'TrustedClientIp must be a private LAN IPv4.'
    }
    $trustedNetworks += "$TrustedClientIp/32"
} else {
    $trustedNetworks += @($lanAddresses | ForEach-Object { "$($_.IPAddress)/$($_.PrefixLength)" })
}
$env:VLM_ALLOWED_NETWORKS = $trustedNetworks -join ','
$env:OLLAMA_BASE_URL = 'http://127.0.0.1:11434'
$env:DEPTH_ENABLED = 'false' # This mode uses offline Android YOLO; do not load/download Depth.
$env:VLM_DISCOVERY = 'true'
$env:VLM_HTTP_PORT = "$Port"
$env:VLM_DISCOVERY_PORT = '8001'

$ollamaListeners = @(Get-NetTCPConnection -State Listen -LocalPort 11434 -ErrorAction SilentlyContinue)
if (@($ollamaListeners | Where-Object { $_.LocalAddress -notin @('127.0.0.1', '::1') }).Count -gt 0) {
    throw 'Ollama is exposed beyond loopback. Set OLLAMA_HOST=127.0.0.1:11434 and restart Ollama.'
}
try {
    $tags = Invoke-RestMethod -Uri "$env:OLLAMA_BASE_URL/api/tags" -TimeoutSec 2
    if (@($tags.models | Where-Object { $_.name -eq 'qwen3-vl:2b-instruct' }).Count -eq 0) {
        Write-Warning 'qwen3-vl:2b-instruct is missing. Backend will start with vlm_available=false. No download performed.'
    } else { Write-Output 'Ollama and qwen3-vl:2b-instruct are available.' }
} catch { Write-Warning 'Ollama unavailable. Start the installed Ollama application. Backend will remain available.' }

if ($ConfigureFirewall) {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Run PowerShell as Administrator once with -ConfigureFirewall to create the two Private LAN rules.'
    }
    $remoteScope = if ($TrustedClientIp) { $TrustedClientIp } else { 'LocalSubnet' }
    foreach ($rule in @(@{Name="Navi-VLM-TCP-$Port"; Protocol='TCP'; Port=$Port},
                         @{Name='Navi-VLM-UDP-8001'; Protocol='UDP'; Port=8001})) {
        $existing = Get-NetFirewallRule -Name $rule.Name -ErrorAction SilentlyContinue
        if ($existing) { $existing | Remove-NetFirewallRule }
        New-NetFirewallRule -Name $rule.Name -DisplayName $rule.Name -Direction Inbound `
            -Action Allow -Profile Private -Protocol $rule.Protocol -LocalPort $rule.Port `
            -RemoteAddress $remoteScope -Program $pythonPath | Out-Null
    }
}
foreach ($lanAddress in $lanAddresses) {
    Write-Output "LAN: ${scheme}://$($lanAddress.IPAddress):$Port (health: /health)"
}
Write-Output "Discovery: UDP 8001. Trusted networks: $env:VLM_ALLOWED_NETWORKS"
if ($NoTls) {
    Write-Warning 'TLS disabled: camera images travel unencrypted over Wi-Fi.'
} else {
    Write-Output "TLS on. Certificate SHA-256 (the phone pins it): $env:VLM_TLS_SHA256"
}
Write-Output 'Use a trusted Private Windows network. No router port forwarding is needed.'
if ($CheckOnly) { return }
& $pythonPath -m uvicorn server:app --app-dir (Join-Path $repoPath 'backend') `
    --host 0.0.0.0 --port $Port --no-proxy-headers @tlsArgs
if ($LASTEXITCODE -ne 0) { throw "FastAPI failed (exit $LASTEXITCODE). Check the port, model paths and messages above." }

$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Set-Location -LiteralPath $root
if (-not [Environment]::Is64BitOperatingSystem -or $env:PROCESSOR_ARCHITECTURE -eq 'ARM64') {
    throw 'This installer requires Windows 10/11 x64 (Intel/AMD).'
}
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
function Run-Python([string[]]$Arguments) {
    & $script:python @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Python command failed: $($Arguments -join ' ')" }
}
$pythonHome = Join-Path $env:LOCALAPPDATA 'Programs\APIserverPython311'
$python = Join-Path $pythonHome 'python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    Write-Host '[1/5] Downloading Python 3.11.9 from python.org...'
    $installer = Join-Path $env:TEMP 'apiserver-python-3.11.9-amd64.exe'
    Invoke-WebRequest 'https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe' -OutFile $installer -UseBasicParsing
    $signature = Get-AuthenticodeSignature -LiteralPath $installer
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'Python Software Foundation') {
        throw 'Python installer signature verification failed.'
    }
    $process = Start-Process -FilePath $installer -ArgumentList @('/quiet', 'InstallAllUsers=0', 'Include_launcher=0', 'Include_test=0', 'PrependPath=0', ('TargetDir="{0}"' -f $pythonHome)) -WindowStyle Hidden -Wait -PassThru
    if ($process.ExitCode -notin @(0,3010)) { throw "Python installation failed: $($process.ExitCode)" }
    if (-not (Test-Path $python)) { throw 'Python was not installed at the expected location.' }
}
Write-Host '[2/5] Creating environment and installing packages...'
if (-not (Test-Path '.venv\Scripts\python.exe')) { Run-Python @('-m', 'venv', '.venv') }
$python = Join-Path $root '.venv\Scripts\python.exe'
Run-Python @('-m', 'pip', 'install', '--upgrade', 'pip')
Run-Python @('-m', 'pip', 'install', '-r', 'requirements.txt')
Run-Python @('-m', 'pip', 'check')
Write-Host '[3/5] Installing Chromium...'
Run-Python @('-m', 'playwright', 'install', 'chromium')
Write-Host '[4/5] Installing Cloudflare Tunnel...'
$toolsDir = Join-Path $root '.tools'
New-Item -ItemType Directory -Force -Path $toolsDir | Out-Null
$release = Invoke-RestMethod 'https://api.github.com/repos/cloudflare/cloudflared/releases/latest'
$asset = $release.assets | Where-Object name -eq 'cloudflared-windows-amd64.exe'
if (-not $asset -or $asset.digest -notmatch '^sha256:([a-fA-F0-9]{64})$') { throw 'Cloudflared release checksum unavailable.' }
$expected = $Matches[1]
$download = Join-Path $toolsDir 'cloudflared.download'
Invoke-WebRequest $asset.browser_download_url -OutFile $download -UseBasicParsing
if ((Get-FileHash $download -Algorithm SHA256).Hash -ne $expected) { throw 'Cloudflared checksum mismatch.' }
Move-Item -LiteralPath $download -Destination (Join-Path $toolsDir 'cloudflared.exe') -Force
$tunnelConfig = Join-Path $root '.secrets\cloudflared\config.yml'
if (Test-Path $tunnelConfig) {
    $config = Get-Content -LiteralPath $tunnelConfig -Raw
    $credential = Get-ChildItem (Split-Path $tunnelConfig) -Filter '*.json' | Select-Object -First 1
    if (-not $credential) { throw 'Tunnel credential JSON is missing.' }
    $config = [regex]::Replace($config, '(?m)^credentials-file:.*$', ('credentials-file: ''' + $credential.FullName.Replace("'", "''") + ''''))
    [IO.File]::WriteAllText($tunnelConfig, $config, (New-Object Text.UTF8Encoding($false)))
} else { Write-Warning 'Tunnel credentials missing. Local server only until .secrets/cloudflared is restored.' }
Write-Host '[5/5] Checking configuration...'
if (-not (Test-Path '.env')) { throw 'Copy the private .env next to main.py, then run this installer again.' }
Run-Python @('-c', 'import fastapi, uvicorn, httpx, playwright, firebase_admin; print("Core imports OK")')
Write-Host 'Ready. Stop the old server before starting this copy. Run start_all.bat, then open http://localhost:8000/docs'

$chrome = "C:\Program Files\Google\Chrome\Application\chrome.exe"
$userDataDir = "C:\Users\ASUS\AppData\Local\Google\Chrome\User Data"
$profileDirectory = "Default"
$port = 9222

if (-not (Test-Path -LiteralPath $chrome)) {
    throw "Chrome not found at $chrome"
}

try {
    $response = Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:$port/json" -TimeoutSec 2
    if ($response.StatusCode -eq 200) {
        Write-Host "Chrome remote debugging already active at 127.0.0.1:$port"
        exit 0
    }
} catch {
    # Port is not active yet.
}

Write-Host "IMPORTANT: close all normal Chrome windows first if this does not open with remote debugging."
Write-Host "Launching Chrome Person 1 / Default profile with remote debugging on 127.0.0.1:$port ..."

Start-Process -FilePath $chrome -ArgumentList @(
    "--remote-debugging-port=$port",
    "--user-data-dir=$userDataDir",
    "--profile-directory=$profileDirectory",
    "--no-first-run",
    "--no-default-browser-check",
    "https://x.com/home"
)

Start-Sleep -Seconds 4

try {
    Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:$port/json" -TimeoutSec 5 | Out-Null
    Write-Host "OK: Chrome remote debugging is active at 127.0.0.1:$port"
} catch {
    Write-Host "FAILED: 127.0.0.1:$port is not active."
    Write-Host "Close every Chrome window from Task Manager, then run this script again."
    exit 1
}

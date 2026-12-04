# Launch Dot local daemon (127.0.0.1:8765) + Tauri floating HUD on Windows.
# Reuses an already-running daemon on :8765 if healthy.
$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $RootDir

$DaemonRunning = $false
try {
    $resp = Invoke-WebRequest -Uri "http://127.0.0.1:8765/health" -UseBasicParsing -TimeoutSec 1
    if ($resp.StatusCode -eq 200) { $DaemonRunning = $true }
} catch {}

$DaemonProc = $null
if ($DaemonRunning) {
    Write-Host "Dot daemon is already running on http://127.0.0.1:8765 (reusing it)." -ForegroundColor Yellow
} else {
    Write-Host "Starting Dot voice daemon on http://127.0.0.1:8765..." -ForegroundColor Cyan
    $DaemonDir = Join-Path $RootDir "services\dot-daemon"
    $DaemonProc = Start-Process -FilePath "uv" `
        -ArgumentList "run", "python", "-m", "dot_daemon", "--voice", "--debug" `
        -WorkingDirectory $DaemonDir `
        -PassThru
}

try {
    if (-not $DaemonRunning) {
        for ($i = 0; $i -lt 40; $i++) {
            try {
                $resp = Invoke-WebRequest -Uri "http://127.0.0.1:8765/health" -UseBasicParsing -TimeoutSec 1
                if ($resp.StatusCode -eq 200) { break }
            } catch {
                Start-Sleep -Milliseconds 500
            }
        }
    }
    Write-Host "Launching Dot floating HUD..." -ForegroundColor Cyan
    npm run dev:dot
} finally {
    if ($DaemonProc -and -not $DaemonProc.HasExited) {
        Write-Host "Stopping Dot daemon (PID $($DaemonProc.Id))..."
        Stop-Process -Id $DaemonProc.Id -Force -ErrorAction SilentlyContinue
    }
}

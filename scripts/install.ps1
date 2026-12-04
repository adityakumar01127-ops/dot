# Dot — Windows 10/11 PowerShell Installer (v0.2.0)
# Usage:
#   powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1
$ErrorActionPreference = "Stop"

$RepoUrl = "https://github.com/adityakumar01127-ops/dot.git"
$InstallDir = if ($env:DOT_INSTALL_DIR) { $env:DOT_INSTALL_DIR } else { Join-Path $HOME "dot" }

Write-Host "==================================================" -ForegroundColor Cyan
Write-Host "  Dot OS Agent — Windows Installer (v0.2.0)" -ForegroundColor Cyan
Write-Host "==================================================" -ForegroundColor Cyan
Write-Host "Detected device: Windows ($env:PROCESSOR_ARCHITECTURE)"

if ((Test-Path ".\services\dot-daemon\pyproject.toml") -and (Test-Path ".\apps\dot-hud\package.json")) {
    $RootDir = (Get-Location).Path
    Write-Host "Using existing local repo: $RootDir"
} else {
    if (-not (Test-Path (Join-Path $InstallDir ".git"))) {
        Write-Host "Cloning Dot into $InstallDir..."
        git clone $RepoUrl $InstallDir
    } else {
        Write-Host "Updating existing Dot checkout in $InstallDir..."
        git -C $InstallDir pull --ff-only
    }
    $RootDir = $InstallDir
}

Set-Location $RootDir

# 1. Ensure uv is installed
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "Installing uv (Python package manager)..."
    powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
    $env:Path = "$HOME\.local\bin;$HOME\.cargo\bin;$env:Path"
}

# 2. Check Node.js & Rust
if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
    Write-Warning "Node.js 20+ not found. Install from https://nodejs.org to run the HUD from source, or download the .exe/.msi from GitHub Releases."
}
if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
    Write-Host "NOTE: Rust/Cargo not found. Install via https://rustup.rs if building the Tauri HUD from source." -ForegroundColor Yellow
}

# 3. Install Python daemon dependencies
Write-Host "`nInstalling Dot local daemon dependencies (Voice + Faster-Whisper + Silero VAD)..."
Push-Location (Join-Path $RootDir "services\dot-daemon")
uv sync --python 3.12 --extra voice
Pop-Location

# 4. Install Node workspace packages
if (Get-Command npm -ErrorAction SilentlyContinue) {
    Write-Host "`nInstalling Dot HUD & Protocol workspace packages..."
    npm install
}

# 5. Create .env from template if missing
$EnvPath = Join-Path $RootDir ".env"
if (-not (Test-Path $EnvPath)) {
    Copy-Item (Join-Path $RootDir ".env.example") $EnvPath
    Write-Host "`nCreated $EnvPath from .env.example."
}

Write-Host "`n==================================================" -ForegroundColor Green
Write-Host "  Dot Installation Complete!" -ForegroundColor Green
Write-Host "==================================================" -ForegroundColor Green
Write-Host "Next steps to activate Dot:"
Write-Host "  1) Add at least ONE free AI key in $EnvPath (or run Ollama locally):"
Write-Host "     - Groq Free (~600ms, no card):     https://console.groq.com/keys"
Write-Host "     - Google AI Studio (Gemini/Gemma): https://aistudio.google.com/apikey"
Write-Host "     - OpenRouter Free (:free vision):  https://openrouter.ai/settings/keys"
Write-Host "  2) Start Dot (daemon + floating HUD):"
Write-Host "     .\scripts\start-dot.ps1"
Write-Host "  3) Global Hotkeys:"
Write-Host "     - Ctrl+Shift+Escape : Instant hardware kill-switch"
Write-Host "     - Ctrl+Shift+Space  : Toggle Dot INTERACT text console"

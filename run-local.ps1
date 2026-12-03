# R1 Trader - chay local tren Windows.
# Mo PowerShell tai thu muc goc project roi chay:  ./run-local.ps1
# Backend phuc vu CA API lan giao dien tai http://127.0.0.1:8800
# Bot tu khoi dong cung backend (R1_BOT_AUTOSTART=true trong .env).
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

if (-not (Test-Path (Join-Path $root ".env"))) {
    Write-Host "Thieu file .env o goc project. Tao .env (xem deploy/.env.example)." -ForegroundColor Red
    exit 1
}

# Dam bao fastapi + uvicorn da cai
python -c "import fastapi, uvicorn" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Dang cai fastapi + uvicorn ..." -ForegroundColor Yellow
    python -m pip install -r (Join-Path $root "backend\requirements.txt")
}

$host_ = if ($env:R1_HOST) { $env:R1_HOST } else { "127.0.0.1" }
$port  = if ($env:R1_PORT) { $env:R1_PORT } else { "8800" }

Write-Host ""
Write-Host "  R1 Trader dang chay tai:  http://$host_`:$port" -ForegroundColor Green
Write-Host "  Dang nhap:  admin / admin123   (doi mat khau trong .env)" -ForegroundColor Green
Write-Host "  Dung lai:   Ctrl + C" -ForegroundColor DarkGray
Write-Host ""

Set-Location (Join-Path $root "backend")
python -m uvicorn app.main:app --host $host_ --port $port

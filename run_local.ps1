<#
.SYNOPSIS
    Starts the complete Group 1 microservices banking system on this machine.

.DESCRIPTION
    * 4 FastAPI microservices, each as its own process in its own console window
      (close a window to simulate a crashed service during the demo):
          api-gateway :8000 | account-service :8001 | transaction-service :8002 | fraud-service :8003
    * the static frontend on http://localhost:5501
    * database-per-service:
          - PostgreSQL on localhost:5434 (docker compose service "postgres") when it is reachable, or
          - one SQLite file per service in .data\ (account.db, transaction.db, fraud.db)

.PARAMETER Database
    auto (default): PostgreSQL if localhost:5434 answers, otherwise SQLite.
    postgres:       starts the PostgreSQL container if needed and uses it.
    sqlite:         always uses the SQLite files.

.PARAMETER Stop
    Stops every process started by the previous run.

.PARAMETER NoBrowser
    Does not open the UI in the default browser.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\run_local.ps1
.EXAMPLE
    .\run_local.ps1 -Database postgres
.EXAMPLE
    .\run_local.ps1 -Stop
#>
[CmdletBinding()]
param(
    [ValidateSet("auto", "sqlite", "postgres")]
    [string]$Database = "auto",
    [switch]$Stop,
    [switch]$NoBrowser
)

$ErrorActionPreference = "Continue"
$Root = $PSScriptRoot
$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"
$StateDir = Join-Path $Root ".run"
$PidFile = Join-Path $StateDir "processes.json"
$PostgresPort = 5434
$Ports = @(8000, 8001, 8002, 8003, 5501)

function Write-Step([string]$Message) {
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Test-TcpPort([int]$Port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $connect = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
        if (-not $connect.AsyncWaitHandle.WaitOne(700)) { return $false }
        $client.EndConnect($connect)
        return $true
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function ConvertTo-PsLiteral([string]$Value) {
    return "'" + $Value.Replace("'", "''") + "'"
}

function Start-ServiceWindow([string]$Title, [string]$Body) {
    # -EncodedCommand avoids every quoting problem (spaces and non-ASCII characters in paths).
    $script = "`$Host.UI.RawUI.WindowTitle = $(ConvertTo-PsLiteral $Title); " +
              "Set-Location -LiteralPath $(ConvertTo-PsLiteral $Root); $Body"
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($script))
    return Start-Process -FilePath "powershell.exe" -PassThru `
        -ArgumentList "-NoExit", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", $encoded
}

function Stop-BankingSystem {
    if (-not (Test-Path $PidFile)) {
        Write-Host "Nothing to stop: no processes were recorded by a previous run."
        return
    }
    # Assign first: Windows PowerShell 5.1 emits a JSON array as ONE pipeline object.
    $entries = Get-Content $PidFile -Raw | ConvertFrom-Json
    foreach ($entry in $entries) {
        if (Get-Process -Id $entry.pid -ErrorAction SilentlyContinue) {
            & taskkill.exe /PID $entry.pid /T /F 2>&1 | Out-Null  # /T also stops the child python process
            Write-Host ("  stopped {0,-20} (pid {1})" -f $entry.name, $entry.pid)
        }
    }
    Remove-Item $PidFile -Force
    Write-Host "All local services stopped. (The PostgreSQL container, if any, keeps running: docker compose stop postgres)"
}

if ($Stop) {
    Stop-BankingSystem
    return
}

# --- 1. Python environment -------------------------------------------------------------
if (-not (Test-Path $VenvPython)) {
    Write-Step "Creating the virtual environment (.venv)"
    if (Get-Command py -ErrorAction SilentlyContinue) {
        & py -3 -m venv (Join-Path $Root ".venv")
    } else {
        & python -m venv (Join-Path $Root ".venv")
    }
    if (-not (Test-Path $VenvPython)) {
        Write-Host "Could not create .venv - install Python 3.11+ first." -ForegroundColor Red
        exit 1
    }
}
& $VenvPython -c "import fastapi, uvicorn, sqlalchemy, httpx, psycopg, pydantic_settings" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Step "Installing dependencies from requirements-dev.txt"
    & $VenvPython -m pip install --disable-pip-version-check -r (Join-Path $Root "requirements-dev.txt")
    if ($LASTEXITCODE -ne 0) { Write-Host "pip install failed." -ForegroundColor Red; exit 1 }
}

# --- 2. Free ports ---------------------------------------------------------------------
$busy = @($Ports | Where-Object { Test-TcpPort $_ })
if ($busy.Count -gt 0) {
    Write-Host "Port(s) already in use: $($busy -join ', ')" -ForegroundColor Red
    Write-Host "Stop the previous run with '.\run_local.ps1 -Stop' (or 'docker compose down' if the Docker stack runs)."
    exit 1
}

# --- 3. Databases (one per service) ----------------------------------------------------
if ($Database -eq "postgres" -and -not (Test-TcpPort $PostgresPort)) {
    Write-Step "Starting the PostgreSQL container on localhost:$PostgresPort"
    & docker compose -f (Join-Path $Root "docker-compose.yml") up -d postgres
    $deadline = (Get-Date).AddSeconds(90)
    while (-not (Test-TcpPort $PostgresPort) -and (Get-Date) -lt $deadline) { Start-Sleep -Seconds 1 }
    if (-not (Test-TcpPort $PostgresPort)) {
        Write-Host "PostgreSQL did not open port $PostgresPort - is Docker Desktop running?" -ForegroundColor Red
        exit 1
    }
}
$usePostgres = ($Database -eq "postgres") -or ($Database -eq "auto" -and (Test-TcpPort $PostgresPort))
if ($usePostgres) {
    $databaseUrls = @{
        account     = "postgresql+psycopg://account_svc:account_pw@localhost:$PostgresPort/account_db"
        transaction = "postgresql+psycopg://transaction_svc:transaction_pw@localhost:$PostgresPort/transaction_db"
        fraud       = "postgresql+psycopg://fraud_svc:fraud_pw@localhost:$PostgresPort/fraud_db"
    }
    $databaseLabel = "PostgreSQL localhost:$PostgresPort  (account_db | transaction_db | fraud_db)"
} else {
    New-Item -ItemType Directory -Force -Path (Join-Path $Root ".data") | Out-Null
    $databaseUrls = @{
        account     = "sqlite:///./.data/account.db"
        transaction = "sqlite:///./.data/transaction.db"
        fraud       = "sqlite:///./.data/fraud.db"
    }
    $databaseLabel = "SQLite files in .data\  (account.db | transaction.db | fraud.db)"
}

# --- 4. One process per microservice ---------------------------------------------------
$services = @(
    @{ Name = "account-service"; Port = 8001; App = "account_service.main:app"; Dir = "services\account-service"
       Env = @{ ACCOUNT_DATABASE_URL = $databaseUrls.account } },
    @{ Name = "fraud-service"; Port = 8003; App = "fraud_service.main:app"; Dir = "services\fraud-service"
       Env = @{ FRAUD_DATABASE_URL = $databaseUrls.fraud } },
    @{ Name = "transaction-service"; Port = 8002; App = "transaction_service.main:app"; Dir = "services\transaction-service"
       Env = @{ TRANSACTION_DATABASE_URL = $databaseUrls.transaction
                ACCOUNT_SERVICE_URL = "http://localhost:8001"; FRAUD_SERVICE_URL = "http://localhost:8003" } },
    @{ Name = "api-gateway"; Port = 8000; App = "api_gateway.main:app"; Dir = "services\api-gateway"
       Env = @{ ACCOUNT_SERVICE_URL = "http://localhost:8001"; TRANSACTION_SERVICE_URL = "http://localhost:8002"
                FRAUD_SERVICE_URL = "http://localhost:8003" } }
)

Write-Step "Databases: $databaseLabel"
Write-Step "Starting 4 microservices + frontend (one window each)"
$started = @()
foreach ($svc in $services) {
    $envAssignments = ($svc.Env.GetEnumerator() | ForEach-Object { "`$env:$($_.Key) = $(ConvertTo-PsLiteral $_.Value)" }) -join "; "
    $command = "$envAssignments; & $(ConvertTo-PsLiteral $VenvPython) -m uvicorn $($svc.App) " +
               "--app-dir $(ConvertTo-PsLiteral $svc.Dir) --host 127.0.0.1 --port $($svc.Port) --no-access-log"
    $process = Start-ServiceWindow -Title "$($svc.Name) :$($svc.Port)" -Body $command
    $started += [pscustomobject]@{ name = $svc.Name; port = $svc.Port; pid = $process.Id }
    Write-Host ("  {0,-20} http://localhost:{1}/docs" -f $svc.Name, $svc.Port)
}
$frontendCommand = "& $(ConvertTo-PsLiteral $VenvPython) -m http.server 5501 --bind 127.0.0.1 " +
                   "--directory $(ConvertTo-PsLiteral (Join-Path $Root 'frontend'))"
$process = Start-ServiceWindow -Title "frontend :5501" -Body $frontendCommand
$started += [pscustomobject]@{ name = "frontend"; port = 5501; pid = $process.Id }
Write-Host ("  {0,-20} http://localhost:5501" -f "frontend")

New-Item -ItemType Directory -Force -Path $StateDir | Out-Null
ConvertTo-Json -InputObject $started | Set-Content -Path $PidFile -Encoding UTF8

# --- 5. Wait until the gateway sees every service ----------------------------------------
Write-Step "Waiting for GET /api/system/status to report every service UP"
$status = $null
$deadline = (Get-Date).AddSeconds(60)
do {
    Start-Sleep -Seconds 1
    try { $status = Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/system/status" -TimeoutSec 5 } catch { $status = $null }
} until (($status -and $status.overall_status -eq "UP") -or (Get-Date) -gt $deadline)

if ($status) {
    foreach ($svc in $status.services) {
        $color = if ($svc.status -eq "UP") { "Green" } else { "Yellow" }
        Write-Host ("  {0,-24} {1,-5} {2,6} ms   {3}" -f $svc.display_name, $svc.status, $svc.latency_ms, $svc.docs_url) -ForegroundColor $color
    }
} else {
    Write-Host "The gateway did not answer within 60 s - check the service windows for errors." -ForegroundColor Yellow
}

Write-Host ""
Write-Host "UI:          http://localhost:5501" -ForegroundColor Green
Write-Host "Gateway API: http://localhost:8000/docs"
Write-Host "Stop all:    .\run_local.ps1 -Stop"
if (-not $NoBrowser) { Start-Process "http://localhost:5501" }

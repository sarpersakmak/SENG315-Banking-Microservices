# Microservices Banking System: SENG 315 Homework III, Group 1

A small banking system built with the **Microservices** architectural pattern. The account, transaction and
fraud-checking services each run as a separate process, deploy on their own and own their own database. Clients reach
them only through an **API Gateway**.

| Service | Port | Owns | Swagger UI |
|---|---|---|---|
| API Gateway | 8000 | (no data) routing, fault isolation, `/api/system/status` | http://localhost:8000/docs |
| Account Service | 8001 | `account_db`: accounts and balance ledger | http://localhost:8001/docs |
| Transaction Service | 8002 | `transaction_db`: transfers, deposits, withdrawals and their call traces | http://localhost:8002/docs |
| Fraud-Checking Service | 8003 | `fraud_db`: fraud audit log | http://localhost:8003/docs |
| Web UI (static) | 5501 | (none) talks only to the gateway | http://localhost:5501 |

**Live deployment**

| Component | URL |
|---|---|
| Web UI (GitHub Pages) | https://sarpersakmak.github.io/SENG315-Banking-Microservices/ |
| API Gateway (Render) | https://seng315-g1-api-gateway.onrender.com ([status](https://seng315-g1-api-gateway.onrender.com/api/system/status), [Swagger](https://seng315-g1-api-gateway.onrender.com/docs)) |
| Account Service (Render) | https://seng315-g1-account-service.onrender.com/docs |
| Transaction Service (Render) | https://seng315-g1-transaction-service.onrender.com/docs |
| Fraud-Checking Service (Render) | https://seng315-g1-fraud-service.onrender.com/docs |

The services run on Render's free plan and sleep after 15 minutes without traffic, so the first request can take up to
a minute. Each service uses its own Neon.tech PostgreSQL database (`account_db`, `transaction_db`, `fraud_db`).

Locally, PostgreSQL runs on **5434**. Ports 5432 and 6379 are deliberately left alone, because another local
project uses them.

```
Browser (frontend/, GitHub Pages)
   │  REST/JSON
   ▼
API Gateway :8000 ──► /api/accounts*      ──► Account Service :8001      ──► account_db
                 ──► /api/transactions*  ──► Transaction Service :8002  ──► transaction_db
                 ──► /api/fraud*         ──► Fraud-Checking Svc :8003   ──► fraud_db

Transfer saga (orchestrated by the Transaction Service):
  GET source + destination (Account) → POST /api/fraud/evaluate (Fraud)
  → DEBIT source → CREDIT destination   (CREDIT fails → compensating REFUND of the source)
```

Fraud rules: amount > 50,000 TRY (`AMOUNT_EXCEEDS_50000_LIMIT`, risk 90) · 3 approved transfers from the same account
within 60 s (`VELOCITY_LIMIT_EXCEEDED`, risk 85) · BLACKLISTED/FROZEN account (`BLACKLISTED_OR_FROZEN_ACCOUNT`, risk 95)
· amount ≤ 0 (`INVALID_AMOUNT`, risk 100).

## Repository layout

```
services/
  account-service/       account_service/   Dockerfile  requirements.txt
  transaction-service/   transaction_service/  (saga orchestrator, HTTP clients, trace)
  fraud-service/         fraud_service/     (rule engine + audit log)
  api-gateway/           api_gateway/       (reverse proxy, health aggregation)
frontend/                index.html, css/, js/   static UI, no build step
tests/                   pytest suite (all four services wired together in-process)
docs/                    report scaffold, presentation, architecture diagram, PDF build script
docker-compose.yml       PostgreSQL 16 (:5434) + the four services + the UI
init-dbs.sql             three databases, one owner role per service
render.yaml              Render Blueprint (four Docker web services)
run_local.ps1            one-command local start/stop on Windows
api-requests.http        ready-to-run requests for the VS Code REST Client
```

## Run it locally (Windows)

Prerequisites: Python 3.11+ (developed on 3.14), Git, optionally Docker Desktop.
If `python` is not on your PATH, use the launcher: `py -3.14`.

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt

# start everything: one window per service + the UI on http://localhost:5501
powershell -ExecutionPolicy Bypass -File .\run_local.ps1                 # auto: PostgreSQL :5434 if Docker is up, else SQLite
powershell -ExecutionPolicy Bypass -File .\run_local.ps1 -Database sqlite
powershell -ExecutionPolicy Bypass -File .\run_local.ps1 -Database postgres
powershell -ExecutionPolicy Bypass -File .\run_local.ps1 -Stop          # stops exactly what the script started
```

The script creates the virtual environment if it is missing and refuses to start if one of the ports is already
taken. `-ExecutionPolicy Bypass` applies only to that single run and changes no system setting.
With SQLite, each service keeps its own file in `.data\` (`account.db`, `transaction.db`, `fraud.db`).
Delete the folder to start again from the seeded demo data.

**Full stack in Docker** (PostgreSQL + 4 service images + UI):

```powershell
docker compose up --build -d      # UI: http://localhost:5501, gateway: http://localhost:8000
docker compose stop fraud-service # demo: fault isolation (gateway answers 503 for /api/fraud*, the rest keeps working)
docker compose down               # add -v to also delete the database volume
```

**VS Code:** the workspace selects `.venv\Scripts\python.exe` and offers these tasks (*Terminal → Run Task*): start/stop,
`pytest -v`, docker compose up/down, and building the PDFs. Launch configurations debug each service, or all four at
once with the compound *"All 4 microservices (debug)"*. `api-requests.http` contains every endpoint and every error
scenario. Use *Ctrl+Alt+E* to switch between the local and the Render environment.

**Tests:**

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

The suite starts all four ASGI apps in-process and connects them with an in-memory HTTP transport, so the real
inter-service calls run with no ports or Docker. It covers account CRUD and balance rules, every fraud rule, the
transfer saga end to end, compensation, fail-closed behaviour and gateway routing/503 handling.

### Seeded demo accounts

| # | Owner | Balance | Status | Used for |
|---|---|---|---|---|
| 1 | Ayşe Yılmaz | 25,000 TRY | ACTIVE | normal transfer |
| 2 | Mehmet Demir | 10,000 TRY | ACTIVE | velocity burst, insufficient funds |
| 3 | Elif Kaya | 150,000 TRY | ACTIVE | amount > 50,000 rule, saga compensation |
| 4 | Can Öztürk | 7,500 TRY | BLACKLISTED | blacklist rule |

The UI's *Demo scenarios* list runs each case with one click.

## Team workflow (3 members)

| Member | Branch | Scope |
|---|---|---|
| Sarper Sakmak | `feat/account-gateway-ui` | `services/account-service`, `services/api-gateway`, `frontend/` |
| Meriç Kılıç | `feat/transaction-service` | `services/transaction-service` (saga orchestration) |
| Zeynep Tuna Tosun | `feat/fraud-service` | `services/fraud-service`, `tests/` |

```powershell
git switch main; git pull
git switch -c feat/transaction-service      # or: git switch feat/transaction-service
# ...work, then:
.\.venv\Scripts\python.exe -m pytest -v
git add -A; git commit -m "transaction-service: ..."
git push -u origin feat/transaction-service
# open a pull request into main; CI (.github/workflows/ci.yml) runs the tests and builds every image
```

Services share **HTTP contracts, never code or databases**. If you change a request or response shape, update its
caller in the same pull request (e.g. the Account Service and the Transaction Service's `clients.py`).

## Deployment (free tier): Neon + Render + GitHub Pages

Repository: https://github.com/sarpersakmak/SENG315-Banking-Microservices (public).

### 1. Databases on Neon.tech

1. Create a Neon project (region: Frankfurt, close to Render's Frankfurt region).
2. In *Databases*, create `account_db`, `transaction_db` and `fraud_db`.
3. Copy one connection string per database (*Connect* → choose the database). Each looks like
   `postgresql://<user>:<password>@<host>.neon.tech/account_db?sslmode=require`.

The services create their own tables on start-up, and the Account Service seeds the demo accounts into an empty
database.

### 2. Services on Render (Blueprint)

1. Render dashboard → **New → Blueprint** → connect the GitHub repository. Render reads `render.yaml` and proposes
   four Docker web services (`seng315-g1-account-service`, `-fraud-service`, `-transaction-service`, `-api-gateway`).
2. When asked, paste the three Neon URLs into `ACCOUNT_DATABASE_URL`, `TRANSACTION_DATABASE_URL` and
   `FRAUD_DATABASE_URL`. Render generates `INTERNAL_API_KEY` once and shares it between the Account and Transaction services.
3. Click *Apply*. After the builds finish, open `https://seng315-g1-api-gateway.onrender.com/api/system/status`.
   It should report all services `UP`.
4. If Render gave a service a different URL (for example because the name was taken), correct the `*_SERVICE_URL`
   variables of the transaction service and the gateway, and set `deployedGatewayUrl` in `frontend/js/config.js`.

Free instances sleep after 15 minutes without traffic, and the first request then takes about a minute. Open the
status URL a few minutes before the presentation.

### 3. Frontend on GitHub Pages

1. Repository → **Settings → Pages → Source: GitHub Actions**.
2. Push to `main`. `.github/workflows/pages.yml` publishes the `frontend/` folder.
   The site is `https://<github-user>.github.io/<repository>/`.
3. The page uses the Render gateway by default. The *Local* button (or `?gateway=http://localhost:8000`) switches it
   to a locally running backend. When the browser asks whether the site may access your local network, allow it.

## API overview (through the gateway)

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/system/status` | concurrent health of every service |
| GET, POST | `/api/accounts` | list / open an account (IBAN generated, T.C. Kimlik No validated) |
| GET | `/api/accounts/{id}` | account details |
| POST | `/api/accounts/{id}/deposit`, `/withdraw` | direct balance operations |
| PATCH | `/api/accounts/{id}/status` | ACTIVE / FROZEN / BLACKLISTED |
| POST | `/api/transactions/transfer` | transfer saga (`X-Simulate-Failure: credit` demonstrates compensation) |
| POST | `/api/transactions/deposit`, `/withdraw` | recorded cash operations |
| GET | `/api/transactions`, `/api/transactions/{ref}` | history incl. stored service trace |
| GET | `/api/fraud/logs`, `/api/fraud/rules` | fraud audit log and active rules |

`POST /api/accounts/{id}/internal-transfer-adjust` is service-to-service only. It requires `X-Internal-Api-Key`, and
the gateway never routes it.
Every error uses the same JSON shape: `{error_code, message, service, request_id, details, timestamp}`.

## Notes

- **OneDrive:** the project lives in a synced folder. `.venv`, `.data` and the caches are git-ignored. Pausing
  OneDrive sync while developing avoids file-lock warnings from SQLite.
- `docs/build-pdfs.ps1` renders `docs/report.html` and `docs/presentation.html` to PDF with headless Microsoft Edge.

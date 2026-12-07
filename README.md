# Retail Analytics Platform

[![Retail analytics checks](https://github.com/David-saytrue/retail-analytics-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/David-saytrue/retail-analytics-platform/actions/workflows/ci.yml)

A data engineering and BI portfolio project that turns synthetic retail files
into a PostgreSQL warehouse and a Power BI report. The main demo shows how to
investigate **why a report still shows figures from the previous load**.

When a malformed cost CSV is rejected, the previous financial results stay
available. A read-only monitor shows the rejection, the last successful load,
and the latest accepted source timestamp. FastAPI exposes those facts, and an
optional local agent explains them using the same evidence.

[Quick start](#quick-start) · [Failure and recovery demo](#failure-and-recovery-demo) · [API and agent](#api-and-agent) · [Power BI report](#power-bi-report) · [Tests](#tests)

## Power BI report

![Power BI report with retail revenue, profit, orders, returns, and product performance](docs/images/retail-overview.png)

The included snapshot shows **190 GEL net revenue**, **98 GEL gross profit**,
**2 orders**, and an **average order value of 140 GEL**. Open the
[PBIX report](powerbi/Retail%20Analytics/Retail%20Analytics.pbix) in Power BI
Desktop or use the [editable PBIP project](powerbi/Retail%20Analytics/Retail%20Analytics.pbip).
The report opens with the verified embedded SQL snapshot. Direct PostgreSQL
refresh is configured as an option and remains unverified. See the
[Power BI guide](powerbi/README.md).

## How it works

```mermaid
flowchart LR
    Files["Sales and returns JSON<br/>Costs CSV"] --> Loader["Python validation and load"]
    Airflow["Airflow schedule"] --> Loader
    Loader --> Warehouse["PostgreSQL warehouse<br/>Raw versions, star schema, marts"]
    Loader --> Journal["PostgreSQL run journal<br/>ops.runs"]
    Warehouse --> Snapshot["Exported SQL snapshot"]
    Snapshot --> BI["Power BI"]
    Journal --> Monitor["Read-only monitor"]
    Warehouse --> Monitor
    Monitor --> CLI["CLI JSON"]
    Monitor --> API["FastAPI<br/>Status and diagnosis"]
    Model["Optional local Ollama model"] --> API
```

Airflow runs the warehouse workflow daily at 06:00 in Asia/Tbilisi. The warehouse
load and the Power BI refresh are separate events. The diagnostic report covers
warehouse activity and source freshness.

## Quick start

From the repository root in PowerShell, with Docker Desktop running. Use a fresh
demo database to reproduce the totals below.

```powershell
$env:RETAIL_DB_PASSWORD = Read-Host 'Password for the demo database'
docker compose up -d --wait db
docker compose run --rm app generate
docker compose run --rm app load --batch data/generated/day1.json --costs data/generated/costs.csv
docker compose run --rm app report
docker compose run --rm --entrypoint python app -m monitor
```

Expect **260 GEL net revenue**, **108 GEL gross profit**, and **2 orders** after
day 1. The first app run builds the Docker image. If a database volume already
exists, enter its original password. Run `docker compose stop` when finished to
keep the stored data.

## Failure and recovery demo

Run these commands after the quick start. The synthetic cost file in the example
has two columns. The loader requires four, so it records the rejection.

```powershell
'product_id,unit_cost', '1,60.00' | Set-Content -Encoding utf8 data/generated/demo-bad-costs.csv
docker compose run --rm app load --batch data/generated/day1.json --costs data/generated/demo-bad-costs.csv
docker compose run --rm --entrypoint python app -m monitor
docker compose run --rm app report
```

The second command is expected to exit with an error. Look for these fields in
the monitor output:

| Field | What to look for |
| --- | --- |
| `latest_attempt.status` | `failed`. The accompanying `error` describes the missing CSV headers. |
| `last_successful_run` | The successful day 1 run and its completion time. |
| `latest_source_update` | The same source timestamp as before the rejected batch. |
| `sources` | The PostgreSQL journal and raw source column behind the report. |

The financial report still shows the day 1 totals. Replay the original package
to see a successful attempt with `new_versions: 0`, then load the return and
correction to reach the Power BI snapshot totals.

```powershell
docker compose run --rm app load --batch data/generated/day1.json --costs data/generated/costs.csv
docker compose run --rm app load --batch data/generated/day2.json
docker compose run --rm app load --batch data/generated/day3-correction.json
docker compose run --rm app check
docker compose run --rm app report
```

| Package | Business event | Net revenue | Gross profit |
| --- | --- | ---: | ---: |
| Day 1 | Two orders with three sale lines | 260 GEL | 108 GEL |
| Day 2 | One keyboard returned for 90 GEL | 170 GEL | 78 GEL |
| Day 3 | Mouse price corrected from 50 to 70 GEL | 190 GEL | 98 GEL |

## API and agent

Keep the Compose database running and load at least one demo package. Install
Python 3.10+ and the PostgreSQL client (`psql`) on the host. In the same
PowerShell session as the quick start, set the connection and start FastAPI.

```powershell
$env:PSQL = 'C:\Program Files\PostgreSQL\17\bin\psql.exe'
$env:PGHOST = '127.0.0.1'
$env:PGPORT = '55432'
$env:PGDATABASE = 'retail'
$env:PGUSER = 'retail'
$env:PGPASSWORD = $env:RETAIL_DB_PASSWORD
python -m venv .venv
./.venv/Scripts/python.exe -m pip install -r requirements-api.txt
./.venv/Scripts/python.exe -m uvicorn api:app --host 127.0.0.1 --port 8000
```

Set `PSQL` to your installed client path, or omit it if `psql` is on `PATH`.
Leave the server running and open the
[interactive API docs](http://127.0.0.1:8000/docs). Expand an endpoint, choose
**Try it out**, then **Execute**.

| Endpoint | Purpose |
| --- | --- |
| `GET /status` | Returns the same JSON report as `python -m monitor`. |
| `POST /diagnose` | Takes a question and returns `answer`, `mode`, and the underlying `evidence`. |

Paste this JSON into the request body for `POST /diagnose`.

```json
{
  "question": "Why are the figures stale?"
}
```

For the clearest failure demonstration, call both endpoints after rejecting the
malformed CSV and before replaying the original package. HTTP `200` means the
API returned a report. The ETL outcome is inside `latest_attempt.status`.
HTTP `503` means the service could not read the status.

The default `demo` mode returns a template-based summary. For model-generated
answers, install and start [Ollama](https://ollama.com/), stop Uvicorn, and
restart it in the same terminal with a tool-capable model selected.

```powershell
ollama pull qwen3:4b
$env:RETAIL_OLLAMA_MODEL = 'qwen3:4b'
./.venv/Scripts/python.exe -m uvicorn api:app --host 127.0.0.1 --port 8000
```

The agent accepts one `read_etl_status` tool call with no arguments. The same
report is returned as `evidence`. The API is intended for a loopback-only demo
with synthetic data and operational error messages. Tests verify the Ollama
request and response contract with a stubbed model response. A live Ollama
generation remains unverified.

## Warehouse guarantees and boundaries

- **Order-line and return-event grain.** Sales and returns have separate facts.
  Customer, product, and date dimensions are shared. Returns are aggregated
  before joining sales so multiple events cannot multiply revenue.
- **Historical cost and partial returns.** Each sale uses the cost effective on
  its sale date. Returns use the original cost and a proportional discount.
  Cumulative allocation preserves cents across multiple partial returns.
- **Replay and corrections.** A source version is keyed by entity, record ID,
  and source timestamp. Exact duplicates are skipped. Conflicting payloads
  with the same key fail. Staging selects the latest source time, which lets
  older arrivals coexist with corrections.
- **Atomic publication.** A transaction serializes publication and commits raw
  versions, warehouse changes, quality checks, and successful status together.
  SQL failures roll back the package. Cost CSV rejections are recorded before
  publication. Batch JSON and inbox checksum errors may appear only in task logs.
- **Local scope.** Raw ingestion is incremental and the SQL model refreshes
  from all latest versions. Airflow publishes one package per transaction.
  Abrupt termination can leave a running audit row. Customer and product
  attributes use Type 1 updates. Records omitted from later batches remain in
  the warehouse.

## Other ways to run

For the scheduled workflow, follow the
[Airflow runbook](airflow/README.md). The Windows helper prepares the immutable
inbox, triggers the DAG, and manages local credentials.

For a native setup, use a separate PostgreSQL 17+ database and set the same
`PG*` variables shown above to match that server. The CLI uses the Python
standard library plus `psql`. Run these commands from the repository root.

```powershell
python retail.py generate
python retail.py load --batch data/generated/day1.json --costs data/generated/costs.csv
python -m monitor
```

The default synthetic seed is 42. Use an empty dedicated database when testing
a different seed to avoid conflicting source versions.

## Tests

```powershell
python -m unittest discover -s tests -v
python -m pip install -r requirements-test.txt
python -m pytest -q tests/api
```

Database integration tests require `RETAIL_TEST_DB=1` and a separate empty
database for each suite. They cover malformed input, rollback, replay, historical
costs, returns, concurrent publication during report validation, and API status
after a rejected file. The [GitHub Actions workflow](.github/workflows/ci.yml)
runs the PostgreSQL and API checks and loads the DAG in the pinned Airflow
image. See [recorded validation results](docs/validation.md).

## Read the code

| Path | Start here to understand |
| --- | --- |
| [`retail.py`](retail.py) and [`sql/`](sql/) | Input validation, warehouse tables, financial marts, and quality checks |
| [`pipeline.py`](pipeline.py) and [Airflow DAG](airflow/dags/retail_daily_ingestion.py) | Verified inbox packages, scheduling, and publication |
| [`monitor.py`](monitor.py) | How the diagnostic snapshot is built from PostgreSQL |
| [`api.py`](api.py) and [`agent.py`](agent.py) | HTTP endpoints and the agent's read-only tool |
| [Lesson 1](docs/lesson-01.md) | A step-by-step walkthrough of the sample retail numbers |

# trdr — Local research and decisions

trdr is a local research and paper-execution system: sourced company and macro
research, a three-sleeve deterministic replay, a paper OMS with reconciliation,
a deterministic verification mesh for research proposals, a sandbox knowledge
loop, and the owner's long-term watchlist. Live execution is disabled unless
explicitly enabled with separate credentials and a passed gate. The default
replay is invented demonstration data; it does not evaluate the actual watched
companies or establish investment returns.

Current status and known gaps: [system review](docs/SYSTEM_REVIEW.md). Live
enablement checklist: [live gate](docs/LIVE_GATE.md). Adapter status:
[adapter integration](docs/ADAPTER_INTEGRATION.md).

Use **Research** to inspect point-in-time observations, **Decisions** for fundamental/tactical/protection cards and their exact cash/risk/outcome trail, and **Watchlist** to inspect unresolved company watches. Read the [M2 status](docs/M2_STATUS.md), [repository reuse plan](docs/REPO_INTEGRATION_PLAN.md) and [next handoff](docs/M3_HANDOFF.md). All 23 shared GitHub repositories are reviewed in that plan; no external repository runtime is integrated yet.

Specifications live in [`docs/specs/`](docs/specs/). The API is read-only
except the authenticated owner kill-switch route, which enqueues a durable
control job. Live SEC/FRED fetches remain optional; normal startup, tests and
replay make no provider/model/broker calls.

## Requirements

- Docker with Compose v2 for PostgreSQL 16 and pgvector 0.8.6.
- Python 3.12–3.14 and Node.js 22 with npm.
- Two free localhost ports: 55432 (app database) and 55433 (test database). The containers do not expose these ports beyond loopback.

## Start locally

From the repository root:

```sh
docker compose up -d db test-db
export TRDR_DATABASE_DSN='postgresql://trdr:trdr_local_only@127.0.0.1:55432/trdr'
export TRDR_TEST_DSN='postgresql://trdr:trdr_local_only@127.0.0.1:55433/trdr_test'
python3 -m venv backend/.venv
backend/.venv/bin/python -m pip install -e './backend[test]'
backend/.venv/bin/python -m trdr.seed_demo
backend/.venv/bin/python -m uvicorn trdr.api:app --host 127.0.0.1 --port 8000
```

Use a second terminal for the frontend:

```sh
cd frontend
npm ci
npm run dev
```

Open `http://127.0.0.1:5173`. Vite forwards `/api` calls to the local API. If port 8000 is occupied, start Uvicorn on another port and set `TRDR_API_PROXY_TARGET=http://127.0.0.1:<port>` before `npm run dev`. The `trdr_local_only` database password is a disposable local default. To change it, set `TRDR_LOCAL_DB_PASSWORD` **before the first** `docker compose up`, then update both DSNs. Changing that variable later does not rotate the password stored in an initialized PostgreSQL volume. Keep real credentials in your private environment, never in a tracked file.

## Test and inspect

With both database containers healthy and `TRDR_TEST_DSN` set as above:

```sh
backend/.venv/bin/python -m pytest -q backend/tests
cd frontend && npm test && npm run build
```

The backend integration suite requires the real `trdr_test` PostgreSQL database; it fails if `TRDR_TEST_DSN` is missing or does not name `trdr_test`. It creates the pgvector extension during migrations and exercises point-in-time storage against PostgreSQL. The frontend tests use local fixtures and do not prove provider or broker behavior. GitHub Actions runs the same checks against a pgvector PostgreSQL service and installs frontend dependencies with the committed lockfile.

To stop the local database containers, run `docker compose down`. This retains the app database volume. `docker compose down -v` erases that local volume and should only be used when you intend to discard it.

## Optional provider access

The SEC adapter requires a descriptive `User-Agent` with contact information for automated requests. The FRED/ALFRED adapter requires a FRED API key. Neither is needed for the demo, tests, or dashboard. Provider fetches have not been used to validate a trading strategy, and all source text must be treated as untrusted data.

## Synthetic replay and contract artifacts

The replay endpoint does not need a database. From the repository root, using the environment installed above:

```sh
PYTHONPATH=backend backend/.venv/bin/python -c 'import json; from trdr.demo_replay import run_demo; print(json.dumps(run_demo(), indent=2))'
PYTHONPATH=backend backend/.venv/bin/python scripts/generate_contracts.py --check
```

Read-only endpoints:

- `GET /api/v1/replay`: deterministic fixture ideas, decisions, simulation events, portfolio, timeline and version/data hashes.
- `GET /api/v1/replay/evidence/{evidence_id}`: exact hashed synthetic source payload and time lineage.
- `GET /api/v1/watchlist`: all 16 watch-only names, unresolved identity, no assigned instrument or invented company research.

There is no order or trade-intent submission endpoint. Fixture limits are not owner-approved paper/live limits. Frozen verification artifacts are in `docs/evidence/` and generated serialized decision contracts in `docs/contracts/` plus `frontend/src/contracts.generated.ts`. Regenerate with `PYTHONPATH=backend backend/.venv/bin/python scripts/generate_contracts.py` after a contract change.

## Current isolated preview

M2 verification used UI `http://127.0.0.1:5175` and API `http://127.0.0.1:8102`, leaving the pre-existing 5173/8100 services alone. The database was the existing local PostgreSQL Unix socket `/private/tmp` at port 55432; `trdr_demo` served observations and separate `trdr_test` served tests. These are machine-specific observations, not guaranteed available ports. Check readiness before reusing them. The standard Compose instructions above remain the reproducible startup path; do not reset occupied ports or databases.

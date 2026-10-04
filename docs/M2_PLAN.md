# M2 implementation plan — 2026-10-04

Existing uncommitted M1 files are preserved. Work is in `/Users/kriz/trdr`, branch `main`; no broker, paid provider, or deployment actions.

## Ownership

- Contracts/risk agent: `backend/trdr/decisions.py`, `backend/trdr/risk.py`, matching new tests. Immutable versioned Decimal/aware-time contracts and fail-closed deterministic risk.
- Replay agent: `backend/trdr/strategies.py`, `backend/trdr/replay.py`, `backend/trdr/demo_replay.py`, matching new tests. Three sleeves, point-in-time replay, cost/corporate-action accounting, reproducible synthetic fixture.
- Interface agent: `frontend/src/DecisionWorkspace.tsx`, tests and stylesheet, integration in App.tsx. Existing research UI remains available.
- Parent: API routes/tests, watchlist input, documentation, integration verification and review.

## Shared boundaries

Decision contracts live in `trdr.decisions`; existing M1 contracts remain compatible. Risk exposes `evaluate_risk(intent, portfolio, policy, now, evidence=..., pending=..., seen_intent_ids=...)` returning `RiskDecision`. Replay exposes `run_demo()` returning a JSON-serializable dict with `demo: true`, `execution_enabled: false`, fixture policy labeling, ideas, decisions, journal, portfolio, timeline, and reproducibility metadata. GET `/api/v1/replay` returns that dict, GET `/api/v1/watchlist` returns watch-only companies. No execution endpoint. UI consumes these read-only endpoints; synthetic idea cards never imply research on actual watched companies.

## Verification

Write and observe failing behavioral tests before decision implementation. Verify invalid/missing policy, stale/future data, loss/exposure/frequency limits, pending reservations, duplicates, three sleeves, replay repeatability, corporate actions, fees/slippage/cash, and UI selection/error paths. Run full backend including dedicated real PostgreSQL, frontend tests/build, and browser inspection. Record exact evidence and unresolved limits in M2_STATUS.md and M3_HANDOFF.md.

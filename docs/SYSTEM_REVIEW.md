# trdr — system review

Snapshot: branch `feat/phase0-1-substrate`, 24 commits ahead of `main`,
**424 backend tests / 16 frontend tests**, contract drift check clean, frontend
build clean. No live provider, broker or model calls have been made.

## 1. Architecture

```
L0 Data        clock · market_calendar · jobs · instruments · store · marketdata ·
               sources/{fred,sec,edgar,form4,form13f,congress,reddit,openbb,apify}
L1 Metrics     features (reserved) · bars · observations · evidence
L2 Signals     strategies (fixture) · sandbox momentum · portfolio construction
L3 Research    llm structured adapter · verify mesh · research pipeline ·
               knowledge store · autoresearch
L4 Construction sizing · planner · portfolio
L5 Verify/Risk risk gates · guards · verify mesh · OMS re-evaluation
L6 Execution   oms · broker/{paper,alpaca} · reconcile · lease · kill switch
L7 Learning    attribution · costs · knowledge report · backtest/walk-forward
KB             knowledge notes (embeddings) · hypotheses · experiments · calibration
Cross-cutting  audit_log · journal (intents/decisions/snapshots) · provenance hashes
```

## 2. Built and tested

- **Substrate**: deterministic clock, DST-aware exchange calendar, PostgreSQL
  jobs with leases/heartbeat/retry/idempotency, audit log, executor lease.
- **Data**: Alpaca bar ingestion + point-in-time store, instrument registry with
  dated aliases, FRED/SEC/SEC-submissions/Form 4/13F/EDGAR full-text,
  congress (licensed API or CSV), Reddit, optional OpenBB and Apify adapters.
- **Execution**: OMS state machine, paper and Alpaca adapters (short/cover mapped
  to broker side + position intent), reconciliation, incidents, kill switch,
  fee/slippage propagation, single executor lease.
- **Decision path**: stored observations → verification mesh → planner/sizing →
  deterministic risk → OMS, with durable intents/decisions/snapshots and
  submission-time re-evaluation.
- **Research**: structured LLM adapter, verification gates (schema/entity/
  grounding/time-travel/contradiction/adversarial/statistical/confidence),
  knowledge base with embeddings, hypotheses/experiments/calibration,
  autoresearch loop.
- **Learning**: momentum backtest, walk-forward, attribution by sleeve/horizon,
  cost reports, knowledge summary.
- **Interface**: research, decisions, watchlist and a read-only Operations view
  (health, kill switch state, orders, incidents, costs, attribution, knowledge).
- **Ops**: `/healthz`, JSON logging, request IDs, SEC/EDGAR rate limiting,
  provider smoke script, backup/restore scripts, live-gate checklist.

## 3. Safety invariants and where they live

| Invariant | Enforced by |
| --- | --- |
| LLM proposes; deterministic code sizes and approves | `verify`, `sizing`, `planner`, `risk` |
| Missing/stale/conflicting data abstains | `verify`, `risk` |
| Denied intent cannot reach a broker | `oms._validate_approval` + kill switch |
| Approval binds intent/portfolio/policy/reservation | `risk`, `oms.submit` |
| Risk re-evaluated before submission | `oms.submit(policy=..., portfolio=...)` |
| Single executor per account | `executor_lease` |
| Sandbox cannot pollute live accounting | `orders.origin`, `mode=sim`, report filters |
| Point-in-time reads | `ObservationStore.as_of`, `BarStore.as_of` |
| Every mutation audited | `audit_log` + decision journal |
| Paper/live separation | `config`, `TRDR_ENABLE_LIVE`, distinct DSNs/keys |

## 4. Verification status

- Unit/contract/property-style tests across risk, OMS, reconciliation, sandbox,
  pipeline, knowledge, backtest, sources and API.
- Deterministic replay/repeatability tests remain green.
- Frontend component tests and production build pass.
- **Not verified**: live SEC/FRED/congress/Apify/OpenBB calls; Alpaca paper
  orders; VPS deployment; backup/restore drill; eight-week paper run; any live
  capital.

## 5. Known gaps / risks

1. **No live evidence.** Provider smoke, paper fills and deployment are
   runnable but unverified. `docs/LIVE_GATE.md` defines the gate.
2. **Embeddings are offline hashing vectors**, not semantic embeddings. Real
   embeddings can be supplied, but no model provider is bundled.
3. **13D/G narrative parsing** is absent; filing discovery and 13F holdings are
   present. 13F values are assumed to be thousands of USD as reported.
4. **Replay route is untyped**; older routes (`/replay`) still return dicts.
5. **UI coverage** is research/decisions/watchlist/operations only; no knowledge
   search or controls mutation UI.
6. **PTD/PDT**: PDT uses filled order history; partial/unknown states are not
   counted. Equity threshold is hard-coded at $25,000.
7. **Scheduling** is a single process loop; no separate worker deployment,
   dead-letter queue, or migration rollback.
8. **Corporate actions**: splits/dividends only; no delisting, mergers or
   symbol changes beyond aliases.
9. **LLM evaluation set** exists only as fixtures; no provider calibration.
10. **OpenBB** is an adapter boundary, not a pinned SDK integration.

## 6. Operating configuration

- `TRDR_STAGE=paper|live`, stage-prefixed DSN/keys, `TRDR_ENABLE_LIVE=1`.
- `TRDR_POLICY_FILE` enables `proposal-decide`.
- `TRDR_OWNER_TOKEN` enables `POST /api/v1/kill-switch`.
- `TRDR_SEC_USER_AGENT`, `FRED_API_KEY`, `TRDR_CONGRESS_*`, `APIFY_TOKEN`,
  `TRDR_SANDBOX_*` enable their handlers/schedules.
- `python -m trdr.service --once` runs one tick; without `--once` it serves.

## 7. Recommended next steps

1. Run the live gate on a real paper account and record evidence levels.
2. Add a semantic embedding provider behind `HashingEmbedder`'s interface.
3. Add a worker process/deployment and migration rollback.
4. Add knowledge search and kill-switch controls to the UI.
5. Expand corporate actions and delisting handling.
6. Add the 13D/G narrative parser and a documented full-text query UI.

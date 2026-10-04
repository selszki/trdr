# trdr — M2 status

Verified locally on 2026-10-04 in `/Users/kriz/trdr`. **M2's three-sleeve replay and shared portfolio/risk exit condition is met for the synthetic local workflow.** This does not establish investment performance, provider integration, or broker-paper/live readiness.

## Implemented

- Immutable versioned Evidence, Instrument, TradeIntent, RiskPolicy/RiskDecision, PortfolioSnapshot/Position, IdeaCard, Fill, future OrderEvent and Reconciliation contracts. Decimal inputs reject floats/nonfinite values; decision timestamps require timezone awareness. Serialized TypeScript and JSON Schema contracts are generated and checked for drift.
- Independent deterministic replay-only risk: explicit fixture policy/universe, mode, all position/asset/sector/total exposures, cash, pending buy/sell reservations, freshness, SIP delay, liquidity/spread, UTC fixture trading windows, duplicate/frequency checks, paused/unreconciled state, projected fee/slippage losses and approval content bindings. Missing/invalid required configuration denies. No broker adapter or order submission endpoint exists.
- Pure versioned fundamental, tactical and protection evaluators. Each emits an evidence-backed fixture action or sleeve-attributed abstention, opposing case, invalidation, alternatives and residual risk. Protection sells into cash in the fixture. Actual watched companies receive no synthetic research.
- Reproducible replay with later-sample fills, publication/availability/ingestion filtering, fresh risk at executable price, shared pending exposure/liquidity, partial-fill accounting, exact fees/slippage/cash/weighted-average cost basis, overnight loss anchors and peak history. Splits/dividends are represented; unsupported delisting and a split with pending orders stop safely. Decision/fill/abstention outcomes and simulation-event schema version are journaled.
- Read-only API for replay, exact hashed fixture evidence and all 16 watch-only company names, alongside the preserved M1 source/overview API.
- Research, Decisions and Watchlist navigation. Three sleeve selection, latest risk evaluation, evidence/source inspection, opposing case and outcomes; combined portfolio/fixture limits/positions; interactive equity timeline; event journal and reproducibility details. Every watch remains identity pending with no instrument assignment or investment action.
- Official-documentation reuse review of all 23 supplied GitHub repositories. [Integration plan](REPO_INTEGRATION_PLAN.md) identifies actual purposes, proposed wrappers/references, constraints and next deliverables. **None of those external repository runtimes is installed/integrated yet.** Reference review is not runtime proof.

## Verification evidence

| Check | Observed result | Evidence boundary |
| --- | --- | --- |
| Full backend suite | **109 passed, 0 failed, 0 skipped** | 99 local contract/fixture/API tests and 10 tests using dedicated real PostgreSQL; no providers/brokers |
| Database baseline | PostgreSQL 16.15 Homebrew; pgvector 0.8.1 | Existing local `trdr_test`; not configured Docker image proof |
| Full frontend suite | **14 passed, 0 failed, 0 skipped** | Component tests with fixture API responses; includes latest-risk denial, abstention attribution and all 16 watch selections |
| Frontend typecheck/production build | **Passed** | TypeScript/Vite output only, no deployment |
| Generated contract check | **Passed** | `scripts/generate_contracts.py --check` |
| Frozen replay repeatability | **Identical reports** | Exact source/data/strategy/policy hashes stored in manifest; no statistical strategy evidence |
| Final local API smoke | **Passed** | Replay equals frozen artifact, all three evidence payload hashes reconstruct, all 16 watches unresolved, existing eight M1 company observations remain visible, execution disabled |
| Browser DOM interactions | **Passed within tested desktop paths** | Research loaded; Fundamental/Tactical/Protection selection and Watchlist navigation worked; source links and disabled-execution labels present; 1440px viewport had no horizontal overflow |
| Browser visual screenshots / mobile visual inspection | **Not verified** | Playwright screenshots timed out three times. CUA fallback access was denied because its admin-enforced security-policy check was unavailable. No browser security controls were bypassed; no screenshot or visual pass is claimed. |

New behavioral tests were observed failing before implementation. Review regressions caught malformed temporal copies, over-limit unrelated positions, projected fee/slippage loss breaches, late-ingested/future source knowledge, reused partial-fill volume, overnight loss reset, first-versus-latest risk display and abstention attribution. An intermediate integrated run had 108 passes and one still-failing new journal-attribution test; the completed rerun passed all 109.

Exact commands, source hashes and results: [verification manifest](evidence/m2-manifest.json). Frozen output: [synthetic replay](evidence/m2-replay.json). The checkout has no commits and remains uncommitted; source content hashes identify this evidence without implying a Git SHA or pushed CI run.

## Hand-checked fixture outcome

The synthetic portfolio starts at $10,000 ($9,000 cash plus ten synthetic shares). Fundamental buys five synthetic shares, tactical buys 0.01 synthetic BTC/USD units, and protection sells two synthetic shares into cash. All three simulated fills occur on later eligible samples after fresh risk checks. Final cash is **$8,488**, equity **$10,138**, fees **$3** and slippage **$9**. Realized P&L is **−$3.80**, unrealized P&L **$141.80**. These invented prices exercise accounting; the 1.38% fixture change is not an investment return claim.

## Limits and next work

- Strategies and source/price inputs are deliberately synthetic. No SEC/FRED live retrieval, real SIP entitlement, model calls, OpenBB SDK/provider integration, external engine execution or actual research on the 16 watches was verified.
- GitHub Actions and Docker Compose were not run during M2. No separate Python lint/static-type gate is configured in this checkout. Frontend type checking and runtime contract validation passed as stated.
- This is a small conformance replay, not a frozen real historical Parquet catalog, walk-forward evaluation or scored stock/ETF/crypto benchmark study. The only current benchmark is fixture cash. No statistical investing edge is established.
- UTC fixture windows do not implement exchange calendars/holidays/DST. Broker instrument precision, venue eligibility and licensed feed checks require M3 work. General IDs are stable opaque strings; risk-decision IDs are deterministic UUID5. Broker identity contracts need tightening before paper networking.
- Dividend entitlement is supplied by the fixture; corporate-action lineage hashes synthetic event content. Real record/ex/pay-date entitlement, delisting, symbol changes and pending-order split adjustment need fuller supported semantics before real history or brokers.
- Simulation events use their own versioned dictionary schema; typed broker OrderEvent/Reconciliation contracts exist for later networking. M2 journal/portfolio/thesis fixtures are reproducible artifacts, not a durable forward account/order store. Persistent order/thesis revisions, account leases, reconciliation and kill-switch controls remain M3/M4 work.
- No paid providers, model downloads, paper orders, live capital, subscriptions, packaging or VPS deployment occurred. No automatic strategy/prompt promotion was added.

Start the next slice with the repository reuse plan and [M3 handoff](M3_HANDOFF.md), including a narrow OpenBB/data and research-template adapter before broker execution. The owner's trailing “but” constraint remained unanswered during this implementation; incorporate subsequent steering before selecting an external architecture.

## Preview

Isolated local UI: `http://127.0.0.1:5175/`; API: `http://127.0.0.1:8102/`. These processes must remain running. Existing 5173/8100 services were left alone. README contains reproducible startup; check ports/database state before reuse.

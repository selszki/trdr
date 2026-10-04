# trdr — Validation and rollout plan

**Status:** Draft v0.1, 2026-10-03  
**Companion documents:** [Product specification](PRODUCT_SPEC.md) · [Technical specification](TECH_SPEC.md)

## 1. Evidence standard

Every claim about trdr states its evidence level: **unit/contract test**, **historical replay**, **local end-to-end test**, **Alpaca paper observation**, or **live observation**. A skipped or unavailable check is reported as **not verified**, never as a pass. Reports include the exact code/strategy/prompt versions, configuration, data snapshot, provider/feed, run interval, benchmark definition, costs, and known limitations. Paper trading validates the workflow and supplies forward observations; it does not reproduce all live fills or prove an enduring edge. [Alpaca's paper-trading limitations](https://docs.alpaca.markets/us/v1.4.2/docs/paper-trading).

Build risk, order state, point-in-time data, and calculation rules with test-driven development: first write a failing behavior test, implement the smallest rule that passes, then refactor with the tests still green. Changes to the strategy evaluator, risk policy or broker adapter require new focused tests for their failure modes. CI runs unit, type, lint, database integration, replay-fixture, and frontend workflow checks. Optional or external-service tests are labeled separately and cannot silently satisfy a required gate.

## 2. Test matrix

| Layer | Required scenarios | Pass condition |
| --- | --- | --- |
| Contracts and calculations | Decimal/currency handling; instrument precision; financial ratios and DCF sensitivity; valuation fact versus estimate labels; schema versioning. | Golden fixtures and property tests match independent expected results; invalid values are rejected. |
| Time and source integrity | Filing amended after a decision; macro revision; late publication; timezone and market holidays; conflicting sources; missing/withdrawn document; symbol change, split, dividend, delisting. | Replay never reads a value before `available_at`; corrections preserve the prior decision view; unresolved claims remain non-actionable. |
| Research quality | Citation points to the correct passage/value; strong opposing case; red-flag unknown versus clean; numerical cross-check; prompt injection hidden in retrieved text. | Required fields and citations pass evaluator fixtures; source text cannot issue tool or policy commands; failed evidence blocks action. |
| Strategy and replay | Same snapshot yields same intents; no future bar or revised data leakage; gap, spread, fee, slippage, liquidity and partial-fill sensitivity; rejected order; cash and ETF hedge accounting. | Deterministic replay with complete assumptions; results include uncertainty and cost sensitivity; no unauthorized intent is executable. |
| Risk invariants | Missing/negative/stale limit; concurrent sleeve intents; changing portfolio after approval; duplicate and expired intent; breached daily loss/drawdown; kill switch; stale feed; closed market. | Every unsafe case denies before submission; risk decision and reason are journaled. |
| Broker and recovery | Paper credentials only; timeout before/after broker acceptance; duplicate retry; partial fill; cancellation race; restart; external account activity; API/rate-limit outage. | Client order ID makes retries idempotent; ambiguous outcomes pause submissions until broker reconciliation; no unexplained position difference remains. |
| User journey | Discover → cited idea → risk preview → paper order → fill → outcome/thesis review; incident and kill-switch flow; paper/live mode display. | UI and API show the same state and source trail; live mode cannot be enabled through an ordinary order flow. |
| Operations | Backup/restore; secret handling; VPS restart; single active executor lease; alert delivery; AI/data cost cap. | Restored state reconciles before orders resume; secrets never appear in logs or UI; optional jobs stop before budget overrun. |

The database integration suite runs against real PostgreSQL with pgvector enabled. Broker contract tests use captured, redacted API fixtures; a separate scheduled paper test uses actual Alpaca paper credentials and records its run ID and results. A mock success alone never proves a paper or live integration.

## 3. Strategy evaluation and benchmarks

### Historical replay

Freeze the data catalog and strategy version before each scored run. Use chronological walk-forward splits, with parameter selection confined to training periods and at least one untouched evaluation period. Record universe membership as known at the time. A backtest over today's surviving symbols is explicitly labeled survivor-biased and cannot support a discovery-edge claim. Apply corporate actions and conservative execution costs. Re-run each sleeve under worse spread, slippage, missed-fill and data-delay assumptions; show how much of any apparent advantage survives.

Declare benchmarks **before** the scored paper period. At minimum, report: an uninvested cash baseline; a broad US equity ETF buy-and-hold baseline for stock and ETF exposure; a buy-and-hold BTC/ETH baseline weighted to the crypto sleeve's initial risk budget; and the owner's simple passive mix at the same starting capital. Compare net return, maximum drawdown, volatility, turnover and exposure, not just gross return. Attribution separates fundamental, tactical, hedge, cash, and interaction effects. A hedge is assessed for reduction in targeted exposure/drawdown and its cost, not for standalone positive return.

No performance threshold is invented in this draft. The live gate requires a complete, honest benchmark report and owner judgment on whether the evidence justifies a small pilot. Eight weeks is too short to label long-term fundamental results statistically established. If a sleeve has too few decisions, mark its strategy evidence **insufficient** even when its operating checks pass.

### AI and memory evaluation

Maintain a fixed evaluation set of filings, earnings updates, contradictory sources, macro revisions and malicious instructions embedded in source text. Score source-citation correctness, numerical correctness, omission of material red flags, counterargument strength, temporal correctness, and abstention when data is missing. Keep model/prompt versions and evaluator rubrics fixed for comparisons. Human review samples both good and bad outputs. Graphiti's pilot is compared with PostgreSQL/pgvector retrieval on the same questions, emphasizing provenance and point-in-time answers; extra graph complexity is justified only by a measured gain within the operating budget.

### Strategy self-improvement gate

Automatic promotion applies only to an owner-approved allowlist of parameter ranges and research-prompt fields. Before promotion, a candidate must have:

1. A reproducible diff, immutable version, passing contract/risk suite, and frozen-data replay with no material deterioration against its parent on predeclared risk and benchmark measures.
2. A shadow run of at least **14 calendar days and 10 candidate decisions** in the affected sleeve, with no unexplained divergence, reconciliation incident, or risk breach. If a low-frequency sleeve cannot reach 10 decisions, it remains in shadow until it can; an owner may review it manually but the automatic gate does not waive evidence.
3. A recorded promotion decision, alert to the owner, and automatic rollback on any subsequent risk invariant failure or unresolved order-state incident.

Execution-code and hard-risk-policy changes are never auto-promoted. They require a reviewed diff, full test suite, new shadow evidence, an owner approval record, and a controlled release. This remains true if later live data suggests a promising change.

## 4. Eight-week paper gate and live pilot

Before the clock starts, record proposed starting capital, instrument list, strategy versions, broker paper account, risk limits, data feeds, cost assumptions, benchmarks, and alert destination. The paper account should approximate the intended live capital scale rather than relying on an arbitrary broker default. Start the eight-week clock only after all three sleeves can produce or abstain from decisions, risk checks work, and orders reconcile. Material architecture or strategy resets start a new scored interval for the affected evidence; maintenance fixes are recorded with their impact.

The gate report must contain, **for stocks, ETFs and crypto separately and together**: uptime and missed decision windows; research and citation coverage; data freshness and feed rights; all intents, denials, orders, fills and reconciliation outcomes; limit breaches and incidents; cost and benchmark results; worst-case replay sensitivity; model and data spend; unresolved questions; and each strategy's version history. The operational gate passes only with no unresolved critical risk or reconciliation incident, no unauthorized order, working backups/restore and kill switch, and complete audit records. Strategy evidence is reviewed separately; an operational pass does not imply profitable trading.

The owner then makes an explicit go/no-go decision. A **go** authorizes only a small, capped pilot after these additional conditions are met:

- US account and Alpaca permissions/eligibility are confirmed; paper and live credentials are distinct.
- Live capital and every required numerical risk limit are entered and reviewed. Missing fields keep live order submission disabled.
- VPS deployment is reachable only through authenticated private access, secrets and backups are configured, alerts arrive, and a restart/reconciliation drill passes.
- Stocks, ETFs, and crypto each have complete sleeve evidence. Because the chosen rollout enables all three together, failure of any sleeve blocks that joint activation until fixed or the scope is explicitly revised by the owner.
- The owner views the exact strategy/configuration hashes and authorizes live enablement. Activation and every later policy change are audit events.

During the pilot, monitor positions and broker state continuously at the order boundary, reconcile on startup and regularly while running, and pause all new orders on uncertain broker state, stale required data, missed risk checks, alerting failure, or an exceeded hard limit. The first live review compares actual fills, fees, and operational behavior with paper assumptions; it does not silently increase capital or limits. A documented rollback disables new orders, cancels eligible open orders, reconciles positions, and leaves the owner with a clear manual recovery path.

## 5. Release sequence and ownership

| Milestone | Reviewable output | Exit condition |
| --- | --- | --- |
| M1 — Contracts and data | Versioned schemas, source lineage, point-in-time fixtures, first local dashboard | Data and calculation tests pass; sample company and macro claims reconstruct; selecting a chart point updates its exact value, dates, and source; the dashboard remains usable on mobile. |
| M2 — Three sleeves | Fundamental/tactical/protection cards, deterministic risk service, replay | Each sleeve has end-to-end replay and a shared portfolio/risk view. |
| M3 — Broker paper | Alpaca adapter, journal, reconciliation, alerts, costs | Actual paper orders and failures are observed and reconciled. |
| M4 — Stable local workflow | Usable web app, backup/restore, test and incident reports | The paper workflow is stable enough to package as a macOS desktop app without backend changes. |
| M5 — Scored paper run | At least eight weeks of locked-configuration reporting | Complete operational and strategy gate report; owner go/no-go review. |
| M6 — VPS pilot | Headless deployment, private client access, configured live limits | Owner-authorized joint three-asset pilot with active monitoring and rollback. |

At every milestone, the report distinguishes **implemented**, **locally tested**, **paper observed**, **live observed**, and **not verified**. The next milestone does not inherit a pass from a different evidence level.

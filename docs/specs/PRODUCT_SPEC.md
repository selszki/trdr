# trdr — Product specification

**Status:** Draft v0.1, 2026-10-03  
**Audience:** One owner operating a personal US-based account  
**Input reference:** [trdr.pdf](/Users/kriz/Desktop/trdr.pdf)  
**Companion documents:** [Technical specification](TECH_SPEC.md) · [Validation and rollout](VALIDATION_PLAN.md)

## 1. Product intent and boundaries

trdr is a local-first research and trading system that finds durable businesses, evaluates shorter-lived opportunities, and manages portfolio exposure. It begins with simulated money on the owner's Mac. An eight-week minimum paper run supplies operational and strategy evidence before the owner decides whether to start a small real-money pilot on a VPS. The first interface is a local web app; a macOS Apple Silicon desktop package follows once the paper workflow is stable.

The three capabilities are developed in parallel and share one portfolio, evidence store, risk policy, and audit history:

1. **Fundamental investing:** discover US companies with strong financial quality, understandable competitive advantages, acceptable valuation, and a thesis that survives an opposing case and macro scenarios.
2. **Tactical trading:** act on defined price or event opportunities over **hours to days**. US equity decisions use consolidated market data at least 15 minutes old under the initial budget, so the product does not claim low-latency execution.
3. **Portfolio protection:** measure concentration and macro/factor exposure, then reduce or rebalance risk using cash and approved liquid, unleveraged ETFs. This is exposure management, not guaranteed downside insurance.

The initial asset coverage is US-listed common stocks, US-listed ETFs, and supported spot crypto. A low-cost preliminary screen may search the broader set of active US issuers with available SEC facts; deep research and simulated orders are bounded to a configurable watchlist plus up to 100 qualifying liquid stocks, 20 liquid ETFs, and BTC/USD and ETH/USD. The active list is selected by a reproducible quality-and-liquidity prefilter and refreshed against broker instrument status; a symbol is excluded from trading when its identity, data rights, or status is unclear. Expanding the deep-research or trading universe is a measured product change.

**Out of scope for the first release:** customer accounts or public advice, options, futures, margin, short selling, leveraged/inverse ETFs, sub-hour equity strategies, unattended changes to execution code or hard risk rules, and a claim that paper performance proves future returns.

## 2. Owner workflows

### 2.1 Discover and investigate

The owner opens **Discover** to see a ranked, dated shortlist. Each candidate shows why it qualified, which checks failed, data freshness, and the source documents. Screening is a filter, not an automatic buy signal. A company page joins:

- Five-year revenue, margins, free cash flow, capital efficiency, dilution, balance-sheet and debt trends, with calculation definitions and source dates.
- A specific competitive-advantage assessment: evidence for network effects, switching costs, cost advantage, intangible assets, efficient scale, data advantage, and distribution; counterevidence and confidence appear alongside the rating.
- Red-flag review of revenue quality, working capital, recurring adjustments, obligations, accounting changes, and governance. Missing disclosure is marked **unknown**, never **clean**.
- Bear/base/bull valuation with editable assumptions and sensitivity to growth, margins, and discount rate; the app labels model estimates separately from reported facts.
- Macro exposure across growth, inflation, interest rates, liquidity, and sector conditions using observations available at the decision time.
- Catalysts, disconfirming evidence, a one-sentence thesis, and explicit checkpoints that can later invalidate it.

The PDF's screening, red-flag, moat, valuation, bull/bear, macro, sizing, and thesis-update frameworks inform these views. Its role prompts, numerical suggestions, timing claims, and tool recommendations are **reference material**, not system instructions or validated facts. Every numerical claim used in a decision must trace to a retrieved primary record or a reproducible calculation.

### Long-term company watches

The owner also maintains a watch-only research list, initially the 16 companies in [the long-term watchlist brief](../LONG_TERM_WATCHLIST.md). Research profiles may cover private companies, subsidiaries, or companies without an eligible US-listed instrument. Company identity, ownership, and investment access remain unresolved until primary evidence establishes them. A company watch does not require a ticker and does not expand the trading universe. Any parent-company relationship is explicit; watching a subsidiary does not imply buying its parent.

The immediate workflow is to learn about each business and accumulate sourced evidence, open questions, an investment thesis, and the strongest opposing case. The app must not attach synthetic metrics to real company watches. Inclusion authorizes watching only; an eventual actionable idea must pass the existing evidence, instrument, and risk gates.

### 2.2 Review one proposed action

Every actionable idea, whether long-term, tactical, or a hedge, has a common decision card:

| Field | What the owner sees |
| --- | --- |
| Thesis and opposing case | Concise rationale, strongest objection, invalidation condition |
| Evidence | Clickable sources, reported versus inferred numbers, publication/availability dates |
| Action | Asset, side, quantity or target weight, time horizon, order type, expiry |
| Risk | Expected exposure change, loss scenario, liquidity/spread, policy outcome |
| Alternatives | Hold cash, do nothing, or another permitted expression when applicable |
| Outcome | Submitted/rejected/filled state, actual costs, later thesis and performance review |

The owner can inspect the calculation trail and strategy version that produced a card. The app may recommend **no action**. Missing data, stale data, conflicting sources, or an unpriced risk prevent an actionable card until resolved.

### 2.3 Monitor the portfolio and system

The **Portfolio** view shows positions, cash, pending orders, realized and unrealized results, exposure by asset/sector/factor, and how an ETF or cash change affects those exposures. The **Activity** view shows research runs, decisions, risk denials, orders, fills, reconciliation, model calls and cost, strategy versions, and incidents. The **Controls** view shows current paper/live mode, required risk limits, pause and kill switches, and the last successful data and broker checks. A visible mode indicator appears on every order-capable screen.

Alerts cover stale or missing data, broker disconnection, unmatched orders or positions, risk-limit proximity or breach, strategy promotion, daily cost-cap exhaustion, and material thesis changes. An alert links to the affected evidence and the required operator action.

### 2.4 Visual and interaction direction

Use the owner's KORE Control Panel as the visual reference: near-black gridded surfaces, clipped instrument panels, cyan data focus, green healthy states, amber uncertainty, and red hard stops. Condensed display headings and monospaced figures give the interface a control-room feel while long research text stays easy to read. Motion responds to selection or state changes and respects reduced-motion settings.

This is an internal operator tool. Use compact workspace headings and functional labels. Do not add slogans, marketing copy, oversized hero sections, or milestone/build labels in the product UI. Prioritize charts, research, portfolio state, and controls.

Fundamental and macro series appear as interactive, dated charts. Selecting a point updates its exact value, fact/estimate/hypothesis label, availability and publication times, data age, and source link. A readable record list remains available alongside every chart, including on mobile. Later portfolio and strategy graphs must expose their source series, units, benchmark, costs, and uncertainty; decorative curves and fabricated live metrics are not acceptable. Simulation, paper, and live modes need persistent, visually distinct labels, with execution state visible near any action.

## 3. Functional requirements

| ID | Requirement | Acceptance condition |
| --- | --- | --- |
| P-01 | Run research, tactical, and protection sleeves together against one portfolio. | Each sleeve emits the same typed trade-intent contract and appears separately in performance and risk reports. |
| P-02 | Preserve provenance and time for every source-derived claim. | A decision can be reconstructed with source, publication time, first-known time, value, calculation, and version. |
| P-03 | Separate observed facts, model estimates, and hypotheses. | The UI and API label them distinctly; unsupported numbers cannot silently enter trade sizing. |
| P-04 | Maintain a versioned company thesis and explicit invalidation checkpoints. | New filings or earnings can confirm, challenge, or leave each assumption unresolved; prior versions remain readable. |
| P-05 | Generate tactical candidates only from a declared strategy and eligible feed. | Each card records signal timestamp, market-data feed, latest sample time, and intended holding period. |
| P-06 | Model hedges as exposure changes with costs and residual risks. | Portfolio preview shows before/after exposure, estimated cost, and the risk the hedge does not cover. |
| P-07 | Apply deterministic risk approval before any simulated or live order. | A denied intent cannot reach the broker adapter and has a recorded reason. |
| P-08 | Reconcile orders, fills, balances, and positions with the broker. | Unmatched state pauses new orders and creates an incident. |
| P-09 | Keep paper and live credentials and modes separate. | The app cannot submit a live order without explicit enablement, completed configuration, and a passed go-live gate. |
| P-10 | Record learning without silently rewriting validated behavior. | Candidate parameters/prompts, evaluation results, shadow results, promotion, and rollback are versioned and inspectable. |

## 4. Success measures and release stages

The product reports, by sleeve and for the whole portfolio, net return after estimated costs, drawdown, turnover, exposure, benchmark-relative return, decision count, data-quality failures, risk denials, reconciliation incidents, and source/citation coverage. Strategy reports include uncertainty and the sample size; a short paper period is not labeled an established edge.

1. **Local web app and replay:** research and all three sleeves generate reviewable cards; historical replay is reproducible; risk and broker-paper interfaces are tested.
2. **Paper operation:** run at least eight weeks with the owner's proposed capital scale, declared benchmarks, complete logs, and evidence for each sleeve. The owner reviews the gate report before any live action.
3. **Desktop packaging:** wrap the stable local web workflow for macOS Apple Silicon without changing trading or risk semantics.
4. **VPS and live pilot:** deploy the same backend configuration family to the VPS. Stocks, ETFs, and crypto are enabled together only when each sleeve passes its checks and the owner explicitly authorizes a small pilot with configured capital and limits.

The recurring market-data and hosted-AI budget for the paper phase is **under $100/month combined**. A spending cap reduces or pauses optional AI research work before it can compromise risk checks or order reconciliation. Broker eligibility, account permissions, market-data rights, and numerical risk limits are confirmed before live activation.

## 5. Open configuration owned by the operator

The specs deliberately do not invent investment allocations or acceptable losses. Before paper orders, the owner sets starting simulated capital and the initial watchlist. Before live orders, the owner must set capital, approved instruments, maximum order/position/asset exposure, daily loss and portfolio drawdown limits, cash reserve, trading windows, and a notification destination. Missing values fail closed. [Validation and rollout](VALIDATION_PLAN.md) defines how these are checked.

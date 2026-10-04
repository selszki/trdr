# trdr — Technical specification

**Status:** Draft v0.1, 2026-10-03  
**Companion documents:** [Product specification](PRODUCT_SPEC.md) · [Validation and rollout](VALIDATION_PLAN.md)

## 1. Architecture and deployment

trdr is a single-owner, local-first system. Use **React + TypeScript** for the web interface; **FastAPI + Pydantic** for the Python API and typed contracts; Python workers for ingestion, research, scheduled decisions and reconciliation; **PostgreSQL + pgvector** for operational state, provenance and retrieval; and immutable **Parquet** datasets queried with DuckDB for historical replay. Use PostgreSQL-backed jobs initially, with leases and idempotency keys, rather than adding a queue service before load requires one. Package these services with pinned dependencies and Docker Compose. The local app binds to loopback; the VPS deployment exposes the API only through authenticated TLS/private access.

```mermaid
flowchart LR
  UI[Local web app / later desktop shell] --> API[API and auth]
  API --> DB[(PostgreSQL + pgvector)]
  Ingest[Data ingestion] --> DB
  Ingest --> Catalog[(Versioned Parquet catalog)]
  DB --> Research[AI research workers]
  DB --> Strategy[Versioned strategy workers]
  Catalog --> Replay[Deterministic replay]
  Research --> Strategy
  Strategy --> Risk[Independent risk service]
  Risk --> Broker[Paper/live broker adapter]
  Broker --> Journal[Order and fill journal]
  Journal --> DB
  Broker --> Reconcile[Reconciliation worker]
  Reconcile --> DB
```

The research worker has read access to source data and permission to write proposed theses and intents. It has **no broker credentials, order endpoint, or risk-policy write permission**. Strategy workers can propose intents but cannot submit orders. The risk service checks every intent again immediately before the broker adapter submits it. The order journal is append-only at the application level; amendments are new events. Paper and live are separate broker clients, credentials, account identifiers, databases or schemas, and deployment configurations. There is no default live endpoint or implicit paper-to-live switch.

The first browser workflow runs locally. After the paper workflow is stable, package the same UI with [Tauri 2](https://v2.tauri.app/start/) for macOS Apple Silicon while keeping its API contract unchanged. On the VPS, run the backend, scheduler, data store, and broker connection headlessly; the desktop/web client connects through authenticated private access. A single active executor per account is enforced with a database lease so local and VPS instances cannot both place orders.

## 2. Data contracts and point-in-time rules

### Sources and normalization

- Use [OpenBB Platform](https://github.com/OpenBB-finance/OpenBB/blob/develop/openbb_platform/README.md) as an adapter layer where it exposes the needed provider, and retain the original provider payload and license/entitlement metadata. OpenBB is an interface to providers, not a guarantee of a particular dataset.
- Pull US filing metadata and structured company facts from [SEC EDGAR APIs](https://www.sec.gov/search-filings/edgar-application-programming-interfaces), respecting the [SEC's automated-access guidance](https://www.sec.gov/about/developer-resources). Fetch filing passages only when needed for a cited review.
- Pull macro series with [FRED/ALFRED real-time or vintage dates](https://fred.stlouisfed.org/docs/api/fred/realtime_period.html). The replay engine must use the value known at the simulated decision time, not a later revision.
- Use [Alpaca market data](https://docs.alpaca.markets/us/docs/market-data-faq) for initial market and paper execution integration. The first equity strategy may use consolidated SIP history only when its end time is at least 15 minutes old under the free plan. Record `feed`, entitlement, sample timestamp, and decision timestamp. Crypto data, trading hours, fees, precision, and supported order types are separate asset rules.

Every normalized observation carries `instrument_id`, `provider`, `source_id`, `observed_at`, `published_at` when available, `available_at` (earliest time trdr could have known it), `ingested_at`, unit/currency, adjustment state, payload hash, and source URL or immutable locator. `available_at` is never earlier than the provider's accessible release. Corrections create a new version rather than overwriting history. Replay reads only observations with `available_at <= decision_at` and uses point-in-time symbol identity and corporate-action adjustments.

### Typed application records

Define these Pydantic models and matching generated TypeScript types. UUIDs identify records; timestamps are timezone-aware UTC; money and quantities use decimal values with an explicit currency/unit.

| Record | Required fields and invariants |
| --- | --- |
| `Evidence` | Source identity/locator, claim or extracted value, fact/estimate/hypothesis label, `published_at`, `available_at`, retrieval time, content hash, cited passage or calculation inputs, uncertainty. A claim lacking provenance is non-actionable. |
| `ResearchNote` | Instrument, thesis and opposing case, quality/red-flag/moat/valuation/macro sections, evidence IDs, author/model and prompt version, created time, thesis version, unresolved questions. |
| `TradeIntent` | Unique intent/idempotency ID, sleeve, strategy version, instrument and venue, side, quantity or target weight, order type/limit, decision/data-as-of times, expiry, rationale/evidence IDs, expected costs, proposed risk effect, mode. An intent is never itself an order. |
| `RiskDecision` | Intent ID, policy version, account snapshot ID, approved/denied, checked limits, reasons, evaluated time, and short-lived approval token. Approval is valid only for the unchanged intent and snapshot freshness window. |
| `OrderEvent` | Intent and client order IDs, broker order ID when known, account/mode, submitted/acknowledged/rejected/part-filled/filled/cancelled/unknown state, broker timestamp, received timestamp, price/quantity/fee, raw payload hash. Retries preserve client order ID. |
| `StrategyCandidate` | Parent version, code hash, parameter/prompt diff, data and test-set hashes, replay report, shadow report, allowed change class, promotion/rollback state. |

The order path is `TradeIntent → RiskDecision → OrderEvent`. An expired or denied approval, changed account state, unknown broker outcome, or missing data halts submission until a fresh risk check or reconciliation resolves it. Reconciliation treats the broker as the source of truth for actual orders, fills, balances and positions, while retaining trdr's decision history.

### API surface

Version endpoints under `/api/v1`. Read endpoints include ideas, instruments/research, sources, portfolio, orders, risk status, strategies, paper reports, and incidents. Write endpoints permit watchlist/config changes, paper control, incident acknowledgement, and live enablement only through authenticated owner actions. `POST /trade-intents` is internal; the UI cannot bypass risk by calling a broker route. Streaming updates use server-sent events for card/order/status changes. Every mutation has an idempotency key and audit actor. No secrets or raw model-provider credentials are returned to the UI.

## 3. Research, strategy, risk, and memory

### Research workflow

A weekly deterministic SEC-facts screen searches the wider active-issuer set without calling an LLM for every company. Scheduled deep discovery refreshes the bounded candidate universe after the US close; filing and macro updates trigger focused re-analysis; the tactical sleeve evaluates eligible data on an hourly cadence and event triggers; crypto is evaluated continuously on the same bounded cadence. The worker retrieves primary evidence, computes financial ratios deterministically, asks hosted or local models for **structured** thesis and counter-thesis fields, verifies each numeric reference against the stored observation, then publishes a note or a non-actionable uncertainty report. It must not obey instructions embedded in filings, transcripts, web pages, or broker data.

The hybrid model router can choose local inference for low-cost extraction/summaries and a configured hosted model for difficult synthesis. It records model and prompt versions, token/currency cost, and source IDs. The aggregate market-data plus hosted-AI monthly limit is **strictly below $100** during paper operation. Optional research jobs are deferred when the cap is reached; risk checks, reconciliation, incident logging and owner access continue. Model-provider choice is an adapter/configuration decision validated by the evaluation suite, not a dependency of stored research records.

### Strategy and execution separation

Each sleeve implements a pure, versioned `evaluate(as_of_snapshot) -> list[TradeIntent]` interface. Replay and paper execution call the same strategy implementation and risk policy; only the clock, data adapter and fill adapter differ. A historical simulator uses conservative spread, fee, latency, slippage, liquidity and partial-fill assumptions and reports sensitivity to them. Alpaca paper remains a second forward simulation, never treated as a realistic fill model by itself. Its documentation notes limitations including market impact, latency slippage, queue position, and dividends. [Alpaca paper trading](https://docs.alpaca.markets/us/v1.4.2/docs/paper-trading).

The risk policy is a deterministic service with owner-configured allowed instruments and limits for order notional, position/asset/sector concentration, total exposure, cash reserve, daily loss, drawdown, order frequency, spread/liquidity, data freshness, market hours and duplicate orders. It also checks conflicts among sleeves against the combined portfolio. Missing configuration or stale broker state denies orders. A persistent kill switch cancels eligible open orders and blocks new intents; recovery requires explicit owner action after reconciliation. No AI process can alter hard limits or disable the switch.

### Learning and retrieval

PostgreSQL stores theses, evidence edges, entities, strategy versions and outcomes; pgvector supports semantic retrieval alongside exact symbol, filing, date and relation filters. Retrieval must return cited source records and their valid/known times. A [Graphiti](https://github.com/getzep/graphiti) pilot indexes a small, fixed company set in isolation and is scored on source traceability, historical correctness, contradictory-fact handling, retrieval quality, latency and operating cost. It is promoted only if it materially improves those measured tasks. Graph output cannot replace primary evidence or become an order authority.

Automatic strategy promotion is limited to preapproved parameter ranges and research-prompt changes. A candidate must pass a frozen replay set, risk regression checks and a shadow run against live paper inputs before promotion; versions are immutable and one-click rollback is available. Generated execution-code or hard-risk-policy changes are kept as reviewable proposals and require owner approval and a separate release gate, even after real-money evidence accumulates. The [validation plan](VALIDATION_PLAN.md) defines the proof and stop conditions.

## 4. Security, operations, and dependency choices

Store secrets outside the database and repository using local OS secret storage or VPS secret injection. Encrypt backups, rotate credentials, pin dependencies, scan releases, restrict network access, and redact source/provider payloads and model prompts in logs where they could expose secrets. Paper keys never authorize live endpoints. Privileged configuration changes require reauthentication and leave an audit record. Daily database/catalog backups and a tested restore procedure are required before VPS deployment.

Use structured logs, trace IDs propagated from research to orders, health checks for feed/worker/broker/database, and alerts for missed jobs, cost-cap exhaustion, unknown orders, and reconciliation drift. If an order response is ambiguous after a timeout, query by client order ID before retrying. A restart reconstructs state from the journal plus broker snapshot before enabling decisions.

| Repository | Role in this spec | Decision |
| --- | --- | --- |
| [OpenBB](https://github.com/OpenBB-finance/OpenBB) | Provider normalization for financial/economic data | Use selectively; retain original source lineage. |
| [pgvector](https://github.com/pgvector/pgvector) | Search over cited history in PostgreSQL | Use in the core store. |
| [Graphiti](https://github.com/getzep/graphiti) | Temporal entity/relation retrieval | Pilot only, with a measured adoption gate. |
| [alpaca-py](https://github.com/alpacahq/alpaca-py) | Broker market-data and paper/live client | Use for first broker adapter. |
| [NautilusTrader](https://nautilustrader.io/docs/latest/integrations/) | Richer event-driven simulation candidate | Revisit if the initial replay needs it; no listed official Alpaca adapter at drafting time. |
| [LEAN](https://github.com/QuantConnect/Lean) | Alternative multi-asset engine | Revisit if its dataset and [local CLI cost requirements](https://www.quantconnect.com/docs/v2/lean-cli/api-reference/lean-backtest) fit the budget. |

Versions, provider plans, license terms and eligibility must be checked again before implementation or procurement; this table is an architectural decision record, not an instruction to install every project.

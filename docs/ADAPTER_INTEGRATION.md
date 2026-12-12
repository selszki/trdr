# trdr — adapter integration status

This note records what is actually wired, as opposed to what a specification
selects. A component is only "integrated" when it has a pinned version, a
license review, an adapter entry point, and fixture tests. Installing a package
or referencing a README is not integration.

## Implemented boundaries

| Component | Boundary | Status | What it may do |
| --- | --- | --- | --- |
| OpenBB Platform | `trdr.sources.openbb.OpenBBAdapter` | Adapter implemented; SDK not installed; provider smoke not run | Normalize provider rows into observations with lineage and conservative availability. The caller pins the SDK and provider. |
| SEC submissions / EDGAR | `trdr.sources.edgar` | Implemented (fixtures) | Filing-index observations, form filtering, fair-access limiter. |
| SEC Form 4 | `trdr.sources.form4` | Implemented (fixtures) | Signed insider-share observations from Form 4 XML, with owner, code, price and filing date. |
| SEC Form 13F | `trdr.sources.form13f` | Implemented (fixtures) | Institutional holding shares and value observations; filing discovery for 13F/13D/8-K and EDGAR full-text hits. |
| Congress disclosures | `trdr.sources.congress` | Licensed-API client + CSV/PTR export parser | Disclosure events dated by disclosure availability, with lag recorded. No House/Senate site scraping. |
| Apify actors | `trdr.sources.apify` | Adapter implemented; token not configured | Run an actor, read its dataset, normalize social mentions or private-company profiles. |
| Reddit | `trdr.sources.reddit` | Implemented (fixtures) | Mention-count observations; text is data, never a trigger. |
| FRED / ALFRED | `trdr.sources.fred` + `trdr.ingest` | Implemented (fixtures) | Point-in-time vintage observations. |
| Structured LLM | `trdr.llm` | Adapter implemented; no provider key or paid call | Strict JSON proposals only; the verification mesh decides. |

## Proposal-only candidates (not integrated)

These may emit proposals or research output through trdr contracts. They must
not import their own broker executor, write hard risk limits, or bypass the
verification mesh and OMS.

| Repository | Intended use | Gate before integration |
| --- | --- | --- |
| FinRL-Trading | One offline target-weight strategy as proposal-only data | Pin revision, reproduce accounting/leakage against replay, no broker executor |
| ai-hedge-fund | Competing research agent emitting cited proposals | Pin interface, ignore its simulated ledger as brokerage evidence |
| QuantDinger | Read-only research/backtest API | Review backend and client licenses separately |
| AI-Trading-Skills / investorskills / ai-trading-claude | Research templates and thesis/invalidation schema | Preserve source attribution; template sizing is not owner policy |
| capitol-alpha-terminal | Dated disclosure context | Resolve license/rights; never backdate to the undisclosed transaction time |

## Deferred / not adopted

- **NautilusTrader, LEAN:** would duplicate the OMS, portfolio, and replay
  boundaries. Revisit only if the custom replay becomes the bottleneck.
- **nofx, AI-Trader, forex-trading-ai-agent, vibe-investing, trump-code,
  stock-prediction:** reference or deferred; no runtime wrapper.
- **buffett-skills, laya, Probabilistic-ML:** license or calibration review
  pending.

The governing rule remains: adapters write immutable source payloads and
observations; research adapters emit cited notes; strategy adapters emit
proposal-only quantities. None of them can call a broker, change hard policy,
or silently promote code.

## Env-driven schedules (optional, fail closed)

The runtime registers a handler only when its credentials exist, and a partial
schedule group raises at startup rather than silently skipping work.

| Job | Required variables | Optional |
| --- | --- | --- |
| `ingest-form4` | `TRDR_FORM4_URL`, `TRDR_FORM4_INSTRUMENT_ID`, `TRDR_FORM4_FILED_DATE`, `TRDR_SEC_USER_AGENT` | `TRDR_FORM4_ACCESSION`, `TRDR_FORM4_INTERVAL_SECONDS` (default 86400) |
| `ingest-form4-discovery` | `TRDR_FORM4_DISCOVERY_CIK`, `TRDR_FORM4_DISCOVERY_INSTRUMENT_ID`, `TRDR_SEC_USER_AGENT` | `TRDR_FORM4_DISCOVERY_LIMIT`, `TRDR_FORM4_DISCOVERY_INTERVAL_SECONDS` (default 3600) |
| `ingest-congress` | `TRDR_CONGRESS_INSTRUMENT_ID`, `TRDR_CONGRESS_BASE_URL`, `TRDR_CONGRESS_API_KEY` | `TRDR_CONGRESS_CHAMBER` (default house), `TRDR_CONGRESS_INTERVAL_SECONDS` (default 86400) |
| `ingest-apify-mentions` | `TRDR_APIFY_ACTOR_ID`, `TRDR_APIFY_PLATFORM`, `TRDR_APIFY_QUERY`, `TRDR_APIFY_INSTRUMENT_ID`, `APIFY_TOKEN` | `TRDR_APIFY_INPUT_JSON`, `TRDR_APIFY_INTERVAL_SECONDS` (default 3600) |
| `ingest-apify-companies` | `TRDR_APIFY_COMPANIES_ACTOR_ID`, `APIFY_TOKEN` | `TRDR_APIFY_COMPANIES_TOPIC` (default crunchbase), `TRDR_APIFY_COMPANIES_INPUT_JSON`, `TRDR_APIFY_COMPANIES_INTERVAL_SECONDS` (default 86400) |
| `proposal-decide` | `TRDR_POLICY_FILE` | Enqueued by the operator; no schedule |
| `kill-switch` | `TRDR_OWNER_TOKEN` (API header) | Enqueued by `POST /api/v1/kill-switch` |

`ingest-form4` uses an explicit filing URL and date. `ingest-form4-discovery`
reads the SEC submissions index, selects recent Form 4/4-A accessions, fetches
each XML document and ingests it idempotently, so it can run on a schedule
without a static URL.

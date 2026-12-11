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

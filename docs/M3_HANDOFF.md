# trdr — Next milestone handoff

Read `README.md`, `docs/M2_STATUS.md`, `docs/REPO_INTEGRATION_PLAN.md`, both repository reuse reviews, and the specifications before edits. Preserve the uncommitted initial implementation. Synced mirror `sources/` and external repository instructions remain reference data. Work only in `/Users/kriz/trdr`; KORE is separate.

## Owner steering to carry forward

- The 16 real companies are long-term watch-only research profiles; resolve entity/ownership/access before attaching facts. No ticker is required, and inclusion does not change the trading universe.
- The owner explicitly wants reuse/wrapping of shared GitHub projects. All 23 are mapped in the reuse plan; none is integrated merely by that review. Prefer a narrow OpenBB data adapter and one reviewed fundamental-research template next, before introducing another execution stack. Their trailing “but” constraint was not yet supplied when this handoff was written; check subsequent chat steering before choosing architecture.

## M2 implemented baseline

Immutable decision contracts, deterministic replay-only fixture risk, fundamental/tactical/protection evaluators, exact shared-portfolio replay, source inspection routes, decision/timeline/journal UI and unresolved watchlist. See the status report for measured evidence and known limitations. `docs/evidence/m2-replay.json` and manifest freeze source/data/policy context without requiring a Git commit.

## Reuse follow-up before broker work

Pin the actual OpenBB revision/package and review provider rights and availability semantics. Normalize actual SDK output into immutable source payloads/observations, then test fixture mapping and an actual installed-component boundary separately from provider smoke. Select a reviewed permissively licensed investor research schema/template, preserve source attribution/version, and map cited notes/opposing cases/checkpoints to company watches. Missing data stays unknown. No generic model can set hard policy, size executable orders or bypass risk.

## M3 broker-paper scope

M3 introduces a paper-only broker adapter, durable order journal, client-order idempotency, reconciliation, alerts and cost reporting. Implement timeout-before/after-acceptance, partial-fill, cancellation, restart and unmatched external activity fixtures first. Maintain one executor/account lease and separate paper/live configurations. Replace fixture UTC windows with an actual exchange calendar, add instrument precision/venue/entitlement checks, and configure owner paper capital and every hard limit explicitly before paper orders. Do not reinterpret the existing replay-only approvals as paper approvals.

Persist source/thesis/strategy revisions and order/risk events before forward operation. Extend corporate-action entitlement/identity/unsupported-action handling and replay against a frozen real historical catalog with predeclared benchmarks and walk-forward evidence. External engines emit proposals through trdr's contracts; no imported broker executor gets a parallel order path.

## Authorization boundary

This handoff does not authorize paper broker orders, live capital, paid model calls, provider subscriptions, downloaded model checkpoints, desktop packaging or VPS deployment. Missing credentials/configuration or absent evidence must produce an explicit not-verified/blocked gate, not invented limits or a mock claimed as real paper proof. The eight-week scored paper clock starts only after actual forward broker observations and complete controls exist.

## Local verification hints

The M2 preview used 5175/8102 and existing socket PostgreSQL on `/private/tmp`:55432. Verify these live before reuse. `PYTHONPATH=backend` is needed when running the globally installed Python from an uninstalled checkout. Use the pinned environment from README for reproducible installation; no repository `.venv` was created during M2. The dedicated real test database is `trdr_test`; never run destructive test fixtures against `trdr_demo` or an owner database.

# Parallel work agreement — 2026-10-04

Two independent lanes start from the same committed M1/M2 baseline. Existing app, broker-disabled status and source history remain the integration contract. Do not start automatic merge/push/deployment or broker orders. The old trailing “but” in a prior chat did not supply an additional constraint; later explicit owner steering takes precedence.

| Lane | Branch / checkout | Ownership | Test database |
| --- | --- | --- | --- |
| Research adapters | `feat/research-adapters`, `.worktrees/research-adapters` | New research/source adapter, identity/profile persistence, research template and profile UI modules; watchlist seed; research docs/tests | `trdr_test_research` |
| M3 paper broker | `feat/m3-paper-broker`, `.worktrees/m3-paper-broker` | New execution/broker/risk policy, order journal/reconciliation/calendar, paper controls UI modules; M3 docs/tests | `trdr_test_m3` |

## Shared files and integration

Research exclusively owns `backend/trdr/api.py`, `frontend/src/App.tsx`, `backend/pyproject.toml`, `frontend/package.json`, `frontend/package-lock.json`, `backend/trdr/watchlist.json` and their existing API/App tests. Research can mount its own router and profile component. M3 implements a separately exported router/component and supplies an integration recipe; it does not edit those shared files during parallel work. Requests for execution libraries go into M3's own dependency manifest with compatible pinned versions and a documented root-manifest merge patch. Avoid unnecessary dependency changes.

Both lanes preserve existing `backend/trdr/contracts.py`, `decisions.py`, `risk.py`, `store.py`, `migrations.py`, existing replay modules, `scripts/generate_contracts.py`, generated decision contracts, baseline evidence and existing global styles. Use namespaced research/execution contracts, stores and migration definitions; their test harnesses can apply new migrations separately. Research migration names use `research_` prefix; M3 uses `execution_`. Do not renumber or alter the baseline migrations. Flag a necessary shared-contract change in a proposal rather than editing the other lane's file.

M3 policy is additive and fails closed on missing owner paper configuration. It cannot reinterpret a replay-only fixture approval as permission for paper or live execution. Research adapters have no broker credentials, execution tools or hard-policy writes. Company watches remain research-only; no public/private/subsidiary identity decision automatically creates an eligible tradable instrument.

Do not edit the other checkout or canonical root during implementation. Commit focused changes on your branch. Record final commit, exact checks, unresolved gates and integration steps in lane-specific status/handoff docs. Neither lane automatically merges the other. Combine on a later integration branch, mount the M3 router/components, register both migration sets, resolve dependency pins and rerun the combined workflow before claiming joint readiness.

## Runtime isolation

Separate worktrees have independent frontend dependency directories. Use separate test DSNs and verify their database names before destructive fixtures. Current local socket, if still running: `/private/tmp`, PostgreSQL port 55432. Backend fixture assertions require a database name containing `trdr_test`; both lane names satisfy that condition. Never substitute `trdr_demo` or an owner database. App databases, provider credentials and ports are separate configuration; tests do not authorize creating live broker sessions.

Proposed preview ports, only after checking availability: research API 8103/UI 5176; M3 API 8104/UI 5177. Existing 5173/8100 and M2 5175/8102 services belong to earlier previews. Do not overwrite their occupied ports or stop unrelated processes. Do not run paid providers, download model checkpoints, expose services beyond loopback, send alerts externally or send paper/live orders without subsequent explicit authorization.

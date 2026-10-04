# trdr M1 status

Verified locally on 2026-10-04. Repository: `/Users/kriz/trdr`.

## Implemented

- Product, technical, and validation specifications, including the KORE visual direction.
- React/TypeScript research dashboard: dark gridded background, cyan and mint charts, selected-point evidence, source ledger, UTC snapshot selection, and persistent synthetic/read-only labels.
- Python read-only API, versioned observation/research/strategy contracts, PostgreSQL migrations, raw-source hashes, and locally available point-in-time history.
- SEC company-facts and FRED/ALFRED normalization adapters with conservative date-only availability and source provenance. Live fetches are optional.
- Reconstructable synthetic fixture: eight revenue quarters and twelve policy-rate observations. These numbers are invented demonstration data.
- Separate test database, pinned dependencies, local Compose configuration, and a CI workflow definition.

## Evidence

| Check | Result | Limits |
| --- | --- | --- |
| Backend unit and real PostgreSQL integration suite | 28 passed | Local PostgreSQL 16 with pgvector 0.8.1; not the configured Docker image |
| Frontend suite | 4 passed | Local fixture responses |
| Type checking and production build | Passed | Build output only; no deployment |
| Browser chart selection | Passed | Selecting revenue for 2023-03-31 displayed $820K and the corresponding source record |
| Responsive browser inspection | Checked during this milestone at desktop, tablet, and mobile sizes | Manual visual checks, not automated end-to-end CI |
| KORE panel repair | 77 tests passed; page rendered; no captured console errors | One existing Starlette deprecation warning; packaged app/DMG not rebuilt |

The KORE repair connects its existing Knowledge component, corrects the malformed tab declaration and tool response extraction, and refreshes the static asset cache version. Existing unrelated KORE work remains in place.

## Current preview

- Web interface: `http://127.0.0.1:5173/`
- API: `http://127.0.0.1:8100/`
- The current temporary development database uses a local Unix socket and the disposable `trdr_demo` database. The separate `trdr_test` database is used for tests.
- These processes must remain running to use this preview. See the repository README for reproducible startup using Compose.

## Not verified or implemented

Docker startup and GitHub Actions have not been executed. Live SEC/FRED access has not been verified. No OpenBB integration, model calls, knowledge graph, trading strategy, deterministic risk service, broker connection, paper orders, live orders, desktop packaging, or VPS deployment is implemented in M1.

This milestone demonstrates source storage and UI interaction. It provides no evidence of investment returns or a trading edge.

## Next milestone

Follow M2 in `docs/specs/VALIDATION_PLAN.md`: implement fundamental, tactical, and protection idea cards, typed trade/risk contracts, a deterministic risk service, reproducible replay, and a shared portfolio view. Begin with failing risk and replay tests. Keep execution disabled while those boundaries are being built. Require explicit configuration and the later paper/live gates before enabling broker execution.

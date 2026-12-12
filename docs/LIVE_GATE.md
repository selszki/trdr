# trdr — live go-live gate

This is a checklist, not a pass. Every item records an evidence level:
**implemented**, **locally tested**, **paper observed**, **live observed**, or
**not verified**. A lower level never inherits a higher one.

## 1. Preconditions

- [ ] Eight-week paper run completed with a locked configuration.
- [ ] `main` and the release candidate use the same risk policy file
  (`TRDR_POLICY_FILE`), contract artifacts, and migrations.
- [ ] Alpaca paper and live accounts are distinct; credentials are distinct and
  stored outside the repository.
- [ ] `TRDR_ENABLE_LIVE=1` is set only in the live deployment.
- [ ] Single executor proven: a second runtime cannot acquire the account lease.
- [ ] Kill switch proven: `POST /api/v1/kill-switch` with the owner token
  cancels open orders and blocks new intents.
- [ ] Universe, capital, order/position/exposure caps, daily loss, drawdown,
  cash reserve, trading windows and alert destination are recorded.

## 2. Operational evidence

- [ ] No unresolved critical risk or reconciliation incident in the paper run.
- [ ] No unauthorized order; every risk denial is journaled.
- [ ] Reconciliation matches orders, fills, balances and positions; unexplained
  drift opens an incident and pauses.
- [ ] Restart/recovery drill: state reconstructs from the journal and broker
  snapshot before decisions resume.
- [ ] Backup and restore drill:

```sh
TRDR_DATABASE_DSN=... scripts/backup_postgres.sh backups
TRDR_DATABASE_DSN=... scripts/restore_postgres.sh backups/trdr-<stamp>.dump
```

- [ ] Alerts arrive for stale data, disconnect, unknown order state and limit
  proximity.
- [ ] AI/data spend stays under the configured monthly cap; optional research
  pauses before risk or reconciliation is affected.

## 3. Provider checks

Run only after rights, entitlements and budgets are confirmed:

```sh
FRED_API_KEY=... TRDR_SEC_USER_AGENT='trdr ops contact@example.org' \
  python scripts/smoke_providers.py --run
```

- [ ] SEC submissions/Form 4 read succeeds with the declared user agent.
- [ ] FRED read succeeds.
- [ ] Congress source (licensed API or CSV/PTR import) is configured and rated.
- [ ] Apify actor rights and cost caps are confirmed; no run without a budget.
- [ ] OpenBB provider pinned; license/entitlement recorded; one labeled smoke.

## 4. Go/no-go

- [ ] Owner reviews the exact strategy, policy, contract and configuration
  hashes.
- [ ] Owner authorizes a small, capped live pilot in writing.
- [ ] Live limits are smaller than or equal to the paper limits.
- [ ] Rollback is documented: disable new orders, cancel eligible orders,
  reconcile, leave a manual recovery path.

## 5. First live review

- [ ] Compare actual fills, fees and operational behaviour with paper
  assumptions.
- [ ] Do not increase capital or loosen limits from the first review.
- [ ] Any risk invariant failure or unresolved order-state incident triggers the
  kill switch and a fresh gate review.

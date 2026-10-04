# trdr — Repository reuse and integration decisions

2026-10-04. Owner asked whether trdr is using/wrapping the 23 shared repositories. **Current answer: the trdr application, contracts, deterministic risk, source history and synthetic replay are custom. None of these 23 external runtimes is integrated today.** M1 already uses ordinary libraries such as React, FastAPI, Pydantic, PostgreSQL and pgvector, and direct SEC/FRED normalization. The spec chose OpenBB for selective data access, but a spec choice is not runtime proof.

This is a proposed hybrid architecture, based on official repository documentation reviewed today: reuse data and research components through adapters; retain one portfolio, one source-time policy, and one risk/order boundary. All listed repositories are accounted for below. The owner's last message ended with “but”; an optional clarification remains pending. This plan assumes no change to the existing no-broker/no-paid-call M2 scope.

## Complete map

“Candidate” means a proposed follow-up, not an adopted dependency. Evidence and detailed license/interface notes: [review A](REPO_REUSE_RESEARCH_A.md) and [review B](REPO_REUSE_RESEARCH_B.md). Branch links are mutable and require pinning before adoption. No performance claims from these repositories have been reproduced.

| Repository | Role proposed in trdr | Concrete next deliverable | Runtime status |
| --- | --- | --- | --- |
| [openbq-org/OpenBB](https://github.com/openbq-org/OpenBB) | Priority financial/economic data adapter | Pin package/commit; map provider outputs into source snapshots and observations with explicit availability/rights. Prove against actual SDK output and a no-network fixture before a separately labeled provider smoke. | Not integrated |
| [agents-for-openbb](https://github.com/OpenBB-finance/agents-for-openbb) | Cited-response/chart examples; optional Workspace agent bridge | Select a supported citation example and evaluate against trdr's source-checking fixtures. Repository reports archived; confirm maintained replacement before runtime adoption. | Reference reviewed |
| [experimental-openbb-platform-agent](https://github.com/OpenBB-finance/experimental-openbb-platform-agent) | Optional read-only research-agent candidate | Inspect tool interface/license, restrict data tools, map structured output to Evidence/ResearchNote; benchmark abstention/citations. | Deferred |
| [openbb-docs](https://github.com/OpenBB-finance/openbb-docs) | API documentation reference | Use for the pinned OpenBB adapter contract, not as another runtime. | Reference reviewed |
| [backends-for-openbb](https://github.com/OpenBB-finance/backends-for-openbb) | Optional read-only trdr-to-Workspace export | Export selected sourced JSON plus widget metadata if Workspace becomes a desired second UI. | Deferred |
| [HKUDS/AI-Trader](https://github.com/HKUDS/AI-Trader) | Alternative platform/evaluation reference | Compare a specific offline evaluation module; avoid community registration/copying as part of local research. | Deferred |
| [forex-trading-ai-agent](https://github.com/Signal-Execution-Labs/forex-trading-ai-agent) | Research/orchestration comparison | Identify a separable read-only tool before considering an adapter. Full gateway/forex executor outside asset scope. | Deferred |
| [NoFxAiOS/nofx](https://github.com/NoFxAiOS/nofx) | Hard-limit/journal architecture reference | Evaluate one analytics interface with its AGPL license context. No autopilot, wallet funding or exchange executor. | Deferred |
| [tradingview-mcp](https://github.com/tradesdontlie/tradingview-mcp) | Optional owner-directed chart research | Confirm Desktop/subscription compatibility and allowlist chart-only tools; it does not replace point-in-time market records. | Deferred |
| [AI-Trading-Skills](https://github.com/BaggaT236/AI-Trading-Skills) | Selected research/review workflow templates | Pin and review a market-regime/review workflow, with provenance and sizing kept outside template authority. | Candidate |
| [FinRL-Trading](https://github.com/AI4Finance-Foundation/FinRL-Trading) | Offline target-weight strategy/backtest comparison | Wrap one strategy output as proposal-only data; test accounting and leakage against trdr replay. Do not import its broker executor. | Candidate |
| [QuantDinger](https://github.com/OpenByteInc/QuantDinger) | Optional research/backtest API | Pin backend and review licenses separately from clients; adapter reads only approved analysis endpoints. | Deferred |
| [ai-trading-claude](https://github.com/zubair-trabzada/ai-trading-claude) | Fundamental/thesis/watchlist research templates | Map a reviewed MIT template into versioned cited research output, with unsupported fields unknown. | Priority candidate |
| [capitol-alpha-terminal](https://github.com/daviddme/capitol-alpha-terminal) | Optional disclosure event source | Resolve license/rights; preserve disclosure dates/ranges, never backdate signal to undisclosed transaction time. | Deferred |
| [buffett-skills](https://github.com/agi-now/buffett-skills) | Long-term business/moat/valuation framework | Resolve copying license, then use selected checkpoints as reference with independently sourced facts. | Candidate, license unresolved |
| [vibe-investing](https://github.com/gameworkerkim/vibe-investing) | Regime/earnings/momentum references | Select and audit one subproject, provider and asset scope; no whole-collection installation. | Deferred |
| [investorskills](https://github.com/questflowai/investorskills) | Investment thesis/invalidation/monitoring schema | Review MIT public schema and adapt research fields with trdr source/time/version metadata; example sizing is not owner policy. | Priority candidate |
| [Probabilistic-ML-for-finance-and-investing](https://github.com/dkanungo/Probabilistic-ML-for-finance-and-investing) | Probabilistic evaluation/scenario references | Extract one reviewed calculation with independent expected values and frozen data. | Reference reviewed |
| [trump-code](https://github.com/sstklen/trump-code) | Optional dated event context | Read-only post adapter after source-rights and first-seen-time tests; exclude automatic rule promotion and out-of-scope markets. | Deferred |
| [stock-prediction](https://github.com/when2buy/stock-prediction) | Optional baseline model experiment | Independent walk-forward/leakage/cost evaluation before any inference adapter. | Deferred |
| [ai-hedge-fund](https://github.com/virattt/ai-hedge-fund) | Optional competing research agent | Pin interface; import cited agent outputs as proposals. Its simulated ledger is not observed brokerage paper evidence. | Candidate |
| [12-factor-agents](https://github.com/humanlayer/12-factor-agents) | Agent architecture principles | Apply typed outputs, explicit control flow and focused steps; no runtime wrapper is needed for principles. | Reference reviewed |
| [laya](https://github.com/NandhaKishorM/laya) | Optional local evidence classifier | Pin SDK and model/checkpoint license; measure Apple Silicon memory/latency and financial calibration/abstention. | Candidate |

## Architecture and integration gates

Data adapters write immutable source payloads and observations. Research adapters emit cited notes and opposing cases. Strategy adapters emit proposal-only quantities/weights translated to TradeIntent. They cannot call brokers, modify hard policy, or silently promote code. Every candidate remains subject to trdr's point-in-time availability, exact accounting, combined portfolio exposure and deterministic risk checks.

Before marking a component **integrated**, record the actual pinned revision/package, license, exact adapter entry point, dependency/permission/cost scope, input/output contract, fixture-versus-real component evidence, and failure/abstention tests. Live provider and model evidence get separate status. Installing a package, inspecting a README, referencing a design pattern, or testing a fake client is insufficient.

The next reuse slice should connect OpenBB data and one reviewed fundamental-research template first, then compare a single external strategy/research engine against the existing conformance replay. This can precede broker networking in M3. Adopting every full platform concurrently would create overlapping stores/executors and incompatible operating assumptions; it is not the proposed plan. Broader architecture replacement remains a deliberate owner choice once the trailing constraint is clarified.

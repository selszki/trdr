import { useEffect, useState } from 'react'
import './decisions.css'
import type { IdeaCard, PortfolioSnapshot, RiskDecision, RiskPolicy } from './contracts.generated'

type Sleeve = 'fundamental' | 'tactical' | 'protection'
type Idea = IdeaCard & { sleeve?: Sleeve }
type JournalEvent = {
  event_id: string; idea_id?: string; intent_id?: string; sleeve?: string; symbol?: string; kind: string; at: string
  quantity?: string; price?: string; fee?: string; slippage_cost?: string
}
type Snapshot = {
  at: string; cash: string; equity: string; exposure: string; drawdown: string
  realized_pnl: string; unrealized_pnl: string; pending_count?: number
}
type ReplayPayload = {
  demo: boolean; execution_enabled: boolean; policy_label: string; ideas: Idea[]
  decisions: RiskDecision[]; journal: JournalEvent[]
  policy?: RiskPolicy; portfolio: PortfolioSnapshot & { equity: string }; timeline: Snapshot[]; metadata: Record<string, unknown>
}
type Watch = {
  id: string; name: string; identity_status: string; instrument_id: string | null
  research_notes: unknown[]; unresolved_questions: string[]
}
type WatchlistPayload = { watch_only: boolean; companies: Watch[] }
const sleeves: Sleeve[] = ['fundamental', 'tactical', 'protection']
const sleeveNames = { fundamental: 'Fundamental', tactical: 'Tactical', protection: 'Protection' }
const sleeveDescriptions = { fundamental: 'Durable business quality', tactical: 'Hours to days', protection: 'Portfolio exposure and cash' }

function money(value: string | number | undefined) {
  const number = Number(value)
  return value === undefined || !Number.isFinite(number) ? 'Unavailable' : new Intl.NumberFormat('en-US', {
    style: 'currency', currency: 'USD', minimumFractionDigits: 2, maximumFractionDigits: 2
  }).format(number)
}
function percent(value: string | undefined) {
  return value === undefined || !Number.isFinite(Number(value)) ? 'Unavailable' : (Number(value) * 100).toFixed(2) + '%'
}
function time(value: string) {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? 'Unknown time' : new Intl.DateTimeFormat('en-GB', {
    day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone: 'UTC'
  }).format(date) + ' UTC'
}
function dataAge(decision: string, sample: string) {
  const minutes = (Date.parse(decision) - Date.parse(sample)) / 60_000
  return !Number.isFinite(minutes) || minutes < 0 ? 'Data age unavailable' : 'Data age at decision ' + Math.floor(minutes) + ' minutes'
}
function sourceUrl(value: string) {
  if (/^\/api\/v1\/sources\/\d+$/.test(value) || /^\/api\/v1\/replay\/evidence\/[a-zA-Z0-9_-]+$/.test(value)) return value
  try { const url = new URL(value); return url.protocol === 'https:' ? url.toString() : undefined } catch { return undefined }
}
function useReadOnly<T>(url: string, validate: (value: unknown) => boolean) {
  const [data, setData] = useState<T | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    setLoading(true); setError(false); setData(null)
    fetch(url, { signal: controller.signal }).then(response => {
      if (!response.ok) throw new Error('Read unavailable')
      return response.json() as Promise<unknown>
    }).then(payload => {
      if (!validate(payload)) throw new Error('Unexpected response')
      if (!controller.signal.aborted) setData(payload as T)
    }).catch(() => { if (!controller.signal.aborted) setError(true) })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [url, attempt, validate])
  return { data, loading, error, retry: () => setAttempt(value => value + 1) }
}
function isReplay(value: unknown) {
  if (!value || typeof value !== 'object') return false
  const data = value as ReplayPayload
  return data.demo === true && data.execution_enabled === false && Array.isArray(data.ideas)
    && Array.isArray(data.decisions) && Array.isArray(data.journal) && Array.isArray(data.timeline)
    && !!data.portfolio && Array.isArray(data.portfolio.positions) && !!data.metadata
    && (!data.policy || (data.policy.fixture === true && data.policy.mode === 'replay'))
    && data.ideas.every(idea => !!idea && typeof idea.thesis === 'string'
      && Array.isArray(idea.alternatives) && Array.isArray(idea.evidence)
      && idea.evidence.every(item => !!item && typeof item.source_url === 'string'))
}
function isWatchlist(value: unknown) {
  return !!value && typeof value === 'object' && (value as WatchlistPayload).watch_only === true
    && Array.isArray((value as WatchlistPayload).companies)
    && (value as WatchlistPayload).companies.every(company => !!company && typeof company.name === 'string' && Array.isArray(company.unresolved_questions))
}
function ReadState({ loading, error, retry, name }: { loading: boolean; error: boolean; retry: () => void; name: string }) {
  return <>
    {loading && <p className="message" role="status">Loading {name}…</p>}
    {error && <div className="message error" role="alert"><strong>The {name} could not load.</strong>
      <p>Check that the local API is running, then try again.</p><button type="button" onClick={retry}>Try again</button></div>}
  </>
}
function ModeBar({ watch = false }: { watch?: boolean }) {
  return <div className="decision-mode"><span className="mode-kind">{watch ? 'Watch only' : 'Synthetic replay'}</span>
    <span className="mode-disabled">Execution disabled</span></div>
}
function Stat({ label, value }: { label: string; value: string }) {
  return <div className="decision-stat"><span>{label}</span><strong>{value}</strong></div>
}
function PortfolioTimeline({ snapshots }: { snapshots: Snapshot[] }) {
  const [selectedIndex, setSelectedIndex] = useState<number | null>(null)
  if (!snapshots.length) return <section className="decision-panel"><h2>Portfolio timeline</h2><p>No replay snapshots recorded.</p></section>
  const values = snapshots.map(item => Number(item.equity))
  const numeric = values.every(Number.isFinite)
  const min = Math.min(...values), max = Math.max(...values), span = max - min || Math.max(Math.abs(max) * .05, 1)
  const index = selectedIndex === null ? snapshots.length - 1 : Math.min(selectedIndex, snapshots.length - 1)
  const selected = snapshots[index]
  const points = snapshots.map((_, i) => ({ x: snapshots.length === 1 ? 500 : 40 + i * 920 / (snapshots.length - 1), y: 170 - ((values[i] - min) / span) * 130 }))
  return <section className="decision-panel portfolio-timeline" aria-label="Portfolio timeline">
    <div className="decision-section-head"><div><h2>Portfolio timeline</h2><p>Select a point to inspect the combined portfolio.</p></div><span className="muted">Net of replay costs</span></div>
    {numeric && <div className="timeline-stage">
      <svg viewBox="0 0 1000 210" role="img" aria-label="Synthetic portfolio equity history" preserveAspectRatio="none">
        {[40, 83, 126, 170].map(y => <line key={y} x1="40" x2="960" y1={y} y2={y} className="chart-grid-line" />)}
        <polyline points={points.map(p => p.x + ',' + p.y).join(' ')} className="chart-line" />
        <line x1={points[index].x} x2={points[index].x} y1="20" y2="180" className="chart-crosshair" />
      </svg>
      <div className="timeline-points">{snapshots.map((item, i) => <button key={item.at + i} type="button"
        className={'chart-point' + (index === i ? ' active' : '')} aria-pressed={index === i}
        aria-label={'Inspect portfolio at ' + time(item.at)} onClick={() => setSelectedIndex(i)}
        style={{ left: points[i].x / 10 + '%', top: points[i].y / 210 * 100 + '%' }} />)}</div>
      <div className="chart-axis"><span>{time(snapshots[0].at)}</span><span>{time(snapshots[snapshots.length - 1].at)}</span></div>
    </div>}
    <div className="timeline-selection" role="region" aria-label="Selected portfolio snapshot">
      <p>{time(selected.at)}</p><div className="snapshot-stats">
        <Stat label="Equity" value={money(selected.equity)} /><Stat label="Cash" value={money(selected.cash)} />
        <Stat label="Drawdown" value={percent(selected.drawdown)} /><Stat label="Realized result" value={money(selected.realized_pnl)} />
        <Stat label="Unrealized result" value={money(selected.unrealized_pnl)} />
      </div>
    </div>
  </section>
}
function SelectedIdea({ idea, replay }: { idea: Idea; replay: ReplayPayload }) {
  const intent = idea.intent
  const risk = [...replay.decisions].reverse()
    .filter(decision => !!intent && decision.intent_id === intent.intent_id)
    .sort((a, b) => (Date.parse(b.evaluated_at) || 0) - (Date.parse(a.evaluated_at) || 0))[0]
  const events = replay.journal.filter(event => intent ? event.intent_id === intent.intent_id : event.idea_id === idea.idea_id)
  return <section className="decision-panel idea-detail" role="region" aria-label="Selected idea">
    <div className="decision-section-head"><h2>{intent?.instrument.symbol || 'No proposed instrument'}</h2>
      <span className={'decision-status ' + (risk?.approved ? 'status-approved' : 'status-denied')}>
        {idea.abstention_reason ? 'Abstained' : risk ? risk.approved ? 'Last replay risk approved' : 'Risk denied' : 'Not evaluated'}
      </span></div>
    <h3>Thesis</h3><p>{idea.thesis}</p>
    {risk && <p className="muted">Last risk check {time(risk.evaluated_at)}</p>}
    {intent && <div className="intent-summary"><span>Proposed action</span><strong>{intent.side === 'buy' ? 'Buy' : intent.side === 'sell' ? 'Sell' : intent.side} {intent.quantity} {intent.instrument.symbol}</strong>
      <small>Simulation only · Strategy v{intent.strategy_version}</small></div>}
    {idea.abstention_reason && <p className="risk-reason">{idea.abstention_reason}</p>}
    {risk && !risk.approved && <div className="risk-reasons"><h3>Risk reasons</h3><ul>{risk.reasons.map((reason, i) => <li key={i}>{reason.replaceAll('_', ' ')}</li>)}</ul></div>}
    <div className="case-grid"><div><h3>Opposing case</h3><p>{idea.opposing_case}</p></div><div><h3>Invalidation</h3><p>{idea.invalidation}</p></div></div>
    <div className="case-grid"><div><h3>Residual risk</h3><p>{idea.residual_risk}</p></div><div><h3>Alternatives</h3><ul>{idea.alternatives.map((item, i) => <li key={i}>{item}</li>)}</ul><p>Estimated cost {money(idea.estimated_cost)}</p></div></div>
    <div className="idea-evidence"><h3>Evidence known at the decision</h3>
      {intent && <p className="muted">Decision {time(intent.created_at)} · Data as of {time(intent.market_data_at)} · {intent.feed} · {dataAge(intent.created_at, intent.market_data_at)}</p>}
      {idea.evidence.length === 0 && <p>No supporting evidence recorded.</p>}
      {idea.evidence.map(item => {
        const href = sourceUrl(item.source_url)
        return <article key={item.evidence_id} className="decision-evidence"><span className={'evidence-label label-' + item.label}>{item.label}</span><p>{item.claim}</p>
          <div className="evidence-times"><span>Available {time(item.available_at)}</span><span>{item.published_at ? 'Published ' + time(item.published_at) : 'Publication time not recorded'}</span></div>
          {href ? <a href={href} target="_blank" rel="noopener noreferrer">Inspect evidence source</a> : <span className="source-missing">Source link unavailable</span>}
          <details><summary>Provenance</summary><dl><dt>Source hash</dt><dd>{item.source_hash}</dd><dt>Ingested</dt><dd>{time(item.ingested_at)}</dd></dl></details>
        </article>
      })}
    </div>
    <div className="idea-outcome"><h3>Subsequent replay outcome</h3>{events.length ? <ul>{events.map(event => <li key={event.event_id}>
      <span>{event.kind.replaceAll('_', ' ')}</span><span>{time(event.at)}{event.price ? ' · ' + money(event.price) + ' per unit' : ''}{event.fee ? ' · fee ' + money(event.fee) : ''}</span>
    </li>)}</ul> : <p>No subsequent event recorded for this idea.</p>}</div>
  </section>
}

export function DecisionWorkspace() {
  const { data, loading, error, retry } = useReadOnly<ReplayPayload>('/api/v1/replay', isReplay)
  const [sleeve, setSleeve] = useState<Sleeve>('fundamental')
  const [ideaId, setIdeaId] = useState<string | null>(null)
  const ideas = data?.ideas.filter(idea => (idea.sleeve || idea.intent?.sleeve) === sleeve) || []
  const selected = ideas.find(idea => idea.idea_id === ideaId) || ideas[0]
  const grossExposure = data?.portfolio.positions.reduce((sum, position) => sum + Math.abs(Number(position.quantity) * Number(position.market_price)), 0)
  const final = data?.timeline[data.timeline.length - 1]
  return <div className="decision-workspace"><div className="workspace-heading"><h1>Decisions</h1><ModeBar /></div>
    <ReadState loading={loading} error={error} retry={retry} name="replay" />
    {data && <>
      <section className="decision-panel portfolio-overview" role="region" aria-label="Portfolio and risk">
        <div className="decision-section-head"><h2>Portfolio and risk</h2><span className="muted">{time(data.portfolio.as_of)}</span></div>
        <div className="portfolio-stats"><Stat label="Portfolio equity" value={money(data.portfolio.equity)} />
          <Stat label="Cash" value={money(data.portfolio.cash)} /><Stat label="Gross exposure" value={money(grossExposure)} />
          <Stat label="Current drawdown" value={percent(final?.drawdown)} /></div>
        <div className="risk-summary"><span className="fixture-policy">{data.policy_label}</span>
          <span>{data.decisions.filter(decision => !decision.approved).length} risk denials</span><span>{data.portfolio.positions.length} positions</span><span>{final?.pending_count ?? 0} pending proposals</span>
          <span>Owner limits pending</span></div>
        {data.policy && <details className="position-drawer fixture-limits"><summary>Fixture risk limits</summary><div className="snapshot-stats">
          <Stat label="Maximum order" value={money(data.policy.max_order_notional)} />
          <Stat label="Maximum position" value={percent(data.policy.max_position_fraction)} />
          <Stat label="Minimum cash" value={percent(data.policy.min_cash_fraction)} />
          <Stat label="Daily loss limit" value={percent(data.policy.max_daily_loss_fraction)} />
          <Stat label="Drawdown limit" value={percent(data.policy.max_drawdown_fraction)} />
        </div><p className="muted">Synthetic test configuration. Owner-approved paper and live limits are not set.</p></details>}
        {data.portfolio.positions.length > 0 && <details className="position-drawer"><summary>Positions</summary><div className="position-table"><div className="position-row position-labels"><span>Instrument</span><span>Quantity</span><span>Market value</span><span>Cost per unit</span></div>
          {data.portfolio.positions.map((position, i) => <div className="position-row" key={position.instrument.symbol + i}><strong>{position.instrument.symbol}</strong><span>{position.quantity}</span><span>{money(Number(position.quantity) * Number(position.market_price))}</span><span>{money(position.cost_basis)}</span></div>)}
        </div></details>}
      </section>
      <div className="sleeve-controls" aria-label="Idea sleeves">{sleeves.map(option => <button type="button" key={option} aria-pressed={sleeve === option}
        aria-label={sleeveNames[option]} onClick={() => { setSleeve(option); setIdeaId(null) }}><strong>{sleeveNames[option]}</strong><span>{sleeveDescriptions[option]}</span>
        <small>{data.ideas.filter(idea => (idea.sleeve || idea.intent?.sleeve) === option).length} ideas</small></button>)}</div>
      {ideas.length > 1 && <div className="idea-picker" aria-label="Select idea">{ideas.map((idea, i) => <button type="button" key={idea.idea_id} aria-pressed={selected?.idea_id === idea.idea_id}
        onClick={() => setIdeaId(idea.idea_id)}>{idea.intent?.instrument.symbol || 'Abstention'} · {i + 1}</button>)}</div>}
      {selected ? <SelectedIdea idea={selected} replay={data} /> : <section className="decision-panel"><h2>{sleeveNames[sleeve]}</h2><p>No ideas recorded for this sleeve.</p></section>}
      <PortfolioTimeline snapshots={data.timeline} />
      <section className="decision-panel journal-panel" aria-label="Decision journal"><div className="decision-section-head"><h2>Decision journal</h2><span className="muted">{data.journal.length} replay events</span></div>
        <div className="journal-list">{data.journal.map(event => <div className="journal-row" key={event.event_id}><time>{time(event.at)}</time><span>{event.sleeve || 'Portfolio'}</span><strong>{event.symbol || 'Cash'}</strong><span>{event.kind.replaceAll('_', ' ')}</span><span>{event.quantity ? event.quantity + ' units' : ''}{event.price ? ' / ' + money(event.price) : ''}</span></div>)}</div>
        {!data.journal.length && <p>No replay events recorded.</p>}
      </section>
      <details className="replay-provenance"><summary>Replay reproducibility and costs</summary><dl>{Object.entries(data.metadata).map(([key, value]) => <div key={key}><dt>{key.replaceAll('_', ' ')}</dt><dd>{typeof value === 'object' ? JSON.stringify(value) : String(value)}</dd></div>)}</dl><p>Synthetic fixtures do not establish investment performance.</p></details>
    </>}
  </div>
}
export function WatchlistWorkspace() {
  const { data, loading, error, retry } = useReadOnly<WatchlistPayload>('/api/v1/watchlist', isWatchlist)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const selected = data?.companies.find(company => company.id === selectedId) || data?.companies[0]
  return <div className="decision-workspace"><div className="workspace-heading"><h1>Long-term watchlist</h1><ModeBar watch /></div>
    <p className="watch-intro">Company watches for future sourced research. Identity, financial evidence and investment access need verification.</p>
    <ReadState loading={loading} error={error} retry={retry} name="watchlist" />
    {data && <div className="watch-layout"><section className="decision-panel watch-companies" aria-label="Watched companies"><div className="decision-section-head"><h2>Companies</h2><span className="muted">{data.companies.length} watching</span></div>
      <div className="watch-buttons">{data.companies.map(company => <button type="button" key={company.id} aria-pressed={selected?.id === company.id} onClick={() => setSelectedId(company.id)}>{company.name}</button>)}</div>
    </section>{selected && <section className="decision-panel watch-detail" role="region" aria-label="Selected company watch"><h2>{selected.name}</h2>
      <p className="decision-status status-denied">{selected.identity_status === 'unverified' ? 'Identity pending' : selected.identity_status}</p>
      <h3>Research</h3><p>No verified research yet.</p><p>Financial quality, progress, valuation and the strongest opposing case will be assessed from verified sources.</p>
      <h3>Open questions</h3><ul>{selected.unresolved_questions.map((question, i) => <li key={i}>{question}</li>)}</ul>
      <div className="watch-boundary">Research watch only. No investment recommendation or tradable instrument has been assigned.</div>
    </section>}</div>}
  </div>
}

import { FormEvent, useEffect, useState } from 'react'
import { DecisionWorkspace, WatchlistWorkspace } from './DecisionWorkspace'
import { OperationsWorkspace } from './OperationsWorkspace'

type Observation = {
  metric: string
  value: string
  unit: string
  period_end: string
  available_at: string
  published_at: string | null
  source_url: string
  label: 'fact' | 'estimate' | 'hypothesis'
  provider?: string
}

type Overview = {
  as_of: string
  demo: boolean
  company: { symbol: string; name: string; observations: Observation[] }
  macro: { series_id: string; name: string; observations: Observation[] }
}

const initialUtc = () => new Date().toISOString().slice(0, 16)

function formatDateTime(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return 'Unknown time'
  return new Intl.DateTimeFormat('en-GB', {
    day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit',
    hourCycle: 'h23', timeZone: 'UTC'
  }).format(date) + ' UTC'
}

function formatValue(value: string, unit: string): string {
  const numeric = Number(value)
  if (!Number.isFinite(numeric) || value.trim() === '') return 'Unknown value'
  if (unit === 'USD') {
    return new Intl.NumberFormat('en-US', {
      style: 'currency', currency: 'USD', notation: 'compact', minimumFractionDigits: 0,
      maximumFractionDigits: 2
    }).format(numeric)
  }
  if (unit === '%' || unit === 'PCT') {
    return new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 }).format(numeric) + '%'
  }
  return new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 }).format(numeric) + ' ' + unit
}

function ageAtSnapshot(asOf: string, periodEnd: string): string {
  const then = Date.parse(periodEnd + 'T00:00:00Z')
  const now = Date.parse(asOf)
  if (Number.isNaN(then) || Number.isNaN(now)) return 'Period age unknown'
  const days = Math.max(0, Math.floor((now - then) / 86_400_000))
  return 'Age at snapshot: ' + days + (days === 1 ? ' day' : ' days')
}

function safeSourceUrl(value: string): string | undefined {
  if (/^\/api\/v1\/sources\/\d+$/.test(value)) return value
  try {
    const url = new URL(value)
    return url.protocol === 'https:' ? url.toString() : undefined
  } catch {
    return undefined
  }
}

function SourceLink({ sourceUrl }: { sourceUrl: string }) {
  const safe = safeSourceUrl(sourceUrl)
  if (!safe) return <span className="source-missing">Source link unavailable</span>
  const local = safe.startsWith('/api/')
  return <a className="source-link" href={safe} target="_blank" rel="noopener noreferrer"
    aria-label={local ? 'Inspect source record' : 'View original source'}>
    {local ? 'Inspect source record' : 'View original source'} <span aria-hidden="true">↗</span>
  </a>
}

type ChartPoint = { observation: Observation; x: number; y: number }

function EvidencePanel({
  kind, name, code, description, observations, asOf
}: {
  kind: 'company' | 'macro'
  name: string
  code: string
  description: string
  observations: Observation[]
  asOf: string
}) {
  const metrics = [...new Set(observations.map((observation) => observation.metric))]
  const [metric, setMetric] = useState(metrics[0] || '')
  const [selectedPeriod, setSelectedPeriod] = useState<string | null>(null)
  const series = observations
    .filter((observation) => observation.metric === metric)
    .sort((a, b) => a.period_end.localeCompare(b.period_end))
  const selected = series.find((observation) => observation.period_end === selectedPeriod) || series[series.length - 1]
  const values = series.map((observation) => Number(observation.value))
  const numeric = values.every(Number.isFinite)
  const rawMin = numeric ? Math.min(...values) : 0
  const rawMax = numeric ? Math.max(...values) : 0
  const padding = rawMax === rawMin ? Math.max(Math.abs(rawMax) * 0.1, 1) : (rawMax - rawMin) * 0.12
  const min = rawMin - padding
  const max = rawMax + padding
  const points: ChartPoint[] = numeric ? series.map((observation, index) => ({
    observation,
    x: series.length === 1 ? 300 : 40 + index * 520 / (series.length - 1),
    y: 170 - (Number(observation.value) - min) * 130 / (max - min)
  })) : []
  const polyline = points.map((point) => point.x + ',' + point.y).join(' ')
  const area = points.length > 1
    ? '40,180 ' + polyline + ' 560,180'
    : ''
  const panelLabel = kind === 'company' ? 'Company observations' : 'Macro observations'
  const selectedLabel = kind === 'company' ? 'Selected company evidence' : 'Selected macro evidence'

  return <section className={'research-panel ' + kind + '-panel'} aria-label={panelLabel}>
    <div className="panel-header">
      <div>
        <p className="panel-type">{kind === 'company' ? 'Company evidence' : 'Macro context'}</p>
        <h2>{name}</h2>
      </div>
      <span className="ticker">{code}</span>
    </div>
    <p className="panel-description">{description}</p>

    {metrics.length > 1 && <div className="metric-switch" aria-label={kind + ' metric'}>
      {metrics.map((option) => <button key={option} type="button" aria-pressed={option === metric}
        onClick={() => { setMetric(option); setSelectedPeriod(null) }}>{option}</button>)}
    </div>}

    {selected && numeric ? <>
      <div className="chart-heading">
        <div>
          <span className="micro-label">{metric} / selected period</span>
          <strong>{formatValue(selected.value, selected.unit)}</strong>
        </div>
        <span className="chart-period">{selected.period_end}</span>
      </div>
      <div className="chart-stage">
        <svg className="chart-visual" role="img" aria-label={metric + ' history'} viewBox="0 0 600 220"
          preserveAspectRatio="none">
          <defs>
            <linearGradient id={kind + '-area'} x1="0" x2="0" y1="0" y2="1">
              <stop offset="0%" stopColor={kind === 'company' ? '#4fd8ff' : '#3fffa8'} stopOpacity=".21" />
              <stop offset="100%" stopColor={kind === 'company' ? '#4fd8ff' : '#3fffa8'} stopOpacity="0" />
            </linearGradient>
          </defs>
          {[40, 83, 126, 170].map((line) =>
            <line key={line} className="chart-grid-line" x1="40" x2="560" y1={line} y2={line} />
          )}
          {area && <polygon className="chart-area" points={area} fill={'url(#' + kind + '-area)'} />}
          {points.length > 1 && <polyline className="chart-line" points={polyline} />}
          {points.filter((point) => point.observation.period_end === selected.period_end).map((point) =>
            <line key={point.observation.period_end} className="chart-crosshair"
              x1={point.x} x2={point.x} y1="28" y2="180" />
          )}
        </svg>
        <div className="chart-points">
          {points.map((point) => <button key={point.observation.period_end} type="button"
            className={'chart-point' + (point.observation.period_end === selected.period_end ? ' active' : '')}
            style={{ left: (point.x / 600 * 100) + '%', top: (point.y / 220 * 100) + '%' }}
            aria-label={'Select ' + metric + ', period ended ' + point.observation.period_end}
            aria-pressed={point.observation.period_end === selected.period_end}
            onClick={() => setSelectedPeriod(point.observation.period_end)} />)}
        </div>
        <div className="chart-axis">
          <span>{series[0].period_end}</span>
          <span>{series[series.length - 1].period_end}</span>
        </div>
      </div>
      <p className="chart-range">Series range {formatValue(String(rawMin), selected.unit)}–{formatValue(String(rawMax), selected.unit)} · {series.length} observations</p>
      <div className="selected-evidence" role="region" aria-label={selectedLabel}>
        <div className="evidence-topline">
          <span className={'evidence-label label-' + selected.label}>
            {selected.label.charAt(0).toUpperCase() + selected.label.slice(1)}
          </span>
          <span>{selected.period_end}</span>
        </div>
        <div className="evidence-figure">
          <span>{selected.metric}</span>
          <strong>{formatValue(selected.value, selected.unit)}</strong>
        </div>
        <div className="evidence-times">
          <span>Available {formatDateTime(selected.available_at)}</span>
          <span>{selected.published_at ? 'Published ' + formatDateTime(selected.published_at) : 'Publication time not recorded'}</span>
          <span>{ageAtSnapshot(asOf, selected.period_end)}</span>
        </div>
        <SourceLink sourceUrl={selected.source_url} />
      </div>
      <details className="evidence-drawer">
        <summary>All source records <span>{series.length}</span></summary>
        <div className="ledger-rows">
          {series.map((observation) => <div className="ledger-row" key={observation.period_end + observation.metric}>
            <span>{observation.period_end}</span>
            <span>{formatValue(observation.value, observation.unit)}</span>
            <SourceLink sourceUrl={observation.source_url} />
          </div>)}
        </div>
      </details>
    </> : <p className="empty-state">No observations were available by this time.</p>}
  </section>
}

export default function App() {
  const [workspace, setWorkspace] = useState<'research' | 'decisions' | 'watchlist' | 'operations'>('research')
  const [selectedUtc, setSelectedUtc] = useState(initialUtc)
  const [requestedAsOf, setRequestedAsOf] = useState(() => initialUtc() + ':00Z')
  const [retryCount, setRetryCount] = useState(0)
  const [overview, setOverview] = useState<Overview | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    setError(false)
    setOverview(null)

    fetch('/api/v1/overview?as_of=' + encodeURIComponent(requestedAsOf), { signal: controller.signal })
      .then((response) => {
        if (!response.ok) throw new Error('Overview unavailable')
        return response.json() as Promise<Overview>
      })
      .then((data) => setOverview(data))
      .catch((caught: unknown) => {
        if (caught instanceof Error && caught.name === 'AbortError') return
        setError(true)
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })

    return () => controller.abort()
  }, [requestedAsOf, retryCount])

  function showSnapshot(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (selectedUtc) setRequestedAsOf(selectedUtc + ':00Z')
  }

  return <div className="app-shell">
    <div className="ambient-grid" aria-hidden="true" />
    <header className="masthead">
      <div className="brand">
        <span className="brand-core" aria-hidden="true"><i /><b /></span>
        <div><strong>trdr</strong><small>Local research</small></div>
      </div>
      <div className="masthead-right">
        <span className="status-lamp" aria-hidden="true" />
        <span>{workspace === 'research' ? 'Research active' : workspace === 'decisions' ? 'Replay active' : workspace === 'operations' ? 'Operations' : 'Watch only'}</span>
        <span className="header-divider" />
        <span className="offline-status">Execution offline</span>
      </div>
    </header>

    <main className="page">
      <nav className="workspace-nav" aria-label="Workspace">
        {(['research', 'decisions', 'watchlist', 'operations'] as const).map(option => <button type="button" key={option}
          aria-current={workspace === option ? 'page' : undefined} onClick={() => setWorkspace(option)}>
          {option === 'research' ? 'Research' : option === 'decisions' ? 'Decisions' : option === 'operations' ? 'Operations' : 'Watchlist'}
        </button>)}
      </nav>
      {workspace === 'decisions' && <DecisionWorkspace />}
      {workspace === 'watchlist' && <WatchlistWorkspace />}
      {workspace === 'operations' && <OperationsWorkspace />}
      <div hidden={workspace !== 'research'}>
      <div className="intro">
        <div className="intro-copy-block">
          <h1>Research</h1>
        </div>
        <form className="snapshot-form" onSubmit={showSnapshot}>
          <label htmlFor="as-of">Known by (UTC)</label>
          <div className="snapshot-controls">
            <input id="as-of" type="datetime-local" value={selectedUtc}
              onChange={(event) => setSelectedUtc(event.target.value)} required />
            <button type="submit">Show snapshot <span aria-hidden="true">↗</span></button>
          </div>
        </form>
      </div>

      {loading && <p className="message" role="status">Loading the research snapshot…</p>}
      {error && <div className="message error" role="alert">
        <strong>The research overview could not load.</strong>
        <p>Check that the local API is running, then try again.</p>
        <button type="button" onClick={() => setRetryCount((count) => count + 1)}>Try again</button>
      </div>}

      {overview && <>
        <div className="snapshot-banner">
          <div className="snapshot-time"><span className="snapshot-dot" aria-hidden="true" />
            <span>Snapshot as of</span> <strong>{formatDateTime(overview.as_of)}</strong>
          </div>
          <div className="snapshot-modes">
            {overview.demo && <span className="demo-badge">Demo data</span>}
            <span className="read-only-badge">Read only</span>
          </div>
        </div>
        <div className="research-grid">
          <EvidencePanel key={'company-' + overview.as_of} kind="company"
            name={overview.company.name} code={overview.company.symbol}
            description="Company observations with their recorded availability and source."
            observations={overview.company.observations} asOf={overview.as_of} />
          <EvidencePanel key={'macro-' + overview.as_of} kind="macro"
            name={overview.macro.name} code={overview.macro.series_id}
            description="Macro observations and revisions visible at this snapshot."
            observations={overview.macro.observations} asOf={overview.as_of} />
        </div>
      </>}
      </div>
    </main>
  </div>
}

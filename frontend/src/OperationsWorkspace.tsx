import { FormEvent, useEffect, useState } from 'react'
import './operations.css'

type Health = { status: string; database: string }
type Status = {
  kill_switch: boolean
  open_orders: number
  open_incidents: number
  fills: number
}
type Order = {
  order_id: string
  symbol: string
  side: string
  quantity: string
  status: string
  filled_quantity: string
  average_price: string | null
  created_at: string
}
type Incident = {
  incident_id: string
  kind: string
  severity: string
  detail: unknown
  created_at: string
}
type Costs = {
  since: string
  until: string
  fill_count: number
  notional: string
  fees: string
  slippage: string
  by_instrument: Record<string, string>
}
type AttributionRow = {
  sleeve: string
  horizon: string
  fill_count: number
  notional: string
  fees: string
  slippage: string
}
type KnowledgeNote = {
  note_id: string
  instrument_id: string | null
  topic: string
  label: string
  evidence_ids: string[]
  payload_hash: string
  available_at: string
}
type KnowledgeSummary = {
  hypotheses: Record<string, number>
  experiments: Record<string, number>
  notes: number
  calibration_rows: number
  best_brier: string | null
  latest_note_at: string | null
}
type SearchNote = KnowledgeNote & { body: string; similarity: number }
type Operations = {
  health: Health
  status: Status
  orders: Order[]
  incidents: Incident[]
  costs: Costs
  attribution: AttributionRow[]
  notes: KnowledgeNote[]
  knowledge: KnowledgeSummary
}

function time(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return 'Unknown time'
  return (
    new Intl.DateTimeFormat('en-GB', {
      day: 'numeric',
      month: 'short',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      hourCycle: 'h23',
      timeZone: 'UTC',
    }).format(date) + ' UTC'
  )
}

function money(value: string): string {
  const number = Number(value)
  if (!Number.isFinite(number)) return 'Unavailable'
  return new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency: 'USD',
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(number)
}

function useOperations(refresh: number) {
  const [data, setData] = useState<Operations | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    setError(false)
    const now = new Date()
    const since = new Date(now.getTime() - 86_400_000)
    const window =
      'since=' +
      encodeURIComponent(since.toISOString()) +
      '&until=' +
      encodeURIComponent(now.toISOString())
    const urls = [
      '/healthz',
      '/api/v1/status',
      '/api/v1/orders?limit=50',
      '/api/v1/incidents?limit=50',
      '/api/v1/costs?' + window,
      '/api/v1/attribution?' + window,
      '/api/v1/knowledge/notes?limit=20',
      '/api/v1/knowledge/report',
    ]
    Promise.all(urls.map((url) => fetch(url, { signal: controller.signal })))
      .then((responses) => {
        if (responses.some((response) => !response.ok)) {
          throw new Error('Operations unavailable')
        }
        return Promise.all(responses.map((response) => response.json()))
      })
      .then(
        ([health, status, orders, incidents, costs, attribution, notes, report]) => {
          if (controller.signal.aborted) return
          setData({
            health: health as Health,
            status: status as Status,
            orders: (orders as { orders: Order[] }).orders,
            incidents: (incidents as { incidents: Incident[] }).incidents,
            costs: costs as Costs,
            attribution: (attribution as { rows: AttributionRow[] }).rows,
            notes: (notes as { notes: KnowledgeNote[] }).notes,
            knowledge: report as KnowledgeSummary,
          })
        },
      )
      .catch((caught: unknown) => {
        if (caught instanceof Error && caught.name === 'AbortError') return
        if (!controller.signal.aborted) setError(true)
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => controller.abort()
  }, [refresh])

  return { data, loading, error }
}

function Badge({ ok, children }: { ok: boolean; children: string }) {
  return (
    <span className={'decision-status ' + (ok ? 'status-approved' : 'status-denied')}>
      {children}
    </span>
  )
}

export function OperationsWorkspace() {
  const [refresh, setRefresh] = useState(0)
  const { data, loading, error } = useOperations(refresh)
  const [query, setQuery] = useState('')
  const [results, setResults] = useState<SearchNote[]>([])
  const [searching, setSearching] = useState(false)
  const [searchError, setSearchError] = useState(false)

  async function searchKnowledge(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const value = query.trim()
    if (!value) return
    setSearching(true)
    setSearchError(false)
    try {
      const response = await fetch(
        '/api/v1/knowledge/search?q=' +
          encodeURIComponent(value) +
          '&limit=10',
      )
      if (!response.ok) throw new Error('Search unavailable')
      const body = (await response.json()) as { notes: SearchNote[] }
      setResults(body.notes)
    } catch {
      setSearchError(true)
      setResults([])
    } finally {
      setSearching(false)
    }
  }

  return (
    <div className="decision-workspace">
      <div className="workspace-heading">
        <h1>Operations</h1>
        <div className="decision-mode">
          <span className="mode-kind">Read only</span>
          <span className="mode-disabled">Execution state shown</span>
        </div>
      </div>
      <button
        type="button"
        className="ops-refresh"
        onClick={() => setRefresh((value) => value + 1)}
      >
        Refresh
      </button>

      {loading && (
        <p className="message" role="status">
          Loading operations…
        </p>
      )}
      {error && (
        <div className="message error" role="alert">
          <strong>The operations view could not load.</strong>
          <p>Check that the local API and database are running.</p>
          <button type="button" onClick={() => setRefresh((value) => value + 1)}>
            Try again
          </button>
        </div>
      )}

      {data && (
        <>
          <section
            className="ops-summary"
            role="region"
            aria-label="Operational status"
          >
            <article className="ops-card">
              <span>API</span>
              <strong>{data.health.status}</strong>
              <Badge ok={data.health.status === 'ok'}>
                {data.health.database}
              </Badge>
            </article>
            <article className="ops-card">
              <span>Kill switch</span>
              <strong>{data.status.kill_switch ? 'Engaged' : 'Normal'}</strong>
              <Badge ok={!data.status.kill_switch}>
                {data.status.kill_switch ? 'Orders blocked' : 'Orders allowed'}
              </Badge>
            </article>
            <article className="ops-card">
              <span>Open orders</span>
              <strong>{data.status.open_orders}</strong>
              <small>{data.status.fills} fills recorded</small>
            </article>
            <article className="ops-card">
              <span>Open incidents</span>
              <strong>{data.status.open_incidents}</strong>
              <small>Reconciliation and drift</small>
            </article>
            <article className="ops-card">
              <span>Knowledge notes</span>
              <strong>{data.knowledge.notes}</strong>
              <small>
                {data.knowledge.calibration_rows} calibration rows
                {data.knowledge.best_brier
                  ? ' · best Brier ' + data.knowledge.best_brier
                  : ''}
              </small>
            </article>
          </section>

          <section className="decision-panel" aria-label="Orders">
            <div className="decision-section-head">
              <h2>Orders</h2>
              <span className="muted">{data.orders.length} recent</span>
            </div>
            {data.orders.length === 0 ? (
              <p className="ops-empty">No orders recorded.</p>
            ) : (
              <div className="ops-table">
                <div className="ops-row ops-labels">
                  <span>Symbol</span>
                  <span>Side</span>
                  <span>Quantity</span>
                  <span>Filled</span>
                  <span>Average</span>
                  <span>Status</span>
                  <span>Created</span>
                </div>
                {data.orders.map((order) => (
                  <div className="ops-row" key={order.order_id}>
                    <strong>{order.symbol}</strong>
                    <span>{order.side}</span>
                    <span>{order.quantity}</span>
                    <span>{order.filled_quantity}</span>
                    <span>
                      {order.average_price === null
                        ? '—'
                        : money(order.average_price)}
                    </span>
                    <span>{order.status.replaceAll('_', ' ')}</span>
                    <time>{time(order.created_at)}</time>
                  </div>
                ))}
              </div>
            )}
          </section>

          <section className="decision-panel" aria-label="Incidents">
            <div className="decision-section-head">
              <h2>Incidents</h2>
              <span className="muted">{data.incidents.length} recent</span>
            </div>
            {data.incidents.length === 0 ? (
              <p className="ops-empty">No incidents recorded.</p>
            ) : (
              <ul className="ops-incidents">
                {data.incidents.map((incident) => (
                  <li key={incident.incident_id}>
                    <div>
                      <Badge ok={incident.severity !== 'critical'}>
                        {incident.severity}
                      </Badge>
                      <strong>{incident.kind.replaceAll('_', ' ')}</strong>
                    </div>
                    <time>{time(incident.created_at)}</time>
                    <p>{JSON.stringify(incident.detail)}</p>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="decision-panel" aria-label="Costs">
            <div className="decision-section-head">
              <h2>Costs</h2>
              <span className="muted">
                {time(data.costs.since)} – {time(data.costs.until)}
              </span>
            </div>
            <div className="ops-summary">
              <article className="ops-card">
                <span>Fills</span>
                <strong>{data.costs.fill_count}</strong>
              </article>
              <article className="ops-card">
                <span>Notional</span>
                <strong>{money(data.costs.notional)}</strong>
              </article>
              <article className="ops-card">
                <span>Fees</span>
                <strong>{money(data.costs.fees)}</strong>
              </article>
              <article className="ops-card">
                <span>Slippage</span>
                <strong>{money(data.costs.slippage)}</strong>
              </article>
            </div>
            {Object.keys(data.costs.by_instrument).length > 0 && (
              <div className="ops-table">
                <div className="ops-row ops-labels ops-cost-row">
                  <span>Instrument</span>
                  <span>Notional</span>
                </div>
                {Object.entries(data.costs.by_instrument).map(
                  ([instrument, notional]) => (
                    <div
                      className="ops-row ops-cost-row"
                      key={instrument}
                    >
                      <strong>{instrument}</strong>
                      <span>{money(notional)}</span>
                    </div>
                  ),
                )}
              </div>
            )}
          </section>

          <section className="decision-panel" aria-label="Attribution">
            <div className="decision-section-head">
              <h2>Attribution</h2>
              <span className="muted">Net of costs</span>
            </div>
            {data.attribution.length === 0 ? (
              <p className="ops-empty">No fills in the window.</p>
            ) : (
              <div className="ops-table">
                <div className="ops-row ops-attribution-row ops-labels">
                  <span>Sleeve</span>
                  <span>Horizon</span>
                  <span>Fills</span>
                  <span>Notional</span>
                  <span>Fees</span>
                  <span>Slippage</span>
                </div>
                {data.attribution.map((row) => (
                  <div
                    className="ops-row ops-attribution-row"
                    key={row.sleeve + row.horizon}
                  >
                    <strong>{row.sleeve}</strong>
                    <span>{row.horizon}</span>
                    <span>{row.fill_count}</span>
                    <span>{money(row.notional)}</span>
                    <span>{money(row.fees)}</span>
                    <span>{money(row.slippage)}</span>
                  </div>
                ))}
              </div>
            )}
          </section>

          <section className="decision-panel" aria-label="Knowledge">
            <div className="decision-section-head">
              <h2>Knowledge</h2>
              <span className="muted">{data.notes.length} recent notes</span>
            </div>
            <form className="ops-search" onSubmit={searchKnowledge}>
              <input
                aria-label="Search knowledge"
                placeholder="Search knowledge…"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
              />
              <button type="submit" disabled={searching}>
                {searching ? 'Searching…' : 'Search'}
              </button>
            </form>
            {searchError && (
              <p className="ops-empty">Knowledge search is unavailable.</p>
            )}
            {results.length > 0 && (
              <ul className="ops-notes ops-search-results">
                {results.map((note) => (
                  <li key={note.note_id}>
                    <div>
                      <Badge ok={note.label === 'fact'}>{note.label}</Badge>
                      <strong>{note.topic}</strong>
                    </div>
                    <time>{(note.similarity * 100).toFixed(0)}% match</time>
                    <p>{note.body}</p>
                  </li>
                ))}
              </ul>
            )}
            {data.notes.length === 0 ? (
              <p className="ops-empty">No knowledge notes recorded.</p>
            ) : (
              <ul className="ops-notes">
                {data.notes.map((note) => (
                  <li key={note.note_id}>
                    <div>
                      <Badge ok={note.label === 'fact'}>{note.label}</Badge>
                      <strong>{note.topic}</strong>
                    </div>
                    <time>{time(note.available_at)}</time>
                    <p>
                      {note.instrument_id ?? 'Macro'} ·{' '}
                      {note.evidence_ids.length} evidence ·{' '}
                      {note.payload_hash.slice(0, 12)}…
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </>
      )}
    </div>
  )
}

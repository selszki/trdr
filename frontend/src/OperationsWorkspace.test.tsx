import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { OperationsWorkspace } from './OperationsWorkspace'

const order = {
  order_id: 'o1',
  client_order_id: 'trdr-1',
  instrument_id: 'AAPL',
  symbol: 'AAPL',
  side: 'buy',
  quantity: '2',
  status: 'acknowledged',
  filled_quantity: '0',
  average_price: null,
  created_at: '2026-01-05T15:00:00Z',
  updated_at: '2026-01-05T15:00:00Z',
}

const incident = {
  incident_id: 'inc-1',
  kind: 'reconciliation_drift',
  severity: 'critical',
  detail: { drift: ['ghost-1'] },
  created_at: '2026-01-05T15:00:00Z',
  resolved_at: null,
}

const costs = {
  since: '2026-01-04T15:00:00Z',
  until: '2026-01-05T15:00:00Z',
  fill_count: 1,
  notional: '200',
  fees: '0.5',
  slippage: '0.25',
  by_instrument: { AAPL: '200' },
}

const attribution = {
  since: '2026-01-04T15:00:00Z',
  until: '2026-01-05T15:00:00Z',
  rows: [
    {
      sleeve: 'tactical',
      horizon: 'swing',
      fill_count: 1,
      notional: '200',
      fees: '0.5',
      slippage: '0.25',
    },
  ],
}

const notes = {
  notes: [
    {
      note_id: 'n1',
      instrument_id: 'AAPL',
      topic: 'AAPL demand',
      label: 'fact',
      evidence_ids: ['e1'],
      payload_hash: 'a'.repeat(64),
      available_at: '2026-01-05T15:00:00Z',
    },
  ],
}

const knowledgeReport = {
  hypotheses: { open: 1 },
  experiments: {},
  notes: 1,
  calibration_rows: 0,
  best_brier: null,
  latest_note_at: '2026-01-05T15:00:00Z',
}

const searchPayload = {
  query: 'AAPL',
  notes: [
    {
      note_id: 's1',
      instrument_id: 'AAPL',
      topic: 'Search hit',
      label: 'fact',
      body: 'Grounded demand signal',
      evidence_ids: ['e1'],
      payload_hash: 'b'.repeat(64),
      available_at: '2026-01-05T15:00:00Z',
      similarity: 0.98,
    },
  ],
}

function payloadFor(url: string) {
  if (url === '/healthz') return { status: 'ok', database: 'ok' }
  if (url === '/api/v1/status') {
    return { kill_switch: false, open_orders: 1, open_incidents: 1, fills: 1 }
  }
  if (url.startsWith('/api/v1/orders')) return { orders: [order] }
  if (url.startsWith('/api/v1/incidents')) return { incidents: [incident] }
  if (url.startsWith('/api/v1/costs')) return costs
  if (url.startsWith('/api/v1/attribution')) return attribution
  if (url.startsWith('/api/v1/knowledge/notes')) return notes
  if (url === '/api/v1/knowledge/report') return knowledgeReport
  if (url.startsWith('/api/v1/knowledge/search')) return searchPayload
  throw new Error('Unexpected URL ' + url)
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('operations workspace', () => {
  it('shows health, orders, incidents and costs', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: string | URL | Request) => {
        const url = String(input)
        return new Response(JSON.stringify(payloadFor(url)), { status: 200 })
      }),
    )
    render(<OperationsWorkspace />)

    const status = await screen.findByRole('region', { name: 'Operational status' })
    expect(within(status).getByText('Normal')).toBeInTheDocument()
    expect(within(status).getByText('Orders allowed')).toBeInTheDocument()

    const orders = screen.getByRole('region', { name: 'Orders' })
    expect(within(orders).getByText('AAPL')).toBeInTheDocument()
    expect(within(orders).getByText('acknowledged')).toBeInTheDocument()

    const incidents = screen.getByRole('region', { name: 'Incidents' })
    expect(within(incidents).getByText('reconciliation drift')).toBeInTheDocument()
    expect(within(incidents).getByText('critical')).toBeInTheDocument()

    const costsRegion = screen.getByRole('region', { name: 'Costs' })
    expect(within(costsRegion).getAllByText('$200.00').length).toBeGreaterThan(0)
    expect(within(costsRegion).getByText('$0.50')).toBeInTheDocument()

    const attributionRegion = screen.getByRole('region', { name: 'Attribution' })
    expect(within(attributionRegion).getByText('tactical')).toBeInTheDocument()
    expect(within(attributionRegion).getByText('swing')).toBeInTheDocument()

    const knowledgeRegion = screen.getByRole('region', { name: 'Knowledge' })
    expect(within(knowledgeRegion).getByText('AAPL demand')).toBeInTheDocument()
    expect(within(knowledgeRegion).getByText('fact')).toBeInTheDocument()

    expect(screen.getByText('Knowledge notes')).toBeInTheDocument()
    expect(screen.getByText(/0 calibration rows/)).toBeInTheDocument()
  })

  it('searches the knowledge base', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: string | URL | Request) => {
        const url = String(input)
        const payload = url.startsWith('/api/v1/knowledge/search')
          ? searchPayload
          : payloadFor(url)
        return new Response(JSON.stringify(payload), { status: 200 })
      }),
    )
    render(<OperationsWorkspace />)
    await screen.findByText('AAPL demand')

    fireEvent.change(screen.getByLabelText('Search knowledge'), {
      target: { value: 'AAPL' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Search' }))

    expect(await screen.findByText('Search hit')).toBeInTheDocument()
    expect(screen.getByText('98% match')).toBeInTheDocument()
  })

  it('shows an actionable error when the API is unavailable', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('Unavailable', { status: 503 })),
    )
    render(<OperationsWorkspace />)
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The operations view could not load',
    )
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
  })
})

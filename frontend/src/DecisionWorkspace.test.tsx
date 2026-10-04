import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { DecisionWorkspace, WatchlistWorkspace } from './DecisionWorkspace'
import actualWatchlist from '../../backend/trdr/watchlist.json'

const evidence = {
  evidence_id: 'e1', claim: 'Synthetic quality observation', source_url: '/api/v1/replay/evidence/fixture-financials',
  source_hash: 'fixture-hash', label: 'fact', published_at: '2024-01-02T12:00:00Z',
  available_at: '2024-01-02T12:00:00Z', ingested_at: '2024-01-02T12:00:00Z'
}
const replay = {
  demo: true, execution_enabled: false, policy_label: 'Synthetic fixture limits',
  ideas: ['fundamental', 'tactical', 'protection'].map((sleeve, index) => ({
    idea_id: 'idea-' + index,
    intent: { intent_id: 'intent-' + index, sleeve, instrument: { symbol: sleeve === 'tactical' ? 'BTC/USD' : 'SYNTH' },
      side: index === 2 ? 'sell' : 'buy', quantity: '2', strategy_version: 1,
      created_at: '2024-01-03T12:00:00Z', market_data_at: '2024-01-03T11:40:00Z', feed: 'synthetic SIP delayed' },
    thesis: sleeve + ' synthetic thesis', opposing_case: sleeve + ' opposing case',
    invalidation: 'Thesis condition fails', alternatives: ['Keep cash'], evidence: [evidence],
    estimated_cost: '1.50', residual_risk: 'Market prices can fall', abstention_reason: null
  })),
  decisions: [{ intent_id: 'intent-0', approved: true, reasons: [] },
    { intent_id: 'intent-1', approved: false, reasons: ['Maximum exposure exceeded'] }],
  journal: [{ event_id: 'j1', intent_id: 'intent-0', sleeve: 'fundamental', symbol: 'SYNTH',
    kind: 'filled', at: '2024-01-03T12:00:00Z', quantity: '2', price: '10', fee: '1.50' }],
  portfolio: { snapshot_id: 'p1', as_of: '2024-01-04T12:00:00Z', cash: '900', equity: '1050',
    positions: [{ instrument: { symbol: 'SYNTH' }, quantity: '2', market_price: '10', cost_basis: '18' }] },
  timeline: [{ at: '2024-01-03T12:00:00Z', cash: '1000', equity: '1000', exposure: '0', drawdown: '0', realized_pnl: '0', unrealized_pnl: '0' },
    { at: '2024-01-04T12:00:00Z', cash: '900', equity: '1050', exposure: '150', drawdown: '0.02', realized_pnl: '2', unrealized_pnl: '3' }],
  metadata: { strategy_hash: 'strategy-fixture', data_hash: 'data-fixture', policy_hash: 'policy-fixture', fees: '1.50', slippage_cost: '0.25' }
}

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

function serveReplay(payload: unknown = replay) {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(payload), { status: 200 })))
}

describe('decision workspace', () => {
  it('switches sleeves and exposes the selected opposing case, evidence and risk denial', async () => {
    serveReplay()
    render(<DecisionWorkspace />)
    expect(await screen.findByText('fundamental synthetic thesis')).toBeInTheDocument()
    expect(screen.getByText('Synthetic replay')).toBeInTheDocument()
    expect(screen.getByText('Execution disabled')).toBeInTheDocument()
    expect(screen.getByText('Synthetic fixture limits')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Tactical' }))
    const idea = screen.getByRole('region', { name: 'Selected idea' })
    expect(within(idea).getByText('tactical opposing case')).toBeInTheDocument()
    expect(within(idea).getByText('Maximum exposure exceeded')).toBeInTheDocument()
    const source = within(idea).getByRole('link', { name: 'Inspect evidence source' })
    expect(source).toHaveAttribute('href', '/api/v1/replay/evidence/fixture-financials')
    expect(source).toHaveAttribute('target', '_blank')
    expect(source).toHaveAttribute('rel', 'noopener noreferrer')
    expect(screen.queryByRole('button', { name: /buy|submit|execute/i })).not.toBeInTheDocument()
  })

  it('displays the latest denied risk check rather than the earlier proposal approval', async () => {
    serveReplay({ ...replay, decisions: [
      { intent_id: 'intent-0', approved: true, reasons: [], evaluated_at: '2024-01-03T12:00:00Z' },
      { intent_id: 'intent-0', approved: false, reasons: ['portfolio_state_changed'], evaluated_at: '2024-01-03T14:00:00Z' }
    ] })
    render(<DecisionWorkspace />)
    const idea = await screen.findByRole('region', { name: 'Selected idea' })
    expect(within(idea).getByText('portfolio state changed')).toBeInTheDocument()
    expect(within(idea).getByText('Risk denied')).toBeInTheDocument()
    expect(within(idea).queryByText('Replay risk approved')).not.toBeInTheDocument()
  })

  it('keeps an abstention in its sleeve and shows only its corresponding journal outcome', async () => {
    serveReplay({ ...replay, ideas: [{ ...replay.ideas[1], sleeve: 'tactical', intent: null,
      abstention_reason: 'Insufficient market evidence', thesis: 'No tactical action proposed' }],
      journal: [{ event_id: 'a1', idea_id: 'idea-1', kind: 'abstained', at: '2024-01-03T12:00:00Z' },
        { event_id: 'c1', kind: 'corporate_action', at: '2024-01-03T12:00:00Z' }] })
    render(<DecisionWorkspace />)
    await screen.findByRole('region', { name: 'Portfolio and risk' })
    fireEvent.click(screen.getByRole('button', { name: 'Tactical' }))
    const idea = screen.getByRole('region', { name: 'Selected idea' })
    expect(within(idea).getByText('No tactical action proposed')).toBeInTheDocument()
    expect(within(idea).getByText('Insufficient market evidence')).toBeInTheDocument()
    expect(within(idea).getByText('abstained')).toBeInTheDocument()
    expect(within(idea).queryByText('corporate action')).not.toBeInTheDocument()
  })

  it('selects a historical portfolio snapshot without changing the final portfolio overview', async () => {
    serveReplay()
    render(<DecisionWorkspace />)
    expect(await screen.findByRole('img', { name: 'Synthetic portfolio equity history' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Inspect portfolio at 3 Jan 2024, 12:00 UTC' }))
    const snapshot = screen.getByRole('region', { name: 'Selected portfolio snapshot' })
    expect(within(snapshot).getAllByText('$1,000.00')).toHaveLength(2)
    expect(within(screen.getByRole('region', { name: 'Portfolio and risk' })).getByText('$1,050.00')).toBeInTheDocument()
  })

  it('rejects unsafe evidence links', async () => {
    serveReplay({ ...replay, ideas: [{ ...replay.ideas[0], evidence: [{ ...evidence, source_url: 'javascript:alert(1)' }] }] })
    render(<DecisionWorkspace />)
    expect(await screen.findByText('Source link unavailable')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Inspect evidence source' })).not.toBeInTheDocument()
  })

  it('fails closed when the replay response declares execution enabled', async () => {
    serveReplay({ ...replay, execution_enabled: true })
    render(<DecisionWorkspace />)
    expect(await screen.findByRole('alert')).toHaveTextContent('The replay could not load')
    expect(screen.queryByText('fundamental synthetic thesis')).not.toBeInTheDocument()
    expect(screen.getByText('Execution disabled')).toBeInTheDocument()
  })

  it('recovers from an unavailable replay API', async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(new Response('Offline', { status: 503 }))
      .mockResolvedValueOnce(new Response(JSON.stringify(replay), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    render(<DecisionWorkspace />)
    expect(await screen.findByRole('alert')).toHaveTextContent('The replay could not load')
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('fundamental synthetic thesis')).toBeInTheDocument()
  })
})

it('keeps company watches separate from tradable instruments and displays unanswered research', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ watch_only: true, companies: [
    { id: 'watch-001', name: 'Yasa motors', status: 'watching', identity_status: 'unverified', instrument_id: null,
      research_notes: [], unresolved_questions: ['Confirm company identity and investment access.'] },
    { id: 'watch-002', name: 'Halocell energy', status: 'watching', identity_status: 'unverified', instrument_id: null,
      research_notes: [], unresolved_questions: ['Confirm company identity.'] }
  ] }), { status: 200 })))
  render(<WatchlistWorkspace />)
  expect(await screen.findByRole('button', { name: 'Yasa motors' })).toBeInTheDocument()
  expect(screen.getByText('Watch only')).toBeInTheDocument()
  expect(screen.getByText('Identity pending')).toBeInTheDocument()
  expect(screen.getByText('No verified research yet.')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Halocell energy' }))
  expect(within(screen.getByRole('region', { name: 'Selected company watch' })).getByRole('heading', { name: 'Halocell energy' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /buy|submit|execute/i })).not.toBeInTheDocument()
})


it('exposes all 16 owner watches and leaves every selected identity unresolved', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(actualWatchlist), { status: 200 })))
  render(<WatchlistWorkspace />)
  const companies = await screen.findByRole('region', { name: 'Watched companies' })
  expect(actualWatchlist.companies).toHaveLength(16)
  expect(within(companies).getAllByRole('button')).toHaveLength(16)
  for (const company of actualWatchlist.companies) {
    fireEvent.click(within(companies).getByRole('button', { name: company.name }))
    const selected = screen.getByRole('region', { name: 'Selected company watch' })
    expect(within(selected).getByRole('heading', { name: company.name })).toBeInTheDocument()
    expect(within(selected).getByText('Identity pending')).toBeInTheDocument()
    expect(within(selected).getByText('No verified research yet.')).toBeInTheDocument()
    for (const question of company.unresolved_questions) expect(within(selected).getByText(question)).toBeInTheDocument()
  }
})

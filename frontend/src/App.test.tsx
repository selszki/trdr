import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import App from './App'

const julyOverview = {
  as_of: '2024-07-01T12:00:00Z',
  demo: true,
  company: {
    symbol: 'ACME',
    name: 'Acme Holdings',
    observations: [{
      metric: 'Revenue', value: '1200000', unit: 'USD', period_end: '2023-12-31',
      available_at: '2024-02-12T15:00:00Z', published_at: null,
      source_url: '/api/v1/sources/42', label: 'fact'
    }]
  },
  macro: {
    series_id: 'GDP', name: 'Gross domestic product',
    observations: [{
      metric: 'Real GDP growth', value: '2.4', unit: 'PCT', period_end: '2024-03-31',
      available_at: '2024-04-25T12:30:00Z', published_at: '2024-04-25T12:30:00Z',
      source_url: 'https://fred.stlouisfed.org/series/GDP', label: 'estimate'
    }]
  }
}

const octoberOverview = {
  ...julyOverview,
  as_of: '2024-10-01T12:00:00Z',
  demo: false,
  company: {
    ...julyOverview.company,
    observations: [{
      ...julyOverview.company.observations[0], metric: 'Operating income', value: '410000',
      available_at: '2024-08-15T15:00:00Z'
    }]
  }
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2024-07-01T12:00:00Z'))
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('research overview', () => {
  it('lets the user inspect a historical chart point and its exact source', async () => {
    const overview = {
      ...julyOverview,
      company: {
        ...julyOverview.company,
        observations: [
          julyOverview.company.observations[0],
          {
            ...julyOverview.company.observations[0],
            value: '900000', period_end: '2023-09-30',
            available_at: '2023-11-12T15:00:00Z', source_url: '/api/v1/sources/41'
          }
        ]
      }
    }
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(overview), { status: 200 })))
    render(<App />)

    expect(await screen.findByRole('img', { name: 'Revenue history' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Select Revenue, period ended 2023-09-30' }))
    const selected = screen.getByRole('region', { name: 'Selected company evidence' })
    expect(within(selected).getByText('$900K')).toBeInTheDocument()
    expect(within(selected).getByRole('link', { name: 'Inspect source record' }))
      .toHaveAttribute('href', '/api/v1/sources/41')
  })

  it('shows sourced company and macro observations with their availability and data labels', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(julyOverview), { status: 200 })))
    render(<App />)

    expect(await screen.findByRole('heading', { name: /Acme Holdings/ })).toBeInTheDocument()
    expect(screen.getByText('Demo data')).toBeInTheDocument()
    expect(screen.getByText('ACME')).toBeInTheDocument()
    expect(screen.getByText('Gross domestic product')).toBeInTheDocument()
    const companyRegion = screen.getByRole('region', { name: 'Company observations' })
    const macroRegion = screen.getByRole('region', { name: 'Macro observations' })
    const companyEvidence = within(companyRegion).getByRole('region', { name: 'Selected company evidence' })
    const macroEvidence = within(macroRegion).getByRole('region', { name: 'Selected macro evidence' })
    expect(within(companyEvidence).getByText('Revenue')).toBeInTheDocument()
    expect(within(companyEvidence).getByText('Fact')).toBeInTheDocument()
    expect(within(companyEvidence).getByText('$1.2M')).toBeInTheDocument()
    expect(within(companyEvidence).getByText(/Available 12 Feb 2024/)).toBeInTheDocument()
    expect(within(companyEvidence).getByText('Publication time not recorded')).toBeInTheDocument()
    expect(within(companyEvidence).getByText(/Age at snapshot: 183 days/)).toBeInTheDocument()
    expect(within(companyEvidence).getByRole('link', { name: 'Inspect source record' }))
      .toHaveAttribute('href', '/api/v1/sources/42')
    expect(within(macroEvidence).getByText('Estimate')).toBeInTheDocument()
    expect(within(macroEvidence).getByText('2.4%')).toBeInTheDocument()
    expect(within(macroEvidence).getByRole('link', { name: 'View original source' }))
      .toHaveAttribute('href', 'https://fred.stlouisfed.org/series/GDP')
  })

  it('reconstructs a selected UTC snapshot and replaces the displayed observations', async () => {
    vi.stubGlobal('fetch', vi.fn(async (input: string | URL | Request) => {
      const asOf = new URL(String(input), 'http://localhost').searchParams.get('as_of')
      const payload = asOf === '2024-10-01T12:00:00Z' ? octoberOverview : julyOverview
      return new Response(JSON.stringify(payload), { status: 200 })
    }))
    render(<App />)
    expect(await screen.findByText('Revenue')).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText('Known by (UTC)'), { target: { value: '2024-10-01T12:00' } })
    fireEvent.click(screen.getByRole('button', { name: 'Show snapshot' }))

    expect(await screen.findByText('Operating income')).toBeInTheDocument()
    expect(screen.queryByText('Revenue')).not.toBeInTheDocument()
    expect(screen.queryByText('Demo data')).not.toBeInTheDocument()
    expect(screen.getByText(/1 Oct 2024/)).toBeInTheDocument()
  })

  it('shows a recoverable error when the source service is unavailable', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('Unavailable', { status: 503 })))
    render(<App />)

    expect(await screen.findByRole('alert')).toHaveTextContent('The research overview could not load')
    expect(screen.queryByText('Revenue')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
  })
})


it('opens the separate read-only company watchlist and returns to research', async () => {
  vi.stubGlobal('fetch', vi.fn(async (input: string | URL | Request) => {
    const payload = String(input) === '/api/v1/watchlist' ? { watch_only: true, companies: [{
      id: 'watch-001', name: 'Yasa motors', identity_status: 'unverified', instrument_id: null,
      research_notes: [], unresolved_questions: ['Confirm company identity.']
    }] } : julyOverview
    return new Response(JSON.stringify(payload), { status: 200 })
  }))
  render(<App />)
  expect(await screen.findByRole('heading', { name: /Acme Holdings/ })).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Watchlist' }))
  expect(await screen.findByRole('heading', { name: 'Yasa motors' })).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: 'Research', level: 1 })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Research' }))
  expect(screen.getByRole('heading', { name: 'Research', level: 1 })).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: 'Yasa motors' })).not.toBeInTheDocument()
})

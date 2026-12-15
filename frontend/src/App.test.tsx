import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import App from './App'
import { money, runway } from './format'

const order = {
  id: 7, name: 'web-01', service: 'web', team: '', created_day: '2026-01-01', action: 'reduce', from_type: 'm6a.xlarge',
  to_type: 'm6a.large', reason: 'A cheaper size still fits', evidence: {}, expected_daily_usd: 2, status: 'proposed',
  effective_day: null, days_active: 0, realised_usd: 0, short_days: 0,
}
const paper = {
  days_left: 60,
  paper: {
    opened: '2026-01-01', current: '2026-01-01', auto_approve: false, days: 0, actual_usd: 0, paper_usd: 0, saving_usd: 0, saving_pct: 0,
    actual_short_days: 0, paper_short_days: 0, short_days_caused: 0, short_days_avoided: 0, daily: [], orders: [order],
  },
}
const sources = {
  mode: 'demo', day: '2026-01-01', match: { both: 1, cost_only: 0, capacity_only: 0, memory_unknown: 0 },
  linked: { cost: true, capacity: true }, latest: {}, runs: [], claude: false,
}
let replies: Record<string, { status?: number; body: unknown }>
const sent: { url: string; init?: RequestInit }[] = []

beforeEach(() => {
  sent.length = 0
  sessionStorage.clear()
  replies = { '/api/sources': { body: sources }, '/api/paper': { body: paper }, '/api/paper/orders': { body: paper } }
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    sent.push({ url, init })
    const reply = replies[url]
    return new Response(JSON.stringify(reply.body), { status: reply.status ?? 200 })
  }))
})
afterEach(() => vi.unstubAllGlobals())

it('approves one suggestion', async () => {
  window.location.hash = '#paper'
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'Approve web-01' }))
  await waitFor(() => expect(sent.some((s) => s.url === '/api/paper/orders')).toBe(true))
  expect(JSON.parse(String(sent.find((s) => s.url === '/api/paper/orders')!.init!.body))).toEqual({ ids: [7], approve: true })
})

it('asks for a token and then uses it', async () => {
  window.location.hash = '#paper'
  replies['/api/sources'] = { status: 401, body: { detail: 'Enter a valid access token' } }
  render(<App />)
  const input = await screen.findByLabelText('Access token')
  replies['/api/sources'] = { body: sources }
  fireEvent.change(input, { target: { value: 'secret' } })
  fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
  await screen.findByText('web-01')
  expect(new Headers(sent[sent.length - 1].init?.headers).get('Authorization')).toBe('Bearer secret')
})

it('shows the reason when a request fails', async () => {
  window.location.hash = '#paper'
  replies['/api/paper'] = { status: 400, body: { detail: 'Paper mode needs data' } }
  render(<App />)
  expect(await screen.findByText('Paper mode needs data')).toBeInTheDocument()
})

it('answers a question and links each claim to its source', async () => {
  window.location.hash = '#ask'
  replies['/api/ask'] = { body: {
    question: 'Annual spend?', answer: 'Server spend is $87,136 a year. [FACT-000]', citations: ['FACT-000'], used_llm: false,
    evidence: [{ id: 'FACT-000', source: 'Overview', text: 'Server spend is $87,136 a year.' }],
  } }
  render(<App />)
  fireEvent.change(await screen.findByLabelText('Your question'), { target: { value: 'Annual spend?' } })
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
  expect(await screen.findByText(/Server spend is \$87,136 a year/)).not.toHaveTextContent('FACT')
  expect(screen.getByRole('button', { name: 'Fact 1' })).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Overview' })).toHaveAttribute('href', '#overview')
})

it('says when there is no spending data', async () => {
  window.location.hash = '#spending'
  replies['/api/insights'] = { body: null }
  render(<App />)
  expect(await screen.findByText(/no settled cost data yet/)).toBeInTheDocument()
})

it('formats values', () => {
  expect(money(-0.001)).toBe('$0')
  expect(money(1234.5)).toBe('$1,235')
  expect([runway(null), runway(0), runway(1), runway(900)]).toEqual(['Not growing', 'At the limit', '1 day', 'Over a year'])
})

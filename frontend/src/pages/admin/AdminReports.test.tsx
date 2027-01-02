import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { ReactElement } from 'react'
import AdminAttention from './AdminAttention'
import { moneyKept, salesNotes, shareSold } from './AdminSales'
import AdminStorage from './AdminStorage'

const fetchMock = vi.fn()
beforeEach(() => { vi.stubGlobal('fetch', fetchMock) })
afterEach(() => { cleanup(); fetchMock.mockReset(); vi.unstubAllGlobals() })
const json = (body: unknown) => new Response(JSON.stringify(body))
const show = (page: ReactElement) =>
  render(<MemoryRouter><QueryClientProvider client={new QueryClient()}>{page}</QueryClientProvider></MemoryRouter>)

it('summarises sales in plain figures', () => {
  const sales = {
    event_id: 1, name: 'Sample', date: '2026-01-01', status: 'ACTIVE' as const, photo_count: 200, paid_orders: 2,
    free_orders: 1, photos_sold: 7, different_photos_sold: 5, estimated_orders: 0,
    money: [{ currency: 'GBP', taken_pence: 2100, refunded_pence: 300 }],
  }
  expect(moneyKept(sales)).toBe('£18.00')
  expect(shareSold(sales)).toBe('2.5%')
  expect(salesNotes(sales)).toBe('£3.00 refunded, 1 free order')
  expect(shareSold({ ...sales, photo_count: 0 })).toBe('No photos')
})

it('dismisses a problem and can bring it back', async () => {
  const issue = { key: 'zip:4', kind: 'zip', title: 'ZIP failed for order #4', detail: 'Retry it.', order_id: 4, dismissed: false }
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/settings/alerts')) return json({ alert_email: null, email_enabled: true })
    if (init?.method === 'POST') return json({ open_count: 0, issues: [{ ...issue, dismissed: true }] })
    return json({ open_count: 1, issues: [issue] })
  })
  show(<AdminAttention />)
  expect(await screen.findByRole('link', { name: 'Open order' })).toHaveAttribute('href', '/admin/orders/4')
  expect(await screen.findByText(/You are not being emailed/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /Dismiss/ }))
  expect(await screen.findByText('Nothing needs attention.')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Show 1 dismissed problem' }))
  expect(screen.getByRole('button', { name: /Restore/ })).toBeInTheDocument()
})

it('shows copies that are out of date or blocked', async () => {
  const copy = { asset_type: 'PROOFS', status: 'READY', total_count: 3, migrated_count: 3, skipped_count: 0, failed_count: 0 }
  const event = { status: 'ACTIVE', photo_count: 3, preview_bytes: 1e6, original_bytes: 1e9 }
  const none = { ...copy, asset_type: 'ORIGINALS', status: 'NOT_STARTED' }
  fetchMock.mockImplementation(async () => json({
    r2_configured: true, previews_backend: 'local', originals_backend: 'local',
    events: [
      { ...event, event_id: 1, name: 'Changed', previews: { ...copy, needs_recheck: true }, originals: none },
      { ...event, event_id: 2, name: 'Stuck', previews: { ...copy, status: 'RUNNING', stalled: true }, originals: none },
    ],
  }))
  show(<AdminStorage />)
  expect(await screen.findByText('Previews: needs checking again')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Restart previews for Stuck' })).toBeEnabled()
  expect(screen.getByRole('button', { name: 'Copy originals for Stuck' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Copy originals for Changed' })).toBeEnabled()
})

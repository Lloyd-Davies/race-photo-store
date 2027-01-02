import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import AdminOrderDetail from './AdminOrderDetail'

const fetchMock = vi.fn()

function show(refunded: number) {
  vi.stubGlobal('fetch', fetchMock)
  fetchMock.mockImplementation(async (url: string) => {
    if (url.endsWith('/communications')) return new Response('[]')
    if (url.endsWith('/timeline')) return new Response(JSON.stringify({ entries: [] }))
    if (url.endsWith('/recovery')) return new Response(JSON.stringify({ steps: [], jobs: [] }))
    return new Response(JSON.stringify({
      id: 7, status: 'PAID', email: 'runner@example.com', currency: 'GBP', item_count: 1, items: [],
      subtotal_pence: 500, refunded_pence: refunded, refund_hold: refunded > 0, promotion_codes: [], stripe_pricing_status: 'SYNCED',
      created_at: '2026-07-01T10:00:00Z', originals_waiting_since: '2026-07-01T10:00:00Z',
    }))
  })
  render(<MemoryRouter initialEntries={['/orders/7']}><QueryClientProvider client={new QueryClient()}><Routes><Route path="/orders/:orderId" element={<AdminOrderDetail />} /></Routes></QueryClientProvider></MemoryRouter>)
}
afterEach(() => { cleanup(); fetchMock.mockReset(); vi.unstubAllGlobals(); vi.restoreAllMocks() })

const released = () => fetchMock.mock.calls.filter(([url]) => String(url).endsWith('/orders/7/release')).length

it('releases a refunded order only after confirmation', async () => {
  vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValue(true)
  show(100)
  const button = await screen.findByRole('button', { name: 'Release order' })
  expect(screen.getByText(/It has a refund/)).toBeInTheDocument()
  fireEvent.click(button)
  expect(released()).toBe(0)
  fireEvent.click(button)
  await waitFor(() => expect(released()).toBe(1))
})

it('does not offer release without a refund', async () => {
  show(0)
  expect(await screen.findByText(/emailed automatically/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Release order' })).toBeNull()
})

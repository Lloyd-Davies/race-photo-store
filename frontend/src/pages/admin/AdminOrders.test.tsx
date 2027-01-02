import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import AdminOrders from './AdminOrders'

const order = {
  id: 42, status: 'EXPIRED', email: 'runner@example.com', created_at: '2026-01-01T00:00:00Z', item_count: 1,
  currency: 'GBP', collected_pence: 500, refunded_pence: 0, promotion_codes: [], max_downloads: 100,
}
const fetchMock = vi.fn()
const resets = () => fetchMock.mock.calls.filter(([url]) => String(url).includes('reset-delivery')).length

beforeEach(() => {
  vi.stubGlobal('fetch', fetchMock)
  fetchMock.mockImplementation(async (url) => {
    if (String(url).includes('reset-delivery')) return new Response(JSON.stringify({ detail: 'No delivery yet' }), { status: 409 })
    return new Response(JSON.stringify(String(url).includes('/events') ? [] : { orders: [order], total: 1, page_size: 50 }))
  })
})
afterEach(() => { cleanup(); fetchMock.mockReset(); vi.restoreAllMocks(); vi.unstubAllGlobals() })

it('confirms before restoring access and shows a failed action', async () => {
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
  render(<MemoryRouter><QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><AdminOrders /></QueryClientProvider></MemoryRouter>)
  const button = (await screen.findAllByLabelText('Reset delivery'))[0]
  fireEvent.click(button)
  expect(confirm.mock.calls[0][0]).toContain('Restore access to order #42?')
  expect(resets()).toBe(0)
  confirm.mockReturnValue(true)
  fireEvent.click(button)
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('No delivery yet'))
  expect(resets()).toBe(1)
})

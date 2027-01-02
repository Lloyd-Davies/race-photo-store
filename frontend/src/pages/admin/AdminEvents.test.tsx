import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import AdminEvents from './AdminEvents'

const event = {
  id: 7, slug: 'sample-race', name: 'Sample Race', date: '2026-01-01T00:00:00Z', status: 'ACTIVE',
  is_password_protected: false, photo_price_pence: 0, effective_photo_price_pence: 0, currency: 'GBP',
}
const fetchMock = vi.fn()
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })
const calls = (method: string) => fetchMock.mock.calls.filter(([, init]) => init?.method === method)

beforeEach(() => { vi.stubGlobal('fetch', fetchMock) })
afterEach(() => { cleanup(); fetchMock.mockReset(); vi.unstubAllGlobals() })

function show() {
  render(<MemoryRouter><QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><AdminEvents /></QueryClientProvider></MemoryRouter>)
}

it('follows the name while typing but keeps a slug edited by hand', async () => {
  fetchMock.mockImplementation(async () => json([]))
  show()
  fireEvent.click(screen.getByText('New event'))
  const name = screen.getByPlaceholderText('Spring 10k 2025')
  const slug = screen.getByPlaceholderText('spring-10k-2025')
  for (const value of ['S', 'Sp', 'Spring 5k']) fireEvent.change(name, { target: { value } })
  expect(slug).toHaveValue('spring-5k')
  fireEvent.change(slug, { target: { value: 'my-race' } })
  fireEvent.change(name, { target: { value: 'Spring 5k 2026' } })
  expect(slug).toHaveValue('my-race')
})

it('saves a free event without losing its zero price', async () => {
  fetchMock.mockImplementation(async (_url, init) => json(init?.method === 'PATCH' ? { id: 7 } : [event]))
  show()
  fireEvent.click(await screen.findByText('Edit'))
  expect(screen.getByPlaceholderText('Photo price')).toHaveValue(0)
  fireEvent.click(screen.getByText('Save'))
  await waitFor(() => expect(calls('PATCH')).toHaveLength(1))
  expect(JSON.parse(calls('PATCH')[0][1].body).photo_price_pence).toBe(0)
})

it('explains why an edit cannot be saved', async () => {
  fetchMock.mockImplementation(async () => json([event]))
  show()
  fireEvent.click(await screen.findByText('Edit'))
  fireEvent.change(screen.getByPlaceholderText('Photo price'), { target: { value: '' } })
  fireEvent.click(screen.getByText('Save'))
  expect(screen.getByRole('alert')).toHaveTextContent('Enter a photo price')
  expect(calls('PATCH')).toHaveLength(0)
})

it('requires a second confirmation when customer orders would lose photos', async () => {
  fetchMock.mockImplementation(async (url, init) => {
    if (init?.method !== 'DELETE') return json([event])
    return String(url).includes('force=true')
      ? json({ slug: event.slug })
      : json({ detail: { orders_affected: 2, message: '2 paid order(s)' } }, 409)
  })
  show()
  fireEvent.click(await screen.findByLabelText('Delete event'))
  fireEvent.click(screen.getByText('Delete'))
  expect(await screen.findByText(/2 customer orders include photos/)).toBeInTheDocument()
  expect(screen.getByText('Delete')).toBeDisabled()
  fireEvent.click(screen.getByLabelText(/I understand/))
  fireEvent.click(screen.getByText('Delete'))
  await waitFor(() => expect(calls('DELETE')).toHaveLength(2))
  expect(calls('DELETE')[1][0]).toContain('force=true')
})

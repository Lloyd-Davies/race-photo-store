import { cleanup, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import AdminEventDetail from './AdminEventDetail'

const event = {
  id: 7, slug: 'sample-race', name: 'Sample Race', date: '2026-01-01T00:00:00Z', status: 'ACTIVE',
  is_password_protected: false, effective_photo_price_pence: 300, currency: 'GBP', order_count: 1,
}
const healthy = {
  photo_count: 4, missing_preview_count: 0, missing_original_count: 0, bib_photo_count: 3, untimed_photo_count: 0,
  first_captured_at: '2026-01-01T10:00:00Z', last_captured_at: '2026-01-01T11:30:00Z',
  preview_bytes: 1_200_000, original_bytes: 44_000_000_000,
}
const fetchMock = vi.fn()
beforeEach(() => { vi.stubGlobal('fetch', fetchMock) })
afterEach(() => { cleanup(); fetchMock.mockReset(); vi.unstubAllGlobals() })

function show(summary: object) {
  fetchMock.mockImplementation(async (url) => new Response(JSON.stringify(String(url).endsWith('/photo-summary') ? summary : [event])))
  render(<MemoryRouter initialEntries={['/events/7']}><QueryClientProvider client={new QueryClient()}><Routes><Route path="/events/:eventId" element={<AdminEventDetail />} /></Routes></QueryClientProvider></MemoryRouter>)
}

it('shows a complete upload without opening maintenance tools', async () => {
  show(healthy)
  expect(await screen.findByText('3 of 4 photos (75%)')).toBeInTheDocument()
  expect(screen.getAllByLabelText('OK')).toHaveLength(4)
  expect(screen.getByText(/44.0 GB of/)).toBeInTheDocument()
  expect(fetchMock.mock.calls.some(([url]) => String(url).includes('storage-migrations'))).toBe(false)
})

it('explains what missing files mean for customers', async () => {
  show({ ...healthy, missing_original_count: 2, missing_preview_count: 1 })
  expect(await screen.findByText('2 originals missing')).toBeInTheDocument()
  expect(screen.getByText('1 preview missing')).toBeInTheDocument()
  expect(screen.getByText(/orders wait until you upload the originals/)).toBeInTheDocument()
})

it('points an empty event to the desktop app', async () => {
  show({ ...healthy, photo_count: 0, bib_photo_count: 0 })
  expect(await screen.findByText('No photos yet')).toBeInTheDocument()
  expect(screen.getByText('Upload them from the desktop app.')).toBeInTheDocument()
})

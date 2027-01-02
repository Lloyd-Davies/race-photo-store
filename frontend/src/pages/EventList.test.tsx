import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import { fetchEvents } from '../api/events'
import { fetchSiteConfig, type SiteConfig } from '../api/siteConfig'
import { SiteConfigProvider } from '../context/SiteConfig'
import EventList from './EventList'

vi.mock('../api/events', () => ({ fetchEvents: vi.fn() }))
vi.mock('../api/siteConfig', () => ({ fetchSiteConfig: vi.fn() }))

afterEach(() => {
  cleanup()
  document.getElementById('public-snapshot')?.remove()
  vi.resetAllMocks()
})

function mount() {
  const script = document.createElement('script')
  script.id = 'public-snapshot'
  script.type = 'application/json'
  script.textContent = JSON.stringify({
    config: { site_name: 'Synthetic Studio' },
    events: [{ id: 1, slug: 'race', name: 'Spring Run', date: '2026-04-01T00:00:00Z',
      currency: 'gbp', effective_photo_price_pence: 100 }],
  })
  document.body.append(script)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><MemoryRouter>
    <SiteConfigProvider><EventList /></SiteConfigProvider>
  </MemoryRouter></QueryClientProvider>)
}

it('keeps the public snapshot on failures until a successful empty refresh', async () => {
  vi.mocked(fetchEvents).mockRejectedValueOnce(new Error()).mockResolvedValueOnce([])
  vi.mocked(fetchSiteConfig).mockRejectedValueOnce(new Error())
    .mockResolvedValueOnce({ site_name: 'Updated Studio' } as SiteConfig)
  mount()
  expect(screen.getByText('Spring Run').closest('a')).toHaveAttribute('href', '/events/race')
  await screen.findByText('Could not refresh galleries.')
  expect(screen.getByText('Synthetic Studio')).toBeVisible()
  expect(screen.getByText('Spring Run')).toBeVisible()
  expect(screen.queryByText('0')).toBeNull()
  fireEvent.click(screen.getByText('Try again'))
  await screen.findByText('Updated Studio')
  await waitFor(() => expect(screen.queryByText('Spring Run')).toBeNull())
  expect(screen.getByText('No events are public yet')).toBeVisible()
})

it('keeps links visible while refresh is pending', () => {
  vi.mocked(fetchEvents).mockReturnValue(new Promise(() => {}))
  vi.mocked(fetchSiteConfig).mockReturnValue(new Promise(() => {}))
  mount()
  expect(screen.getByText('Spring Run')).toBeVisible()
  expect(screen.getByText('Synthetic Studio')).toBeVisible()
})

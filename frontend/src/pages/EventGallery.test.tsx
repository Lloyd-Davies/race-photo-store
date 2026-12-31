import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Routes, Route, useLocation, useNavigate } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import EventGallery from './EventGallery'
import Cart from './Cart'
import { useCartStore } from '../store/cart'
import { galleryParams } from '../hooks/useGalleryNavigation'

vi.mock('../hooks/useIntersection', () => ({ useIntersection: () => [{ current: null }, true] }))

const event = { id: 1, slug: 'race', name: 'Race', currency: 'GBP', effective_photo_price_pence: 500 }
const requests: URL[] = []
const timelines: URL[] = []
function mount(path: string, locked = false, failOnce = false) {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    const request = new URL(url, 'https://example.com')
    if (request.pathname === '/api/events') return Response.json([event])
    if (request.pathname.endsWith('/photo-times')) {
      timelines.push(request)
      return Response.json(request.searchParams.get('bib') === '0' ? [] : [
        { start_minute: 720, count: 43 }, { start_minute: 1435, count: 1 },
      ])
    }
    if (!request.pathname.endsWith('/photos')) return Response.json({ ...event, is_password_protected: locked })
    requests.push(request)
    if (failOnce) {
      failOnce = false
      return Response.json({ detail: 'Unavailable' }, { status: 503 })
    }
    const page = Number(request.searchParams.get('page'))
    const size = Number(request.searchParams.get('page_size'))
    const total = request.searchParams.get('bib') === '0' ? 0 : 1759
    const start = (page - 1) * size
    const photos = Array.from({ length: Math.max(0, Math.min(size, total - start)) }, (_, i) => ({
      photo_id: 'pic-' + (start + i + 1), proof_url: '/proofs/' + (start + i + 1),
    }))
    return Response.json({ photos, page, pages: Math.ceil(total / size), total })
  }))
  let navigate: ReturnType<typeof useNavigate>
  let location: ReturnType<typeof useLocation>
  function Navigation() {
    navigate = useNavigate()
    location = useLocation()
    return null
  }
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}>
    <MemoryRouter initialEntries={[{ pathname: path.split('?')[0], search: path.includes('?') ? path.slice(path.indexOf('?')) : '', key: crypto.randomUUID() }]}>
      <Navigation />
      <Routes>
        <Route path="/events/:eventRef" element={<EventGallery />} />
        <Route path="/cart" element={<Cart />} />
      </Routes>
    </MemoryRouter>
  </QueryClientProvider>)
  return { get location() { return location }, move: (delta: number) => navigate(delta) }
}

const cards = () => document.querySelectorAll<HTMLElement>('[data-gallery-photo]')
const waitForCard = (n: number) => waitFor(() => expect(cards()[0]?.dataset.galleryPhoto).toBe('pic-' + n))
beforeEach(() => {
  vi.stubGlobal('scrollTo', vi.fn())
  HTMLElement.prototype.scrollIntoView = vi.fn()
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
})
afterEach(() => {
  cleanup()
  useCartStore.getState().clear()
  vi.unstubAllGlobals()
  requests.length = 0
  timelines.length = 0
})

it('normalises invalid page, size and time values', () => {
  expect(galleryParams('?page=-1&page_size=500&start_time=27:80')).toMatchObject({ page: 1, size: 60, startTime: undefined })
})

it('keeps filters on slug redirects and clamps an out-of-range link to the last 19 photos', async () => {
  const router = mount('/events/1?page=99&bib=007&start_time=10:00&end_time=10:30&access_token=private')
  await waitForCard(1741)
  expect(cards()).toHaveLength(19)
  expect(router.location.pathname).toBe('/events/race')
  expect(router.location.search).toContain('page=30')
  expect(router.location.search).not.toContain('access_token')
  expect(requests[requests.length - 1].searchParams.get('end_time')).toBe('10:30')
  expect(requests[requests.length - 1].searchParams.get('bib')).toBe('007')
  expect(screen.getAllByLabelText('Next page')[0]).toBeDisabled()
})

it('jumps on mobile, keeps a visible tile on resize and supports Back and Forward', async () => {
  const router = mount('/events/race')
  await waitForCard(1)
  const bar = within(screen.getByLabelText('Browse photos'))
  fireEvent.click(bar.getByLabelText(/Jump to page, page/))
  fireEvent.change(bar.getByLabelText(/Page number/), { target: { value: '7' } })
  fireEvent.click(bar.getByText('Go to page'))
  await waitForCard(361)
  expect(screen.getByText('361–420')).toBeInTheDocument()
  cards()[34].getBoundingClientRect = () => new DOMRect(0, 100, 100, 100)
  fireEvent.change(screen.getByLabelText('Photos per page'), { target: { value: '30' } })
  await waitForCard(391)
  expect(cards()[4]).toHaveFocus()
  expect(cards()).toHaveLength(30)
  await act(async () => { await router.move(-1) })
  await waitForCard(361)
  await act(async () => { await router.move(1) })
  await waitForCard(391)
})

it('keeps selections through paging and restores filters and the visible photo after cart review', async () => {
  const router = mount('/events/race?page=2&page_size=120&bib=8')
  await waitForCard(121)
  fireEvent.click(cards()[0])
  fireEvent.click(screen.getAllByLabelText('Page 3')[0])
  await waitForCard(241)
  cards()[8].getBoundingClientRect = () => new DOMRect(0, 100, 100, 100)
  fireEvent.scroll(window)
  fireEvent.click(screen.getByText('Review'))
  fireEvent.click(await screen.findByText('Back to gallery'))
  await waitForCard(241)
  expect(cards()[8]).toHaveFocus()
  expect(router.location.search).toContain('bib=8')
  expect(useCartStore.getState().has('pic-121')).toBe(true)
})

it('closes fullscreen on the last viewed tile across the page boundary', async () => {
  mount('/events/race')
  await waitForCard(1)
  fireEvent.click(screen.getAllByLabelText('Open fullscreen viewer')[59])
  expect(screen.queryByLabelText('Browse photos')).toBeNull()
  fireEvent.keyDown(window, { key: 'ArrowRight' })
  await screen.findAllByText('Photo 61 of 1759')
  fireEvent.keyDown(window, { key: 'Escape' })
  await waitForCard(61)
  expect(cards()[0]).toHaveFocus()
})

it('applies drafts on submit only and resets empty results to page one', async () => {
  const router = mount('/events/race?page=7')
  await waitForCard(361)
  const input = screen.getByPlaceholderText('Search bib')
  fireEvent.focus(input)
  expect(screen.queryByLabelText('Browse photos')).toBeNull()
  fireEvent.change(input, { target: { value: '0' } })
  expect(router.location.search).toBe('?page=7')
  fireEvent.submit(input.closest('form')!)
  await screen.findByText('No photos match these filters')
  expect(router.location.search).toBe('?bib=0')
})

it('does not request photos for a locked gallery before unlock', async () => {
  mount('/events/race?page=2', true)
  await screen.findByText('Unlock event')
  expect(requests).toHaveLength(0)
  expect(timelines).toHaveLength(0)
})

it('retries a failed page without losing its filters or page size', async () => {
  mount('/events/race?page=3&page_size=30&bib=007', false, true)
  fireEvent.click(await screen.findByText('Retry this page'))
  await waitForCard(61)
  expect(requests[1].search).toBe(requests[0].search)
})

it('does not toggle selection when activating the fullscreen control from the keyboard', async () => {
  mount('/events/race')
  await waitForCard(1)
  fireEvent.keyDown(screen.getAllByLabelText('Open fullscreen viewer')[0], { key: 'Enter' })
  expect(useCartStore.getState().items).toHaveLength(0)
})

it('uses five-minute slots for the applied bib across pages and restores all times', async () => {
  const router = mount('/events/race?page=7&bib=042&page_size=30')
  await waitForCard(181)
  const start = await screen.findByLabelText('12:00 to 12:04, 43 photos')
  expect(timelines[0].search).toBe('?bib=042')
  fireEvent.click(start)
  await waitForCard(1)
  expect(start).toHaveAttribute('aria-pressed', 'true')
  expect(router.location.search).toBe('?page_size=30&bib=042&start_time=12%3A00&end_time=12%3A04')
  fireEvent.click(screen.getByLabelText('23:55 to 23:59, 1 photo'))
  expect(router.location.search).toContain('end_time=23%3A59')
  fireEvent.click(screen.getByText('All times'))
  expect(router.location.search).toBe('?page_size=30&bib=042')
  expect(timelines).toHaveLength(1)
})

it('hides empty timelines and still allows manual same-minute searches', async () => {
  const router = mount('/events/race?bib=0')
  await screen.findByText('No photos match these filters')
  expect(screen.queryByText('Browse by time')).toBeNull()
  const fields = screen.getAllByPlaceholderText('HH:MM')
  for (const field of fields) fireEvent.change(field, { target: { value: '1202' } })
  fireEvent.click(screen.getByText('Apply'))
  expect(router.location.search).toBe('?bib=0&start_time=12%3A02&end_time=12%3A02')
})

it('keeps the pager out of the way between input blur and Apply on a phone', async () => {
  let setVisible!: (visible: boolean) => void
  vi.stubGlobal('IntersectionObserver', class {
    constructor(callback: (entries: { isIntersecting: boolean }[]) => void) {
      setVisible = visible => callback([{ isIntersecting: visible }])
    }
    observe() {}
    disconnect() {}
  })
  const router = mount('/events/race?page=2')
  await waitForCard(61)
  act(() => setVisible(true))
  expect(screen.getByLabelText('Browse photos')).toBeInTheDocument()
  act(() => setVisible(false))
  const input = screen.getAllByPlaceholderText('HH:MM')[1]
  fireEvent.focus(input)
  fireEvent.change(input, { target: { value: '1202' } })
  const apply = screen.getByText('Apply')
  fireEvent.mouseDown(apply)
  fireEvent.blur(input)
  fireEvent.focus(apply)
  expect(screen.queryByLabelText('Browse photos')).toBeNull()
  fireEvent.mouseUp(apply)
  fireEvent.click(apply)
  await waitForCard(1)
  expect(router.location.search).toBe('?end_time=12%3A02')
  act(() => setVisible(true))
  expect(screen.getByLabelText('Browse photos')).toBeInTheDocument()
})

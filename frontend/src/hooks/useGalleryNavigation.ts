import { useEffect, useLayoutEffect, useRef } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { PHOTO_PAGE_SIZE, type PhotoListResponse } from '../api/events'

export const pageSizes = [30, PHOTO_PAGE_SIZE, 120]
const time = (value: string | null) => value && /^([01]\d|2[0-3]):[0-5]\d$/.test(value) ? value : undefined

export function galleryParams(search: string) {
  const params = new URLSearchParams(search)
  const page = Number(params.get('page'))
  const size = Number(params.get('page_size'))
  return {
    page: Number.isSafeInteger(page) && page > 0 ? page : 1,
    size: pageSizes.includes(size) ? size : PHOTO_PAGE_SIZE,
    bib: params.get('bib')?.trim() || undefined,
    startTime: time(params.get('start_time')),
    endTime: time(params.get('end_time')),
  }
}

type Browse = ReturnType<typeof galleryParams>
// Only public browsing state belongs in shared links and canonical redirects.
export function gallerySearch({ page, size, bib, startTime, endTime }: Browse) {
  const params = new URLSearchParams()
  if (page > 1) params.set('page', String(page))
  if (size !== PHOTO_PAGE_SIZE) params.set('page_size', String(size))
  if (bib) params.set('bib', bib)
  if (startTime) params.set('start_time', startTime)
  if (endTime) params.set('end_time', endTime)
  return params.toString()
}

type Anchor = { id: string; page: number }
const positions = new Map<string, Anchor>()

function visiblePhoto() {
  return Array.from(document.querySelectorAll<HTMLElement>('[data-gallery-photo]')).find(card => {
    const rect = card.getBoundingClientRect()
    return rect.bottom > 72 && rect.top < window.innerHeight - 80
  })
}

export function useGalleryNavigation() {
  const location = useLocation()
  const navigate = useNavigate()
  const current = galleryParams(location.search)
  const pending = useRef<Anchor | undefined>()
  const key = location.key
  function change(patch: Partial<Browse>, anchor?: Anchor, replace = false) {
    pending.current = anchor
    navigate({ search: gallerySearch({ ...current, ...patch }) }, { replace, state: { browse: true } })
  }
  function resize(size: number, data: PhotoListResponse) {
    const id = visiblePhoto()?.dataset.galleryPhoto ?? data.photos[0].photo_id
    const index = Math.max(0, data.photos.findIndex(p => p.photo_id === id))
    const page = 1 + Math.floor(((current.page - 1) * current.size + index) / size)
    change({ size, page }, { id, page })
  }
  return { ...current, change, resize, key, pending }
}

export function useGalleryPosition(nav: ReturnType<typeof useGalleryNavigation>, data: PhotoListResponse | undefined,
  viewer: Anchor | undefined, canonical: boolean) {
  const { page, key, pending, change } = nav
  const location = useLocation()
  const restored = useRef<string>()
  const viewerId = viewer?.id
  const viewerPage = viewer?.page

  // Remember the visible tile for each history entry, including a trip to the basket.
  useLayoutEffect(() => {
    if (!data || !canonical) return
    function remember() {
      const id = viewerId ?? visiblePhoto()?.dataset.galleryPhoto
      if (id) {
        positions.set(key, { id, page: viewerPage ?? page })
        if (positions.size > 50) positions.delete(positions.keys().next().value!)
      }
    }
    if (viewerId) remember()
    window.addEventListener('scroll', remember, { passive: true })
    return () => window.removeEventListener('scroll', remember)
  }, [data, canonical, key, viewerId, viewerPage, page])

  useEffect(() => {
    if (!data || !canonical || viewerId || restored.current === key) return
    restored.current = key
    const anchor = pending.current ?? positions.get(key)
    pending.current = undefined
    const target = Math.min(Math.max(1, data.pages), anchor?.page ?? page)
    if (target !== page) {
      change({ page: target }, anchor && { ...anchor, page: target }, true)
      return
    }
    const tile = anchor && Array.from(document.querySelectorAll<HTMLElement>('[data-gallery-photo]'))
      .find(el => el.dataset.galleryPhoto === anchor.id)
    if (tile) {
      tile.focus({ preventScroll: true })
      tile.scrollIntoView({ block: 'center' })
    } else if (location.state?.browse || page > 1 || anchor) {
      const grid = document.getElementById('gallery-results')
      grid?.focus({ preventScroll: true })
      grid?.scrollIntoView({ block: 'start' })
    }
  }, [canonical, change, data, key, location.state, page, pending, viewerId])
}

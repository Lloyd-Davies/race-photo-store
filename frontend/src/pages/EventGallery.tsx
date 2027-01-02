import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import {
  ArrowLeft,
  CalendarDays,
  Clock3,
  ImageOff,
  Lock,
  MapPin,
  Search,
  ShoppingBag,
  SlidersHorizontal,
  Tag,
  X,
} from 'lucide-react'
import { fetchEvent, fetchPhotos, unlockEvent } from '../api/events'
import type { Photo } from '../api/events'
import CaptureTimeline from '../components/CaptureTimeline'
import GalleryPagination from '../components/GalleryPagination'
import SelectedActionBar from '../components/SelectedActionBar'
import { gallerySearch, pageSizes, useGalleryNavigation, useGalleryPosition } from '../hooks/useGalleryNavigation'
import Button from '../components/Button'
import FocusViewer from '../components/FocusViewer'
import type { FocusViewerDirection, FocusViewerItem } from '../components/FocusViewer'
import PhotoCard from '../components/PhotoCard'
import PublicPageShell from '../components/PublicPageShell'
import { PhotoSkeleton } from '../components/Skeleton'
import { useCartStore } from '../store/cart'
import { formatMoney } from '../utils/money'
import SeoHead, { absoluteSeoUrl, robotsForQuery, titleFromTemplate } from '../components/SeoHead'
import { useSiteConfig } from '../context/SiteConfig'

function formatEventDate(date?: string) {
  if (!date) return 'Date to be confirmed'
  return new Date(date).toLocaleDateString('en-GB', {
    timeZone: 'UTC',
    day: 'numeric',
    month: 'long',
    year: 'numeric',
  })
}

interface MetadataPillProps {
  icon: ReactNode
  label: string
}

function MetadataPill({ icon, label }: MetadataPillProps) {
  return (
    <span className="inline-flex min-h-8 max-w-full items-center gap-2 rounded border border-surface-700 bg-surface-900 px-2.5 py-1 text-xs text-content-muted sm:min-h-9 sm:px-3 sm:py-1.5 sm:text-sm">
      <span className="shrink-0 text-content-muted">{icon}</span>
      <span className="truncate">{label}</span>
    </span>
  )
}

function GalleryStat({ label, value }: { label: string; value: string | number }) {
  return (
    <div className="min-w-0 rounded border border-surface-700 bg-surface-950 px-3 py-2 sm:p-3">
      <p className="truncate text-base font-semibold text-content sm:text-2xl">{value}</p>
      <p className="mt-0.5 text-[11px] uppercase tracking-[0.12em] text-content-muted sm:mt-1 sm:text-xs sm:normal-case sm:tracking-normal">
        {label}
      </p>
    </div>
  )
}

interface FilterPillProps {
  label: string
  onClear: () => void
}

function FilterPill({ label, onClear }: FilterPillProps) {
  return (
    <span className="inline-flex items-center gap-1.5 rounded border border-surface-700 bg-surface-900 px-2.5 py-1 text-xs text-content">
      {label}
      <button
        type="button"
        onClick={onClear}
        className="rounded text-content-muted transition-colors hover:text-content focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500"
        aria-label={`Clear ${label} filter`}
      >
        <X size={13} />
      </button>
    </span>
  )
}

function formatTimeInput(value: string) {
  const digits = value.replace(/\D/g, '').slice(0, 4)
  if (digits.length <= 2) return digits
  return `${digits.slice(0, 2)}:${digits.slice(2)}`
}

function toViewerItems(photos: Photo[], page: number, size: number): FocusViewerItem[] {
  return photos.map((photo, indexOnPage) => ({
    photo,
    page,
    indexOnPage,
    position: (page - 1) * size + indexOnPage + 1,
  }))
}

function mergeViewerItems(currentItems: FocusViewerItem[], nextItems: FocusViewerItem[]) {
  const byId = new Map<string, FocusViewerItem>()
  currentItems.forEach((item) => byId.set(item.photo.photo_id, item))
  nextItems.forEach((item) => byId.set(item.photo.photo_id, item))

  return Array.from(byId.values()).sort((a, b) => {
    if (a.page !== b.page) return a.page - b.page
    return a.indexOnPage - b.indexOnPage
  })
}

export default function EventGallery() {
  const { eventRef } = useParams<{ eventRef: string }>()
  const navigate = useNavigate()
  const location = useLocation()
  const siteConfig = useSiteConfig()
  const nav = useGalleryNavigation()
  const { page, size, bib, startTime, endTime } = nav
  const [bibInput, setBibInput] = useState(bib ?? '')
  const [startTimeInput, setStartTimeInput] = useState(startTime ?? '')
  const [endTimeInput, setEndTimeInput] = useState(endTime ?? '')
  useEffect(() => {
    setBibInput(bib ?? '')
    setStartTimeInput(startTime ?? '')
    setEndTimeInput(endTime ?? '')
  }, [bib, startTime, endTime])
  const [editing, setEditing] = useState(false)
  const [showBar, setShowBar] = useState(typeof IntersectionObserver === 'undefined')
  const resultsRef = useRef<HTMLDivElement>(null)
  const [activePhotoId, setActivePhotoId] = useState<string | null>(null)
  const [viewerItems, setViewerItems] = useState<FocusViewerItem[]>([])
  const [viewerLoadedPages, setViewerLoadedPages] = useState<Set<number>>(() => new Set())
  const [viewerLoadingDirection, setViewerLoadingDirection] = useState<FocusViewerDirection | null>(null)
  const [viewerLoadError, setViewerLoadError] = useState<string | null>(null)
  const viewerSession = useRef(0)
  useEffect(() => {
    viewerSession.current++
    setActivePhotoId(null)
    setViewerItems([])
    setViewerLoadedPages(new Set())
    setViewerLoadingDirection(null)
  }, [nav.key])
  const [eventAccessToken, setEventAccessToken] = useState<string | null>(null)
  const [unlockSecret, setUnlockSecret] = useState('')
  const [unlockError, setUnlockError] = useState<string | null>(null)
  const [unlocking, setUnlocking] = useState(false)
  const selectedItems = useCartStore((s) => s.items)
  const selectedEventId = useCartStore((s) => s.eventId)

  const { data: event, isLoading: eventLoading, error: eventError } = useQuery({
    queryKey: ['event', eventRef],
    queryFn: () => fetchEvent(eventRef as string),
    enabled: !!eventRef,
  })

  const isEventLocked = !!event?.is_password_protected
  const canBrowse = !eventError && (!isEventLocked || !!eventAccessToken)
  useEffect(() => {
    const results = resultsRef.current
    if (!canBrowse || !results || typeof IntersectionObserver === 'undefined') return
    // Leave room for both pager and selection rows. Blurring a time field
    // must never place the floating bar over Apply before its click fires.
    const observer = new IntersectionObserver(([entry]) => setShowBar(entry.isIntersecting), {
      rootMargin: '0px 0px -190px 0px',
    })
    observer.observe(results)
    return () => observer.disconnect()
  }, [canBrowse])

  const selectedCount = event && selectedEventId === event.id ? selectedItems.length : 0
  const selectedTotal = event ? selectedCount * event.effective_photo_price_pence : 0
  const hasActiveFilters = !!(bib || startTime || endTime)

  const publicSearch = gallerySearch(nav)
  useEffect(() => {
    if (!event || !eventRef || eventRef === event.slug) return
    navigate({ pathname: `/events/${event.slug}`, search: publicSearch }, { replace: true })
  }, [event, eventRef, navigate, publicSearch])

  const eventAccessKey = useMemo(() => event ? `eventAccess:${event.id}` : null, [event])

  useEffect(() => {
    if (!eventAccessKey) {
      setEventAccessToken(null)
      return
    }
    const token = sessionStorage.getItem(eventAccessKey)
    setEventAccessToken(token)
  }, [eventAccessKey])

  const { data, isLoading: photosLoading, error: photosError, refetch: reloadPhotos } = useQuery({
    queryKey: ['photos', event?.slug, page, size, bib, startTime, endTime, eventAccessToken],
    queryFn: () => fetchPhotos(event!.slug, page, bib, startTime, endTime, eventAccessToken ?? undefined, size),
    enabled: !!event && (!isEventLocked || !!eventAccessToken),
  })

  useEffect(() => {
    if (!isEventLocked || !photosError || !eventAccessKey) return
    const message = photosError instanceof Error ? photosError.message : ''
    if (!message.startsWith('401:')) return
    sessionStorage.removeItem(eventAccessKey)
    setEventAccessToken(null)
    setUnlockError('Access expired. Please enter the event secret again.')
  }, [photosError, eventAccessKey, isEventLocked])

  async function handleUnlock(e: FormEvent) {
    e.preventDefault()
    if (!event || !eventAccessKey) return
    if (!unlockSecret.trim()) {
      setUnlockError('Please enter the event secret.')
      return
    }

    setUnlocking(true)
    setUnlockError(null)
    try {
      const unlocked = await unlockEvent(event.slug, unlockSecret.trim())
      sessionStorage.setItem(eventAccessKey, unlocked.access_token)
      setEventAccessToken(unlocked.access_token)
      setUnlockSecret('')
    } catch {
      setUnlockError('Invalid event secret.')
    } finally {
      setUnlocking(false)
    }
  }

  function handleFilterSubmit(e: FormEvent) {
    e.preventDefault()
    nav.change({ page: 1, bib: bibInput.trim() || undefined, startTime: startTimeInput || undefined, endTime: endTimeInput || undefined })
  }

  function clearFilters() {
    setBibInput('')
    setStartTimeInput('')
    setEndTimeInput('')
    nav.change({ page: 1, bib: undefined, startTime: undefined, endTime: undefined })
  }

  const pager = {
    page,
    pages: data?.pages ?? 0,
    onPage: (next: number) => {
      if (next !== page) nav.change({ page: next })
    },
  }

  const activeViewerIndex = viewerItems.findIndex((item) => item.photo.photo_id === activePhotoId)
  const activeViewerItem = activeViewerIndex >= 0 ? viewerItems[activeViewerIndex] : null
  useGalleryPosition(nav, data, activeViewerItem ? { id: activeViewerItem.photo.photo_id, page: activeViewerItem.page } : undefined,
    !!event && eventRef === event.slug)
  const viewerPageNumbers = useMemo(() => Array.from(viewerLoadedPages), [viewerLoadedPages])
  const minViewerPage = viewerPageNumbers.length ? Math.min(...viewerPageNumbers) : page
  const maxViewerPage = viewerPageNumbers.length ? Math.max(...viewerPageNumbers) : page
  const totalViewerPages = data?.pages ?? 0
  const hasPreviousViewer = activeViewerIndex > 0 || minViewerPage > 1
  const hasNextViewer = activeViewerIndex >= 0 && (activeViewerIndex < viewerItems.length - 1 || maxViewerPage < totalViewerPages)

  const canonicalUrl = absoluteSeoUrl(`/events/${event?.slug ?? eventRef ?? ''}`, siteConfig)
  const eventDescription = event
    ? `Browse and purchase photographs from ${event.name}, photographed on ${formatEventDate(event.date)}${event.location ? ` at ${event.location}` : ''} by ${siteConfig.site_name}.`
    : 'The requested event photo gallery could not be found.'
  const eventTitle = event
    ? titleFromTemplate(`${event.name} – ${formatEventDate(event.date)} Photos`, siteConfig)
    : titleFromTemplate(eventError ? 'Gallery not found' : 'Gallery', siteConfig)
  const socialImage = event?.cover_url && !event.is_password_protected
    ? absoluteSeoUrl(event.cover_url.split('?')[0], siteConfig)
    : undefined
  const eventStructuredData = event && !event.is_password_protected
    ? [
        {
          '@context': 'https://schema.org',
          '@type': 'CollectionPage',
          name: event.name,
          description: eventDescription,
          url: canonicalUrl,
          isPartOf: { '@type': 'WebSite', name: siteConfig.site_name, url: siteConfig.seo_site_url },
          mainEntity: {
            '@type': 'ImageGallery',
            name: `${event.name} photo gallery`,
            description: eventDescription,
            url: canonicalUrl,
            image: socialImage,
          },
        },
        {
          '@context': 'https://schema.org',
          '@type': 'BreadcrumbList',
          itemListElement: [
            { '@type': 'ListItem', position: 1, name: 'Events', item: `${siteConfig.seo_site_url}/` },
            { '@type': 'ListItem', position: 2, name: event.name, item: canonicalUrl },
          ],
        },
      ]
    : null

  const loadViewerPage = useCallback(
    async (targetPage: number, direction: FocusViewerDirection) => {
      if (!event?.slug || !data || targetPage < 1 || targetPage > data.pages) return []

      if (viewerLoadedPages.has(targetPage)) {
        return viewerItems.filter((item) => item.page === targetPage)
      }

      const session = viewerSession.current
      setViewerLoadingDirection(direction)
      setViewerLoadError(null)
      try {
        const response = await fetchPhotos(
          event.slug,
          targetPage,
          bib,
          startTime,
          endTime,
          eventAccessToken ?? undefined,
          size,
        )
        if (session !== viewerSession.current) return []
        const nextItems = toViewerItems(response.photos, targetPage, size)
        setViewerItems((currentItems) => mergeViewerItems(currentItems, nextItems))
        setViewerLoadedPages((currentPages) => {
          const nextPages = new Set(currentPages)
          nextPages.add(targetPage)
          return nextPages
        })
        return nextItems
      } catch {
        if (session === viewerSession.current) setViewerLoadError('Could not load more photos.')
        return []
      } finally {
        if (session === viewerSession.current) setViewerLoadingDirection(null)
      }
    },
    [bib, data, size, endTime, event?.slug, eventAccessToken, startTime, viewerItems, viewerLoadedPages],
  )

  function handleOpenViewer(photo: Photo) {
    if (!data) return
    viewerSession.current++
    setViewerItems(toViewerItems(data.photos, data.page, size))
    setViewerLoadedPages(new Set([data.page]))
    setViewerLoadError(null)
    setActivePhotoId(photo.photo_id)
  }

  function handleCloseViewer() {
    setActivePhotoId(null)
    setViewerItems([])
    setViewerLoadedPages(new Set())
    setViewerLoadingDirection(null)
    setViewerLoadError(null)
    viewerSession.current++
    if (activeViewerItem) {
      const target = activeViewerItem.page
      nav.change({ page: target }, { id: activeViewerItem.photo.photo_id, page: target }, true)
    }
  }

  async function handleViewerPrevious() {
    if (viewerLoadingDirection) return
    if (activeViewerIndex > 0) {
      setActivePhotoId(viewerItems[activeViewerIndex - 1].photo.photo_id)
      return
    }
    if (minViewerPage <= 1) return

    const previousItems = await loadViewerPage(minViewerPage - 1, 'previous')
    if (previousItems.length > 0) {
      setActivePhotoId(previousItems[previousItems.length - 1].photo.photo_id)
    }
  }

  async function handleViewerNext() {
    if (viewerLoadingDirection) return
    if (activeViewerIndex >= 0 && activeViewerIndex < viewerItems.length - 1) {
      setActivePhotoId(viewerItems[activeViewerIndex + 1].photo.photo_id)
      return
    }
    if (!totalViewerPages || maxViewerPage >= totalViewerPages) return

    const nextItems = await loadViewerPage(maxViewerPage + 1, 'next')
    if (nextItems.length > 0) {
      setActivePhotoId(nextItems[0].photo.photo_id)
    }
  }

  return (
    <>
      {!eventLoading && <SeoHead
        title={eventTitle}
        description={eventDescription}
        canonicalUrl={canonicalUrl}
        robots={eventError || event?.is_password_protected ? 'noindex, nofollow, noarchive' : robotsForQuery(location.search, !!event)}
        siteName={siteConfig.site_name}
        socialImage={socialImage}
        socialImageAlt={event && `Photograph from ${event.name}`}
        structuredData={eventStructuredData}
      />}
      <PublicPageShell className="space-y-5 sm:space-y-8">
      <nav className="flex min-w-0 items-center gap-3 text-sm" aria-label="Breadcrumb">
        <Link
          to="/"
          className="inline-flex shrink-0 items-center gap-1.5 rounded py-1 text-content-muted transition-colors hover:text-content focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500"
        >
          <ArrowLeft size={16} />
          Events
        </Link>
        <span className="text-surface-600">/</span>
        <span className="min-w-0 truncate font-medium text-content">
          {event?.name ?? 'Gallery'}
        </span>
      </nav>

      {eventError && (
        <div className="flex min-h-80 flex-col items-center justify-center gap-3 rounded-lg border border-surface-700 bg-surface-900 px-4 text-center text-content-muted">
          <ImageOff size={38} />
          <p className="font-medium text-content">Event not found</p>
          <p className="max-w-sm text-sm">
            This gallery may have been archived or the link may no longer be available.
          </p>
          <Link to="/" className="mt-2 text-sm font-medium text-sky-500 hover:text-sky-400">
            Back to events
          </Link>
        </div>
      )}

      {!eventError && (
        <section className="space-y-4 rounded-lg border border-surface-700 bg-surface-900 p-4 sm:space-y-5 sm:p-6">
          <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_auto] lg:items-start">
            <div className="min-w-0">
              <p className="text-xs font-medium uppercase tracking-[0.14em] text-content-muted sm:text-sm sm:tracking-[0.16em]">
                Event gallery
              </p>
              <h1 className="mt-2 text-2xl font-semibold leading-tight text-content sm:mt-3 sm:text-4xl">
                {event?.name ?? 'Loading gallery'}
              </h1>
              <div className="mt-3 flex min-w-0 flex-wrap gap-2 sm:mt-4">
                <MetadataPill icon={<CalendarDays size={15} />} label={formatEventDate(event?.date)} />
                {event?.location && (
                  <MetadataPill icon={<MapPin size={15} />} label={event.location} />
                )}
                <MetadataPill
                  icon={<Tag size={15} />}
                  label={event ? `${formatMoney(event.effective_photo_price_pence, event.currency)} each` : 'Price loading'}
                />
                <MetadataPill
                  icon={<Lock size={15} />}
                  label={event?.is_password_protected ? 'Protected event' : 'Open gallery'}
                />
              </div>
              {event && (
                <p className="mt-4 max-w-3xl text-sm leading-6 text-content-muted sm:text-base">
                  {eventDescription}
                </p>
              )}
            </div>

            <div className="grid min-w-0 grid-cols-3 gap-2 lg:w-full lg:max-w-sm lg:gap-3">
              <GalleryStat label="Photos" value={data?.total ?? event?.photo_count ?? '-'} />
              <GalleryStat label="Selected" value={selectedCount} />
              <GalleryStat label="Total" value={event ? formatMoney(selectedTotal, event.currency) : '-'} />
            </div>
          </div>

          {selectedCount > 0 && (
            <div className="flex flex-col gap-3 rounded border border-sky-500/30 bg-sky-500/10 p-3 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex min-w-0 items-center gap-3">
                <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded bg-sky-500 text-white">
                  <ShoppingBag size={18} />
                </span>
                <div className="min-w-0">
                  <p className="truncate text-sm font-semibold text-content">
                    {selectedCount} selected photo{selectedCount === 1 ? '' : 's'}
                  </p>
                  <p className="text-sm text-content-muted">
                    {event && formatMoney(selectedTotal, event.currency)}
                  </p>
                </div>
              </div>
              <Link
                to="/cart" state={{ fromGallery: true }}
                className="inline-flex min-h-10 items-center justify-center rounded bg-sky-500 px-4 py-2 text-sm font-semibold text-white transition-colors hover:bg-sky-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500"
              >
                Review selected
              </Link>
            </div>
          )}
        </section>
      )}

      {!eventError && isEventLocked && !eventAccessToken && (
        <section className="mx-auto max-w-lg rounded-lg border border-surface-700 bg-surface-900 p-5 sm:p-6">
          <div className="flex items-start gap-3">
            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded bg-surface-800 text-content">
              <Lock size={18} />
            </span>
            <div>
              <h2 className="font-semibold text-content">This event is protected</h2>
              <p className="mt-1 text-sm leading-6 text-content-muted">
                Enter the event secret to view and select photos.
              </p>
              {event?.access_hint && (
                <p className="mt-2 text-sm text-content-muted">Hint: {event.access_hint}</p>
              )}
            </div>
          </div>

          <form onSubmit={handleUnlock} className="mt-5 space-y-3">
            <label className="block text-sm font-medium text-content" htmlFor="event-secret">
              Event secret
            </label>
            <input
              id="event-secret"
              type="password"
              value={unlockSecret}
              onChange={(e) => setUnlockSecret(e.target.value)}
              placeholder="Enter event secret"
              className="min-h-11 w-full rounded border border-surface-600 bg-surface-800 px-3 py-2 text-sm text-content placeholder:text-content-muted focus:outline-none focus:ring-2 focus:ring-sky-500"
            />
            {unlockError && <p className="text-sm text-red-400">{unlockError}</p>}
            <Button type="submit" loading={unlocking} className="min-h-11 w-full sm:w-auto">
              Unlock event
            </Button>
          </form>
        </section>
      )}

      {canBrowse && (
        <section className="space-y-5 pb-24 md:pb-0"
          onFocus={(e) => setEditing(e.target instanceof HTMLInputElement)}
          onBlur={() => setEditing(false)}>
          <div className="rounded-lg border border-surface-700 bg-surface-900 p-4">
            <div className="mb-4 flex items-center gap-2 text-sm font-semibold text-content">
              <SlidersHorizontal size={17} />
              Find photos
            </div>
            <p className="mb-3 text-xs text-content-muted">UK time (GMT or BST). The entire end minute is included.</p>
            <form onSubmit={handleFilterSubmit} className="grid min-w-0 gap-3 lg:grid-cols-[minmax(0,1fr)_minmax(0,11rem)_minmax(0,11rem)_auto_auto] lg:items-end">
              <label className="block min-w-0">
                <span className="mb-1.5 block text-xs font-medium uppercase tracking-[0.12em] text-content-muted">
                  Bib number
                </span>
                <div className="relative min-w-0">
                  <Search size={16} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-content-muted" />
                  <input
                    type="text"
                    value={bibInput}
                    onChange={(e) => setBibInput(e.target.value)}
                    placeholder="Search bib"
                    className="min-h-11 w-full min-w-0 rounded border border-surface-600 bg-surface-800 px-9 py-2 text-sm text-content placeholder:text-content-muted focus:outline-none focus:ring-2 focus:ring-sky-500"
                  />
                </div>
              </label>

              <div className="grid min-w-0 grid-cols-1 gap-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] lg:contents">
                <label className="block min-w-0">
                  <span className="mb-1.5 block truncate text-xs font-medium uppercase tracking-[0.12em] text-content-muted">
                    Start time
                  </span>
                  <div className="relative min-w-0">
                    <Clock3 size={16} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-content-muted" />
                    <input
                      type="text"
                      inputMode="numeric"
                      pattern="(0[0-9]|1[0-9]|2[0-3]):[0-5][0-9]"
                      maxLength={5}
                      value={startTimeInput}
                      onChange={(e) => setStartTimeInput(formatTimeInput(e.target.value))}
                      placeholder="HH:MM"
                      title="Use 24-hour time, for example 09:30"
                      className="min-h-11 w-full min-w-0 rounded border border-surface-600 bg-surface-800 px-9 py-2 text-sm text-content placeholder:text-content-muted focus:outline-none focus:ring-2 focus:ring-sky-500"
                    />
                  </div>
                </label>

                <label className="block min-w-0">
                  <span className="mb-1.5 block truncate text-xs font-medium uppercase tracking-[0.12em] text-content-muted">
                    End time
                  </span>
                  <div className="relative min-w-0">
                    <Clock3 size={16} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-content-muted" />
                    <input
                      type="text"
                      inputMode="numeric"
                      pattern="(0[0-9]|1[0-9]|2[0-3]):[0-5][0-9]"
                      maxLength={5}
                      value={endTimeInput}
                      onChange={(e) => setEndTimeInput(formatTimeInput(e.target.value))}
                      placeholder="HH:MM"
                      title="Use 24-hour time, for example 10:45"
                      className="min-h-11 w-full min-w-0 rounded border border-surface-600 bg-surface-800 px-9 py-2 text-sm text-content placeholder:text-content-muted focus:outline-none focus:ring-2 focus:ring-sky-500"
                    />
                  </div>
                </label>
              </div>

              <div className="grid min-w-0 grid-cols-2 gap-3 lg:contents">
                <Button type="submit" className="min-h-11 w-full lg:w-auto">
                  Apply
                </Button>
                <Button
                  type="button"
                  variant="secondary"
                  className="min-h-11 w-full lg:w-auto"
                  onClick={clearFilters}
                  disabled={!hasActiveFilters && !bibInput && !startTimeInput && !endTimeInput}
                >
                  Clear
                </Button>
              </div>
            </form>

            {event && (
              <CaptureTimeline slug={event.slug} token={eventAccessToken ?? undefined}
                bib={bib} start={startTime} end={endTime}
                onSelect={(from, until) => {
                  setStartTimeInput(from ?? '')
                  setEndTimeInput(until ?? '')
                  nav.change({ page: 1, startTime: from, endTime: until })
                }}
              />
            )}

            {hasActiveFilters && (
              <div className="mt-4 flex flex-wrap items-center gap-2">
                <span className="text-xs font-medium uppercase tracking-[0.12em] text-content-muted">
                  Active
                </span>
                {bib && (
                  <FilterPill
                    label={`Bib ${bib}`}
                    onClear={() => {
                      nav.change({ page: 1, bib: undefined })
                    }}
                  />
                )}
                {startTime && (
                  <FilterPill
                    label={`From ${startTime}`}
                    onClear={() => {
                      nav.change({ page: 1, startTime: undefined })
                    }}
                  />
                )}
                {endTime && (
                  <FilterPill
                    label={`Until ${endTime}`}
                    onClear={() => {
                      nav.change({ page: 1, endTime: undefined })
                    }}
                  />
                )}
              </div>
            )}
          </div>

          <div ref={resultsRef} id="gallery-results" tabIndex={-1} className="scroll-mt-20 space-y-4 outline-none" aria-busy={photosLoading}>
            {(eventLoading || photosLoading) && <PhotoSkeleton />}

            {photosError && !photosLoading && (
              <div className="flex min-h-72 flex-col items-center justify-center gap-3 rounded-lg border border-surface-700 bg-surface-900 px-4 text-center text-content-muted">
                <ImageOff size={36} />
                <p className="font-medium text-content">Photos could not be loaded</p>
                <Button variant="secondary" onClick={() => void reloadPhotos()}>Retry this page</Button>
              </div>
            )}

            {data && data.photos.length === 0 && !photosLoading && (
              <div className="flex min-h-72 flex-col items-center justify-center gap-3 rounded-lg border border-surface-700 bg-surface-900 px-4 text-center text-content-muted">
                <ImageOff size={36} />
                <p className="font-medium text-content">
                  {hasActiveFilters ? 'No photos match these filters' : 'No photos yet'}
                </p>
                <p className="max-w-sm text-sm">
                  {hasActiveFilters
                    ? 'Clear the filters or widen the time range to keep searching.'
                    : 'Photos will appear here once this event has been processed.'}
                </p>
                {hasActiveFilters && (
                  <Button type="button" variant="secondary" onClick={clearFilters}>
                    Clear filters
                  </Button>
                )}
              </div>
            )}

            {data && data.photos.length > 0 && event && (
              <>
                <div className="flex flex-wrap items-center justify-between gap-2 text-sm text-content-muted">
                  <p role="status" className="tabular-nums">
                    Showing <strong className="text-content">{(page - 1) * size + 1}–{(page - 1) * size + data.photos.length}</strong> of {data.total.toLocaleString('en-GB')} photos
                  </p>
                  <label className="flex items-center gap-2">Photos per page
                    <select className="min-h-11 rounded-md border border-surface-700 bg-surface-900 px-3 text-base text-content"
                      value={size} onChange={(e) => nav.resize(Number(e.target.value), data)}>
                      {pageSizes.map(n => <option key={n}>{n}</option>)}
                    </select>
                  </label>
                </div>
                <GalleryPagination label="Above photos" {...pager} />
                <div className="masonry">
                  {data.photos.map((photo) => (
                    <PhotoCard
                      key={photo.photo_id}
                      photo={photo}
                      eventId={event.id}
                      eventSlug={event.slug}
                      eventName={event.name}
                      onFullscreen={handleOpenViewer}
                    />
                  ))}
                </div>

                <GalleryPagination label="Below photos" {...pager} />
              </>
            )}
          </div>
        </section>
      )}

      {!activePhotoId && !editing && showBar && <SelectedActionBar navigation={pager.pages > 1
        ? <GalleryPagination mobile label="Browse photos" {...pager} />
        : undefined} />}

      {activePhotoId && activeViewerItem && event && data && (
        <FocusViewer
          items={viewerItems}
          activePhotoId={activePhotoId}
          total={data.total}
          eventId={event.id}
          eventSlug={event.slug}
          eventName={event.name}
          photoPricePence={event.effective_photo_price_pence}
          currency={event.currency}
          hasPrevious={hasPreviousViewer}
          hasNext={hasNextViewer}
          loadingDirection={viewerLoadingDirection}
          loadError={viewerLoadError}
          onPrevious={handleViewerPrevious}
          onNext={handleViewerNext}
          onSelectPhoto={setActivePhotoId}
          onClose={handleCloseViewer}
        />
      )}
      </PublicPageShell>
    </>
  )
}

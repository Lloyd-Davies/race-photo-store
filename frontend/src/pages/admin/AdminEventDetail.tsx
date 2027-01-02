import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, ArrowLeft, CheckCircle2, ExternalLink, Images, Pencil } from 'lucide-react'
import { fetchAdminEvents, fetchEventPhotoSummary, updateEvent, type Event, type EventPhotoSummary } from '../../api/events'
import { fetchSales } from '../../api/adminReports'
import Button from '../../components/Button'
import { Skeleton } from '../../components/Skeleton'
import EventMaintenance from './EventMaintenance'
import { moneyKept, salesNotes, shareSold } from './AdminSales'
import { STATUS_LABELS, formatBytes, plural } from './eventStatus'

const linkButton =
  'inline-flex items-center gap-1.5 rounded border border-surface-600 bg-surface-800 px-3 py-2 text-sm font-medium text-content transition-colors hover:bg-surface-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500'

function checks(event: Event, photos: EventPhotoSummary) {
  const total = photos.photo_count
  if (total === 0) {
    return [{ ok: false, title: 'No photos yet', note: 'Upload them from the desktop app.' }]
  }
  return [
    photos.missing_preview_count > 0
      ? { ok: false, title: `${plural(photos.missing_preview_count, 'preview')} missing`, note: 'Runners will see broken images. Upload the previews again from the desktop app.' }
      : { ok: true, title: 'Previews', note: `All ${total} uploaded` },
    photos.missing_original_count > 0
      ? { ok: false, title: `${plural(photos.missing_original_count, 'original')} missing`, note: 'Customers can buy these, but their orders wait until you upload the originals from the desktop app.' }
      : event.status === 'ARCHIVED'
        ? { ok: true, title: 'Originals', note: 'None reported missing' }
        : { ok: true, title: 'Originals', note: `All ${total} uploaded` },
    photos.bib_photo_count === 0
      ? { ok: false, title: 'No bib numbers', note: 'Runners cannot search by bib. Skip this if the event had none.' }
      : { ok: true, title: 'Bib numbers', note: `${photos.bib_photo_count} of ${total} photos (${Math.round((photos.bib_photo_count / total) * 100)}%)` },
    photos.untimed_photo_count > 0
      ? { ok: false, title: `${plural(photos.untimed_photo_count, 'photo')} without a time`, note: 'These appear at the end of the gallery and are left out of time filters.' }
      : { ok: true, title: 'Capture times', note: 'Every photo has one' },
  ]
}

function timeRange(photos: EventPhotoSummary) {
  if (!photos.first_captured_at || !photos.last_captured_at) return ''
  const first = new Date(photos.first_captured_at)
  const last = new Date(photos.last_captured_at)
  const day = (date: Date) => date.toLocaleDateString('en-GB', { dateStyle: 'medium', timeZone: 'Europe/London' })
  const time = (date: Date) => date.toLocaleTimeString('en-GB', { timeStyle: 'short', timeZone: 'Europe/London' })
  return day(first) === day(last)
    ? `${day(first)}, ${time(first)} to ${time(last)}`
    : `${day(first)}, ${time(first)} to ${day(last)}, ${time(last)}`
}

export default function AdminEventDetail() {
  const id = Number(useParams<{ eventId: string }>().eventId)
  const [maintenanceOpen, setMaintenanceOpen] = useState(false)
  const eventsQuery = useQuery({ queryKey: ['admin-events'], queryFn: fetchAdminEvents })
  const event = eventsQuery.data?.find((item) => item.id === id)
  const photosQuery = useQuery({
    queryKey: ['event-photo-summary', id],
    queryFn: () => fetchEventPhotoSummary(id),
    enabled: !!event,
    // Uploads arrive from the desktop app, so keep the counts moving.
    refetchInterval: 15000,
  })
  const photos = photosQuery.data
  const salesQuery = useQuery({ queryKey: ['admin-sales'], queryFn: fetchSales, enabled: !!event })
  const sales = salesQuery.data?.find((row) => row.event_id === id)
  const queryClient = useQueryClient()
  const publishMut = useMutation({
    mutationFn: () => updateEvent(id, { status: 'ACTIVE' }),
    onSuccess: () => {
      for (const key of ['admin-events', 'events', 'event']) void queryClient.invalidateQueries({ queryKey: [key] })
    },
  })

  return (
    <div className="max-w-3xl">
      <Link to="/admin/events" className="mb-6 inline-flex items-center gap-1 text-sm text-content-muted hover:text-content">
        <ArrowLeft size={16} />
        Events
      </Link>

      {eventsQuery.isLoading && <Skeleton className="h-24 rounded-xl" />}
      {eventsQuery.error && (
        <p role="alert" className="text-sm text-red-700 dark:text-red-400">{(eventsQuery.error as Error).message}</p>
      )}
      {eventsQuery.data && !event && <p className="text-sm text-content-muted">This event no longer exists.</p>}

      {event && (
        <>
          <div className="mb-8 flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
            <div className="min-w-0">
              <h1 className="text-xl font-bold text-content">{event.name}</h1>
              <p className="mt-1 text-sm text-content-muted">
                {new Date(event.date).toLocaleDateString('en-GB', { dateStyle: 'long' })}
                {event.location ? `, ${event.location}` : ''}
              </p>
              <p className="mt-1 text-sm text-content-muted">
                {STATUS_LABELS[event.status]}
                {event.is_password_protected ? ', password protected' : ''}
                {event.cover_url ? '' : ', no cover'}
                {`, ${plural(event.order_count ?? 0, 'order')}`}
              </p>
            </div>
            <div className="flex shrink-0 flex-wrap gap-2">
              <Link to={`/admin/events/${event.id}/photos`} className={linkButton}>
                <Images size={14} />
                Photos
              </Link>
              <Link to={`/admin/events?edit=${event.id}`} className={linkButton}>
                <Pencil size={14} />
                Edit
              </Link>
              {event.status === 'ACTIVE' && (
                <a href={`/events/${event.slug}`} target="_blank" rel="noreferrer" className={linkButton}>
                  <ExternalLink size={14} />
                  View gallery
                </a>
              )}
            </div>
          </div>

          {event.status === 'DRAFT' && (
            <div className="mb-8 flex flex-col gap-3 rounded-lg border border-sky-500/30 bg-sky-500/10 p-4 text-sm sm:flex-row sm:items-center sm:justify-between">
              <p className="text-content">Only you can see this draft. Check its photos, then publish it.</p>
              <Button size="sm" className="shrink-0" loading={publishMut.isPending} onClick={() => publishMut.mutate()}>Publish event</Button>
            </div>
          )}
          {publishMut.error && <p role="alert" className="mb-6 text-sm text-red-700 dark:text-red-400">{(publishMut.error as Error).message}</p>}

          <section aria-labelledby="photo-status" className="mb-10">
            <h2 id="photo-status" className="mb-3 font-semibold text-content">Photo status</h2>
            {photosQuery.isLoading && <Skeleton className="h-48 rounded-xl" />}
            {photosQuery.error && (
              <p role="alert" className="text-sm text-red-700 dark:text-red-400">{(photosQuery.error as Error).message}</p>
            )}
            {photos && (
              <>
                <ul className="divide-y divide-surface-700 border-y border-surface-700">
                  {checks(event, photos).map((check) => (
                    <li key={check.title} className="flex items-start gap-3 py-3 text-sm">
                      {check.ok
                        ? <CheckCircle2 size={18} aria-label="OK" className="mt-px shrink-0 text-green-700 dark:text-green-400" />
                        : <AlertTriangle size={18} aria-label="Check" className="mt-px shrink-0 text-amber-800 dark:text-amber-400" />}
                      <div className="min-w-0 sm:flex sm:flex-1 sm:gap-4">
                        <p className="font-medium text-content sm:w-52 sm:shrink-0">{check.title}</p>
                        <p className="text-content-muted">{check.note}</p>
                      </div>
                    </li>
                  ))}
                </ul>
                {photos.photo_count > 0 && (
                  <p className="mt-3 text-sm text-content-muted">
                    {timeRange(photos) && `Taken ${timeRange(photos)}. `}Files on this server: {formatBytes(photos.original_bytes)} of
                    originals and {formatBytes(photos.preview_bytes)} of previews.
                  </p>
                )}
              </>
            )}
          </section>

          {sales && event.status !== 'DRAFT' && (
            <section aria-labelledby="event-sales" className="mb-10">
              <h2 id="event-sales" className="mb-3 font-semibold text-content">Sales</h2>
              <dl className="grid grid-cols-2 gap-4 border-y border-surface-700 py-4 text-sm sm:grid-cols-4">
                {[
                  ['Money kept', moneyKept(sales)],
                  ['Paid orders', sales.paid_orders],
                  ['Photos sold', sales.photos_sold],
                  ['Gallery sold', shareSold(sales)],
                ].map(([label, value]) => (
                  <div key={label}>
                    <dt className="text-content-muted">{label}</dt>
                    <dd className="mt-0.5 font-medium tabular-nums text-content">{value}</dd>
                  </div>
                ))}
              </dl>
              {salesNotes(sales) && <p className="mt-3 text-sm text-content-muted">Includes {salesNotes(sales)}.</p>}
            </section>
          )}
          {salesQuery.error && <p role="alert" className="mb-10 text-sm text-red-700 dark:text-red-400">Sales could not be loaded. {(salesQuery.error as Error).message}</p>}

          <details onToggle={(e) => setMaintenanceOpen(e.currentTarget.open)}>
            <summary className="cursor-pointer py-2 text-sm font-medium text-content">Maintenance tools</summary>
            {maintenanceOpen && <div className="mt-2"><EventMaintenance event={event} /></div>}
          </details>
        </>
      )}
    </div>
  )
}

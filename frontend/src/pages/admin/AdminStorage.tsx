import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { copyAllToCloud, fetchStorage, type StorageEvent } from '../../api/adminReports'
import { startEventStorageMigration, type EventAssetMigration } from '../../api/events'
import Button from '../../components/Button'
import { Skeleton } from '../../components/Skeleton'
import { copyStatus, isCopying } from './copyStatus'
import { formatBytes, plural } from './eventStatus'

const KINDS = [
  { type: 'proofs', field: 'previews', bytes: 'preview_bytes', label: 'Previews' },
  { type: 'originals', field: 'originals', bytes: 'original_bytes', label: 'Originals' },
] as const

const isDone = (copy: EventAssetMigration) => copy.status === 'READY' && !copy.needs_recheck

export default function AdminStorage() {
  const queryClient = useQueryClient()
  const { data, isLoading, error } = useQuery({
    queryKey: ['admin-storage'],
    queryFn: fetchStorage,
    refetchInterval: (query) =>
      query.state.data?.events.some((event) => isCopying(event.previews) || isCopying(event.originals)) ? 5000 : false,
  })
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['admin-storage'] })
  const allMut = useMutation({ mutationFn: copyAllToCloud, onSuccess: refresh })
  const oneMut = useMutation({
    mutationFn: ({ eventId, type }: { eventId: number; type: 'proofs' | 'originals' }) =>
      startEventStorageMigration(eventId, type),
    onSuccess: refresh,
  })
  const events = data?.events.filter((event) => event.photo_count > 0) ?? []
  const mutationError = allMut.error || oneMut.error

  const blocked = (event: StorageEvent, type: 'proofs' | 'originals') =>
    type === 'originals' && (event.status === 'ARCHIVED' ? 'Restore this event first'
      : event.previews.status !== 'READY' ? 'Copy previews first' : null)

  return (
    <div className="max-w-5xl">
      <h1 className="text-xl font-bold text-content">Cloud storage</h1>
      <p className="mb-6 mt-1 max-w-prose text-sm text-content-muted">
        Copies photos to R2 and checks that every file matches this server. Nothing is deleted here.
        Customers use the cloud copies only after the server's storage settings are changed.
      </p>
      {isLoading && <Skeleton className="h-64 rounded-xl" />}
      {error && <p role="alert" className="text-sm text-red-700 dark:text-red-400">{(error as Error).message}</p>}
      {mutationError && <p role="alert" className="mb-4 text-sm text-red-700 dark:text-red-400">{(mutationError as Error).message}</p>}
      {data && !data.r2_configured && (
        <p className="mb-6 rounded border border-amber-500/30 bg-amber-500/10 p-3 text-sm text-content">
          R2 is not set up on this server, so copying is unavailable.
        </p>
      )}

      {data && (
        <div className="mb-8 grid gap-6 sm:grid-cols-2">
          {KINDS.map(({ type, field, bytes, label }) => {
            const done = events.filter((event) => isDone(event[field])).length
            const backend = type === 'proofs' ? data.previews_backend : data.originals_backend
            return (
              <section key={type} aria-label={label} className="border-t border-surface-700 pt-4 text-sm">
                <h2 className="font-semibold text-content">{label}</h2>
                <p className="mt-1 text-content-muted">
                  {done} of {plural(events.length, 'event')} copied and checked.{' '}
                  {formatBytes(events.reduce((sum, event) => sum + event[bytes], 0))} on this server.
                </p>
                <p className="mt-1 text-content-muted">
                  Customers currently get these from {backend === 'r2' ? 'R2' : 'this server'}.
                </p>
                <Button className="mt-3" size="sm" variant="secondary"
                  disabled={!data.r2_configured || done === events.length || allMut.isPending}
                  loading={allMut.isPending && allMut.variables === type}
                  onClick={() => allMut.mutate(type)}>
                  Copy all {label.toLowerCase()}
                </Button>
                {allMut.data && allMut.variables === type && (
                  <p role="status" className="mt-2 text-content-muted">
                    {allMut.data.queued ? `${plural(allMut.data.queued, 'event')} queued.` : 'Nothing was queued.'}
                    {allMut.data.skipped.length > 0 &&
                      ` Skipped until previews are copied or the event is restored: ${allMut.data.skipped.join(', ')}.`}
                  </p>
                )}
              </section>
            )
          })}
        </div>
      )}

      {data && events.length === 0 && <p className="text-sm text-content-muted">No events have photos yet.</p>}
      <ul className="divide-y divide-surface-700 border-t border-surface-700">
        {events.map((event) => (
          <li key={event.event_id} className="grid gap-x-6 gap-y-3 py-4 text-sm md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_minmax(0,1fr)]">
            <div className="min-w-0">
              <Link to={`/admin/events/${event.event_id}`} className="font-medium text-content hover:underline">{event.name}</Link>
              <p className="text-xs text-content-muted">{plural(event.photo_count, 'photo')}</p>
            </div>
            {KINDS.map(({ type, field, bytes, label }) => {
              const copy = event[field]
              const status = copyStatus(copy)
              const reason = blocked(event, type)
              return (
                <div key={type} className="flex min-w-0 items-start justify-between gap-3">
                  <div className="min-w-0">
                    <p className={status.className}>{label}: {status.label}</p>
                    <p className="text-xs text-content-muted">{reason && !isDone(copy) ? reason : formatBytes(event[bytes])}</p>
                    {copy.error && <p className="mt-1 break-words text-xs text-red-700 dark:text-red-400">{copy.error}</p>}
                  </div>
                  <Button size="sm" variant="ghost" aria-label={`${status.action} ${label.toLowerCase()} for ${event.name}`}
                    disabled={!data?.r2_configured || !!reason || isCopying(copy) || oneMut.isPending}
                    onClick={() => oneMut.mutate({ eventId: event.event_id, type })}>
                    {status.action}
                  </Button>
                </div>
              )
            })}
          </li>
        ))}
      </ul>
    </div>
  )
}

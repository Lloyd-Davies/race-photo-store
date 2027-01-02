import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, ChevronLeft, ChevronRight, EyeOff, X } from 'lucide-react'
import {
  allowDeletedPhotos,
  deletePhotos,
  fetchAdminGallery,
  setPhotoBibs,
  setPhotosHidden,
  type GalleryFilter,
  type GalleryPhoto,
} from '../../api/adminGallery'
import { fetchAdminEvents } from '../../api/events'
import Button from '../../components/Button'
import GalleryPagination from '../../components/GalleryPagination'
import { Skeleton } from '../../components/Skeleton'
import { plural } from './eventStatus'

const FILTERS: { value: GalleryFilter; label: string }[] = [
  { value: 'all', label: 'All photos' },
  { value: 'hidden', label: 'Hidden' },
  { value: 'no_bib', label: 'No bib number' },
  { value: 'no_original', label: 'Full-size photo missing' },
]
const field = 'rounded-md border border-surface-600 bg-surface-800 px-3 py-2 text-sm text-content placeholder:text-content-muted focus:outline-none focus:ring-1 focus:ring-sky-500'
const iconButton = 'inline-flex h-11 w-11 items-center justify-center rounded text-content hover:bg-surface-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 disabled:opacity-40'

const parseBibs = (value: string) => value.split(/[\s,]+/).filter(Boolean)

interface ViewerProps {
  photo: GalleryPhoto
  busy: boolean
  error: Error | null
  onClose: () => void
  onPrevious?: () => void
  onNext?: () => void
  onSaveBibs: (bibs: string[]) => void
  onHide: (hidden: boolean) => void
  onDelete: () => void
}

function PhotoDialog({ photo, busy, error, onClose, onPrevious, onNext, onSaveBibs, onHide, onDelete }: ViewerProps) {
  const dialog = useRef<HTMLDialogElement>(null)
  const saved = photo.bibs.join(', ')
  const [bibs, setBibs] = useState(saved)
  useEffect(() => { dialog.current?.showModal() }, [])
  useEffect(() => { setBibs(saved) }, [photo.photo_id, saved])
  const changed = parseBibs(bibs).join() !== photo.bibs.join()
  // Moving on with an unsaved correction would silently lose it.
  const leave = (action?: () => void) => {
    if (!changed || window.confirm('Discard the unsaved bib numbers?')) action?.()
  }

  return (
    <dialog ref={dialog} aria-label={`Photo ${photo.photo_id}`}
      onCancel={(e) => { e.preventDefault(); leave(onClose) }}
      className="m-auto max-h-[94vh] w-[min(64rem,96vw)] overflow-y-auto rounded-xl border border-surface-700 bg-surface-900 p-0 text-content backdrop:bg-black/70">
      <div className="flex items-center justify-between gap-2 border-b border-surface-700 px-4 py-2">
        <p className="min-w-0 truncate text-sm font-medium">{photo.photo_id}</p>
        <div className="flex shrink-0">
          <button type="button" className={iconButton} aria-label="Previous photo" disabled={!onPrevious} onClick={() => leave(onPrevious)}><ChevronLeft size={20} /></button>
          <button type="button" className={iconButton} aria-label="Next photo" disabled={!onNext} onClick={() => leave(onNext)}><ChevronRight size={20} /></button>
          <button type="button" className={iconButton} aria-label="Close" onClick={() => leave(onClose)}><X size={20} /></button>
        </div>
      </div>
      <div className="grid md:grid-cols-[minmax(0,1fr)_18rem]">
        <div className="flex items-center justify-center bg-surface-950">
          <img key={photo.photo_id} src={photo.preview_url} alt={`Photo ${photo.photo_id}`} className="max-h-[50vh] w-full object-contain md:max-h-[78vh]" />
        </div>
        <div className="space-y-5 p-4 text-sm">
          <form onSubmit={(e) => { e.preventDefault(); onSaveBibs(parseBibs(bibs)) }}>
            <label htmlFor="photo-bibs" className="mb-1 block font-medium">Bib numbers</label>
            <input id="photo-bibs" value={bibs} onChange={(e) => setBibs(e.target.value)} autoComplete="off" className={`w-full ${field}`} />
            <p className="mt-1 text-xs text-content-muted">Separate several with commas. Later automatic uploads won't change your correction.</p>
            <Button type="submit" size="sm" className="mt-3" disabled={!changed || busy}>Save bib numbers</Button>
          </form>
          <div className="space-y-1 text-content-muted">
            <p>{photo.captured_at
              ? `Taken ${new Date(photo.captured_at).toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'medium', timeZone: 'Europe/London' })}`
              : 'No capture time'}</p>
            {!photo.has_original && <p className="text-amber-800 dark:text-amber-400">Full-size photo not uploaded</p>}
            <p>{photo.hidden_until_original ? 'Hidden until its full-size file is uploaded, because a deleted photo had this number' : photo.is_hidden ? 'Hidden from the gallery' : 'Shown in the gallery'}</p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button size="sm" variant="secondary" disabled={busy} onClick={() => onHide(!photo.is_hidden)}>
              {photo.is_hidden ? 'Show in gallery' : 'Hide from gallery'}
            </Button>
            <Button size="sm" variant="danger" disabled={busy || photo.has_orders} onClick={onDelete}>Delete</Button>
          </div>
          {photo.has_orders && <p className="text-xs text-content-muted">A customer has ordered this photo, so it can be hidden but not deleted.</p>}
          {error && <p role="alert" className="text-red-700 dark:text-red-400">{error.message}</p>}
        </div>
      </div>
    </dialog>
  )
}

export default function AdminGallery() {
  const eventId = Number(useParams<{ eventId: string }>().eventId)
  const queryClient = useQueryClient()
  const [params, setParams] = useSearchParams()
  const page = Math.max(1, Number(params.get('page')) || 1)
  const bib = params.get('bib') ?? ''
  const show = FILTERS.find((filter) => filter.value === params.get('show'))?.value ?? 'all'
  const [bibInput, setBibInput] = useState(bib)
  const [picked, setSelected] = useState<Set<string>>(new Set())
  const [openId, setOpenId] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const events = useQuery({ queryKey: ['admin-events'], queryFn: fetchAdminEvents })
  const event = events.data?.find((item) => item.id === eventId)
  const queryKey = ['admin-gallery', eventId, page, show, bib]
  const { data, isLoading, error } = useQuery({
    queryKey, queryFn: () => fetchAdminGallery(eventId, page, show, bib),
  })

  function go(next: { page?: number; show?: string; bib?: string }) {
    const values = { page: String(next.page ?? 1), show: next.show ?? show, bib: next.bib ?? bib }
    setSelected(new Set())
    setNotice(null)
    setParams(Object.fromEntries(Object.entries(values).filter(([key, value]) => value && value !== { page: '1', show: 'all', bib: '' }[key])))
  }

  // Removing the last photos on the final page leaves it empty.
  useEffect(() => {
    if (data && page > data.pages) go({ page: data.pages })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, page])

  const refresh = () => {
    for (const key of ['admin-gallery', 'admin-events', 'event-photo-summary', 'photos', 'admin-attention']) {
      void queryClient.invalidateQueries({ queryKey: [key] })
    }
  }
  const hideMut = useMutation({
    mutationFn: ({ ids, hidden }: { ids: string[]; hidden: boolean }) => setPhotosHidden(eventId, ids, hidden),
    onSuccess: (photos, { hidden }) => {
      setNotice(`${plural(photos.length, 'photo')} ${hidden
        ? 'hidden. Saved copies of the preview can stay viewable for up to an hour.' : 'shown.'}`)
      setSelected(new Set())
      refresh()
    },
  })
  const bibMut = useMutation({
    mutationFn: ({ id, bibs }: { id: string; bibs: string[] }) => setPhotoBibs(eventId, id, bibs),
    onSuccess: refresh,
  })
  const deleteMut = useMutation({
    mutationFn: (ids: string[]) => deletePhotos(eventId, ids),
    onSuccess: ({ deleted, kept_with_orders: kept }) => {
      setNotice(`${plural(deleted.length, 'photo')} deleted.${kept.length
        ? ` ${plural(kept.length, 'photo')} kept because customers ordered ${kept.length === 1 ? 'it' : 'them'}. Hide ${kept.length === 1 ? 'it' : 'them'} instead.` : ''}`)
      setSelected(new Set())
      setOpenId(null)
      refresh()
    },
  })
  const allowMut = useMutation({
    mutationFn: () => allowDeletedPhotos(eventId),
    onSuccess: () => { setNotice('The desktop app can upload the deleted photos again.'); refresh() },
  })
  const busy = hideMut.isPending || bibMut.isPending || deleteMut.isPending || allowMut.isPending
  const actionError = hideMut.error || bibMut.error || deleteMut.error || allowMut.error

  const photos = data?.photos ?? []
  // An edit can move a picked photo off this page; never act on one that is out of sight.
  const selected = new Set(photos.map((photo) => photo.photo_id).filter((id) => picked.has(id)))
  const openIndex = photos.findIndex((photo) => photo.photo_id === openId)
  const openPhoto = photos[openIndex]
  const selectedIds = [...selected]
  const selectedPhotos = photos.filter((photo) => selected.has(photo.photo_id))

  function open(id: string | null) {
    hideMut.reset(); bibMut.reset(); deleteMut.reset(); allowMut.reset()
    setOpenId(id)
  }
  function toggle(id: string) {
    setSelected((current) => {
      const next = new Set(current)
      if (!next.delete(id)) next.add(id)
      return next
    })
  }
  function confirmDelete(ids: string[]) {
    const what = ids.length === 1 ? 'this photo' : `these ${ids.length} photos`
    if (window.confirm(`Permanently delete ${what}?\n\nThe preview and full-size files are removed from the store and cannot be recovered here. The desktop app will not upload them again. Photos customers have ordered are kept.`)) {
      deleteMut.mutate(ids)
    }
  }
  function search(e: FormEvent) {
    e.preventDefault()
    go({ bib: bibInput.trim() })
  }

  return (
    <div className={selected.size ? 'pb-20' : ''}>
      <Link to={`/admin/events/${eventId}`} className="mb-6 inline-flex items-center gap-1 text-sm text-content-muted hover:text-content">
        <ArrowLeft size={16} />
        {event?.name ?? 'Event'}
      </Link>
      <h1 className="text-xl font-bold text-content">Photos</h1>
      <p className="mb-5 mt-1 text-sm text-content-muted">
        {data ? `${plural(data.total, 'photo')}${show === 'all' && !bib ? `, ${data.hidden_count} hidden` : ' found'}` : ' '}
      </p>

      <div className="mb-4 flex flex-wrap gap-2">
        <form onSubmit={search} className="flex min-w-0 flex-1 gap-2 sm:flex-none">
          <input aria-label="Bib number" value={bibInput} onChange={(e) => setBibInput(e.target.value)} placeholder="Bib number" className={`min-w-0 flex-1 sm:w-40 ${field}`} />
          <Button type="submit" size="sm" variant="secondary">Find</Button>
          {bib && <Button size="sm" variant="ghost" onClick={() => { setBibInput(''); go({ bib: '' }) }}>Clear</Button>}
        </form>
        <select aria-label="Show" value={show} onChange={(e) => go({ show: e.target.value })} className={`w-full sm:w-auto ${field}`}>
          {FILTERS.map((filter) => <option key={filter.value} value={filter.value}>{filter.label}</option>)}
        </select>
      </div>

      {(error || (actionError && !openPhoto)) && (
        <p role="alert" className="mb-4 text-sm text-red-700 dark:text-red-400">{((error || actionError) as Error).message}</p>
      )}
      <p role="status" className={notice ? 'mb-4 text-sm text-content' : 'sr-only'}>{notice}</p>

      {photos.length > 0 && (
        <div className="mb-4 border-y border-surface-700 text-sm">
          <label className="flex min-h-11 w-fit cursor-pointer items-center gap-2 text-content">
            <input type="checkbox" className="h-4 w-4"
              checked={selected.size === photos.length}
              ref={(input) => { if (input) input.indeterminate = selected.size > 0 && selected.size < photos.length }}
              onChange={() => setSelected(selected.size === photos.length ? new Set() : new Set(photos.map((photo) => photo.photo_id)))} />
            Select page
          </label>
        </div>
      )}
      {selected.size > 0 && (
        <div role="region" aria-label="Selected photos"
          className="fixed inset-x-0 bottom-[calc(4rem+env(safe-area-inset-bottom))] z-40 flex min-h-14 items-center gap-2 border-t border-surface-700 bg-surface-900 px-4 py-2 text-sm md:bottom-0 md:left-48 md:px-8">
          <p className="mr-auto tabular-nums text-content">{selected.size} selected</p>
          <Button size="sm" variant="ghost" onClick={() => setSelected(new Set())}>Clear</Button>
          {selectedPhotos.some((photo) => !photo.is_hidden) && (
            <Button size="sm" variant="secondary" disabled={busy} onClick={() => hideMut.mutate({ ids: selectedIds, hidden: true })}>Hide</Button>
          )}
          {selectedPhotos.some((photo) => photo.is_hidden) && (
            <Button size="sm" variant="secondary" disabled={busy} onClick={() => hideMut.mutate({ ids: selectedIds, hidden: false })}>Show</Button>
          )}
          <Button size="sm" variant="danger" disabled={busy} onClick={() => confirmDelete(selectedIds)}>Delete</Button>
        </div>
      )}

      {isLoading && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
          {Array.from({ length: 10 }, (_, i) => <Skeleton key={i} className="aspect-[4/3] rounded" />)}
        </div>
      )}
      {data && photos.length === 0 && (
        <p className="py-12 text-center text-sm text-content-muted">
          {show === 'all' && !bib ? 'No photos yet. Upload them from the desktop app.' : 'No photos match.'}
        </p>
      )}
      <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
        {photos.map((photo) => (
          <li key={photo.photo_id} className={`relative min-w-0 rounded ${selected.has(photo.photo_id) ? 'ring-2 ring-sky-500' : ''}`}>
            <button type="button" onClick={() => open(photo.photo_id)} aria-label={`Edit ${photo.photo_id}`}
              className="block aspect-[4/3] w-full overflow-hidden rounded bg-surface-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500">
              <img src={photo.preview_url} alt="" loading="lazy" decoding="async"
                className={`h-full w-full object-contain ${photo.is_hidden ? 'opacity-40' : ''}`} />
            </button>
            <label className="absolute left-0 top-0 flex h-11 w-11 cursor-pointer items-center justify-center">
              <span className="flex h-6 w-6 items-center justify-center rounded bg-black/60">
                <input type="checkbox" className="h-4 w-4" aria-label={`Select ${photo.photo_id}`}
                  checked={selected.has(photo.photo_id)} onChange={() => toggle(photo.photo_id)} />
              </span>
            </label>
            <div className="px-1 py-1.5 text-xs">
              <p className="truncate text-content">{photo.bibs.length ? photo.bibs.join(', ') : 'No bib'}</p>
              {photo.is_hidden && <p className="flex items-center gap-1 text-content-muted"><EyeOff size={12} aria-hidden /> Hidden</p>}
              {!photo.has_original && <p className="text-amber-800 dark:text-amber-400">Full-size missing</p>}
            </div>
          </li>
        ))}
      </ul>

      {data && data.pages > 1 && (
        <div className="mt-6">
          <GalleryPagination label="Photo pages" page={page} pages={data.pages} onPage={(next) => go({ page: next })} />
          <div className="md:hidden">
            <GalleryPagination mobile label="Photo pages" page={page} pages={data.pages} onPage={(next) => go({ page: next })} />
          </div>
        </div>
      )}

      {!!data?.deleted_count && (
        <div className="mt-8 flex flex-wrap items-center gap-3 border-t border-surface-700 pt-4 text-sm text-content-muted">
          <p>{plural(data.deleted_count, 'deleted photo')} kept out of desktop uploads.</p>
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => {
            if (window.confirm('Let the desktop app upload the deleted photos again?\n\nAny that are still in its output folder will return to the gallery with the next upload.')) allowMut.mutate()
          }}>Allow again</Button>
        </div>
      )}

      {openPhoto && (
        <PhotoDialog
          photo={openPhoto}
          busy={busy}
          error={actionError as Error | null}
          onClose={() => open(null)}
          onPrevious={openIndex > 0 ? () => open(photos[openIndex - 1].photo_id) : undefined}
          onNext={openIndex < photos.length - 1 ? () => open(photos[openIndex + 1].photo_id) : undefined}
          onSaveBibs={(bibs) => bibMut.mutate({ id: openPhoto.photo_id, bibs })}
          onHide={(hidden) => hideMut.mutate({ ids: [openPhoto.photo_id], hidden })}
          onDelete={() => confirmDelete([openPhoto.photo_id])}
        />
      )}
    </div>
  )
}

import { apiBlob, ApiError } from '../../api/client'
import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Plus, Search, CalendarDays, ImageIcon, MapPin, Pencil, Trash2 } from 'lucide-react'
import {
  fetchAdminEvents,
  createEvent,
  updateEvent,
  uploadEventCover,
  clearEventCover,
  deleteEvent,
  type Event,
} from '../../api/events'
import Button from '../../components/Button'
import { Skeleton } from '../../components/Skeleton'
import { formatMoney } from '../../utils/money'
import { STATUS_LABELS, eventWarnings, matchesSearch, plural } from './eventStatus'

interface CreateForm {
  slug: string
  name: string
  date: string
  location: string
  is_password_protected: boolean
  access_secret: string
  access_hint: string
  override_price: boolean
  photo_price_pounds: string
  draft: boolean
}

const EMPTY_FORM: CreateForm = {
  slug: '',
  name: '',
  date: '',
  location: '',
  is_password_protected: false,
  access_secret: '',
  access_hint: '',
  override_price: false,
  photo_price_pounds: '',
  draft: true,
}

interface EditForm {
  name: string
  date: string
  location: string
  status: Event['status']
  is_password_protected: boolean
  access_hint: string
  access_secret: string
  clear_access_secret: boolean
  override_price: boolean
  photo_price_pounds: string
}

function slugify(v: string) {
  return v
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-|-$/g, '')
}

function AdminCover({ url }: { url: string }) {
  const [src, setSrc] = useState<string>()
  useEffect(() => {
    let active = true
    let objectUrl: string | undefined
    apiBlob(url.replace(/^\/api\//, '/')).then(blob => {
      if (!active) return
      objectUrl = URL.createObjectURL(blob)
      setSrc(objectUrl)
    }).catch(() => { if (active) setSrc(undefined) })
    return () => {
      active = false
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [url])
  return src ? <img src={src} alt="" className="h-full w-full object-cover" /> : null
}

export default function AdminEvents() {
  const qc = useQueryClient()
  const [form, setForm] = useState<CreateForm>(EMPTY_FORM)
  const [errors, setErrors] = useState<Partial<Record<keyof CreateForm, string>>>({})
  const [slugEdited, setSlugEdited] = useState(false)
  const [showForm, setShowForm] = useState(false)
  const [editingEventId, setEditingEventId] = useState<number | null>(null)
  const [editForm, setEditForm] = useState<EditForm | null>(null)
  const [editError, setEditError] = useState<string | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<Event | null>(null)
  const [deleteFiles, setDeleteFiles] = useState(false)
  const [forceInfo, setForceInfo] = useState<{ ordersAffected: number } | null>(null)
  const [forceConfirmed, setForceConfirmed] = useState(false)
  const [coverFile, setCoverFile] = useState<File | null>(null)
  const [coverInputKey, setCoverInputKey] = useState(0)
  const [createCover, setCreateCover] = useState<File | null>(null)
  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState<'ALL' | Event['status']>('ALL')
  const [searchParams, setSearchParams] = useSearchParams()

  const { data: events, isLoading } = useQuery({
    queryKey: ['admin-events'],
    queryFn: fetchAdminEvents,
  })

  // Separate from creation: if the cover fails the event still exists, and a
  // retry sends only the cover.
  const newCoverMut = useMutation({
    mutationFn: ({ eventId, file }: { eventId: number; name: string; file: File }) => uploadEventCover(eventId, file),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['admin-events'] })
      qc.invalidateQueries({ queryKey: ['events'] })
    },
  })

  const createMut = useMutation({
    mutationFn: () =>
      createEvent({
        slug: form.slug,
        name: form.name,
        date: form.date,
        location: form.location || undefined,
        status: form.draft ? 'DRAFT' : 'ACTIVE',
        is_password_protected: form.is_password_protected,
        access_secret: form.is_password_protected ? form.access_secret || undefined : undefined,
        access_hint: form.is_password_protected ? form.access_hint || undefined : undefined,
        photo_price_pence: form.override_price ? Math.round(Number(form.photo_price_pounds) * 100) : undefined,
      }),
    onSuccess: (created) => {
      qc.invalidateQueries({ queryKey: ['admin-events'] })
      qc.invalidateQueries({ queryKey: ['events'] })
      if (createCover) newCoverMut.mutate({ eventId: created.id, name: form.name, file: createCover })
      else newCoverMut.reset()
      closeCreateForm()
    },
  })

  const updateMut = useMutation({
    mutationFn: ({ eventId, body }: { eventId: number; body: EditForm }) =>
      updateEvent(eventId, {
        name: body.name,
        date: body.date,
        location: body.location || undefined,
        status: body.status,
        is_password_protected: body.is_password_protected,
        access_hint: body.is_password_protected ? body.access_hint || undefined : null,
        access_secret: body.access_secret || undefined,
        clear_access_secret: body.clear_access_secret || undefined,
        photo_price_pence: body.override_price ? Math.round(Number(body.photo_price_pounds) * 100) : undefined,
        clear_photo_price: !body.override_price || undefined,
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['admin-events'] })
      qc.invalidateQueries({ queryKey: ['events'] })
      setEditingEventId(null)
      setEditForm(null)
      setCoverFile(null)
    },
  })

  const uploadCoverMut = useMutation({
    mutationFn: ({ eventId, file }: { eventId: number; file: File }) => uploadEventCover(eventId, file),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['admin-events'] })
      qc.invalidateQueries({ queryKey: ['events'] })
      setCoverFile(null)
      setCoverInputKey((value) => value + 1)
    },
  })

  const clearCoverMut = useMutation({
    mutationFn: (eventId: number) => clearEventCover(eventId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['admin-events'] })
      qc.invalidateQueries({ queryKey: ['events'] })
      setCoverFile(null)
      setCoverInputKey((value) => value + 1)
    },
  })

  const deleteMut = useMutation({
    mutationFn: ({ eventId, opts }: { eventId: number; opts: { deleteFiles: boolean; force: boolean } }) =>
      deleteEvent(eventId, opts),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['admin-events'] })
      qc.invalidateQueries({ queryKey: ['events'] })
      closeDeleteModal()
    },
    onError: (err: Error) => {
      const detail = err instanceof ApiError && err.status === 409 ? err.detail : null
      const ordersAffected = (detail as { orders_affected?: unknown } | null)?.orders_affected
      if (typeof ordersAffected === 'number') {
        setForceInfo({ ordersAffected })
      }
    },
  })

  function closeCreateForm() {
    setForm(EMPTY_FORM)
    setSlugEdited(false)
    setErrors({})
    setCreateCover(null)
    setShowForm(false)
  }

  function openDeleteModal(event: Event) {
    setDeleteTarget(event)
    setDeleteFiles(false)
    setForceInfo(null)
    setForceConfirmed(false)
    deleteMut.reset()
  }

  function closeDeleteModal() {
    setDeleteTarget(null)
    setDeleteFiles(false)
    setForceInfo(null)
    setForceConfirmed(false)
    deleteMut.reset()
  }

  function handleDelete() {
    if (!deleteTarget) return
    deleteMut.mutate({ eventId: deleteTarget.id, opts: { deleteFiles, force: forceConfirmed } })
  }

  function handleField(field: 'slug' | 'name' | 'date' | 'location' | 'access_secret' | 'access_hint' | 'photo_price_pounds', value: string) {
    if (field === 'slug') setSlugEdited(value !== '')
    setForm((prev) => {
      const next = { ...prev, [field]: value }
      // Keep the slug in step with the name until it is edited by hand
      if (field === 'name' && !slugEdited) {
        next.slug = slugify(value)
      }
      return next
    })
    setErrors((prev) => ({ ...prev, [field]: undefined }))
  }

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    const errs: Partial<Record<keyof CreateForm, string>> = {}
    if (!form.slug) errs.slug = 'Required'
    if (!form.name) errs.name = 'Required'
    if (!form.date) errs.date = 'Required'
    if (form.is_password_protected && !form.access_secret.trim()) {
      errs.access_secret = 'Required for protected events'
    }
    if (form.override_price && (!form.photo_price_pounds || Number(form.photo_price_pounds) < 0)) {
      errs.photo_price_pounds = 'Enter a price of 0 or greater'
    }
    if (Object.keys(errs).length) { setErrors(errs); return }
    createMut.mutate()
  }

  function startEdit(event: Event) {
    setEditingEventId(event.id)
    setEditError(null)
    updateMut.reset()
    setEditForm({
      name: event.name,
      date: event.date.slice(0, 10),
      location: event.location ?? '',
      status: event.status,
      is_password_protected: event.is_password_protected,
      access_hint: event.access_hint ?? '',
      access_secret: '',
      clear_access_secret: false,
      override_price: event.photo_price_pence !== null && event.photo_price_pence !== undefined,
      photo_price_pounds: event.photo_price_pence != null ? (event.photo_price_pence / 100).toFixed(2) : '',
    })
    setCoverFile(null)
    setCoverInputKey((value) => value + 1)
  }

  // Opened from an event's own page with ?edit=<id>
  const editParam = searchParams.get('edit')
  useEffect(() => {
    if (!editParam || !events) return
    const event = events.find((item) => String(item.id) === editParam)
    if (event) startEdit(event)
    setSearchParams({}, { replace: true })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editParam, events])

  useEffect(() => {
    if (editingEventId !== null) {
      document.getElementById(`event-${editingEventId}`)?.scrollIntoView?.({ block: 'nearest' })
    }
  }, [editingEventId])

  const visibleEvents = (events ?? []).filter((event) =>
    event.id === editingEventId
    || ((statusFilter === 'ALL' || event.status === statusFilter) && matchesSearch(event, search.trim())))

  function saveEdit(eventId: number) {
    if (!editForm) return
    if (!editForm.name || !editForm.date) {
      setEditError('Enter an event name and date.')
      return
    }
    if (editForm.override_price && (!editForm.photo_price_pounds || Number(editForm.photo_price_pounds) < 0)) {
      setEditError('Enter a photo price of 0 or greater.')
      return
    }
    setEditError(null)
    updateMut.mutate({ eventId, body: editForm })
  }

  function uploadCover(eventId: number) {
    if (!coverFile) return
    uploadCoverMut.mutate({ eventId, file: coverFile })
  }

  return (
    <div>
      <div className="flex items-center justify-between mb-6">
        <h1 className="text-xl font-bold text-content">Events</h1>
        <Button size="sm" aria-expanded={showForm} disabled={newCoverMut.isPending} onClick={() => setShowForm((v) => !v)}>
          <Plus size={14} className="mr-1" />
          New event
        </Button>
      </div>

      {newCoverMut.isPending && (
        <p role="status" className="mb-6 text-sm text-content-muted">Uploading the cover for {newCoverMut.variables.name}…</p>
      )}
      {newCoverMut.isError && (
        <div role="alert" className="mb-6 rounded-lg border border-amber-500/30 bg-amber-500/10 p-4 text-sm text-content">
          <p className="font-medium">{newCoverMut.variables.name} was created, but its cover didn't upload.</p>
          <p className="mt-1 text-content-muted">{(newCoverMut.error as Error).message}</p>
          <div className="mt-3 flex gap-2">
            <Button size="sm" onClick={() => newCoverMut.mutate(newCoverMut.variables)}>Retry cover</Button>
            <Button size="sm" variant="ghost" onClick={() => newCoverMut.reset()}>Continue without it</Button>
          </div>
        </div>
      )}

      {/* Create form */}
      {showForm && (
        <form
          onSubmit={handleSubmit}
          className="bg-surface-800 border border-surface-600 rounded-xl p-6 mb-8 space-y-4"
        >
          <h2 className="font-semibold text-content text-sm mb-2">Create event</h2>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            {(
              [
                { key: 'name', label: 'Event name', type: 'text', placeholder: 'Spring 10k 2025' },
                { key: 'slug', label: 'Web address', type: 'text', placeholder: 'spring-10k-2025' },
                { key: 'date', label: 'Date', type: 'date', placeholder: '' },
                { key: 'location', label: 'Location (optional)', type: 'text', placeholder: 'London, UK' },
              ] as const
            ).map(({ key, label, type, placeholder }) => (
              <div key={key}>
                <label htmlFor={`new-event-${key}`} className="block text-xs text-content-muted mb-1">{label}</label>
                <input
                  id={`new-event-${key}`}
                  type={type}
                  value={form[key]}
                  onChange={(e) => handleField(key, e.target.value)}
                  placeholder={placeholder}
                  className="w-full bg-surface-900 border border-surface-600 rounded-md text-sm text-content px-3 py-2 focus:outline-none focus:ring-1 focus:ring-sky-500 placeholder:text-content-muted"
                />
                {errors[key] && (
                  <p className="text-xs text-red-700 dark:text-red-400 mt-1">{errors[key]}</p>
                )}
              </div>
            ))}
          </div>

          <div>
            <label htmlFor="new-event-cover" className="block text-xs text-content-muted mb-1">Cover image (optional)</label>
            <input
              id="new-event-cover"
              type="file"
              accept="image/jpeg,image/png,image/webp"
              onChange={(e) => setCreateCover(e.currentTarget.files?.[0] ?? null)}
              className="block w-full min-w-0 text-xs text-content file:mr-3 file:rounded file:border-0 file:bg-surface-700 file:px-3 file:py-2 file:text-xs file:font-medium file:text-content hover:file:bg-surface-600"
            />
          </div>

          <div className="space-y-3 pt-1">
            <label className="flex items-center gap-2 text-xs text-content cursor-pointer select-none">
              <input
                type="checkbox"
                checked={form.override_price}
                onChange={(e) => setForm((prev) => ({ ...prev, override_price: e.target.checked }))}
              />
              Override the default photo price for this event
            </label>
            {form.override_price && (
              <div className="max-w-xs">
                <label className="block text-xs text-content-muted mb-1">Photo price</label>
                <input
                  type="number"
                  min="0"
                  step="0.01"
                  value={form.photo_price_pounds}
                  onChange={(e) => handleField('photo_price_pounds', e.target.value)}
                  placeholder="5.00"
                  className="w-full bg-surface-900 border border-surface-600 rounded-md text-sm text-content px-3 py-2 focus:outline-none focus:ring-1 focus:ring-sky-500 placeholder:text-content-muted"
                />
                {errors.photo_price_pounds && (
                  <p className="text-xs text-red-700 dark:text-red-400 mt-1">{errors.photo_price_pounds}</p>
                )}
              </div>
            )}
          </div>

          <div className="space-y-3 pt-1">
            <label className="flex items-center gap-2 text-xs text-content cursor-pointer select-none">
              <input
                type="checkbox"
                checked={form.is_password_protected}
                onChange={(e) => setForm((prev) => ({ ...prev, is_password_protected: e.target.checked }))}
              />
              Protect this event with a secret
            </label>

            {form.is_password_protected && (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                  <label className="block text-xs text-content-muted mb-1">Event secret</label>
                  <input
                    type="password"
                    value={form.access_secret}
                    onChange={(e) => handleField('access_secret', e.target.value)}
                    className="w-full bg-surface-900 border border-surface-600 rounded-md text-sm text-content px-3 py-2 focus:outline-none focus:ring-1 focus:ring-sky-500"
                  />
                  {errors.access_secret && (
                    <p className="text-xs text-red-700 dark:text-red-400 mt-1">{errors.access_secret}</p>
                  )}
                </div>
                <div>
                  <label className="block text-xs text-content-muted mb-1">Access hint (optional)</label>
                  <input
                    type="text"
                    value={form.access_hint}
                    onChange={(e) => handleField('access_hint', e.target.value)}
                    className="w-full bg-surface-900 border border-surface-600 rounded-md text-sm text-content px-3 py-2 focus:outline-none focus:ring-1 focus:ring-sky-500"
                  />
                </div>
              </div>
            )}
          </div>

          <label className="flex items-center gap-2 text-xs text-content cursor-pointer select-none">
            <input
              type="checkbox"
              checked={form.draft}
              onChange={(e) => setForm((prev) => ({ ...prev, draft: e.target.checked }))}
            />
            Keep as a draft until I publish it
          </label>

          {createMut.error && (
            <p className="text-xs text-red-700 dark:text-red-400">
              {(createMut.error as Error).message ?? 'Failed to create event.'}
            </p>
          )}

          <p className="text-xs text-content-muted">
            {form.draft
              ? 'Only you can see a draft. Upload its photos, check them, then publish it from the event page.'
              : `The event goes live as soon as you create it${form.is_password_protected ? ', behind its password' : ''}.`}
          </p>

          <div className="flex gap-3 pt-2">
            <Button type="submit" size="sm" loading={createMut.isPending}>
              Create event
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => { closeCreateForm(); createMut.reset() }}
            >
              Cancel
            </Button>
          </div>
        </form>
      )}

      {/* Event list */}
      {isLoading && (
        <div className="space-y-3">
          {Array.from({ length: 4 }).map((_, i) => (
            <Skeleton key={i} className="h-16 rounded-xl" />
          ))}
        </div>
      )}

      {events && events.length === 0 && (
        <p className="text-sm text-content-muted text-center py-12">
          No events yet. Create one above.
        </p>
      )}

      {events && events.length > 0 && (
        <div className="mb-4 flex flex-col gap-2 sm:flex-row sm:items-center">
          <label className="relative block flex-1">
            <span className="sr-only">Search events</span>
            <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-content-muted" />
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search by name, place or date"
              className="w-full rounded-md border border-surface-600 bg-surface-800 py-2 pl-9 pr-3 text-sm text-content placeholder:text-content-muted focus:outline-none focus:ring-1 focus:ring-sky-500"
            />
          </label>
          <select
            aria-label="Event status"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value as typeof statusFilter)}
            className="rounded-md border border-surface-600 bg-surface-800 px-3 py-2 text-sm text-content focus:outline-none focus:ring-1 focus:ring-sky-500"
          >
            <option value="ALL">All events</option>
            <option value="DRAFT">Drafts</option>
            <option value="ACTIVE">Live</option>
            <option value="ARCHIVED">Archived</option>
          </select>
        </div>
      )}

      {events && events.length > 0 && visibleEvents.length === 0 && (
        <p className="text-sm text-content-muted text-center py-12">No events match.</p>
      )}

      {visibleEvents.length > 0 && (
        <div className="space-y-3">
          {visibleEvents.map((event: Event) => (
            <div
              key={event.id}
              id={`event-${event.id}`}
              className="bg-surface-900 border border-surface-700 rounded-xl p-4"
            >
              <div className="flex min-w-0 flex-col gap-3 sm:flex-row sm:items-center">
              <div className="min-w-0 flex-1">
                {editingEventId === event.id && editForm ? (
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <input
                      value={editForm.name}
                      onChange={(e) => setEditForm((prev) => (prev ? { ...prev, name: e.target.value } : prev))}
                      className="bg-surface-800 border border-surface-600 rounded-md text-sm text-content px-3 py-2"
                    />
                    <input
                      type="date"
                      value={editForm.date}
                      onChange={(e) => setEditForm((prev) => (prev ? { ...prev, date: e.target.value } : prev))}
                      className="bg-surface-800 border border-surface-600 rounded-md text-sm text-content px-3 py-2"
                    />
                    <input
                      value={editForm.location}
                      onChange={(e) => setEditForm((prev) => (prev ? { ...prev, location: e.target.value } : prev))}
                      placeholder="Location"
                      className="bg-surface-800 border border-surface-600 rounded-md text-sm text-content px-3 py-2"
                    />
                    <select
                      value={editForm.status}
                      onChange={(e) => setEditForm((prev) => (prev ? { ...prev, status: e.target.value as Event['status'] } : prev))}
                      className="bg-surface-800 border border-surface-600 rounded-md text-sm text-content px-3 py-2"
                    >
                      <option value="DRAFT">Draft</option>
                      <option value="ACTIVE">Live</option>
                      <option value="ARCHIVED">Archived</option>
                    </select>
                    <label className="flex items-center gap-2 text-xs text-content cursor-pointer select-none px-1">
                      <input
                        type="checkbox"
                        checked={editForm.override_price}
                        onChange={(e) => setEditForm((prev) => (prev ? {
                          ...prev,
                          override_price: e.target.checked,
                          photo_price_pounds: e.target.checked ? prev.photo_price_pounds : '',
                        } : prev))}
                      />
                      Override default price
                    </label>
                    {editForm.override_price && (
                      <input
                        type="number"
                        min="0"
                        step="0.01"
                        value={editForm.photo_price_pounds}
                        onChange={(e) => setEditForm((prev) => (prev ? { ...prev, photo_price_pounds: e.target.value } : prev))}
                        placeholder="Photo price"
                        className="bg-surface-800 border border-surface-600 rounded-md text-sm text-content px-3 py-2"
                      />
                    )}
                    <label className="flex items-center gap-2 text-xs text-content cursor-pointer select-none px-1">
                      <input
                        type="checkbox"
                        checked={editForm.is_password_protected}
                        onChange={(e) => setEditForm((prev) => (prev ? {
                          ...prev,
                          is_password_protected: e.target.checked,
                          clear_access_secret: !e.target.checked,
                        } : prev))}
                      />
                      Protect event with secret
                    </label>
                    {editForm.is_password_protected && (
                      <>
                        <input
                          type="password"
                          value={editForm.access_secret}
                          onChange={(e) => setEditForm((prev) => (prev ? {
                            ...prev,
                            access_secret: e.target.value,
                            clear_access_secret: false,
                          } : prev))}
                          placeholder="New secret (optional)"
                          className="bg-surface-800 border border-surface-600 rounded-md text-sm text-content px-3 py-2"
                        />
                        <input
                          value={editForm.access_hint}
                          onChange={(e) => setEditForm((prev) => (prev ? { ...prev, access_hint: e.target.value } : prev))}
                          placeholder="Access hint (optional)"
                          className="bg-surface-800 border border-surface-600 rounded-md text-sm text-content px-3 py-2"
                        />
                      </>
                    )}
                    {(editError || updateMut.error) && (
                      <p role="alert" className="text-xs text-red-700 dark:text-red-400 sm:col-span-2">
                        {editError ?? (updateMut.error as Error).message}
                      </p>
                    )}
                    <div className="min-w-0 space-y-3 rounded-lg border border-surface-700 bg-surface-950 p-3 sm:col-span-2">
                      <div className="flex min-w-0 flex-col gap-3 md:flex-row">
                        <div className="relative aspect-[16/9] w-full min-w-0 overflow-hidden rounded border border-surface-700 bg-surface-900 md:w-56 md:shrink-0">
                          {event.cover_url ? (
                            <AdminCover key={event.cover_url} url={event.cover_url} />
                          ) : (
                            <span className="flex h-full w-full items-center justify-center text-content-muted">
                              <ImageIcon size={24} />
                            </span>
                          )}
                        </div>
                        <div className="min-w-0 flex-1 space-y-3">
                          <div className="min-w-0">
                            <p className="text-sm font-medium text-content">Cover image</p>
                            <p className="text-xs text-content-muted">
                              Upload a dedicated cover for the public event tile.
                            </p>
                          </div>
                          <input
                            key={coverInputKey}
                            type="file"
                            accept="image/jpeg,image/png,image/webp"
                            onChange={(e) => setCoverFile(e.currentTarget.files?.[0] ?? null)}
                            className="block w-full min-w-0 text-xs text-content file:mr-3 file:rounded file:border-0 file:bg-surface-700 file:px-3 file:py-2 file:text-xs file:font-medium file:text-content hover:file:bg-surface-600"
                          />
                          {coverFile && (
                            <p className="truncate text-xs text-content-muted">
                              {coverFile.name}
                            </p>
                          )}
                          {(uploadCoverMut.error || clearCoverMut.error) && (
                            <p className="text-xs text-red-700 dark:text-red-400">
                              {((uploadCoverMut.error || clearCoverMut.error) as Error).message}
                            </p>
                          )}
                          <div className="flex flex-wrap gap-2">
                            <Button
                              type="button"
                              size="sm"
                              onClick={() => uploadCover(event.id)}
                              loading={uploadCoverMut.isPending}
                              disabled={!coverFile || uploadCoverMut.isPending}
                            >
                              Upload cover
                            </Button>
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              onClick={() => clearCoverMut.mutate(event.id)}
                              loading={clearCoverMut.isPending}
                              disabled={!event.cover_url || clearCoverMut.isPending}
                            >
                              Clear cover
                            </Button>
                          </div>
                        </div>
                      </div>
                    </div>
                  </div>
                ) : (
                  <>
                    <Link to={`/admin/events/${event.id}`} className="block truncate font-medium text-content hover:underline">{event.name}</Link>
                    <div className="mt-1 flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-xs text-content-muted">
                      <span className="flex items-center gap-1 whitespace-nowrap">
                        <CalendarDays size={11} />
                        {new Date(event.date).toLocaleDateString('en-GB')}
                      </span>
                      {event.location && (
                        <span className="flex min-w-0 items-center gap-1">
                          <MapPin size={11} />
                          <span className="truncate">{event.location}</span>
                        </span>
                      )}
                      {event.is_password_protected && (
                        <span className="text-amber-800 dark:text-amber-300">Protected</span>
                      )}
                      <span className="text-content-muted">
                        {formatMoney(event.effective_photo_price_pence, event.currency)}
                        {event.photo_price_pence != null ? ' override' : ' inherited'}
                      </span>
                      {typeof event.photo_count === 'number' && (
                        <span>{plural(event.photo_count, 'photo')}</span>
                      )}
                      {typeof event.order_count === 'number' && (
                        <span>{plural(event.order_count, 'order')}</span>
                      )}
                      <code className="text-content-muted">{event.slug}</code>
                    </div>
                    {eventWarnings(event).length > 0 && (
                      <p className="mt-1.5 text-xs text-amber-800 dark:text-amber-400">{eventWarnings(event).join(', ')}</p>
                    )}
                  </>
                )}
              </div>

              <div className="flex shrink-0 flex-wrap items-center justify-end gap-1.5">
                <span
                  className={`text-xs rounded px-2 py-0.5 ${
                    event.status === 'ACTIVE'
                      ? 'bg-green-500/10 text-green-700 dark:text-green-400 border border-green-500/20'
                      : 'bg-surface-700 text-content-muted'
                  }`}
                >
                  {STATUS_LABELS[event.status]}
                </span>
                {editingEventId === event.id ? (
                  <>
                    <Button
                      size="sm"
                      onClick={() => saveEdit(event.id)}
                      loading={updateMut.isPending}
                    >
                      Save
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => {
                        setEditingEventId(null)
                        setEditForm(null)
                        setCoverFile(null)
                      }}
                    >
                      Cancel
                    </Button>
                  </>
                ) : (
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => startEdit(event)}
                  >
                    <Pencil size={14} className="mr-1" />
                    Edit
                  </Button>
                )}
                <Button
                  variant="ghost"
                  size="sm"
                  className="text-red-700 dark:text-red-400 hover:text-red-700 dark:hover:text-red-300"
                  onClick={() => openDeleteModal(event)}
                  aria-label="Delete event"
                >
                  <Trash2 size={14} />
                </Button>
              </div>
              </div>
            </div>
          ))}
        </div>
      )}
      {/* Delete confirmation modal */}
      {deleteTarget && (
        <div
          className="fixed inset-0 bg-black/60 flex items-center justify-center z-50 p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="delete-modal-title"
          onKeyDown={(e) => { if (e.key === 'Escape') closeDeleteModal() }}
        >
          <div className="bg-surface-800 border border-surface-600 rounded-xl p-6 max-w-md w-full space-y-4">
            <h2 id="delete-modal-title" className="font-semibold text-content">Delete event</h2>
            <p className="text-sm text-content">
              Delete{' '}
              <span className="font-medium text-content">{deleteTarget.name}</span>? All photos and
              tag data will be permanently removed.
            </p>

            <label className="flex items-center gap-2 text-sm text-content cursor-pointer select-none">
              <input
                type="checkbox"
                checked={deleteFiles}
                onChange={(e) => setDeleteFiles(e.target.checked)}
              />
              Delete files from disk
            </label>

            {forceInfo && (
              <div className="bg-red-500/10 border border-red-500/30 rounded-lg p-3 space-y-2">
                <p className="text-xs text-red-700 dark:text-red-300">
                  {forceInfo.ordersAffected} customer order
                  {forceInfo.ordersAffected !== 1 ? 's include' : ' includes'} photos from this event.
                  Deleting it permanently removes those purchased photos.
                </p>
                <label className="flex items-center gap-2 text-xs text-red-700 dark:text-red-300 cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={forceConfirmed}
                    onChange={(e) => setForceConfirmed(e.target.checked)}
                  />
                  I understand, delete it anyway
                </label>
              </div>
            )}

            {deleteMut.error && (() => {
              const is409 = (deleteMut.error as Error).message?.startsWith('409:')
              // Suppress 409 errors when forceInfo is showing the confirmation UI;
              // always show non-409 errors (e.g. network failures after a force attempt)
              if (forceInfo && is409) return null
              return (
                <p className="text-xs text-red-700 dark:text-red-400">
                  {(deleteMut.error as Error).message}
                </p>
              )
            })()}

            <div className="flex gap-3 pt-2">
              <Button
                variant="danger"
                size="sm"
                onClick={handleDelete}
                loading={deleteMut.isPending}
                disabled={!!forceInfo && !forceConfirmed}
              >
                Delete
              </Button>
              <Button
                variant="ghost"
                size="sm"
                onClick={closeDeleteModal}
                disabled={deleteMut.isPending}
              >
                Cancel
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

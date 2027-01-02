import { apiDelete, apiGet, apiPatch, apiPost, apiPutForm } from './client'

export interface Event {
  id: number
  slug: string
  name: string
  date: string
  location?: string
  status: 'DRAFT' | 'ACTIVE' | 'ARCHIVED'
  is_password_protected: boolean
  access_hint?: string
  public_until?: string
  archive_after?: string
  photo_price_pence?: number | null
  effective_photo_price_pence: number
  currency: string
  cover_url?: string | null
  photo_count?: number
  order_count?: number
  missing_original_count?: number
  bib_photo_count?: number
}

export interface EventPhotoSummary {
  photo_count: number
  missing_preview_count: number
  missing_original_count: number
  bib_photo_count: number
  untimed_photo_count: number
  first_captured_at?: string | null
  last_captured_at?: string | null
  preview_bytes: number
  original_bytes: number
}

export interface Photo {
  photo_id: string
  proof_url: string
  captured_at?: string
  preview_width?: number | null
  preview_height?: number | null
  original_pending?: boolean
}

export interface PhotoListResponse {
  photos: Photo[]
  total: number
  page: number
  pages: number
}

export const PHOTO_PAGE_SIZE = 60

export interface EventUnlockResponse {
  access_token: string
  expires_at: string
}

export interface EventCreatedOut {
  id: number
  slug: string
}

export interface IngestResult {
  ingested: number
  skipped: number
}

export interface BibTagsResult {
  added: number
}

export interface DeleteEventResult {
  slug: string
  photos_deleted: number
  tags_deleted: number
  orders_affected: number
  files_deleted: boolean
}

export const fetchEvents = () => apiGet<Event[]>('/events')

export const fetchEvent = (eventRef: string) =>
  apiGet<Event>(`/events/${encodeURIComponent(eventRef)}`)

export const fetchAdminEvents = () => apiGet<Event[]>('/admin/events')

export interface PhotoTimeBucket {
  start_minute: number
  count: number
}

export function fetchPhotoTimes(eventRef: string, bib?: string, eventAccessToken?: string) {
  const query = bib ? '?' + new URLSearchParams({ bib }) : ''
  const headers = eventAccessToken ? { 'X-Event-Access': eventAccessToken } : undefined
  return apiGet<PhotoTimeBucket[]>(`/events/${encodeURIComponent(eventRef)}/photo-times${query}`, headers)
}

export const fetchPhotos = (
  eventRef: string,
  page = 1,
  bib?: string,
  startTime?: string,
  endTime?: string,
  eventAccessToken?: string,
  pageSize = PHOTO_PAGE_SIZE,
) => {
  const params = new URLSearchParams({ page: String(page), page_size: String(pageSize) })
  if (bib) params.set('bib', bib)
  if (startTime) params.set('start_time', startTime)
  if (endTime) params.set('end_time', endTime)
  const headers: HeadersInit | undefined = eventAccessToken
    ? { 'X-Event-Access': eventAccessToken }
    : undefined
  return apiGet<PhotoListResponse>(`/events/${encodeURIComponent(eventRef)}/photos?${params}`, headers)
}

export type AssetMigrationType = 'PROOFS' | 'ORIGINALS'
export type AssetMigrationStatus = 'NOT_STARTED' | 'QUEUED' | 'RUNNING' | 'READY' | 'FAILED'

export interface EventAssetMigration {
  asset_type: AssetMigrationType
  status: AssetMigrationStatus
  total_count: number
  migrated_count: number
  skipped_count: number
  failed_count: number
  started_at?: string | null
  completed_at?: string | null
  error?: string | null
  needs_recheck?: boolean
  stalled?: boolean
}

export interface EventAssetMigrations {
  migrations: EventAssetMigration[]
}

export const unlockEvent = (eventRef: string, secret: string) =>
  apiPost<EventUnlockResponse>(`/events/${encodeURIComponent(eventRef)}/unlock`, { secret })

export const createEvent = (body: {
  slug: string
  name: string
  date: string
  location?: string
  is_password_protected?: boolean
  access_secret?: string
  access_hint?: string
  photo_price_pence?: number
  status?: Event['status']
}) =>
  apiPost<EventCreatedOut>('/admin/events', body)

export const updateEvent = (
  eventId: number,
  body: {
    name?: string
    date?: string
    location?: string | null
    status?: Event['status']
    public_until?: string | null
    archive_after?: string | null
    is_password_protected?: boolean
    access_secret?: string
    clear_access_secret?: boolean
    access_hint?: string | null
    photo_price_pence?: number | null
    clear_photo_price?: boolean
  }
) => apiPatch<EventCreatedOut>(`/admin/events/${eventId}`, body)

export const uploadEventCover = (eventId: number, file: File) => {
  const body = new FormData()
  body.append('file', file)
  return apiPutForm<EventCreatedOut>(`/admin/events/${eventId}/cover`, body)
}

export const clearEventCover = (eventId: number) =>
  apiDelete<EventCreatedOut>(`/admin/events/${eventId}/cover`)

export const fetchEventPhotoSummary = (eventId: number) =>
  apiGet<EventPhotoSummary>(`/admin/events/${eventId}/photo-summary`)

export const ingestPhotos = (eventId: number) =>
  apiPost<IngestResult>(`/admin/events/${eventId}/ingest`)

export const fetchEventStorageMigrations = (eventId: number) =>
  apiGet<EventAssetMigrations>(`/admin/events/${eventId}/storage-migrations`)

export const startEventStorageMigration = (
  eventId: number,
  type: 'proofs' | 'originals',
) => apiPost<EventAssetMigration>(`/admin/events/${eventId}/storage-migrations/${type}`)

export const uploadBibTags = (eventId: number, tags: { photo_id: string; bib: string; confidence?: number }[]) =>
  apiPost<BibTagsResult>(`/admin/events/${eventId}/tags/bibs`, { tags })

export const listAdminEvents = () => apiGet<Event[]>('/admin/events')

export const deleteEvent = (
  eventId: number,
  opts: { deleteFiles?: boolean; force?: boolean } = {},
) => {
  const params = new URLSearchParams()
  if (opts.deleteFiles) params.set('delete_files', 'true')
  if (opts.force) params.set('force', 'true')
  const qs = params.toString()
  return apiDelete<DeleteEventResult>(`/admin/events/${eventId}${qs ? `?${qs}` : ''}`)
}

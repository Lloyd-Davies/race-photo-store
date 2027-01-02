import { apiGet, apiPost, apiPut } from './client'

export interface GalleryPhoto {
  photo_id: string
  preview_url: string
  captured_at?: string | null
  preview_width?: number | null
  preview_height?: number | null
  is_hidden: boolean
  hidden_until_original?: boolean
  has_original: boolean
  has_orders: boolean
  bibs: string[]
}

export interface GalleryPage {
  photos: GalleryPhoto[]
  total: number
  page: number
  pages: number
  hidden_count: number
  deleted_count: number
}

export type GalleryFilter = 'all' | 'hidden' | 'no_bib' | 'no_original'

const base = (eventId: number) => `/admin/events/${eventId}`

export const fetchAdminGallery = (eventId: number, page: number, show: GalleryFilter, bib: string) => {
  const params = new URLSearchParams({ page: String(page), show })
  if (bib) params.set('bib', bib)
  return apiGet<GalleryPage>(`${base(eventId)}/gallery?${params}`)
}

export const setPhotosHidden = (eventId: number, photoIds: string[], hidden: boolean) =>
  apiPost<GalleryPhoto[]>(`${base(eventId)}/gallery/visibility`, { photo_ids: photoIds, hidden })

export const setPhotoBibs = (eventId: number, photoId: string, bibs: string[]) =>
  apiPut<GalleryPhoto>(`${base(eventId)}/photos/${encodeURIComponent(photoId)}/bibs`, { bibs })

export const deletePhotos = (eventId: number, photoIds: string[]) =>
  apiPost<{ deleted: string[]; kept_with_orders: string[] }>(`${base(eventId)}/gallery/delete`, { photo_ids: photoIds })

export const allowDeletedPhotos = (eventId: number) =>
  apiPost<{ allowed: number }>(`${base(eventId)}/gallery/allow-deleted`)

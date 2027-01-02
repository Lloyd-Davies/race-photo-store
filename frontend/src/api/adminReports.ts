import { apiGet, apiPatch, apiPost } from './client'
import type { Event, EventAssetMigration } from './events'

export interface EventSales {
  event_id: number
  name: string
  date: string
  status: Event['status']
  photo_count: number
  paid_orders: number
  free_orders: number
  photos_sold: number
  different_photos_sold: number
  estimated_orders: number
  money: { currency: string; taken_pence: number; refunded_pence: number }[]
}

export interface AttentionIssue {
  key: string
  kind: 'zip' | 'waiting' | 'email' | 'payment' | 'files' | 'copy'
  title: string
  detail: string
  order_id?: number | null
  event_id?: number | null
  first_seen_at?: string | null
  dismissed: boolean
}

export interface Attention {
  open_count: number
  issues: AttentionIssue[]
}

export interface AlertSettings {
  alert_email?: string | null
  email_enabled: boolean
}

export interface StorageEvent {
  event_id: number
  name: string
  status: Event['status']
  photo_count: number
  preview_bytes: number
  original_bytes: number
  previews: EventAssetMigration
  originals: EventAssetMigration
}

export interface StorageOverview {
  r2_configured: boolean
  previews_backend: string
  originals_backend: string
  events: StorageEvent[]
}

export const fetchSales = () => apiGet<EventSales[]>('/admin/sales')
export const fetchAttention = () => apiGet<Attention>('/admin/attention')
export const dismissIssue = (key: string, dismissed: boolean) =>
  apiPost<Attention>('/admin/attention/dismiss', { key, dismissed })
export const fetchAlertSettings = () => apiGet<AlertSettings>('/admin/settings/alerts')
export const updateAlertSettings = (alert_email: string) =>
  apiPatch<AlertSettings>('/admin/settings/alerts', { alert_email })
export const fetchStorage = () => apiGet<StorageOverview>('/admin/storage')
export const copyAllToCloud = (type: 'proofs' | 'originals') =>
  apiPost<{ queued: number; skipped: string[] }>(`/admin/storage/copy-all/${type}`)

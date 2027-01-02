import type { Event } from '../../api/events'

export const plural = (count: number, noun: string) =>
  `${count.toLocaleString('en-GB')} ${noun}${count === 1 ? '' : 's'}`

export const STATUS_LABELS: Record<Event['status'], string> = { DRAFT: 'Draft', ACTIVE: 'Live', ARCHIVED: 'Archived' }

export function formatBytes(bytes: number) {
  if (bytes === 0) return 'No files'
  if (bytes >= 1e9) return `${(bytes / 1e9).toFixed(1)} GB`
  if (bytes >= 1e6) return `${(bytes / 1e6).toFixed(0)} MB`
  return `${Math.ceil(bytes / 1e3)} KB`
}

/** Problems worth spotting from the event list. */
export function eventWarnings(event: Event) {
  const warnings: string[] = []
  if (event.photo_count === 0) warnings.push('No photos yet')
  if (event.missing_original_count) warnings.push(`${plural(event.missing_original_count, 'original')} missing`)
  if (!event.cover_url) warnings.push('No cover')
  return warnings
}

export function matchesSearch(event: Event, search: string) {
  const text = `${event.name} ${event.location ?? ''} ${event.slug} ${event.date.slice(0, 10)}`.toLowerCase()
  return search.toLowerCase().split(/\s+/).every((word) => text.includes(word))
}

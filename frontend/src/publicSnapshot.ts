import type { Event } from './api/events'
import type { SiteConfig } from './api/siteConfig'

interface Snapshot {
  config?: Partial<SiteConfig>
  events?: Event[]
}

export function readSnapshot(): Snapshot {
  const raw = document.getElementById('public-snapshot')?.textContent
  if (!raw) return {}
  try {
    return JSON.parse(raw) ?? {}
  } catch {
    return {}
  }
}

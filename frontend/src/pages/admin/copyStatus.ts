import type { EventAssetMigration } from '../../api/events'

export const isCopying = (copy?: EventAssetMigration) =>
  !!copy && !copy.stalled && (copy.status === 'QUEUED' || copy.status === 'RUNNING')

const muted = 'text-content-muted'
const warn = 'text-amber-800 dark:text-amber-400'

/** Plain wording for one event's cloud copy, shared by the storage and event pages. */
export function copyStatus(copy?: EventAssetMigration) {
  if (!copy || copy.status === 'NOT_STARTED') return { label: 'not copied', action: 'Copy', className: muted }
  if (copy.stalled) return { label: 'stopped part-way', action: 'Restart', className: warn }
  if (copy.status === 'QUEUED') return { label: 'waiting to start', action: 'Copy', className: muted }
  if (copy.status === 'RUNNING') {
    const checked = copy.migrated_count + copy.skipped_count + copy.failed_count
    return { label: `checking ${checked} of ${copy.total_count}`, action: 'Copy', className: 'text-content' }
  }
  if (copy.status === 'FAILED') {
    return {
      label: copy.failed_count ? `${copy.failed_count} failed` : 'failed', action: 'Retry',
      className: 'text-red-700 dark:text-red-400',
    }
  }
  if (copy.needs_recheck) return { label: 'needs checking again', action: 'Check', className: warn }
  return { label: 'copied and checked', action: 'Check again', className: 'text-green-700 dark:text-green-400' }
}

import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { dismissIssue, fetchAlertSettings, fetchAttention, type AttentionIssue } from '../../api/adminReports'
import Button from '../../components/Button'
import { Skeleton } from '../../components/Skeleton'
import { plural } from './eventStatus'

function destination(issue: AttentionIssue) {
  if (issue.order_id) return { to: `/admin/orders/${issue.order_id}`, label: 'Open order' }
  if (issue.kind === 'copy') return { to: '/admin/storage', label: 'Open storage' }
  return { to: `/admin/events/${issue.event_id}`, label: 'Open event' }
}

export default function AdminAttention() {
  const queryClient = useQueryClient()
  const [showDismissed, setShowDismissed] = useState(false)
  const { data, isLoading, error } = useQuery({
    queryKey: ['admin-attention'], queryFn: fetchAttention, refetchInterval: 60000,
  })
  const alerts = useQuery({ queryKey: ['admin-alert-settings'], queryFn: fetchAlertSettings })
  const dismissMut = useMutation({
    mutationFn: ({ key, dismissed }: { key: string; dismissed: boolean }) => dismissIssue(key, dismissed),
    onSuccess: (next) => queryClient.setQueryData(['admin-attention'], next),
  })

  const dismissedCount = data ? data.issues.length - data.open_count : 0
  const issues = data?.issues.filter((issue) => showDismissed || !issue.dismissed) ?? []
  const alertsOn = alerts.data?.alert_email && alerts.data.email_enabled

  return (
    <div className="max-w-3xl">
      <h1 className="text-xl font-bold text-content">Needs attention</h1>
      {alerts.data && (
        <p className="mb-6 mt-1 text-sm text-content-muted">
          {alertsOn
            ? `New problems are emailed to ${alerts.data.alert_email}. `
            : alerts.data.alert_email
              ? 'Email is switched off on this server, so alerts are not being sent. '
              : 'You are not being emailed about new problems. '}
          <Link to="/admin/settings#alerts" className="text-sky-700 underline dark:text-sky-400">
            {alertsOn ? 'Change' : 'Set up alerts'}
          </Link>
        </p>
      )}
      {isLoading && <Skeleton className="h-40 rounded-xl" />}
      {(error || dismissMut.error) && (
        <p role="alert" className="mb-4 text-sm text-red-700 dark:text-red-400">{((error || dismissMut.error) as Error).message}</p>
      )}
      {data && data.open_count === 0 && (
        <p className="py-8 text-sm text-content">Nothing needs attention.</p>
      )}
      {issues.length > 0 && (
        <ul className="divide-y divide-surface-700 border-y border-surface-700">
          {issues.map((issue) => {
            const link = destination(issue)
            return (
              <li key={issue.key} className="flex flex-col gap-3 py-4 sm:flex-row sm:items-center sm:justify-between">
                <div className="min-w-0 text-sm">
                  <p className="font-medium text-content">{issue.title}</p>
                  <p className="mt-1 text-content-muted">{issue.detail}</p>
                  {issue.first_seen_at && (
                    <p className="mt-1 text-xs text-content-muted">
                      Noticed {new Date(issue.first_seen_at).toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'short' })}
                    </p>
                  )}
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  <Link to={link.to} className="inline-flex items-center rounded border border-surface-600 bg-surface-800 px-3 py-1.5 text-sm font-medium text-content hover:bg-surface-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500">
                    {link.label}
                  </Link>
                  <Button size="sm" variant="ghost" disabled={dismissMut.isPending}
                    aria-label={`${issue.dismissed ? 'Restore' : 'Dismiss'}: ${issue.title}`}
                    onClick={() => dismissMut.mutate({ key: issue.key, dismissed: !issue.dismissed })}>
                    {issue.dismissed ? 'Restore' : 'Dismiss'}
                  </Button>
                </div>
              </li>
            )
          })}
        </ul>
      )}
      {dismissedCount > 0 && (
        <Button size="sm" variant="ghost" className="mt-4" aria-expanded={showDismissed} onClick={() => setShowDismissed((v) => !v)}>
          {showDismissed ? 'Hide dismissed' : `Show ${plural(dismissedCount, 'dismissed problem')}`}
        </Button>
      )}
    </div>
  )
}

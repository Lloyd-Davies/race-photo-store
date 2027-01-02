import { useEffect } from 'react'
import { useParams, Link, useLocation } from 'react-router-dom'
import { useMutation, useQuery } from '@tanstack/react-query'
import { CheckCircle2, Download, Eye, Loader2, XCircle, Clock, ImageIcon } from 'lucide-react'
import { fetchOrder, prepareOrderZip, type OrderStatus as Status } from '../api/orders'
import { useCartStore } from '../store/cart'
import Button from '../components/Button'
import EmbeddedBrowserWarning from '../components/EmbeddedBrowserWarning'
import { isEmbeddedInAppBrowser } from '../utils/embeddedBrowser'

const STEP_ORDER: Status[] = ['PENDING', 'PAID', 'BUILDING', 'READY']

const STEP_LABELS: Record<Status, string> = {
  PENDING:  'Awaiting payment',
  PAID:     'Payment received',
  BUILDING: 'Building your download',
  READY:    'Ready to download',
  FAILED:   'Failed',
  EXPIRED:  'Expired',
}

const POLL_STATUSES: Status[] = ['PENDING', 'PAID', 'BUILDING']

function StatusStep({ label, done, active }: { label: string; done: boolean; active: boolean }) {
  return (
    <li className="flex items-center gap-3">
      <span
        className={`w-5 h-5 rounded-full border-2 flex items-center justify-center shrink-0 transition-colors ${
          done
            ? 'border-sky-500 bg-sky-500'
            : active
              ? 'border-sky-400 bg-transparent animate-pulse'
              : 'border-surface-600 bg-transparent'
        }`}
      >
        {done && <CheckCircle2 size={12} className="text-white" />}
      </span>
      <span className={`text-sm ${done || active ? 'text-content' : 'text-content-muted'}`}>
        {label}
      </span>
    </li>
  )
}

function formatZipExpiry(expiresAt?: string) {
  if (!expiresAt) return null

  const expiry = new Date(expiresAt)
  if (Number.isNaN(expiry.getTime())) return null

  return new Intl.DateTimeFormat(undefined, {
    dateStyle: 'medium',
    timeStyle: 'short',
  }).format(expiry)
}

export default function OrderStatus() {
  const { orderId } = useParams<{ orderId: string }>()
  const location = useLocation()
  const id = Number(orderId)
  const clear = useCartStore((s) => s.clear)
  const queryAccessToken = new URLSearchParams(location.search).get('access_token') || undefined
  const storageKey = Number.isNaN(id) ? null : `orderAccessToken:${id}`
  const storedAccessToken = storageKey ? localStorage.getItem(storageKey) || undefined : undefined
  const orderAccessToken = queryAccessToken || storedAccessToken

  useEffect(() => {
    if (!storageKey || !queryAccessToken) return
    localStorage.setItem(storageKey, queryAccessToken)
  }, [storageKey, queryAccessToken])

  const orderQuery = useQuery({
    queryKey: ['order', id, orderAccessToken],
    queryFn: () => fetchOrder(id, orderAccessToken),
    enabled: !isNaN(id),
    refetchInterval: (query) => {
      const status = query.state.data?.status
      const zipStatus = query.state.data?.zip?.status
      if (query.state.data?.awaiting_originals) return 60000
      return (status && POLL_STATUSES.includes(status)) || zipStatus === 'BUILDING' || query.state.data?.recovery_pending ? 3000 : false
    },
  })
  const order = orderQuery.data
  const error = orderQuery.error

  const prepareZipMutation = useMutation({
    mutationFn: () => prepareOrderZip(id, orderAccessToken),
    onSuccess: () => {
      void orderQuery.refetch()
    },
  })

  // Clear cart when order is confirmed paid
  useEffect(() => {
    if (order?.status === 'PAID' || order?.status === 'READY') {
      clear()
    }
  }, [order?.status, clear])

  if (error) {
    return (
      <div className="max-w-md mx-auto px-4 py-20 text-center">
        <XCircle size={40} className="text-red-400 mx-auto mb-4" />
        <p className="text-gray-400">Order not found or an error occurred.</p>
        <Link to="/" className="mt-6 inline-block">
          <Button variant="secondary">Back to events</Button>
        </Link>
      </div>
    )
  }

  if (!order) {
    return (
      <div className="max-w-md mx-auto px-4 py-20 text-center">
        <Loader2 size={32} className="animate-spin text-sky-500 mx-auto" />
        <p className="text-sm text-gray-400 mt-4">Loading order…</p>
      </div>
    )
  }

  const { status } = order
  const zip = order.zip
  const downloadItems = order.items?.length ? order.items : order.download_items ?? []
  const recovering = !!order?.recovery_pending && status !== 'READY'
  const isFinal = status === 'READY' || (status === 'FAILED' && !recovering) || status === 'EXPIRED'
  const currentStepIdx = STEP_ORDER.indexOf(status as Status)
  const isInAppBrowser = isEmbeddedInAppBrowser()
  const actionLinkClass =
    'inline-flex items-center justify-center rounded-md px-3 py-1.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500'
  const zipLinkClass =
    'inline-flex w-full items-center justify-center rounded-md bg-sky-500 px-6 py-2.5 text-base font-medium text-white shadow-sm transition-colors hover:bg-sky-600 active:bg-sky-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500'
  const zipButtonClass =
    'inline-flex w-full items-center justify-center rounded-md px-6 py-2.5 text-base font-medium shadow-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 disabled:pointer-events-none disabled:opacity-50'
  const zipExpiry = formatZipExpiry(zip?.expires_at)
  const zipStatusLine =
    zip?.status === 'READY' && zipExpiry
      ? `Ready until ${zipExpiry}`
      : zip?.status === 'BUILDING'
        ? 'This page will update automatically.'
        : null

  const individualDownloads = status === 'READY' && downloadItems.length > 0 && (
    <section className="mt-6">
      <div className="mb-3 flex items-center gap-2">
        <ImageIcon size={17} className="text-sky-400" />
        <h2 className="text-sm font-semibold text-content">Your photos</h2>
      </div>
      <div className="divide-y divide-surface-700 overflow-hidden rounded-lg border border-surface-700">
        {downloadItems.map((item) => (
          <div key={item.photo_id} className="flex items-center gap-3 bg-surface-800/60 p-3">
            {item.proof_url ? (
              <img
                src={item.proof_url}
                alt={item.photo_id}
                className="h-12 w-12 shrink-0 rounded object-cover"
              />
            ) : (
              <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded bg-surface-700 text-content-muted">
                <ImageIcon size={18} />
              </div>
            )}
            <span className="min-w-0 flex-1 truncate text-sm text-content">{item.photo_id}</span>
            {item.view_url && (
              <a
                href={item.view_url}
                target="_blank"
                rel="noreferrer"
                className={`${actionLinkClass} bg-surface-700 text-content hover:bg-surface-600`}
              >
                <Eye size={14} className="mr-1.5" />
                Open
              </a>
            )}
            <a
              href={item.download_url}
              download
              className={`${actionLinkClass} bg-sky-500 text-white hover:bg-sky-600`}
            >
              <Download size={14} className="mr-1.5" />
              Download
            </a>
          </div>
        ))}
      </div>
    </section>
  )

  const zipAction = status === 'READY' && zip && (
    <section className="mt-6 rounded-lg border border-surface-700 bg-surface-800/40 p-4">
      <div className="mb-3 flex items-center justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold text-content">All photos</h2>
          {zipStatusLine && (
            <p className="mt-1 text-xs text-content-muted">{zipStatusLine}</p>
          )}
        </div>
        {zip.status === 'BUILDING' || prepareZipMutation.isPending ? (
          <Loader2 size={17} className="shrink-0 animate-spin text-sky-400" />
        ) : (
          <Download size={17} className="shrink-0 text-content-muted" />
        )}
      </div>

      {zip.status === 'READY' && zip.download_url ? (
        <a href={zip.download_url} className={zipLinkClass}>
          <Download size={18} className="mr-2" />
          Download ZIP
        </a>
      ) : zip.status === 'BUILDING' ? (
        <button className={`${zipButtonClass} bg-surface-700 text-content`} disabled>
          <Loader2 size={18} className="mr-2 animate-spin" />
          Preparing ZIP...
        </button>
      ) : (
        <button
          type="button"
          className={`${zipButtonClass} bg-surface-700 text-content hover:bg-surface-600`}
          onClick={() => prepareZipMutation.mutate()}
          disabled={prepareZipMutation.isPending}
        >
          {prepareZipMutation.isPending ? (
            <Loader2 size={18} className="mr-2 animate-spin" />
          ) : (
            <Download size={18} className="mr-2" />
          )}
          {zip.status === 'EXPIRED'
            ? 'Regenerate ZIP'
            : zip.status === 'FAILED'
              ? 'Retry ZIP generation'
              : 'Prepare ZIP'}
        </button>
      )}
      {(zip.error || prepareZipMutation.error) && (
        <p className="mt-3 rounded border border-red-500/20 bg-red-500/10 px-3 py-2 text-sm text-red-400">
          {zip.error || (prepareZipMutation.error as Error).message}
        </p>
      )}
    </section>
  )

  return (
    <div className="max-w-2xl mx-auto px-4 sm:px-6 py-16">
      <div className="bg-surface-900 border border-surface-700 rounded-2xl p-8">
        {/* Icon */}
        <div className="flex justify-center mb-6">
          {status === 'READY' ? (
            <CheckCircle2 size={48} className="text-sky-400" />
          ) : status === 'FAILED' && !recovering ? (
            <XCircle size={48} className="text-red-400" />
          ) : (
            <Clock size={48} className="text-sky-500 animate-pulse" />
          )}
        </div>

          <h1 className="text-xl font-bold text-center text-content mb-1">
          {status === 'READY'
            ? 'Your photos are ready!'
            : status === 'FAILED' && !recovering
              ? 'Something went wrong'
              : order.awaiting_originals
                ? 'Order received'
                : 'Processing your order'}
        </h1>

        <p className="text-sm text-center text-gray-400 mb-8">Order #{id}</p>
        {order?.recovery_pending && <p className="mb-4 text-center text-sm">We are retrying interrupted order steps. This page updates automatically; available photos can still be downloaded.</p>}
        {order?.recovery_needs_review && <p className="mb-4 text-center text-sm">Automatic recovery needs review. Please contact support with your order number.</p>}

        {status === 'READY' && isInAppBrowser && (
          <EmbeddedBrowserWarning mode="download" />
        )}

        {/* Progress steps */}
        {order.awaiting_originals && (
          <p className="mb-6 text-center text-sm text-content">
            Your order is confirmed. We're still uploading the full-size photos and will email you when
            they're ready to download. You can close this page.
          </p>
        )}
        {!order.awaiting_originals && (!isFinal || status === 'READY') ? (
          <ol className="space-y-3 mb-8">
            {STEP_ORDER.map((s, i) => (
              <StatusStep
                key={s}
                label={STEP_LABELS[s]}
                done={currentStepIdx > i || status === 'READY'}
                active={s === status && !isFinal}
              />
            ))}
          </ol>
        ) : null}

        {/* Failed message */}
        {status === 'FAILED' && !recovering && (
          <p className="text-sm text-red-400 bg-red-500/10 border border-red-500/20 rounded px-3 py-2 mb-6">
            Your order could not be completed. Please contact support referencing order #{id}.
          </p>
        )}

        {individualDownloads}
        {zipAction}

        {/* Polling indicator */}
        {!isFinal && !order.awaiting_originals && (
          <p className="text-xs text-gray-500 text-center mt-6">
            Checking automatically every few seconds…
          </p>
        )}

        <div className="mt-6 text-center">
          <Link to="/" className="text-sm text-content-muted hover:text-sky-500 transition-colors">
            Browse more events
          </Link>
        </div>
      </div>
    </div>
  )
}

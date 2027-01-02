import { OrderRecovery } from '../../components/OrderRecovery'
import { useState } from 'react'
import { useParams, Link, useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, Ban, ClipboardCopy, Link2, Mail, RefreshCw, RotateCcw, Clock3, CreditCard } from 'lucide-react'
import Button from '../../components/Button'
import {
  expireAdminOrderDelivery,
  fetchAdminOrder,
  fetchAdminOrderTimeline,
  fetchOrderCommunications,
  rebuildAdminOrderZip,
  releaseAdminOrder,
  resetAdminOrderDelivery,
  sendAdminEmail,
  syncAdminOrderWithStripe,
  type AdminOrder,
  type CommunicationKind,
} from '../../api/adminOrders'
import type { OrderStatus } from '../../api/orders'
import { formatMoney } from '../../utils/money'
import { confirmExpireDelivery, confirmRelease, confirmResetDelivery } from './orderActions'

const COMM_KINDS: CommunicationKind[] = ['ORDER_CONFIRMED', 'DOWNLOAD_READY', 'DELIVERY_RESET']

function statusBadge(status: OrderStatus) {
  switch (status) {
    case 'READY':
      return 'bg-green-500/10 text-green-700 dark:text-green-400 border border-green-500/20'
    case 'FAILED':
      return 'bg-red-500/10 text-red-700 dark:text-red-400 border border-red-500/20'
    case 'BUILDING':
      return 'bg-sky-500/10 text-sky-700 dark:text-sky-400 border border-sky-500/20'
    default:
      return 'bg-surface-700 text-content border border-surface-600'
  }
}

function commStatusBadge(status: string) {
  switch (status) {
    case 'SENT':
    case 'DELIVERED':
      return 'bg-green-500/10 text-green-700 dark:text-green-400 border border-green-500/20'
    case 'FAILED':
    case 'BOUNCED':
    case 'BLOCKED':
      return 'bg-red-500/10 text-red-700 dark:text-red-400 border border-red-500/20'
    case 'QUEUED':
    case 'DEFERRED':
      return 'bg-yellow-500/10 text-yellow-400 border border-yellow-500/20'
    default:
      return 'bg-surface-700 text-content border border-surface-600'
  }
}

interface Props {
  order: AdminOrder
}

function OrderActions({ order }: Props) {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [copied, setCopied] = useState(false)

  const resetMut = useMutation({
    mutationFn: () =>
      resetAdminOrderDelivery(order.id, {
        rotate_token: true,
        days_valid: 30,
        max_downloads: order.max_downloads ?? 5,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-orders'] })
      queryClient.invalidateQueries({ queryKey: ['admin-order', order.id] })
      queryClient.invalidateQueries({ queryKey: ['admin-order-timeline', order.id] })
    },
  })

  const rebuildMut = useMutation({
    mutationFn: () => rebuildAdminOrderZip(order.id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-orders'] })
      queryClient.invalidateQueries({ queryKey: ['admin-order-timeline', order.id] })
      navigate('/admin/orders')
    },
  })

  const releaseMut = useMutation({
    mutationFn: () => releaseAdminOrder(order.id),
    onSuccess: () => {
      for (const key of ['admin-orders', 'admin-order', 'admin-order-timeline', 'admin-order-comms', 'admin-attention']) {
        queryClient.invalidateQueries({ queryKey: [key] })
      }
    },
  })

  const expireMut = useMutation({
    mutationFn: () => expireAdminOrderDelivery(order.id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-orders'] })
      queryClient.invalidateQueries({ queryKey: ['admin-order', order.id] })
      queryClient.invalidateQueries({ queryKey: ['admin-order-timeline', order.id] })
    },
  })

  const syncMut = useMutation({
    mutationFn: () => syncAdminOrderWithStripe(order.id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-orders'] })
      queryClient.invalidateQueries({ queryKey: ['admin-order', order.id] })
      queryClient.invalidateQueries({ queryKey: ['admin-order-timeline', order.id] })
    },
  })

  const actionError = releaseMut.error || resetMut.error || rebuildMut.error || expireMut.error || syncMut.error

  return (
    <>
    <div className="flex gap-2 overflow-x-auto pb-0.5 mt-4 md:flex-wrap md:overflow-visible">
      {order.download_url && (
        <>
          <a href={order.download_url} target="_blank" rel="noreferrer">
            <Button size="sm" variant="secondary">
              <Link2 size={13} className="mr-1" />
              Open link
            </Button>
          </a>
          <Button
            size="sm"
            variant="ghost"
            onClick={async () => {
              await navigator.clipboard.writeText(order.download_url as string)
              setCopied(true)
              setTimeout(() => setCopied(false), 1500)
            }}
          >
            <ClipboardCopy size={13} className="mr-1" />
            {copied ? 'Copied' : 'Copy link'}
          </Button>
        </>
      )}
      {order.refund_hold && (
        <Button size="sm" onClick={() => { if (confirmRelease(order)) releaseMut.mutate() }} loading={releaseMut.isPending}>
          Release order
        </Button>
      )}
      <Button size="sm" onClick={() => { if (confirmResetDelivery(order)) resetMut.mutate() }} loading={resetMut.isPending}>
        <RotateCcw size={13} className="mr-1" />
        Reset delivery
      </Button>
      <Button
        size="sm"
        variant="secondary"
        onClick={() => rebuildMut.mutate()}
        loading={rebuildMut.isPending}
        disabled={order.status === 'PENDING' || order.status === 'BUILDING' || !!order.originals_waiting_since}
      >
        <RefreshCw size={13} className="mr-1" />
        Rebuild ZIP
      </Button>
      <Button
        size="sm"
        variant="danger"
        onClick={() => { if (confirmExpireDelivery(order)) expireMut.mutate() }}
        loading={expireMut.isPending}
        disabled={!order.download_url}
      >
        <Ban size={13} className="mr-1" />
        Expire link
      </Button>
      <Button
        size="sm"
        variant="secondary"
        onClick={() => syncMut.mutate()}
        loading={syncMut.isPending}
      >
        <CreditCard size={13} className="mr-1" />
        Sync Stripe
      </Button>
      {syncMut.data && (
        <span className="self-center whitespace-nowrap text-xs text-content-muted">{syncMut.data.status}</span>
      )}
    </div>
    {actionError && (
      <p role="alert" className="mt-2 text-xs text-red-700 dark:text-red-400">{(actionError as Error).message}</p>
    )}
    </>
  )
}

export default function AdminOrderDetail() {
  const { orderId } = useParams<{ orderId: string }>()
  const id = Number(orderId)
  const queryClient = useQueryClient()
  const [sendKind, setSendKind] = useState<CommunicationKind>('ORDER_CONFIRMED')

  const orderData = useQuery({
    queryKey: ['admin-order', id],
    queryFn: () => fetchAdminOrder(id),
    refetchInterval: 15000,
  })

  const commsQuery = useQuery({
    queryKey: ['admin-order-comms', id],
    queryFn: () => fetchOrderCommunications(id),
    refetchInterval: 15000,
  })

  const timelineQuery = useQuery({
    queryKey: ['admin-order-timeline', id],
    queryFn: () => fetchAdminOrderTimeline(id),
  })

  const sendMut = useMutation({
    mutationFn: () => sendAdminEmail(id, sendKind),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-order-comms', id] })
      queryClient.invalidateQueries({ queryKey: ['admin-order-timeline', id] })
    },
  })

  const order = orderData.data

  return (
    <div>
      <Link
        to="/admin/orders"
        className="inline-flex items-center gap-1 text-sm text-content-muted hover:text-content mb-6"
      >
        <ArrowLeft size={14} />
        Back to orders
      </Link>

      <h1 className="text-xl font-bold text-content mb-4">
        Order #{id}
        {order && (
          <span className={`ml-2 text-xs rounded px-2 py-0.5 align-middle ${statusBadge(order.status)}`}>
            {order.status}
          </span>
        )}
      </h1>

      {orderData.isLoading && <p className="text-sm text-content-muted">Loading…</p>}
      {orderData.error && <p className="text-sm text-red-700 dark:text-red-400">{(orderData.error as Error).message}</p>}

      {order && (
        <div className="bg-surface-900 border border-surface-700 rounded-xl p-4 mb-6">
          {order.originals_waiting_since && (
            <p className="mb-4 rounded border border-amber-500/30 bg-amber-500/10 p-3 text-sm text-content">
              Paid, and waiting for full-size photos since {new Date(order.originals_waiting_since).toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'short' })}.
              {order.refund_hold
                ? 'It has a refund, so it will not be sent automatically. Release it to send the photos that are uploaded.'
                : 'Once you upload them from the desktop app, the customer is emailed automatically.'}
            </p>
          )}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-2 text-sm">
            <p className="text-content-muted">Email: <span className="text-content">{order.email || '—'}</span></p>
            <p className="text-content-muted">Event: <span className="text-content">{order.event_slug || '—'}</span></p>
            <p className="text-content-muted">Items: <span className="text-content">{order.item_count}</span></p>
            <p className="text-content-muted">Catalogue subtotal: <span className="text-content">{formatMoney(order.subtotal_pence, order.currency)}</span></p>
            <p className="text-content-muted">Stripe subtotal: <span className="text-content">{order.stripe_subtotal_pence == null ? 'Not synced' : formatMoney(order.stripe_subtotal_pence, order.currency)}</span></p>
            <p className="text-content-muted">Discount: <span className="text-content">{order.discount_pence == null ? 'Not synced' : formatMoney(order.discount_pence, order.currency)}</span></p>
            <p className="text-content-muted">Collected: <span className="text-content">{order.collected_pence == null ? 'Not synced' : formatMoney(order.collected_pence, order.currency)}</span></p>
            <p className="text-content-muted">Refunded: <span className="text-content">{formatMoney(order.refunded_pence, order.currency)}</span></p>
            <p className="text-content-muted">Net: <span className="text-content">{order.net_pence == null ? 'Not synced' : formatMoney(order.net_pence, order.currency)}</span></p>
            <p className="text-content-muted">Promotion: <span className="text-content">{order.promotion_codes.join(', ') || '-'}</span></p>
            <p className="text-content-muted">Pricing sync: <span className="text-content">{order.stripe_pricing_status}</span></p>
            {order.stripe_pricing_error && <p className="text-red-700 dark:text-red-400 md:col-span-2">Pricing error: {order.stripe_pricing_error}</p>}
            <p className="text-content-muted">
              Downloads: <span className="text-content">{order.download_count ?? '—'} / {order.max_downloads ?? '—'}</span>
            </p>
            <p className="text-content-muted">
              Created: <span className="text-content">{new Date(order.created_at).toLocaleString()}</span>
            </p>
            {order.paid_at && (
              <p className="text-content-muted">
                Paid: <span className="text-content">{new Date(order.paid_at).toLocaleString()}</span>
              </p>
            )}
            {order.expires_at && (
              <p className="text-content-muted">
                Link expires: <span className="text-content">{new Date(order.expires_at).toLocaleString()}</span>
              </p>
            )}
            <p className="text-content-muted">
              ZIP: <span className="text-content">{order.zip_status ?? 'NO ZIP'}</span>
            </p>
            {order.zip_expires_at && (
              <p className="text-content-muted">
                ZIP expires: <span className="text-content">{new Date(order.zip_expires_at).toLocaleString()}</span>
              </p>
            )}
            {order.zip_error && (
              <p className="text-red-700 dark:text-red-400 md:col-span-2">
                ZIP error: <span>{order.zip_error}</span>
              </p>
            )}
          </div>
          <OrderActions order={order} />
          <OrderRecovery orderId={order.id} />
        </div>
      )}

      {order && (
        <div className="bg-surface-900 border border-surface-700 rounded-xl mb-6 overflow-hidden">
          <div className="px-4 py-3 border-b border-surface-700 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-content">Order items</h2>
            <span className="text-sm font-medium text-content">{formatMoney(order.subtotal_pence, order.currency)} catalogue</span>
          </div>
          <div className="divide-y divide-surface-700">
            {order.items.map((item) => (
              <div key={item.photo_id} className="px-4 py-3 grid grid-cols-[1fr_auto] gap-3 text-sm">
                <span className="text-content font-mono truncate">{item.photo_id}</span>
                <span className="text-content">{formatMoney(item.line_total_pence, order.currency)}</span>
                {item.discount_applied_pence > 0 && (
                  <span className="text-xs text-content-muted col-span-2">
                    Unit {formatMoney(item.unit_price_pence, order.currency)} minus {formatMoney(item.discount_applied_pence, order.currency)} discount
                  </span>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Communications section */}
      <div className="mb-4 flex items-center justify-between gap-3">
        <h2 className="text-sm font-semibold text-content">Email history</h2>
        <div className="flex items-center gap-2">
          <select
            value={sendKind}
            onChange={(e) => setSendKind(e.target.value as CommunicationKind)}
            className="bg-surface-800 border border-surface-600 rounded text-xs text-content px-2 py-1.5 focus:outline-none focus:ring-1 focus:ring-sky-500"
          >
            {COMM_KINDS.map((k) => (
              <option key={k} value={k}>{k.replace(/_/g, ' ')}</option>
            ))}
          </select>
          <Button size="sm" onClick={() => sendMut.mutate()} loading={sendMut.isPending}>
            <Mail size={13} className="mr-1" />
            Send email
          </Button>
        </div>
      </div>

      {sendMut.error && (
        <p className="text-xs text-red-700 dark:text-red-400 mb-3">{(sendMut.error as Error).message}</p>
      )}

      {commsQuery.isLoading && <p className="text-sm text-content-muted">Loading history…</p>}
      {commsQuery.error && <p className="text-sm text-red-700 dark:text-red-400">{(commsQuery.error as Error).message}</p>}

      {commsQuery.data && commsQuery.data.length === 0 && (
        <p className="text-sm text-content-muted">No emails sent for this order yet.</p>
      )}

      {commsQuery.data && commsQuery.data.length > 0 && (
        <div className="bg-surface-900 border border-surface-700 rounded-xl divide-y divide-surface-700">
          {commsQuery.data.map((comm) => (
            <div key={comm.id} className="px-4 py-3 grid grid-cols-1 md:grid-cols-[1fr_auto] gap-2 items-start">
              <div>
                <div className="flex items-center gap-2 flex-wrap mb-1">
                  <span className="text-xs font-medium text-content">{comm.kind.replace(/_/g, ' ')}</span>
                  <span className={`text-xs rounded px-1.5 py-0.5 ${commStatusBadge(comm.status)}`}>
                    {comm.status}
                  </span>
                  {comm.initiated_by && (
                    <span className="text-xs text-content-muted">via {comm.initiated_by}</span>
                  )}
                </div>
                <p className="text-xs text-content-muted">{comm.recipient_email} — {comm.subject}</p>
                {comm.error_message && (
                  <p className="text-xs text-red-700 dark:text-red-400 mt-1">{comm.error_message}</p>
                )}
              </div>
              <div className="text-xs text-content-muted text-right whitespace-nowrap">
                <p>{new Date(comm.created_at).toLocaleString()}</p>
                {comm.sent_at && <p>Sent: {new Date(comm.sent_at).toLocaleString()}</p>}
              </div>
            </div>
          ))}
        </div>
      )}

      <div className="mt-6 mb-4 flex items-center justify-between gap-3">
        <h2 className="text-sm font-semibold text-content">Timeline</h2>
        <Clock3 size={15} className="text-content-muted" />
      </div>

      {timelineQuery.isLoading && <p className="text-sm text-content-muted">Loading timeline...</p>}
      {timelineQuery.error && <p className="text-sm text-red-700 dark:text-red-400">{(timelineQuery.error as Error).message}</p>}

      {timelineQuery.data && timelineQuery.data.entries.length === 0 && (
        <p className="text-sm text-content-muted">No timeline entries yet.</p>
      )}

      {timelineQuery.data && timelineQuery.data.entries.length > 0 && (
        <div className="bg-surface-900 border border-surface-700 rounded-xl divide-y divide-surface-700">
          {timelineQuery.data.entries.map((entry) => (
            <div key={`${entry.source}-${entry.id}`} className="px-4 py-3 grid grid-cols-1 gap-2 md:grid-cols-[1fr_auto]">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className={`text-xs rounded border px-1.5 py-0.5 ${commStatusBadge(entry.status ?? entry.action)}`}>
                    {entry.source}
                  </span>
                  <span className="text-sm font-medium text-content">{entry.action.replace(/_/g, ' ')}</span>
                  {entry.actor && <span className="text-xs text-content-muted">via {entry.actor}</span>}
                </div>
                <p className="mt-1 truncate text-xs text-content-muted">{entry.message}</p>
              </div>
              <span className="text-xs text-content-muted md:text-right">
                {new Date(entry.created_at).toLocaleString()}
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

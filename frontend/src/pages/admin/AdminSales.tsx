import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { fetchSales, type EventSales } from '../../api/adminReports'
import { Skeleton } from '../../components/Skeleton'
import { formatMoney } from '../../utils/money'
import { plural } from './eventStatus'

export function shareSold(sales: EventSales) {
  if (!sales.photo_count) return 'No photos'
  const share = (sales.different_photos_sold / sales.photo_count) * 100
  return `${share > 0 && share < 10 ? share.toFixed(1) : Math.round(share)}%`
}

export function moneyKept(sales: EventSales) {
  return sales.money.map((row) => formatMoney(row.taken_pence - row.refunded_pence, row.currency)).join(' + ') || formatMoney(0)
}

export function salesNotes(sales: EventSales) {
  const notes = sales.money.filter((row) => row.refunded_pence > 0)
    .map((row) => `${formatMoney(row.refunded_pence, row.currency)} refunded`)
  if (sales.free_orders) notes.push(plural(sales.free_orders, 'free order'))
  if (sales.estimated_orders) notes.push(`${plural(sales.estimated_orders, 'order')} not yet synced with Stripe`)
  return notes.join(', ')
}

export default function AdminSales() {
  const { data, isLoading, error } = useQuery({ queryKey: ['admin-sales'], queryFn: fetchSales })

  return (
    <div className="max-w-5xl">
      <h1 className="text-xl font-bold text-content">Sales by event</h1>
      <p className="mb-6 mt-1 max-w-prose text-sm text-content-muted">
        All time, after refunds and before Stripe fees. "Gallery sold" is the share of an event's photos bought at least once.
      </p>
      {isLoading && <Skeleton className="h-64 rounded-xl" />}
      {error && <p role="alert" className="text-sm text-red-700 dark:text-red-400">{(error as Error).message}</p>}
      {data?.length === 0 && <p className="text-sm text-content-muted">No events yet.</p>}
      {data && data.length > 0 && (
        <table className="block w-full text-sm md:table">
          <thead className="hidden text-left text-content-muted md:table-header-group">
            <tr className="border-b border-surface-700">
              <th className="py-2 pr-4 font-medium">Event</th>
              {['Money kept', 'Paid orders', 'Photos sold', 'Gallery sold'].map((label) => (
                <th key={label} className="py-2 pl-4 text-right font-medium">{label}</th>
              ))}
            </tr>
          </thead>
          <tbody className="block divide-y divide-surface-700 md:table-row-group">
            {data.map((sales) => (
              <tr key={sales.event_id} className="grid grid-cols-2 gap-x-4 gap-y-2 py-4 md:table-row">
                <td className="col-span-2 min-w-0 md:py-3 md:pr-4">
                  <Link to={`/admin/events/${sales.event_id}`} className="font-medium text-content hover:underline">{sales.name}</Link>
                  <p className="text-xs text-content-muted">
                    {new Date(sales.date).toLocaleDateString('en-GB', { dateStyle: 'medium' })}
                    {salesNotes(sales) && `. ${salesNotes(sales)}`}
                  </p>
                </td>
                {[
                  ['Money kept', moneyKept(sales)],
                  ['Paid orders', sales.paid_orders.toLocaleString('en-GB')],
                  ['Photos sold', sales.photos_sold.toLocaleString('en-GB')],
                  ['Gallery sold', shareSold(sales)],
                ].map(([label, value]) => (
                  <td key={label} className="tabular-nums text-content md:py-3 md:pl-4 md:text-right">
                    <span className="block text-xs text-content-muted md:hidden">{label}</span>
                    {value}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}

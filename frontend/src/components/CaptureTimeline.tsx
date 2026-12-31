import { useEffect, useRef } from 'react'
import { ChevronLeft, ChevronRight } from 'lucide-react'
import { useQuery } from '@tanstack/react-query'
import { fetchPhotoTimes } from '../api/events'

interface Props {
  slug: string
  token?: string
  bib?: string
  start?: string
  end?: string
  onSelect: (start?: string, end?: string) => void
}

function clock(minute: number) {
  return [Math.floor(minute / 60), minute % 60].map(n => String(n).padStart(2, '0')).join(':')
}

export default function CaptureTimeline({ slug, token, bib, start, end, onSelect }: Props) {
  const strip = useRef<HTMLDivElement>(null)
  const { data } = useQuery({
    queryKey: ['photo-times', slug, bib, token],
    queryFn: () => fetchPhotoTimes(slug, bib, token),
    retry: false,
  })

  useEffect(() => {
    const row = strip.current
    if (!row) return
    const selected = row.querySelector<HTMLElement>('[aria-pressed="true"]')
    row.scrollLeft = selected ? selected.offsetLeft - (row.clientWidth - selected.offsetWidth) / 2 : 0
  }, [start, end, data])

  if (!data?.length) return null
  const peak = Math.max(...data.map(slot => slot.count))
  function move(direction: number) {
    const row = strip.current
    if (row) row.scrollBy({ left: direction * Math.max(80, row.clientWidth - 80) })
  }

  return (
    <section aria-label="Browse by capture time" className="mt-4 border-t border-surface-700 pt-3">
      <div className="flex flex-wrap items-center justify-between gap-x-2">
        <h3 className="text-sm font-semibold text-content">Browse by time</h3>
        <div className="flex items-center gap-1">
          {(start || end) && (
            <button type="button" onClick={() => onSelect()} className="min-h-11 px-2 text-sm font-medium text-sky-500">
              All times
            </button>
          )}
          {data.length > 3 && ([-1, 1] as const).map(direction => (
            <button key={direction} type="button" aria-label={direction < 0 ? 'Earlier times' : 'Later times'}
              onClick={() => move(direction)}
              className="grid h-11 w-11 place-items-center rounded-md border border-surface-700 text-content hover:bg-surface-800">
              {direction < 0 ? <ChevronLeft size={18} /> : <ChevronRight size={18} />}
            </button>
          ))}
        </div>
      </div>
      <p className="mb-2 mt-1 text-xs text-content-muted">
        Photos per 5 minutes{bib ? ` for bib ${bib}` : ''}. Choose a start time to see that interval.
      </p>
      <div ref={strip} className="relative flex gap-1.5 overflow-x-auto overscroll-x-contain pb-2 tabular-nums">
        {data.map(({ start_minute: minute, count }, i) => {
          const from = clock(minute)
          const until = clock(minute + 4)
          const active = start === from && end === until
          const gap = i > 0 && minute > data[i - 1].start_minute + 5
          return (
            <div key={minute} className="flex shrink-0 items-center gap-1.5">
              {gap && <span aria-label="Gap in capture times" className="text-content-muted">…</span>}
              <button type="button" aria-pressed={active}
                aria-label={`${from} to ${until}, ${count} ${count === 1 ? 'photo' : 'photos'}`}
                onClick={() => onSelect(from, until)}
                className={`flex w-[4.5rem] flex-col items-center rounded-md border px-2 py-2 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-sky-500 ${active
                  ? 'border-sky-500 bg-sky-500/15 text-content'
                  : 'border-surface-700 bg-surface-950 text-content hover:border-sky-500'}`}>
                <span className="text-xs text-content-muted">{count}</span>
                <span className="my-1 flex h-9 w-full items-end justify-center" aria-hidden>
                  <span className={`w-8 rounded-t-sm ${active ? 'bg-sky-500' : 'bg-sky-500/60'}`}
                    style={{ height: Math.max(3, 36 * count / peak) }} />
                </span>
                <span className="text-sm font-medium">{from}</span>
              </button>
            </div>
          )
        })}
      </div>
    </section>
  )
}

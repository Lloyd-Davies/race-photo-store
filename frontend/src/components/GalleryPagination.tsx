import { useRef } from 'react'
import { ChevronLeft, ChevronRight, ChevronsUpDown, X } from 'lucide-react'

export interface PagerProps {
  page: number
  pages: number
  onPage: (page: number) => void
}

const control = 'inline-flex min-h-11 min-w-11 items-center justify-center gap-1 rounded-md px-2 text-sm font-medium hover:bg-surface-800 focus-visible:ring-2 focus-visible:ring-sky-500 disabled:opacity-40 disabled:hover:bg-transparent'

function Jump({ page, pages, onPage }: PagerProps) {
  const dialog = useRef<HTMLDialogElement>(null)
  const field = useRef<HTMLInputElement>(null)
  return (
    <>
      <button type="button" aria-label={`Jump to page, page ${page} of ${pages}`} aria-haspopup="dialog"
        className={control + ' bg-surface-800 tabular-nums'}
        onClick={() => {
          dialog.current?.showModal()
          field.current?.select()
        }}>
        {page} / {pages} <ChevronsUpDown size={15} />
      </button>
      <dialog ref={dialog} aria-label="Jump to page"
        className="m-auto w-80 max-w-[92vw] rounded-xl border border-surface-700 bg-surface-900 p-5 text-content shadow-xl backdrop:bg-black/60">
        <form onSubmit={(e) => {
          e.preventDefault()
          const value = field.current!.valueAsNumber
          if (!Number.isInteger(value) || value < 1 || value > pages) return
          dialog.current?.close()
          onPage(value)
        }}>
          <div className="mb-3 flex items-center justify-between">
            <strong>Jump to page</strong>
            <button type="button" className={control} aria-label="Cancel" onClick={() => dialog.current?.close()}><X size={18} /></button>
          </div>
          <label className="text-sm">Page number (1–{pages})
            <input ref={field} type="number" inputMode="numeric" min={1} max={pages} required
              defaultValue={page} className="mt-2 block min-h-11 w-full rounded border border-surface-600 bg-surface-950 px-3 text-base" />
          </label>
          <button className="mt-4 min-h-11 w-full rounded bg-sky-600 font-semibold text-white">Go to page</button>
        </form>
      </dialog>
    </>
  )
}

export default function GalleryPagination({ mobile, label, ...props }: PagerProps & { mobile?: boolean; label: string }) {
  const { page, pages, onPage } = props
  if (pages < 2) return null
  const numbers = [...new Set([1, page - 1, page, page + 1, pages])].filter(n => n >= 1 && n <= pages)
  return (
    <nav aria-label={label} className={mobile
      ? 'flex items-center justify-between gap-1 text-content'
      : 'hidden items-center justify-center gap-1 text-content md:flex'}>
      <button type="button" aria-label="Previous page" disabled={page === 1}
        className={control} onClick={() => onPage(page - 1)}>
        <ChevronLeft size={18} /><span className="hidden min-[380px]:inline">Previous</span>
      </button>
      {mobile ? <Jump key={page} {...props} /> : numbers.map((n, i) => (
        <span key={n} className="flex items-center gap-1">
          {n - numbers[i - 1] > 1 && <span aria-hidden className="px-1 text-content-muted">…</span>}
          <button type="button" aria-label={`Page ${n}`} aria-current={page === n ? 'page' : undefined}
            className={control + (page === n ? ' bg-sky-600 text-white hover:bg-sky-600' : '')}
            onClick={() => onPage(n)}>{n}</button>
        </span>
      ))}
      <button type="button" aria-label="Next page" disabled={page === pages}
        className={control} onClick={() => onPage(page + 1)}>
        <span className="hidden min-[380px]:inline">Next</span><ChevronRight size={18} />
      </button>
      {!mobile && <Jump key={page} {...props} />}
    </nav>
  )
}

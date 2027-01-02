import { useState, useRef } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Play, Upload, CheckCircle2, XCircle, CloudUpload } from 'lucide-react'
import {
  fetchEventStorageMigrations,
  ingestPhotos,
  startEventStorageMigration,
  uploadBibTags,
  type AssetMigrationType,
  type BibTagsResult,
  type Event,
  type EventAssetMigration,
  type IngestResult,
} from '../../api/events'
import Button from '../../components/Button'

const MIGRATION_LABELS = {
  NOT_STARTED: 'Not started',
  QUEUED: 'Waiting',
  RUNNING: 'Copying',
  READY: 'Copied',
  FAILED: 'Failed',
}

type BibTagUploadRow = { photo_id: string; bib: string; confidence?: number }

function parseBibCsv(text: string): BibTagUploadRow[] {
  const lines = text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)

  if (lines.length === 0) {
    throw new Error('CSV file is empty')
  }

  const parseLine = (line: string) => line.split(',').map((part) => part.trim().replace(/^"|"$/g, ''))
  const header = parseLine(lines[0]).map((column) => column.toLowerCase())

  const photoIdIdx = header.indexOf('photo_id')
  const bibIdx = header.indexOf('bib')
  const confidenceIdx = header.indexOf('confidence')

  if (photoIdIdx === -1 || bibIdx === -1) {
    throw new Error("CSV must include headers 'photo_id' and 'bib'")
  }

  const rows: BibTagUploadRow[] = []
  for (let i = 1; i < lines.length; i += 1) {
    const cols = parseLine(lines[i])
    const photoId = (cols[photoIdIdx] ?? '').trim()
    const bib = (cols[bibIdx] ?? '').trim()

    if (!photoId || !bib) {
      continue
    }

    let confidence: number | undefined
    if (confidenceIdx >= 0) {
      const raw = (cols[confidenceIdx] ?? '').trim()
      if (raw) {
        const parsed = Number(raw)
        if (Number.isNaN(parsed)) {
          throw new Error(`Invalid confidence value on CSV row ${i + 1}`)
        }
        confidence = parsed
      }
    }

    rows.push({ photo_id: photoId, bib, confidence })
  }

  if (rows.length === 0) {
    throw new Error('CSV contains no valid photo_id/bib rows')
  }

  return rows
}

function parseBibJson(text: string): BibTagUploadRow[] {
  let parsed: unknown
  try {
    parsed = JSON.parse(text)
  } catch {
    throw new Error('File is not valid JSON')
  }

  if (!Array.isArray(parsed)) {
    throw new Error('Expected a JSON array')
  }

  const rows: BibTagUploadRow[] = []
  for (const row of parsed) {
    if (!row || typeof row !== 'object') {
      continue
    }
    const rec = row as Record<string, unknown>
    const photoId = typeof rec.photo_id === 'string' ? rec.photo_id.trim() : ''
    const bib = typeof rec.bib === 'string' ? rec.bib.trim() : ''
    if (!photoId || !bib) {
      continue
    }
    const confidence = typeof rec.confidence === 'number' ? rec.confidence : undefined
    rows.push({ photo_id: photoId, bib, confidence })
  }

  if (rows.length === 0) {
    throw new Error('JSON contains no valid photo_id/bib rows')
  }

  return rows
}

async function parseBibUploadFile(file: File): Promise<BibTagUploadRow[]> {
  const text = await file.text()
  const isCsv = file.name.toLowerCase().endsWith('.csv')
  if (isCsv) {
    return parseBibCsv(text)
  }
  return parseBibJson(text)
}

/** Rarely needed tools; routine uploads come from the desktop app. */
export default function EventMaintenance({ event }: { event: Event }) {
  const id = event.id
  const queryClient = useQueryClient()
  const refreshEvent = () => {
    void queryClient.invalidateQueries({ queryKey: ['admin-events'] })
    void queryClient.invalidateQueries({ queryKey: ['event-photo-summary', id] })
  }
  const bibFileRef = useRef<HTMLInputElement>(null)
  const [ingestResult, setIngestResult] = useState<IngestResult | null>(null)
  const [bibResult, setBibResult] = useState<BibTagsResult | null>(null)
  const [bibError, setBibError] = useState<string | null>(null)

  const migrationsQuery = useQuery({
    queryKey: ['event-storage-migrations', id],
    queryFn: () => fetchEventStorageMigrations(id),
    refetchInterval: (query) =>
      query.state.data?.migrations.some(({ status }) => status === 'QUEUED' || status === 'RUNNING') ? 3000 : false,
  })

  const ingestMut = useMutation({
    mutationFn: () => ingestPhotos(id),
    onSuccess: (data) => { setIngestResult(data); refreshEvent() },
  })

  const bibMut = useMutation({
    mutationFn: async () => {
      setBibError(null)
      const file = bibFileRef.current?.files?.[0]
      if (!file) throw new Error('No file selected')

      const parsed = await parseBibUploadFile(file)
      return uploadBibTags(id, parsed)
    },
    onSuccess: (data) => { setBibResult(data); refreshEvent() },
    onError: (e: Error) => setBibError(e.message),
  })

  const migrationMut = useMutation({
    mutationFn: (type: 'proofs' | 'originals') => startEventStorageMigration(id, type),
    onSuccess: () => migrationsQuery.refetch(),
  })

  const migrationFor = (type: AssetMigrationType): EventAssetMigration | undefined =>
    migrationsQuery.data?.migrations.find((migration) => migration.asset_type === type)
  const proofMigration = migrationFor('PROOFS')
  const originalMigration = migrationFor('ORIGINALS')
  const migrationActive = migrationMut.isPending

  const renderMigration = (
    label: string,
    migration: EventAssetMigration | undefined,
    type: 'proofs' | 'originals',
    disabled = false,
  ) => {
    const status = migration?.status ?? 'NOT_STARTED'
    const active = status === 'QUEUED' || status === 'RUNNING'
    const processed = (migration?.migrated_count ?? 0) + (migration?.skipped_count ?? 0) + (migration?.failed_count ?? 0)
    const total = migration?.total_count ?? 0
    const progress = total > 0 ? Math.min(100, Math.round((processed / total) * 100)) : 0
    const action = status === 'FAILED' ? 'Retry' : status === 'READY' ? 'Check again' : 'Copy'

    return (
      <div className="py-4 border-t border-surface-700 first:border-t-0 first:pt-0 last:pb-0">
        <div className="flex items-start justify-between gap-4">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <span className="text-sm font-medium text-content">{label}</span>
              <span className="text-xs text-content-muted">{MIGRATION_LABELS[status]}</span>
            </div>
            {(active || status === 'READY' || status === 'FAILED') && (
              <p className="text-xs text-content-muted mt-1">
                {processed} of {total} checked
                {(migration?.failed_count ?? 0) > 0 ? `, ${migration?.failed_count} failed` : ''}
              </p>
            )}
            {active && (
              <div className="h-1.5 bg-surface-700 rounded mt-2 overflow-hidden" aria-label={`${label} migration progress`}>
                <div className="h-full bg-sky-500 transition-all" style={{ width: `${progress}%` }} />
              </div>
            )}
            {migration?.error && <p className="text-xs text-red-700 dark:text-red-400 mt-2 break-words">{migration.error}</p>}
          </div>
          <Button
            size="sm"
            variant="secondary"
            disabled={disabled || active || migrationActive}
            loading={migrationMut.isPending && migrationMut.variables === type}
            onClick={() => migrationMut.mutate(type)}
          >
            <CloudUpload size={14} className="mr-1" />
            {action}
          </Button>
        </div>
      </div>
    )
  }

  return (
    <div>
      {/* --- Scan server folder --- */}
      <section className="border-t border-surface-700 py-5">
        <h3 className="text-sm font-semibold text-content mb-1">Scan server folder</h3>
        <p className="text-xs text-content-muted mb-4">
          Only needed if you copied photos to the server by hand. The desktop app registers
          its uploads automatically.
        </p>

        {ingestMut.error && (
          <div className="flex items-center gap-2 text-sm text-red-700 dark:text-red-400 mb-4">
            <XCircle size={16} />
            {(ingestMut.error as Error).message}
          </div>
        )}

        {ingestResult && (
          <div className="flex items-center gap-2 text-sm text-green-700 dark:text-green-400 mb-4">
            <CheckCircle2 size={16} />
            Added {ingestResult.ingested}, already registered {ingestResult.skipped}
          </div>
        )}

        <Button
          size="sm"
          variant="secondary"
          loading={ingestMut.isPending}
          onClick={() => { setIngestResult(null); ingestMut.mutate() }}
        >
          <Play size={14} className="mr-1" />
          Scan folder
        </Button>
      </section>

      <section className="border-t border-surface-700 py-5">
        <h3 className="text-sm font-semibold text-content mb-1">Copy to cloud storage</h3>
        <p className="text-xs text-content-muted mb-4">
          Copies this event's files to R2. The server keeps its own copies, and customers are not
          switched to R2 until the storage settings are changed.
        </p>

        {migrationsQuery.error && (
          <div className="flex items-center gap-2 text-sm text-red-700 dark:text-red-400 mb-4">
            <XCircle size={16} />
            {(migrationsQuery.error as Error).message}
          </div>
        )}
        {migrationMut.error && (
          <div className="flex items-center gap-2 text-sm text-red-700 dark:text-red-400 mb-4">
            <XCircle size={16} />
            {(migrationMut.error as Error).message}
          </div>
        )}

        {renderMigration('Previews', proofMigration, 'proofs')}
        {renderMigration(
          'Originals',
          originalMigration,
          'originals',
          proofMigration?.status !== 'READY' || event.status === 'ARCHIVED',
        )}
      </section>

      {/* --- Bib tags --- */}
      <section className="border-t border-surface-700 pt-5">
        <h3 className="text-sm font-semibold text-content mb-1">Upload bib numbers</h3>
        <p className="text-xs text-content-muted mb-4">
          The desktop app normally sends these. Use a CSV (<code className="text-sky-700 dark:text-sky-400">photo_id,bib,confidence</code>) or
          JSON array (<code className="text-sky-700 dark:text-sky-400">{"[{photo_id, bib}, ...]"}</code>) to add them by hand.
        </p>

        <div className="flex items-center gap-3 mb-4">
          <label className="cursor-pointer">
            <span className="sr-only">Choose file</span>
            <input
              ref={bibFileRef}
              type="file"
              accept=".csv,text/csv,.json,application/json"
              className="text-sm text-content file:mr-3 file:rounded file:border-0 file:bg-surface-700 file:text-content file:px-3 file:py-1 file:text-xs file:cursor-pointer hover:file:bg-surface-600"
            />
          </label>
        </div>

        {bibError && (
          <div className="flex items-center gap-2 text-sm text-red-700 dark:text-red-400 mb-4">
            <XCircle size={16} />
            {bibError}
          </div>
        )}

        {bibResult && (
          <div className="flex items-center gap-2 text-sm text-green-700 dark:text-green-400 mb-4">
            <CheckCircle2 size={16} />
            {bibResult.added} bib number{bibResult.added !== 1 ? 's' : ''} added
          </div>
        )}

        <Button
          size="sm"
          variant="secondary"
          loading={bibMut.isPending}
          onClick={() => { setBibResult(null); bibMut.mutate() }}
        >
          <Upload size={14} className="mr-1" />
          Upload
        </Button>
      </section>
    </div>
  )
}

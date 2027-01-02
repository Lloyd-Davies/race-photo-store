import { useState } from 'react'
import { readSnapshot } from '../publicSnapshot'
import { useQuery } from '@tanstack/react-query'
import { ArrowRight, ImageOff, Loader2 } from 'lucide-react'
import { Link } from 'react-router-dom'
import { useLocation } from 'react-router-dom'
import { fetchEvents } from '../api/events'
import EventTile from '../components/EventTile'
import PublicPageShell from '../components/PublicPageShell'
import { Skeleton } from '../components/Skeleton'
import { useSiteConfig } from '../context/SiteConfig'
import SeoHead, { robotsForQuery } from '../components/SeoHead'

export default function EventList() {
  const siteConfig = useSiteConfig()
  const { site_name } = siteConfig
  const location = useLocation()
  const [initial] = useState(() => location.key === 'default' ? readSnapshot().events : undefined)
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ['events'],
    queryFn: fetchEvents,
  })

  const events = data ?? initial
  const eventCount = events?.length ?? '-'

  return (
    <>
      <SeoHead
        title={siteConfig.seo_default_title}
        description={siteConfig.seo_default_description}
        canonicalUrl={`${siteConfig.seo_site_url}/`}
        robots={robotsForQuery(location.search)}
        siteName={site_name}
        structuredData={{
          '@context': 'https://schema.org',
          '@type': 'Organization',
          name: site_name,
          url: siteConfig.seo_site_url,
          email: siteConfig.support_email || undefined,
          logo: siteConfig.seo_logo_url,
          description: siteConfig.seo_default_description,
        }}
      />
      <PublicPageShell className="space-y-10">
      <section className="grid min-w-0 gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,18rem)] lg:items-end">
        <div className="min-w-0 max-w-3xl">
          <p className="text-sm font-medium uppercase tracking-[0.18em] text-content-muted">
            Event photo galleries
          </p>
          <h1 className="mt-4 break-words text-4xl font-semibold leading-tight text-content sm:text-5xl">
            {site_name}
          </h1>
        </div>

        <div className="min-w-0 rounded-lg border border-surface-700 bg-surface-900 p-5">
          <div className="flex items-center justify-between gap-4">
            <div>
              <p className="text-3xl font-semibold text-content">{eventCount}</p>
              <p className="text-sm text-content-muted">
                active event{eventCount === 1 ? '' : 's'}
              </p>
            </div>
            {isLoading ? (
              <Loader2 size={22} className="animate-spin text-content-muted" />
            ) : (
              <ArrowRight size={22} className="text-content-muted" />
            )}
          </div>
        </div>
      </section>

      <section aria-labelledby="events-heading" className="space-y-5">
        <div className="flex min-w-0 flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <h2 id="events-heading" className="text-2xl font-semibold text-content">
              Events
            </h2>
          </div>
          {events && events.length > 0 && (
            <Link
              to={`/events/${events[0].slug}`}
              className="inline-flex items-center gap-2 text-sm font-medium text-content hover:text-sky-500"
            >
              Latest gallery
              <ArrowRight size={16} />
            </Link>
          )}
        </div>

        {isLoading && !events && (
          <div className="grid gap-4 lg:grid-cols-2">
            {Array.from({ length: 4 }).map((_, i) => (
              <Skeleton key={i} className="h-52 rounded-lg" />
            ))}
          </div>
        )}

        {(error || siteConfig.retryConfig) && (
          <div role="status" className="flex items-center gap-3 text-content-muted">
            <p>{error ? 'Could not refresh galleries.' : 'Could not refresh site settings.'}</p>
            <button className="underline" onClick={() => {
              if (error) void refetch()
              siteConfig.retryConfig?.()
            }}>Try again</button>
          </div>
        )}

        {events && events.length === 0 && (
          <div className="flex min-h-64 flex-col items-center justify-center gap-3 rounded-lg border border-surface-700 bg-surface-900 px-4 text-center text-content-muted">
            <ImageOff size={36} />
            <p className="font-medium text-content">No events are public yet</p>
            <p className="max-w-sm text-sm">Published event galleries will appear here.</p>
          </div>
        )}

        {events && events.length > 0 && (
          <div className="grid gap-4 lg:grid-cols-2">
            {events.map((event) => (
              <EventTile key={event.id} event={event} />
            ))}
          </div>
        )}
      </section>
      </PublicPageShell>
    </>
  )
}

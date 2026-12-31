import { Outlet, Link, useLocation } from 'react-router-dom'
import { Camera, ShoppingBag } from 'lucide-react'
import { useCartStore } from '../store/cart'
import CartDrawer from './CartDrawer'
import SelectedActionBar from './SelectedActionBar'
import ThemeToggle from './ThemeToggle'
import { useState } from 'react'
import { useSiteConfig } from '../context/SiteConfig'
import { clsx } from '../utils/clsx'
import SeoHead, { absoluteSeoUrl, titleFromTemplate } from './SeoHead'

export default function Layout() {
  const items = useCartStore((s) => s.items)
  const [drawerOpen, setDrawerOpen] = useState(false)
  const siteConfig = useSiteConfig()
  const { site_name } = siteConfig
  const location = useLocation()
  const noindexPage = location.pathname === '/cart'
    ? 'Cart'
    : location.pathname.startsWith('/orders/')
      ? 'Order'
      : location.pathname.startsWith('/admin')
        ? 'Admin'
        : null

  return (
    <div className="flex min-h-screen min-w-0 flex-col overflow-x-hidden bg-surface-950">
      {noindexPage && (
        <SeoHead
          title={titleFromTemplate(noindexPage, siteConfig)}
          description={siteConfig.seo_default_description}
          canonicalUrl={absoluteSeoUrl(location.pathname.replace(/\/$/, ''), siteConfig)}
          robots="noindex, nofollow, noarchive"
          siteName={site_name}
        />
      )}
      {/* Top nav */}
      <header className="sticky top-0 z-40 bg-surface-950/90 backdrop-blur border-b border-surface-700">
        <div className="mx-auto flex h-14 w-full max-w-7xl min-w-0 items-center justify-between px-4 sm:px-6">
          <Link
            to="/"
            className="flex min-w-0 items-center gap-2 font-semibold text-content transition-colors hover:text-sky-500"
          >
            <Camera size={20} className="shrink-0 text-sky-500" />
            <span className="truncate">{site_name}</span>
          </Link>

          <nav className="flex shrink-0 items-center gap-3 sm:gap-4">
            <button
              onClick={() => setDrawerOpen(true)}
              className="relative flex items-center gap-2 rounded px-2 py-1.5 text-sm text-content-muted transition-colors hover:bg-surface-900 hover:text-content"
              aria-label="Open selected photos"
            >
              <ShoppingBag size={19} />
              <span className="hidden sm:inline">Selected</span>
              {items.length > 0 && (
                <span className="absolute -top-1.5 -right-1.5 bg-sky-500 text-white text-xs font-bold w-4 h-4 rounded-full flex items-center justify-center leading-none">
                  {items.length}
                </span>
              )}
            </button>

            <ThemeToggle />
          </nav>
        </div>
      </header>

      {/* Page content */}
      <main className={clsx('flex-1', items.length > 0 && 'pb-28 md:pb-0')}>
        <Outlet />
      </main>

      {/* Footer */}
      <footer className="border-t border-surface-700 py-6 text-center text-sm text-content-muted">
        <div className="flex items-center justify-center gap-3">
          <span>{site_name} &copy; {new Date().getFullYear()}</span>
          <span className="text-surface-600">•</span>
          <Link to="/admin/events" className="hover:text-content transition-colors">
            Login
          </Link>
        </div>
      </footer>

      {/* Cart drawer */}
      <CartDrawer open={drawerOpen} onClose={() => setDrawerOpen(false)} />
      {!location.pathname.startsWith('/events/') && <SelectedActionBar />}
    </div>
  )
}

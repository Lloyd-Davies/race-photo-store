import { useState, useEffect } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Outlet, NavLink, useNavigate } from 'react-router-dom'
import { BarChart3, CalendarDays, LogOut, ShieldAlert, ReceiptText, Settings } from 'lucide-react'
import Button from '../../components/Button'
import {
  AdminSessionRejectedError,
  adminLogin,
  refreshAdminSession,
  verifyAdminSession,
  type AdminSession,
} from '../../api/adminAuth'

const ADMIN_ACCESS_TOKEN_KEY = 'adminAccessToken'
const ADMIN_REFRESH_TOKEN_KEY = 'adminRefreshToken'
const REFRESH_INTERVAL_MS = 5 * 60 * 1000

function storeSession(session: AdminSession) {
  sessionStorage.setItem(ADMIN_ACCESS_TOKEN_KEY, session.access_token)
  sessionStorage.setItem(ADMIN_REFRESH_TOKEN_KEY, session.refresh_token)
}

function clearSession() {
  sessionStorage.removeItem(ADMIN_ACCESS_TOKEN_KEY)
  sessionStorage.removeItem(ADMIN_REFRESH_TOKEN_KEY)
}

export default function AdminLayout() {
  const [authed, setAuthed] = useState(false)
  const [input, setInput] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [loadingLogin, setLoadingLogin] = useState(false)
  const [checkingStoredToken, setCheckingStoredToken] = useState(true)
  const navigate = useNavigate()
  const queryClient = useQueryClient()

  useEffect(() => {
    const accessToken = sessionStorage.getItem(ADMIN_ACCESS_TOKEN_KEY)
    const refreshToken = sessionStorage.getItem(ADMIN_REFRESH_TOKEN_KEY)

    if (!accessToken && !refreshToken) {
      setCheckingStoredToken(false)
      return
    }

    const verifyOrRefresh = async () => {
      try {
        if (accessToken) {
          try {
            await verifyAdminSession(accessToken)
            setAuthed(true)
            return
          } catch (err) {
            // The access token is short-lived; the refresh token may still be valid.
            if (!(err instanceof AdminSessionRejectedError) || !refreshToken) throw err
          }
        }

        if (refreshToken) {
          storeSession(await refreshAdminSession(refreshToken))
          setAuthed(true)
        }
      } catch (err) {
        setAuthed(false)
        if (err instanceof AdminSessionRejectedError) {
          clearSession()
          setError('Your admin session has expired. Please sign in again.')
        } else {
          setError('Could not check your admin session. Reload the page to try again.')
        }
      } finally {
        setCheckingStoredToken(false)
      }
    }

    void verifyOrRefresh()
  }, [])

  useEffect(() => {
    if (!authed) return

    let active = true
    let lastRefresh = Date.now()

    const refresh = async () => {
      const refreshToken = sessionStorage.getItem(ADMIN_REFRESH_TOKEN_KEY)
      if (!refreshToken) {
        return
      }

      try {
        const next = await refreshAdminSession(refreshToken)
        if (!active) return
        storeSession(next)
        lastRefresh = Date.now()
        // Retry anything that failed while the access token was out of date.
        void queryClient.invalidateQueries({ predicate: (query) => query.state.status === 'error' })
      } catch (err) {
        // Keep the session through outages; the next refresh tries again.
        if (!active || !(err instanceof AdminSessionRejectedError)) return
        clearSession()
        setAuthed(false)
        setError('Your admin session is no longer valid. Please sign in again.')
      }
    }

    // Timers stop while a phone or laptop sleeps, so catch up on return.
    const refreshOnReturn = () => {
      if (document.visibilityState === 'visible' && Date.now() - lastRefresh >= REFRESH_INTERVAL_MS) {
        void refresh()
      }
    }

    const id = window.setInterval(() => {
      void refresh()
    }, REFRESH_INTERVAL_MS)
    document.addEventListener('visibilitychange', refreshOnReturn)

    return () => {
      active = false
      window.clearInterval(id)
      document.removeEventListener('visibilitychange', refreshOnReturn)
    }
  }, [authed, queryClient])

  async function handleLogin(e: React.FormEvent) {
    e.preventDefault()
    const token = input.trim()
    if (!token) {
      setError('Please enter a token.')
      return
    }

    setLoadingLogin(true)
    setError(null)
    try {
      const session = await adminLogin(token)
      storeSession(session)
      setAuthed(true)
      setInput('')
    } catch {
      clearSession()
      setAuthed(false)
      setError('Invalid admin credentials.')
    } finally {
      setLoadingLogin(false)
    }
  }

  function handleLogout() {
    clearSession()
    setAuthed(false)
    setError(null)
    navigate('/admin/events')
  }

  if (checkingStoredToken) {
    return (
      <div className="min-h-[60vh] flex items-center justify-center px-4">
        <div className="bg-surface-900 border border-surface-700 rounded-2xl p-8 w-full max-w-sm text-center">
          <p className="text-sm text-content-muted">Checking admin session…</p>
        </div>
      </div>
    )
  }

  if (!authed) {
    return (
      <div className="min-h-[60vh] flex items-center justify-center px-4">
        <div className="bg-surface-900 border border-surface-700 rounded-2xl p-8 w-full max-w-sm">
          <div className="flex justify-center mb-6">
            <ShieldAlert size={40} className="text-sky-500" />
          </div>
          <h1 className="text-lg font-bold text-center text-content mb-6">Admin access</h1>
          <form onSubmit={handleLogin} className="space-y-4">
            <input
              type="password"
              autoFocus
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Admin credential"
              className="w-full bg-surface-800 border border-surface-600 rounded-md text-sm text-content px-3 py-2 focus:outline-none focus:ring-1 focus:ring-sky-500 placeholder:text-content-muted"
            />
            {error && (
              <p className="text-xs text-red-700 dark:text-red-400">{error}</p>
            )}
            <Button type="submit" className="w-full" loading={loadingLogin}>
              Sign in
            </Button>
          </form>
        </div>
      </div>
    )
  }

  return (
    <div className="flex min-h-[calc(100vh-64px)] min-w-0 overflow-x-hidden">
      {/* Sidebar — desktop only */}
      <aside className="hidden md:flex md:flex-col w-48 shrink-0 bg-surface-900 border-r border-surface-700 p-4 space-y-1">
        <NavLink
          to="/admin/dashboard"
          className={({ isActive }) =>
            `flex items-center gap-2 rounded-lg px-3 py-2 text-sm font-medium transition-colors ${
              isActive
                ? 'bg-sky-500/20 text-sky-700 dark:text-sky-500'
                : 'text-content-muted hover:bg-surface-800 hover:text-content'
            }`
          }
        >
          <BarChart3 size={16} />
          Dashboard
        </NavLink>

        <NavLink
          to="/admin/events"
          end
          className={({ isActive }) =>
            `flex items-center gap-2 rounded-lg px-3 py-2 text-sm font-medium transition-colors ${
              isActive
                ? 'bg-sky-500/20 text-sky-700 dark:text-sky-500'
                : 'text-content-muted hover:bg-surface-800 hover:text-content'
            }`
          }
        >
          <CalendarDays size={16} />
          Events
        </NavLink>

        <NavLink
          to="/admin/orders"
          className={({ isActive }) =>
            `flex items-center gap-2 rounded-lg px-3 py-2 text-sm font-medium transition-colors ${
              isActive
                ? 'bg-sky-500/20 text-sky-700 dark:text-sky-500'
                : 'text-content-muted hover:bg-surface-800 hover:text-content'
            }`
          }
        >
          <ReceiptText size={16} />
          Orders
        </NavLink>

        <NavLink
          to="/admin/settings"
          className={({ isActive }) =>
            `flex items-center gap-2 rounded-lg px-3 py-2 text-sm font-medium transition-colors ${
              isActive
                ? 'bg-sky-500/20 text-sky-700 dark:text-sky-500'
                : 'text-content-muted hover:bg-surface-800 hover:text-content'
            }`
          }
        >
          <Settings size={16} />
          Settings
        </NavLink>

        <div className="!mt-6">
          <button
            onClick={handleLogout}
            className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-sm text-content-muted hover:text-red-700 dark:hover:text-red-400 hover:bg-surface-800 transition-colors"
          >
            <LogOut size={16} />
            Sign out
          </button>
        </div>
      </aside>

      {/* Content */}
      <main className="min-w-0 flex-1 overflow-x-hidden overflow-y-auto px-4 pt-4 pb-nav-safe md:px-8 md:pt-8 md:pb-8">
        <Outlet />
      </main>

      {/* Mobile bottom nav — visible below md */}
      <nav className="fixed bottom-0 left-0 right-0 z-40 flex md:hidden bg-surface-900 border-t border-surface-700 nav-safe-bottom">
        <NavLink
          to="/admin/dashboard"
          className={({ isActive }) =>
            `flex flex-1 flex-col items-center justify-center gap-0.5 py-3 text-[11px] font-medium transition-colors ${
              isActive ? 'text-sky-700 dark:text-sky-400' : 'text-content-muted'
            }`
          }
        >
          <BarChart3 size={20} />
          Metrics
        </NavLink>
        <NavLink
          to="/admin/events"
          end
          className={({ isActive }) =>
            `flex flex-1 flex-col items-center justify-center gap-0.5 py-3 text-[11px] font-medium transition-colors ${
              isActive ? 'text-sky-700 dark:text-sky-400' : 'text-content-muted'
            }`
          }
        >
          <CalendarDays size={20} />
          Events
        </NavLink>
        <NavLink
          to="/admin/orders"
          className={({ isActive }) =>
            `flex flex-1 flex-col items-center justify-center gap-0.5 py-3 text-[11px] font-medium transition-colors ${
              isActive ? 'text-sky-700 dark:text-sky-400' : 'text-content-muted'
            }`
          }
        >
          <ReceiptText size={20} />
          Orders
        </NavLink>
        <NavLink
          to="/admin/settings"
          className={({ isActive }) =>
            `flex flex-1 flex-col items-center justify-center gap-0.5 py-3 text-[11px] font-medium transition-colors ${
              isActive ? 'text-sky-700 dark:text-sky-400' : 'text-content-muted'
            }`
          }
        >
          <Settings size={20} />
          Settings
        </NavLink>
        <button
          type="button"
          onClick={handleLogout}
          className="flex flex-1 flex-col items-center justify-center gap-0.5 py-3 text-[11px] font-medium text-content-muted hover:text-red-700 dark:hover:text-red-400 transition-colors"
        >
          <LogOut size={20} />
          Sign out
        </button>
      </nav>
    </div>
  )
}

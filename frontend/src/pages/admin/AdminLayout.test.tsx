import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import AdminLayout from './AdminLayout'

const fetchMock = vi.fn()
const next = { access_token: 'new-access', refresh_token: 'new-refresh' }
const reply = (status: number, body: unknown = {}) => new Response(JSON.stringify(body), { status })
const refreshes = () => fetchMock.mock.calls.filter(([url]) => String(url).endsWith('/refresh')).length

function respond(session: number, refresh: number) {
  fetchMock.mockImplementation(async (url) => String(url).endsWith('/refresh')
    ? reply(refresh, refresh === 200 ? next : {})
    : reply(session))
}

beforeEach(() => {
  vi.stubGlobal('fetch', fetchMock)
  sessionStorage.setItem('adminAccessToken', 'old-access')
  sessionStorage.setItem('adminRefreshToken', 'old-refresh')
})
afterEach(() => { cleanup(); fetchMock.mockReset(); sessionStorage.clear(); vi.restoreAllMocks(); vi.unstubAllGlobals() })

function show() {
  render(<MemoryRouter><QueryClientProvider client={new QueryClient()}><Routes><Route element={<AdminLayout />}><Route path="/" element={<p>Admin content</p>} /></Route></Routes></QueryClientProvider></MemoryRouter>)
}

it('renews an expired access token with the refresh token', async () => {
  respond(401, 200)
  show()
  expect(await screen.findByText('Admin content')).toBeInTheDocument()
  expect(sessionStorage.getItem('adminAccessToken')).toBe('new-access')
  expect(sessionStorage.getItem('adminRefreshToken')).toBe('new-refresh')
})

it('asks for sign-in and clears tokens when both are rejected', async () => {
  respond(401, 401)
  show()
  expect(await screen.findByText(/session has expired/)).toBeInTheDocument()
  expect(sessionStorage.getItem('adminRefreshToken')).toBeNull()
})

it('keeps the session tokens when the server is unavailable', async () => {
  respond(503, 503)
  show()
  expect(await screen.findByText(/Could not check your admin session/)).toBeInTheDocument()
  expect(sessionStorage.getItem('adminRefreshToken')).toBe('old-refresh')
})

it('renews on return after sleep and stays signed in through an outage', async () => {
  respond(200, 503)
  show()
  await screen.findByText('Admin content')
  const later = Date.now() + 31 * 60 * 1000
  vi.spyOn(Date, 'now').mockReturnValue(later)
  await act(async () => { fireEvent(document, new Event('visibilitychange')) })
  expect(refreshes()).toBe(1)
  expect(screen.getByText('Admin content')).toBeInTheDocument()
  respond(200, 200)
  await act(async () => { fireEvent(document, new Event('visibilitychange')) })
  expect(sessionStorage.getItem('adminAccessToken')).toBe('new-access')
})

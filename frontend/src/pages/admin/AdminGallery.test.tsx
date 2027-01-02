import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import AdminGallery from './AdminGallery'

const photo = (id: string, extra = {}) => ({
  photo_id: id, preview_url: `/p/${id}`, is_hidden: false, has_original: true, has_orders: false, bibs: [], ...extra,
})
const fetchMock = vi.fn()
let listed: ReturnType<typeof photo>[]
const sent = (path: string) => fetchMock.mock.calls.filter(([url, init]) => String(url).endsWith(path) && init?.method)
  .map(([, init]) => JSON.parse(init.body))

beforeEach(() => {
  listed = [photo('a-1', { bibs: ['17'] }), photo('a-2', { has_orders: true, has_original: false })]
  vi.stubGlobal('fetch', fetchMock)
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
    if (init?.method && url.endsWith('/visibility')) return new Response(JSON.stringify([photo('a-1', { is_hidden: true })]))
    if (init?.method && url.endsWith('/bibs')) return new Response(JSON.stringify(photo('a-1', { bibs: ['12'] })))
    if (init?.method && url.endsWith('/allow-deleted')) return new Response(JSON.stringify({ allowed: 1 }))
    if (init?.method && url.endsWith('/delete')) return new Response(JSON.stringify({ deleted: ['a-1'], kept_with_orders: ['a-2'] }))
    if (url.includes('/gallery')) {
      return new Response(JSON.stringify({
        photos: listed, total: listed.length, page: 1, pages: 1, hidden_count: 0, deleted_count: 1,
      }))
    }
    return new Response(JSON.stringify([{ id: 7, name: 'Sample Race' }]))
  })
  render(<MemoryRouter initialEntries={['/events/7/photos']}><QueryClientProvider client={new QueryClient()}><Routes><Route path="/events/:eventId/photos" element={<AdminGallery />} /></Routes></QueryClientProvider></MemoryRouter>)
})
afterEach(() => { cleanup(); fetchMock.mockReset(); vi.unstubAllGlobals(); vi.restoreAllMocks() })

it('hides selected photos', async () => {
  fireEvent.click(await screen.findByLabelText('Select a-1'))
  fireEvent.click(screen.getByRole('button', { name: 'Hide' }))
  expect(await screen.findByText(/^1 photo hidden\./)).toBeInTheDocument()
  expect(sent('/gallery/visibility')).toEqual([{ photo_ids: ['a-1'], hidden: true }])
})

it('asks before deleting and explains what was kept', async () => {
  const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValue(true)
  fireEvent.click(await screen.findByLabelText('Select page'))
  fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
  expect(sent('/gallery/delete')).toEqual([])
  fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
  expect(await screen.findByText(/1 photo kept because customers ordered it/)).toBeInTheDocument()
  expect(confirm).toHaveBeenCalledTimes(2)
  expect(sent('/gallery/delete')).toEqual([{ photo_ids: ['a-1', 'a-2'] }])
})

it('corrects bib numbers and protects unsaved edits', async () => {
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
  fireEvent.click(await screen.findByLabelText('Edit a-1'))
  const dialog = within(screen.getByRole('dialog'))
  const input = dialog.getByLabelText('Bib numbers')
  expect(input).toHaveValue('17')
  fireEvent.change(input, { target: { value: '12, 13' } })
  fireEvent.click(dialog.getByLabelText('Next photo'))
  expect(confirm).toHaveBeenCalled()
  expect(input).toHaveValue('12, 13')
  fireEvent.click(dialog.getByRole('button', { name: 'Save bib numbers' }))
  await waitFor(() => expect(sent('/photos/a-1/bibs')).toEqual([{ bibs: ['12', '13'] }]))
})

it('does not offer to delete an ordered photo', async () => {
  fireEvent.click(await screen.findByLabelText('Edit a-2'))
  const dialog = within(screen.getByRole('dialog'))
  expect(dialog.getByRole('button', { name: 'Delete' })).toBeDisabled()
  expect(dialog.getByRole('button', { name: 'Hide from gallery' })).toBeEnabled()
  expect(dialog.getByText('Full-size photo not uploaded')).toBeInTheDocument()
})

it('never deletes a picked photo that has left the page', async () => {
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  fireEvent.click(await screen.findByLabelText('Select page'))
  expect(screen.getByText('2 selected')).toBeInTheDocument()
  fireEvent.click(screen.getByLabelText('Edit a-1'))
  const dialog = within(screen.getByRole('dialog'))
  fireEvent.change(dialog.getByLabelText('Bib numbers'), { target: { value: '12' } })
  listed = listed.slice(1)
  fireEvent.click(dialog.getByRole('button', { name: 'Save bib numbers' }))
  expect(await screen.findByText('1 selected')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
  await waitFor(() => expect(sent('/gallery/delete')).toEqual([{ photo_ids: ['a-2'] }]))
})

it('can let deleted photos be uploaded again', async () => {
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  fireEvent.click(await screen.findByRole('button', { name: 'Allow again' }))
  expect(await screen.findByText(/can upload the deleted photos again/)).toBeInTheDocument()
})

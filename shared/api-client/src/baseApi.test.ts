import { AxiosError } from 'axios'
import type { AxiosInstance, AxiosResponse } from 'axios'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { createBaseApi, verifyResult } from './baseApi'

const VERBS = ['get', 'post', 'put', 'patch', 'delete'] as const

/** An axios client whose every verb answers `body`, each recording its calls. */
function fakeClient(body: unknown = { ok: true }) {
  const verbs = Object.fromEntries(
    VERBS.map((verb) => [verb, vi.fn((..._args: unknown[]) => Promise.resolve({ data: body }))]),
  ) as Record<(typeof VERBS)[number], ReturnType<typeof vi.fn>>
  return { client: verbs as unknown as AxiosInstance, ...verbs }
}

/** What axios rejects with for an HTTP error `status`. */
function httpError(status: number): AxiosError {
  const response = { status, data: {} } as AxiosResponse
  return new AxiosError(
    `Request failed with status code ${status}`,
    'ERR_BAD_REQUEST',
    undefined,
    undefined,
    response,
  )
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('verifyResult', () => {
  it('unwraps the body and lets a failure through', async () => {
    await expect(
      verifyResult(Promise.resolve({ data: 42 } as AxiosResponse<number>)),
    ).resolves.toBe(42)
    const failure = httpError(500)
    await expect(verifyResult(Promise.reject(failure))).rejects.toBe(failure)
  })
})

describe('createBaseApi', () => {
  it('keeps the verbs and their arguments, returning the body', async () => {
    const fake = fakeClient({ id: 'x' })
    const http = createBaseApi(fake.client)
    await expect(http.get('/a', { params: { q: 1 } })).resolves.toEqual({ id: 'x' })
    await expect(http.post('/b', { n: 1 })).resolves.toEqual({ id: 'x' })
    await expect(http.put('/c', { n: 2 }, { timeout: 5 })).resolves.toEqual({ id: 'x' })
    await expect(http.patch('/d')).resolves.toEqual({ id: 'x' })
    await expect(http.delete('/e')).resolves.toEqual({ id: 'x' })
    expect(fake.get).toHaveBeenCalledWith('/a', { params: { q: 1 } })
    expect(fake.post).toHaveBeenCalledWith('/b', { n: 1 }, undefined)
    expect(fake.put).toHaveBeenCalledWith('/c', { n: 2 }, { timeout: 5 })
    expect(fake.patch).toHaveBeenCalledWith('/d', undefined, undefined)
    expect(fake.delete).toHaveBeenCalledWith('/e', undefined)
  })

  it('reads the rows of a list, or the whole page', async () => {
    const page = { data: [{ id: 1 }], count: 7 }
    await expect(createBaseApi(fakeClient(page).client).list('/l')).resolves.toEqual([{ id: 1 }])
    await expect(createBaseApi(fakeClient(page).client).page('/l')).resolves.toEqual(page)
    await expect(createBaseApi(fakeClient({ count: 0 }).client).list('/l')).resolves.toEqual([])
  })

  it('creates without an id, updates with one', async () => {
    const fake = fakeClient()
    const http = createBaseApi(fake.client)
    await http.save('/admin/brands', { name: 'A' })
    await http.save('/admin/brands', { name: 'A' }, null)
    await http.save('/admin/brands', { name: 'B' }, 'b1')
    await http.save('/admin/carriers', { name: 'C' }, 'c1', 'patch')
    const calls = (verb: 'post' | 'put' | 'patch') =>
      fake[verb].mock.calls.map((c) => c.slice(0, 2))
    expect(calls('post')).toEqual([
      ['/admin/brands', { name: 'A' }],
      ['/admin/brands', { name: 'A' }],
    ])
    expect(calls('put')).toEqual([['/admin/brands/b1', { name: 'B' }]])
    expect(calls('patch')).toEqual([['/admin/carriers/c1', { name: 'C' }]])
  })

  it('reads a 404 as none, and only a 404', async () => {
    const client = { get: vi.fn() } as unknown as AxiosInstance
    const http = createBaseApi(client)
    vi.mocked(client.get).mockRejectedValueOnce(httpError(404))
    await expect(http.getOrNull('/invoices/me/by-order/o1')).resolves.toBeNull()
    const forbidden = httpError(403)
    vi.mocked(client.get).mockRejectedValueOnce(forbidden)
    await expect(http.getOrNull('/invoices/me/by-order/o1')).rejects.toBe(forbidden)
    const network = new Error('Network Error')
    vi.mocked(client.get).mockRejectedValueOnce(network)
    await expect(http.getOrNull('/invoices/me/by-order/o1')).rejects.toBe(network)
    vi.mocked(client.get).mockResolvedValueOnce({ data: { id: 'i1' } })
    await expect(http.getOrNull('/invoices/me/by-order/o1')).resolves.toEqual({ id: 'i1' })
  })

  it('saves a download under its name, through an attached link', async () => {
    const blob = new Blob(['%PDF'])
    const fake = fakeClient(blob)
    const link = { href: '', download: '', click: vi.fn(), remove: vi.fn() }
    const appendChild = vi.fn()
    vi.stubGlobal('document', { createElement: () => link, body: { appendChild } })
    const create = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:x')
    const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined)

    await createBaseApi(fake.client).download('/admin/invoices/export.csv', 'factures-2026.csv', {
      params: { fiscal_year: 2026 },
    })

    expect(fake.get).toHaveBeenCalledWith('/admin/invoices/export.csv', {
      params: { fiscal_year: 2026 },
      responseType: 'blob',
    })
    expect(create).toHaveBeenCalledWith(blob)
    expect(link).toMatchObject({ href: 'blob:x', download: 'factures-2026.csv' })
    expect(appendChild).toHaveBeenCalledWith(link)
    expect(link.click).toHaveBeenCalledOnce()
    expect(link.remove).toHaveBeenCalledOnce()
    expect(revoke).toHaveBeenCalledWith('blob:x')
  })
})

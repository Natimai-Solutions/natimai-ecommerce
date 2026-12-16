import axios from 'axios'
import type { AxiosInstance, AxiosRequestConfig, AxiosResponse } from 'axios'

/** A list endpoint's envelope: the rows and the total count. */
export interface Page<T> {
  data: T[]
  count: number
}

/**
 * The body of an axios response: `(await request).data`. A failure stays
 * thrown as is (an `AxiosError`, read with `parseApiError` of `@app/utils`).
 */
export async function verifyResult<T>(request: Promise<AxiosResponse<T>>): Promise<T> {
  const { data } = await request
  return data
}

/**
 * The api modules' calls, returning the response body instead of axios'
 * response. The verbs keep axios' arguments (`config` with `params`,
 * `headers`, `responseType`…); errors are thrown unchanged.
 */
export interface BaseApi {
  get<T = unknown>(url: string, config?: AxiosRequestConfig): Promise<T>
  post<T = unknown>(url: string, body?: unknown, config?: AxiosRequestConfig): Promise<T>
  put<T = unknown>(url: string, body?: unknown, config?: AxiosRequestConfig): Promise<T>
  patch<T = unknown>(url: string, body?: unknown, config?: AxiosRequestConfig): Promise<T>
  delete<T = unknown>(url: string, config?: AxiosRequestConfig): Promise<T>
  /** The rows of a `Page` list (none when the envelope has no `data`). */
  list<T>(url: string, config?: AxiosRequestConfig): Promise<T[]>
  /** A whole `Page`: rows and total count. */
  page<T>(url: string, config?: AxiosRequestConfig): Promise<Page<T>>
  /** Creates (`POST url`) without an id, else updates `url/id` with `method`. */
  save<T>(url: string, body: unknown, id?: string | null, method?: 'put' | 'patch'): Promise<T>
  /** A `GET` whose 404 means « none yet »: null instead of an error. */
  getOrNull<T>(url: string, config?: AxiosRequestConfig): Promise<T | null>
  /**
   * Saves an authenticated file as `filename` (browser only): a plain link
   * would not carry the bearer token, so it travels as a blob.
   */
  download(url: string, filename: string, config?: AxiosRequestConfig): Promise<void>
}

/** Hands a blob to the browser as a file named `filename` (browser only). */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  try {
    const link = document.createElement('a')
    link.href = url
    link.download = filename
    // Attached for the click: some browsers ignore it on a detached link.
    document.body.appendChild(link)
    link.click()
    link.remove()
  } finally {
    URL.revokeObjectURL(url)
  }
}

/** The `BaseApi` of an axios client (`createApiClient`'s, with its interceptors). */
export function createBaseApi(client: AxiosInstance): BaseApi {
  const http: BaseApi = {
    get<T>(url: string, config?: AxiosRequestConfig) {
      return verifyResult(client.get<T>(url, config))
    },
    post<T>(url: string, body?: unknown, config?: AxiosRequestConfig) {
      return verifyResult(client.post<T>(url, body, config))
    },
    put<T>(url: string, body?: unknown, config?: AxiosRequestConfig) {
      return verifyResult(client.put<T>(url, body, config))
    },
    patch<T>(url: string, body?: unknown, config?: AxiosRequestConfig) {
      return verifyResult(client.patch<T>(url, body, config))
    },
    delete<T>(url: string, config?: AxiosRequestConfig) {
      return verifyResult(client.delete<T>(url, config))
    },
    async list<T>(url: string, config?: AxiosRequestConfig) {
      const page = await http.get<Partial<Page<T>> | null>(url, config)
      return page?.data ?? []
    },
    page<T>(url: string, config?: AxiosRequestConfig) {
      return http.get<Page<T>>(url, config)
    },
    save<T>(url: string, body: unknown, id?: string | null, method: 'put' | 'patch' = 'put') {
      return id ? http[method]<T>(`${url}/${id}`, body) : http.post<T>(url, body)
    },
    async getOrNull<T>(url: string, config?: AxiosRequestConfig) {
      try {
        return await http.get<T>(url, config)
      } catch (err) {
        if (axios.isAxiosError(err) && err.response?.status === 404) return null
        throw err
      }
    },
    async download(url: string, filename: string, config?: AxiosRequestConfig) {
      const blob = await http.get<Blob>(url, { ...config, responseType: 'blob' })
      saveBlob(blob, filename)
    },
  }
  return http
}

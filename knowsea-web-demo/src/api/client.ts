/**
 * 统一 HTTP 客户端。
 *
 * 后端错误结构是 { error: { code, message, details }, request_id }，
 * 这里把它转成前端的 ApiError，页面只处理一种异常即可。
 */

export const API_PREFIX = '/api/v1'

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public requestId: string,
    public details?: unknown,
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

interface RequestOptions extends RequestInit {
  query?: Record<string, string | number | undefined>
}

function buildUrl(path: string, query?: RequestOptions['query']): string {
  const url = `${API_PREFIX}${path}`
  if (!query) return url
  const params = new URLSearchParams()
  Object.entries(query).forEach(([k, v]) => {
    if (v !== undefined) params.set(k, String(v))
  })
  const qs = params.toString()
  return qs ? `${url}?${qs}` : url
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { query, headers, ...rest } = options
  let response: Response
  try {
    response = await fetch(buildUrl(path, query), {
      ...rest,
      headers: {
        ...(rest.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
        ...(headers || {}),
      },
    })
  } catch (e) {
    throw new ApiError(0, 'NETWORK_ERROR', '无法连接后端服务，请确认 FastAPI 已启动', 'local', String(e))
  }

  const data = await response.json().catch(() => ({}))

  if (!response.ok) {
    const error = (data as any)?.error || {}
    throw new ApiError(
      response.status,
      error.code || 'HTTP_ERROR',
      error.message || `请求失败（${response.status}）`,
      (data as any)?.request_id || response.headers.get('X-Request-ID') || 'unknown',
      error.details,
    )
  }
  return data as T
}

export function post<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, { method: 'POST', body: JSON.stringify(body) })
}

export function get<T>(path: string, query?: RequestOptions['query']): Promise<T> {
  return request<T>(path, { method: 'GET', query })
}

export function postForm<T>(path: string, body: FormData): Promise<T> {
  return request<T>(path, { method: 'POST', body })
}

/** 探活：Vite 会把 /health 也代理到后端 */
export async function checkBackend(): Promise<boolean> {
  try {
    const res = await fetch('/health/live', { signal: AbortSignal.timeout(2000) })
    return res.ok
  } catch {
    return false
  }
}

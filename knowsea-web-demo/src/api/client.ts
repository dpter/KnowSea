/**
 * 统一 HTTP 客户端。
 *
 * 后端错误结构是 { error: { code, message, details }, request_id }，
 * 这里把它转成前端的 ApiError，页面只处理一种异常即可。
 *
 * 令牌由 stores/auth 管理，请求时自动带上；收到 401 时清掉本地登录态。
 */

export const API_PREFIX = '/api/v1'

/** 令牌存储键：唯一来源，urls.ts 等模块从这里导入而不是各自硬编码 */
export const TOKEN_KEY = 'knowsea_token'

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
  /** 登录接口本身不带令牌，避免用过期令牌换新令牌 */
  anonymous?: boolean
}

function authHeaders(): Record<string, string> {
  const token = localStorage.getItem(TOKEN_KEY)
  return token ? { Authorization: `Bearer ${token}` } : {}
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

export async function requestResponse(path: string, options: RequestOptions = {}): Promise<Response> {
  const { query, headers, anonymous, ...rest } = options
  let response: Response
  try {
    response = await fetch(buildUrl(path, query), {
      ...rest,
      headers: {
        ...(rest.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
        ...(anonymous ? {} : authHeaders()),
        ...(headers || {}),
      },
    })
  } catch (e) {
    if (rest.signal?.aborted) throw e
    throw new ApiError(0, 'NETWORK_ERROR', '无法连接后端服务，请确认 FastAPI 已启动', 'local', String(e))
  }

  if (!response.ok) {
    const data = await response.json().catch(() => ({}))
    if (response.status === 401 && !anonymous) {
      // 令牌失效：清掉本地登录态，让路由守卫把用户送回登录页
      localStorage.removeItem(TOKEN_KEY)
      localStorage.removeItem('knowsea_user')
      if (!location.hash.startsWith('#/login')) {
        location.hash = '#/login'
      }
    }
    const error = (data as any)?.error || {}
    throw new ApiError(
      response.status,
      error.code || 'HTTP_ERROR',
      error.message || `请求失败（${response.status}）`,
      (data as any)?.request_id || response.headers.get('X-Request-ID') || 'unknown',
      error.details,
    )
  }
  return response
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const response = await requestResponse(path, options)
  return response.status === 204 ? (undefined as T) : response.json()
}

export function post<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, { method: 'POST', body: JSON.stringify(body) })
}

export function patch<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, { method: 'PATCH', body: JSON.stringify(body) })
}

export function put<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, { method: 'PUT', body: JSON.stringify(body) })
}

export function del<T>(path: string): Promise<T> {
  return request<T>(path, { method: 'DELETE' })
}

export function get<T>(path: string, query?: RequestOptions['query']): Promise<T> {
  return request<T>(path, { method: 'GET', query })
}

export function postForm<T>(path: string, body: FormData): Promise<T> {
  return request<T>(path, { method: 'POST', body })
}

/** 登录：不带令牌，拿到后再写入本地存储 */
export function login<T>(username: string, password: string): Promise<T> {
  return request<T>('/auth/login', {
    method: 'POST',
    body: JSON.stringify({ username, password }),
    anonymous: true,
  })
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

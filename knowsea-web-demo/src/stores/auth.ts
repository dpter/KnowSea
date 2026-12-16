import { computed, reactive } from 'vue'
import { request } from '@/api/client'

const TOKEN_KEY = 'knowsea_token'
const USER_KEY = 'knowsea_user'

interface Rights {
  platform?: boolean
  permissions: string[]
  roles: string[]
  resources: Record<string, string[]>
}

interface UserProfile extends Rights {
  username: string
  displayName?: string | null
  role: string
  kbIds: string[]
  securityLevels: string[]
}

interface LoginResult extends Rights {
  token: string
  username: string
  display_name?: string | null
  role: string
  kb_ids: string[]
  security_levels: string[]
}

function readUser(): UserProfile | null {
  try {
    const raw = localStorage.getItem(USER_KEY)
    return raw ? (JSON.parse(raw) as UserProfile) : null
  } catch {
    return null
  }
}

const state = reactive({
  token: localStorage.getItem(TOKEN_KEY) || '',
  user: readUser(),
})

export function can(action: string, kb?: string) {
  const user = state.user
  if (user?.permissions?.includes('*')) return true
  return !!(kb ? user?.resources?.[kb]?.includes(action) : user?.permissions?.includes(action))
}
export function hasResource(action: string) {
  return can('*') || Object.values(state.user?.resources || {}).some((actions) => actions.includes(action))
}
export const auth = {
  isLoggedIn: computed(() => !!state.token && !!localStorage.getItem(TOKEN_KEY)),
  username: computed(() => state.user?.username || ''),
  role: computed(() => state.user?.role || 'user'),
  isAdmin: computed(() => can('*') || !!state.user?.roles?.includes('super')),
  user: computed(() => state.user),

  can,
  hasResource,
  async refresh() {
    const user = await request<
      Rights & { username: string; role: string; kb_ids: string[]; security_levels: string[] }
    >('/auth/me')
    if (!state.token) return
    state.user = { ...state.user, ...user, platform: user.platform, kbIds: user.kb_ids, securityLevels: user.security_levels }
    localStorage.setItem(USER_KEY, JSON.stringify(state.user))
  },

  /** 走后端登录：口令校验和令牌签发都在服务端完成。 */
  async login(username: string, password: string): Promise<boolean> {
    const result = await request<LoginResult>('/auth/login', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
      anonymous: true,
    })

    const profile: UserProfile = {
      permissions: result.permissions,
      roles: result.roles,
      resources: result.resources,
      username: result.username,
      platform: result.platform,
      displayName: result.display_name,
      role: result.role,
      kbIds: result.kb_ids || [],
      securityLevels: result.security_levels || [],
    }
    state.token = result.token
    state.user = profile
    localStorage.setItem(TOKEN_KEY, result.token)
    localStorage.setItem(USER_KEY, JSON.stringify(profile))
    return true
  },

  logout() {
    state.token = ''
    state.user = null
    localStorage.removeItem(TOKEN_KEY)
    localStorage.removeItem(USER_KEY)
  },
}

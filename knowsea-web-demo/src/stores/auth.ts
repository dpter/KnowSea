import { computed, reactive } from 'vue'
import { request } from '@/api/client'

const TOKEN_KEY = 'knowsea_token'
const USER_KEY = 'knowsea_user'

interface UserProfile {
  username: string
  displayName?: string | null
  role: string
  kbIds: string[]
  securityLevels: string[]
}

interface LoginResult {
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

export const auth = {
  isLoggedIn: computed(() => !!state.token),
  username: computed(() => state.user?.username || ''),
  role: computed(() => state.user?.role || 'user'),
  isAdmin: computed(() => state.user?.role === 'admin'),
  user: computed(() => state.user),

  /** 走后端登录：口令校验和令牌签发都在服务端完成。 */
  async login(username: string, password: string): Promise<boolean> {
    const result = await request<LoginResult>('/auth/login', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
      anonymous: true,
    })

    const profile: UserProfile = {
      username: result.username,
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

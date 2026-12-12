import { computed, reactive } from 'vue'

const TOKEN_KEY = 'knowsea_demo_token'

const state = reactive({
  token: localStorage.getItem(TOKEN_KEY) || '',
  username: localStorage.getItem('knowsea_demo_user') || 'admin',
})

export const auth = {
  isLoggedIn: computed(() => !!state.token),
  username: computed(() => state.username),
  login(username: string, password: string): boolean {
    if (username === 'admin' && password === 'admin') {
      state.token = 'knowsea-demo-token'
      state.username = 'admin'
      localStorage.setItem(TOKEN_KEY, state.token)
      localStorage.setItem('knowsea_demo_user', state.username)
      return true
    }
    return false
  },
  logout() {
    state.token = ''
    localStorage.removeItem(TOKEN_KEY)
  },
}

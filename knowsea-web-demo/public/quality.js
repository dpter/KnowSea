// 独立 QMS 示例：不读写 KnowSea 的 localStorage，不持久化任何令牌或业务正文。
const el = id => document.getElementById(id)
let ticket = '', expiry
function clear() {
  clearTimeout(expiry)
  ticket = ''
  el('identity').hidden = false
  el('work').hidden = el('connected').hidden = true
  el('result').replaceChildren()
  el('member').textContent = el('notice').textContent = el('password').value = ''
}
async function run(fn) {
  if (el('controls').disabled) return
  el('controls').disabled = true
  el('notice').textContent = ''
  try { await fn() } catch (e) {
    el('result').replaceChildren()
    el('notice').textContent = e.message
  } finally { el('controls').disabled = false }
}
async function http(url, body, bearer) {
  const headers = {'Content-Type':'application/json'}
  if (bearer) headers.Authorization = 'Bearer ' + bearer
  const res = await fetch(url, { method: body ? 'POST' : 'GET', headers, body: JSON.stringify(body), cache: 'no-store' })
  const data = await res.json()
  if (res.status === 401) clear()
  if (!res.ok) throw new Error(`${data.error?.message || '请求未完成'}（${data.request_id || res.status}）`)
  return data
}
async function open(path, body) {
  const token = ticket
  const result = await http('/open/v1/' + path, body, token)
  if (!token || ticket !== token) throw new Error('委托已失效，请重新登录。')
  return result
}
function node(tag, text) {
  const n = document.createElement(tag)
  n.textContent = text
  el('result').append(n)
  return n
}
function button(text, fn) {
  const b = node('button', text)
  b.className = 'secondary'
  b.onclick = () => run(fn)
}
el('exit').onclick = clear
window.addEventListener('pagehide', clear)
el('identity').onsubmit = e => {
  e.preventDefault()
  run(async () => {
    const username = el('user').value, password = el('password').value
    el('password').value = ''
    const login = await http('/api/v1/auth/login', { username, password })
    const app = el('app').value
    const grant = await http('/api/v1/platform/delegations/' + encodeURIComponent(app), {}, login.token)
    ticket = grant.token
    expiry = setTimeout(clear, grant.expires_in * 1000)
    el('member').textContent = `${username} · ${app} · 委托有效期 ${grant.expires_in / 60} 分钟`
    el('identity').hidden = true
    el('work').hidden = el('connected').hidden = false
  })
}
el('ask').onsubmit = e => {
  e.preventDefault()
  const op = e.submitter?.value || 'search'
  run(async () => {
    el('result').replaceChildren()
    const data = await open(op, { domain: el('domain').value, query: el('query').value })
    node('small', '调用号 ' + data.request_id)
    if (data.answer) node('h3', data.answer)
    if (data.results?.length === 0) node('p', '没有匹配的现行依据。')
    for (const item of data.results || data.citations) {
      node('article', `${item.title} · ${item.version}\n${item.snippet || ''}`)
      button('回看依据', async () => {
        const { evidence } = await open('evidence/' + encodeURIComponent(item.ref))
        node('article', `${evidence.title} · ${evidence.version} ${evidence.section || ''}\n${evidence.snippet}`)
      })
    }
    node('hr', '')
    const id = crypto.randomUUID()
    for (const [kind,label] of Object.entries({like:'有帮助',correct:'申请复核',miss:'缺少资料'})) {
      button(label, async () => {
        await open('feedback', { request_id: data.request_id, event_id: id, kind })
        el('result').replaceChildren()
        node('p', '反馈已进入人工复核，未修改知识。原调用号 ' + data.request_id)
      })
    }
  })
}

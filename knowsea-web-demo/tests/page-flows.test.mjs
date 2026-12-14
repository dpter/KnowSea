import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { parse, compileScript } from 'vue/compiler-sfc'
import * as vue from 'vue'
import ts from 'typescript'

// 用 Vue 自己的编译器和响应式状态执行页面 setup；不挂载 DOM，也不连接后台。
function setupPage(t, name, api, props = {}) {
  const filename = `${name}.vue`
  const source = readFileSync(new URL(`../src/views/${filename}`, import.meta.url), 'utf8')
  const { descriptor } = parse(source, { filename })
  const script = compileScript(descriptor, { id: name })
  const modules = {
    vue: { ...vue, onMounted() {} },
    'element-plus': {
      ElMessage: { info() {}, warning() {}, error: assert.fail, success() {} },
      ElMessageBox: { prompt: async () => ({ value: '  应为 500 元  ' }), confirm: async () => {} },
    },
    '@/api': api, '@/data/menu': {}, '@/api/client': {}, '@/api/urls': {},
    '@/stores/auth': { auth: { isAdmin: vue.ref(true) } },
    '@/composables/useEvaluationRuns': {
      useEvaluationRuns: () => ({ runs: vue.ref([]), refresh: async () => {}, track() {} }),
    },
  }
  const page = runModule(script.content, modules)
  const scope = vue.effectScope()
  t.after(() => scope.stop())
  return scope.run(() => page.default.setup(props, { expose() {} }))
}

function runModule(source, modules) {
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  })
  const exports = {}
  new Function('require', 'exports', outputText)(id => {
    assert.ok(id in modules, `未模拟的依赖：${id}`)
    return modules[id]
  }, exports)
  return exports
}

const history = id => [
  { id: `u-${id}`, role: 'user', content: `问题${id}`, kb_id: id },
  { id: `a-${id}`, role: 'assistant', content: `回答${id}`, kb_id: id },
]
const reply = id => ({
  session_id: 'A', user_message_id: `u-${id}`, assistant_message_id: `a-${id}`,
  answer: `回答${id}`, citations: [], trace: [], refused: false,
})

test('历史会话续问不改旧答案，双击只发一次，纠错关联后端的助手消息', async t => {
  const sent = [], posted = []
  const pending = Promise.withResolvers()
  const chatApi = {
    messages: async () => [...history('A'), ...history('B')],
    completions(body) { sent.push(body); return pending.promise },
    feedback: async body => posted.push(body),
  }
  const chat = setupPage(t, 'ChatPage', { chatApi })
  await chat.selectSession({ id: 'A' })
  assert.equal(chat.messages.value[0].time, '—')
  const response = chat.send('问题C')
  await chat.send('重复发送')
  assert.equal(sent.length, 1)
  assert.equal(sent[0].session_id, 'A')
  assert.deepEqual(sent[0].knowledge_base_ids, ['B'])
  assert.equal(new Set(chat.messages.value.map(m => m.id)).size, 6)
  pending.resolve(reply('C'))
  await response
  const expected = ['A', 'B', 'C'].flatMap(history)
  assert.deepEqual(chat.messages.value.map(m => [m.id, m.content]), expected.map(m => [m.id, m.content]))
  assert.equal(chat.busy.value, false)
  await chat.feedback(chat.messages.value.at(-1), '纠错')
  assert.deepEqual(posted.map(m => [m.session_id, m.message_id, m.question, m.answer, m.correction]),
    [['A', 'a-C', '问题C', '回答C', '应为 500 元']])
})

test('首轮请求未返回时禁止连发，切换会话后忽略迟到的回答和历史', async t => {
  const answer = Promise.withResolvers(), old = Promise.withResolvers()
  let calls = 0
  const chat = setupPage(t, 'ChatPage', { chatApi: {
    messages: async id => id === 'old' ? old.promise : history(id),
    completions() { calls++; return answer.promise },
  } })
  const sending = chat.send('问题A')
  await chat.send('问题B')
  const loading = chat.selectSession({ id: 'old' })
  await chat.send('问题C')
  assert.equal(calls, 1)
  await chat.selectSession({ id: 'new' })
  old.resolve(history('old'))
  answer.resolve(reply('A'))
  await Promise.all([sending, loading])
  assert.equal(chat.currentSessionId.value, 'new')
  assert.deepEqual(chat.messages.value.map(m => m.id), ['u-new', 'a-new'])
  assert.equal(chat.busy.value, false)
})

test('试搜切库、切档后丢弃旧结果，不回退到其他库或混合评测集', async t => {
  const pending = Promise.withResolvers()
  const page = setupPage(t, 'RetrievalConfigPage', { retrievalApi: { preview: () => pending.promise } })
  page.sets.value = [{ id: 'mixed', kb_ids: ['A', 'B'] }, { id: 'onlyA', kb_ids: ['A'] }]
  page.configs.value = [{ kb_id: 'A', depth: 'fast' }, { kb_id: 'B', depth: 'standard' }]
  page.selectKb('A')
  assert.equal(page.evalSet.value.id, 'onlyA')
  const result = page.preview()
  page.selectKb('B')
  assert.equal(page.evalSet.value, undefined)
  pending.resolve({ total: 1 })
  await result
  assert.equal(page.previewResult.value, null)
  await page.preview()
  assert.equal(page.previewResult.value.total, 1)
  page.draftDepth.value = 'deep'
  assert.equal(page.previewResult.value, null)
})


test('看板区分零与缺失值，加载中、加载失败和实时状态都没有示例数字', async () => {
  const read = name => readFileSync(new URL(`../src/data/${name}.ts`, import.meta.url), 'utf8')
  const shared = runModule(read('pages/shared'), {})
  const { overviewPages } = runModule(read('pages/overview'), { './shared': shared })
  const path = '/overview/workbench/overview'
  const base = overviewPages[path]
  const response = { data: { 今日问答量: 5, 问答满意度: null, 平均响应时延: 0 },
    daily_qa: [{ date: '2026-12-14', count: 5 }] }
  const client = { get: async () => response }
  const { hydratePageConfig } = runModule(read('apiBindings'), { '@/api': {}, '@/api/client': client })
  const live = await hydratePageConfig(path, base)
  const cards = live.sections.find(s => s.type === 'stats').items
  const values = Object.fromEntries(cards.map(c => [c.label, c.value]))
  assert.equal(values.今日问答量, 5)
  assert.equal(values.平均响应时延, 0)
  assert.equal(values.问答满意度, '—')
  assert.equal(values.今日模型成本, '—')
  assert.ok(cards.every(c => !c.trend))
  assert.deepEqual(live.sections.find(s => s.type === 'chart').series[0].data, [5])
  client.get = async () => { throw new Error('offline') }
  await assert.rejects(hydratePageConfig(path, base), /offline/)
  assert.equal(base.sections.length, 1)
  assert.ok(base.sections[0].items.every(c => c.value === '—' && !c.trend))
})

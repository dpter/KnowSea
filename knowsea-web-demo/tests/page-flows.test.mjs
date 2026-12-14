import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { parse, compileScript } from 'vue/compiler-sfc'
import * as vue from 'vue'
import ts from 'typescript'

// 用 Vue 自己的编译器和响应式状态执行页面 setup；不挂载 DOM，也不连接后台。
function setupPage(t, name, api, props = {}, folder = 'views', allowed = () => true) {
  const filename = `${name}.vue`
  const source = readFileSync(new URL(`../src/${folder}/${filename}`, import.meta.url), 'utf8')
  const { descriptor } = parse(source, { filename })
  const script = compileScript(descriptor, { id: name })
  const modules = {
    vue: { ...vue, onMounted() {}, onBeforeUnmount() {}, useModel: (props, key) => vue.toRef(props, key) },
    'element-plus': {
      ElMessage: { info() {}, warning() {}, error: assert.fail, success() {} },
      ElMessageBox: { prompt: async () => ({ value: '  应为 500 元  ' }), confirm: async () => {} },
    },
    '@/components/KnowledgeSelect.vue': {},
    '@/api': api, '@/data/menu': {}, '@/api/client': {}, '@/api/urls': {},
    '@/api/access': {}, '@/data/pages/shared': { col: () => ({}) },
    '@/stores/auth': { auth: { user: vue.ref(null), isAdmin: vue.ref(true), hasResource: allowed, can: allowed } },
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

test('会话摘要每页一次请求，仅打开详情时拉取消息，迟到响应不会覆盖新页', async t => {
  const pages = [], details = []
  const pending = Promise.withResolvers()
  const page = setupPage(t, 'ChatHistoryPage', { chatApi: {
    sessionPage: async (n, size, summary) => {
      pages.push([n, size, summary])
      if (n === 1) return pending.promise
      return { items: [{ id: 'B' }], total: 21 }
    },
    messages: async id => { details.push(id); return history(id) },
  } })
  const first = page.load(1)
  await page.load(2)
  pending.resolve({ items: [{ id: 'A' }], total: 21 })
  await first
  assert.equal(page.rows.value[0].id, 'B')
  assert.deepEqual(pages, [[1, 20, true], [2, 20, true]])
  assert.deepEqual(details, [])
  await page.show('B')
  assert.deepEqual(details, ['B'])
})

test('检索、生成评测分别提交并筛选各自的运行结果', async t => {
  for (const [mode, expected] of [['retrieval', 'retrieval'], ['generation', 'end_to_end']]) {
    const sent = []
    const page = setupPage(t, 'EvaluationCenterPage', { evaluationApi: {
      run: async (id, config) => sent.push([id, config.evaluation_mode]),
    } }, { mode })
    page.sets.value = [{ id: 'gold', case_count: 2 }]
    page.selectedSet.value = 'gold'
    page.runs.value = ['retrieval', 'end_to_end'].map(evaluation_mode => ({
      set_id: 'gold', status: 'completed', config_snapshot: { evaluation_mode },
    }))
    await page.runEval()
    assert.deepEqual(sent, [['gold', expected]])
    assert.equal(page.currentRuns.value.length, 1)
    assert.equal(page.latest.value.config_snapshot.evaluation_mode, expected)
    assert.equal(page.pct(null), '—')
    assert.equal(page.pct(0), '0.0%')
  }
})

test('知识库选择器分页保留已选项，重复请求合并，旧搜索不覆盖新结果', async t => {
  const pending = Promise.withResolvers()
  const calls = []
  const props = vue.reactive({ modelValue: [], activeOnly: true })
  const picker = setupPage(t, 'KnowledgeSelect', { knowledgeApi: {
    async listKb(params, signal) {
      calls.push({ ...params, signal })
      if (params.keyword === '旧') return pending.promise
      return { items: [{ id: params.page === 1 ? 'kb1' : 'kb101' }], total: 101 }
    },
  } }, props, 'components')
  await picker.load()
  await picker.load()
  assert.equal(calls.length, 1)
  props.modelValue = ['kb1']
  await vue.nextTick()
  const old = picker.load('旧')
  await picker.load('', 4)
  pending.resolve({ items: [{ id: 'stale' }], total: 1 })
  await old
  assert.equal(calls[1].signal.aborted, true)
  assert.equal(calls[2].active_only, 'true')
  assert.equal(picker.options.value[0].id, 'kb101')
  assert.equal(picker.retained.value[0].id, 'kb1')
  assert.equal(picker.total.value, 101)
})


test('菜单与默认入口区分问答、阅读、复核和系统管理；系统身份不代替知识授权', () => {
  const read = name => readFileSync(new URL(`../src/${name}.ts`, import.meta.url), 'utf8')
  const menu = runModule(read('data/menu'), { '@element-plus/icons-vue': {} })
  function navigation(permissions, resources, admin = false) {
    return runModule(read('stores/navigation'), {
      './auth': { auth: { isAdmin: vue.ref(admin) }, can: p => permissions.includes(p), hasResource: p => resources.includes(p) },
      '@/data/menu': menu,
    })
  }
  const ask = navigation(['ask'], ['ask'])
  assert.equal(ask.landing(), '/scene/chat/workbench')
  assert.deepEqual(menu.flatRoutes.filter(r => ask.allowed(r.path)).map(r => r.path), ['/scene/chat/workbench', '/scene/chat/history'])
  const reader = navigation(['ask', 'read'], ['ask', 'read'])
  assert.equal(reader.allowed('/scene/chat/library'), true)
  assert.equal(reader.allowed('/data/knowledge/list'), false)
  const review = navigation(['review'], ['review'])
  assert.equal(review.landing(), '/evaluation/feedback/queue')
  assert.equal(review.allowed('/evaluation/center/sets'), false)
  const admin = navigation(['directory', 'audit', 'overview'], [], true)
  assert.equal(admin.landing(), menu.homePath)
  assert.equal(admin.allowed('/system/access/users'), true)
  assert.equal(admin.allowed('/system/permissions/grants'), true)
  assert.equal(admin.allowed('/scene/chat/library'), false)
  assert.equal(admin.allowed('/data/sources/upload'), false)
})

test('仅复核人员不调用评测接口，回流选项只取当前库授权', async t => {
  const chatApi = { listFeedback: async () => [], feedbackStats: async () => ({}) }
  const row = { kb_id: 'A', feedback_type: 'correct' }
  const page = setupPage(t, 'FeedbackFlowPage', { chatApi }, { mode: 'queue' }, 'views', p => p === 'review')
  await page.load()
  page.open(row)
  assert.equal(page.dialog.action, 'manual')
  assert.equal(page.canRetry.value, false)
  const both = setupPage(t, 'FeedbackFlowPage', { chatApi }, { mode: 'queue' }, 'views', (_, kb) => kb === 'A')
  both.sets.value = [{ id: 'a', kb_ids: ['A'] }, { id: 'b', kb_ids: ['B'] }]
  both.open(row)
  assert.equal(both.dialog.action, 'evalset')
  assert.deepEqual(both.targets.value.map(s => s.id), ['a'])
  both.open({ ...row, kb_id: 'B' })
  assert.equal(both.dialog.action, 'manual')
  assert.equal(both.dialog.set_id, '')
})

test('管理检索配置不要求评测权限，试搜另需阅读权限', async t => {
  const retrievalApi = { configs: async () => [{ kb_id: 'A' }], depthOptions: async () => [] }
  const page = setupPage(t, 'RetrievalConfigPage', { retrievalApi }, {}, 'views', p => p === 'manage')
  await page.load()
  assert.equal(page.canManage.value, true)
  assert.equal(page.canPreview.value, false)
  assert.equal(page.canEvaluate.value, false)
})


test('只有上传能力时不轮询任务或打开详情', async t => {
  const documentApi = { upload: async () => ({ created: 1, failed: 0, rejected: 0, duplicated: 0,
    items: [{ status: 'created', document_id: 'doc', job_id: 'job' }] }) }
  const page = setupPage(t, 'UploadPage', { documentApi }, {}, 'views', p => p === 'edit')
  page.kb.value = 'A'
  page.handleChange(new File(['sample'], 'doc.txt'))
  await page.startUpload()
  assert.equal(page.queue.value[0].status, '已接收')
  assert.equal(page.pollTimers.size, 0)
  assert.equal(page.taskVisible.value, false)
})

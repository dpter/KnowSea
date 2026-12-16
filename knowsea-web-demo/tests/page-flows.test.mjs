import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { parse, compileScript } from 'vue/compiler-sfc'
import * as vue from 'vue'
import ts from 'typescript'

// 用 Vue 自己的编译器和响应式状态执行页面 setup；不挂载 DOM，也不连接后台。
function setupPage(t, name, api, props = {}, folder = 'views', allowed = () => true, user = vue.ref(null)) {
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
    '@/components/KnowledgeSelect.vue': {}, '@/components/AnswerMarkdown.vue': {}, '@/components/DocumentPreview.vue': {},
    'vue-router': { useRoute: () => ({ query: {} }) },
    '@/api': api, '@/data/menu': {}, '@/stores/navigation': { allowed }, '@/api/client': api, '@/api/urls': { imgUrl: path => `preview:${path}` },
    '@/api/access': {}, '@/data/pages/shared': { col: () => ({}) },
    '@/stores/auth': { auth: { user, isAdmin: vue.ref(true), hasResource: allowed, can: allowed } },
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

test('图片预览从点击的图片开始，仅切换同一条回答的去重图片，换会话时关闭', async t => {
  const chat = setupPage(t, 'ChatPage', { chatApi: {
    messages: async () => [{ ...history('A')[1], citations: [{ images: ['a', 'b'] }, { images: ['a', 'c'] }] }],
    completions: async () => ({ ...reply('B'), citations: [{ score: 1, images: ['d'] }] }),
  } })
  await chat.selectSession({ id: 'A' })
  await chat.send('问题B')
  chat.previewImage(chat.messages.value[0], 'c')
  assert.deepEqual(chat.imagePreview.value, { urls: ['preview:a', 'preview:b', 'preview:c'], index: 2 })
  chat.previewImage(chat.messages.value[2], 'd')
  assert.deepEqual(chat.imagePreview.value, { urls: ['preview:d'], index: 0 })
  await chat.selectSession({ id: 'B' })
  assert.equal(chat.imagePreview.value, null)
  chat.previewImage(chat.messages.value[0], 'b')
  chat.newSession()
  assert.equal(chat.imagePreview.value, null)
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

test('评测明细用运行快照，区分零分、缺测、不适用与历史未记录', async t => {
  const run = {
    id: 'run-1', case_count: 3, config_snapshot: { set_version: 'V2', evaluation_mode: 'end_to_end' },
    metric_stats: {
      groundedness: { count: 1, coverage: 0.3333, eligible: 3, missing: 2 },
      recall_at_5: { count: 0, coverage: 0, eligible: 0, missing: 0 },
      hit_rate: { count: 1, coverage: 0.3333 },
    },
    metrics: { faithfulness: 0 }, details: [],
  }
  const page = setupPage(t, 'EvaluationCenterPage', { evaluationApi: {
    getRun: async id => { assert.equal(id, run.id); return run },
  } }, { mode: 'reports' })
  await page.openDetail(run)
  assert.equal(page.detailVisible.value, true)
  assert.equal(page.detail.value.config_snapshot.set_version, 'V2')
  assert.equal(page.pct(page.detail.value.metrics.faithfulness), '0.0%')
  assert.equal(page.sample(run, 'faithfulness'), '应测 3 · 有效 1 · 缺测 2')
  assert.equal(page.sample(run, 'recall_at_5'), '不适用')
  assert.equal(page.sample(run, 'hit_rate'), '有效 1/3 · 缺测未记录')
  assert.equal(page.sourceGap({}), '未记录')
  assert.equal(page.sourceGap({ missed_docs: null, should_refuse: true }), '不适用')
  assert.equal(page.sourceGap({ missed_docs: null, should_refuse: false }), '未标注来源')
  assert.equal(page.sourceGap({ missed_docs: [] }), '无遗漏')
  const row = { expected_docs: ['办法', '细则'], missed_docs: ['细则'], rank: 1 }
  assert.equal(page.sourceGap(row), '细则')
  assert.equal(page.retrievalResult(row).text, '部分命中')
  assert.equal(page.retrievalResult({ ...row, missed_docs: undefined }).text, '首命中第 1')
  assert.equal(page.actionDiff({ should_refuse: true, refused: true }), '期望拒答 / 实际拒答（旧口径）')
  assert.equal(page.actionDiff({ should_refuse: true, actual_action: 'clarify' }), '期望拒答 / 实际澄清')
  assert.equal(page.actionDiff({ should_refuse: false, actual_action: 'excerpt' }), '期望作答 / 实际原文回放')
  assert.equal(page.judgeNote({ judge_status: 'partial', scores: { reason: '缺少金额' } }), '部分缺分 · 缺少金额')
  assert.equal(page.judgeNote({ judge_status: 'unavailable' }), '裁判不可用')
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
  function navigation(permissions, resources, admin = false, platform = false) {
    return runModule(read('stores/navigation'), {
      './auth': { auth: { isAdmin: vue.ref(admin), user: vue.ref({platform}) }, can: p => permissions.includes(p), hasResource: p => resources.includes(p) },
      '@/data/menu': menu,
    })
  }
  assert.deepEqual(menu.menuGroups.map(g => g.title), ['平台总览', '数据接入中心', '知识资产中心',
    '知识治理中心', 'AI 能力中心', '应用服务中心', '评测运营中心', '安全管理中心'])
  assert.equal(new Set(menu.flatRoutes.map(r => r.path)).size, menu.flatRoutes.length)
  const platformMenu = (nav, kw = '', assistant = false) => nav.visibleMenu(kw, assistant)
    .flatMap(g => g.pages.filter(p => p.view.startsWith('platform')).map(p => p.title))
  const disabled = navigation(['overview'], ['manage'], true)
  assert.deepEqual(platformMenu(disabled), [])
  const platform = navigation(['overview', 'ask'], ['manage'], true, true)
  assert.equal(platform.landing(), menu.platformPath)
  assert.deepEqual(platformMenu(platform), ['平台概览', '知识域管理', '修订审核', '应用与授权', '调用台账', '平台环境'])
  assert.deepEqual(platformMenu(platform, '知识治理中心'), ['修订审核'])
  assert.deepEqual(platformMenu(platform, '应用与授权'), ['应用与授权'])
  assert.deepEqual(platformMenu(platform, '', true), [])
  assert.deepEqual(platform.visibleMenu('', true).flatMap(g => g.pages.map(p => p.title)), ['对话工作台', '会话记录'])
  assert.equal(platform.allowed('/model/guard/response'), false)
  assert.equal(navigation([], [], true, true).allowed('/overview/workbench/review'), false)
  assert.deepEqual(platformMenu(navigation([], ['manage'], false, true)), ['修订审核'])
  assert.deepEqual(platformMenu(navigation([], ['manage'])), [])
  assert.deepEqual(platformMenu(navigation([], ['read'], false, true)), [])
  const ask = navigation(['ask'], ['ask'])
  assert.equal(ask.landing(), '/scene/chat/workbench')
  assert.deepEqual(menu.flatRoutes.filter(r => ask.allowed(r.path)).map(r => r.path), ['/scene/chat/workbench', '/scene/chat/history'])
  const reader = navigation(['ask', 'read'], ['ask', 'read'])
  assert.equal(reader.allowed('/scene/chat/library'), true)
  assert.equal(reader.allowed('/data/knowledge/list'), false)
  assert.equal(reader.allowed('/data/jobs/quality'), false)
  assert.equal(navigation(['read'], ['chunk']).allowed('/data/jobs/quality'), true)
  assert.equal(navigation(['monitor'], []).allowed('/system/settings/alerts'), true)
  assert.equal(navigation(['overview'], []).allowed('/system/settings/alerts'), false)
  for (const path of ['/model/models/embedding', '/model/models/rerank']) {
    assert.equal(navigation(['models'], []).allowed(path), true)
    assert.equal(reader.allowed(path), false)
  }
  assert.equal(navigation(['billing'], []).allowed('/model/models/billing'), true)
  assert.equal(navigation(['models'], []).allowed('/model/models/billing'), false)
  assert.equal(navigation(['vectors'], []).allowed('/model/models/vectorstore'), true)
  assert.equal(navigation(['vectors'], []).allowed('/data/jobs/scheduler'), true)
  assert.equal(navigation(['models'], []).allowed('/model/models/vectorstore'), false)
  assert.equal(navigation([], ['retry']).allowed('/data/jobs/scheduler'), true)
  assert.equal(reader.allowed('/data/jobs/scheduler'), false)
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

test('流式接收跨字节的中文、分行事件和最终结果，异常结束不伪造成功', async () => {
  const src = readFileSync(new URL('../src/api/index.ts', import.meta.url), 'utf8')
  const { readChatStream } = runModule(src, { './client': {} })
  const chunks = []
  const bytes = new TextEncoder().encode('{"delta":"你"}\n{"delta":"好"}\n{"result":{"answer":"你好"}}\n')
  const response = new Response(new ReadableStream({ start(controller) {
    for (const byte of bytes) controller.enqueue(Uint8Array.of(byte))
    controller.close()
  } }))
  assert.deepEqual(await readChatStream(response, part => chunks.push(part)), { answer: '你好' })
  assert.deepEqual(chunks, ['你', '好'])
  await assert.rejects(readChatStream(new Response('{"delta":"半截"}\n'), () => {}), /中断/)
  await assert.rejects(readChatStream(new Response('{"error":"权限已变化"}\n'), () => {}), /权限已变化/)
})

test('停止生成后允许重试，重新生成保留原知识库、旧答案和输入草稿', async t => {
  const sent = []
  const chat = setupPage(t, 'ChatPage', { chatApi: {
    messages: async () => history('A'),
    completions(body, delta, signal) {
      sent.push(body)
      if (sent.length > 1) return Promise.resolve(reply('new'))
      delta('部分回答')
      return new Promise((_, reject) => signal.addEventListener('abort', () => reject(signal.reason)))
    },
  } })
  await chat.selectSession({ id: 'A' })
  chat.input.value = '下一条问题'
  const pending = chat.regenerate(chat.messages.value[1])
  assert.equal(chat.messages.value.at(-1).content, '部分回答')
  assert.equal(chat.busy.value, true)
  chat.stop()
  await pending
  assert.equal(chat.messages.value.at(-1).stopped, true)
  assert.equal(chat.busy.value, false)
  chat.kb.value = 'B'
  await chat.regenerate(chat.messages.value.at(-1))
  assert.deepEqual(sent[1].knowledge_base_ids, ['A'])
  assert.equal(sent[1].question, '问题A')
  assert.equal(chat.messages.value[1].content, '回答A')
  assert.equal(chat.messages.value.at(-1).content, '回答new')
  assert.equal(chat.input.value, '下一条问题')
})

test('收藏、取消收藏和转人工不覆盖点赞状态', async t => {
  const actions = []
  const chat = setupPage(t, 'ChatPage', { chatApi: {
    messages: async () => [history('A')[0], { ...history('A')[1], favorite: true, feedback: 'like' }],
    favorite: async (...args) => actions.push(args),
    feedback: async body => actions.push(body.feedback_type),
  } })
  await chat.selectSession({ id: 'A' })
  const msg = chat.messages.value[1]
  await chat.toggleFavorite(msg)
  await chat.feedback(msg, '转人工')
  await chat.toggleFavorite(msg)
  assert.equal(msg.favorite, true)
  assert.equal(msg.feedback, '赞')
  assert.deepEqual(actions, [['A', 'a-A', false], 'handoff', ['A', 'a-A', true]])
})

test('搜索只采用最后一次请求的结果，删除当前会话同步清空消息', async t => {
  const slow = Promise.withResolvers()
  let removed = false
  const chat = setupPage(t, 'ChatPage', { chatApi: {
    sessionPage: async (page, size, summary, term) => term === '旧' ? slow.promise : {
      page, total: removed ? 0 : 1, items: removed ? [] : [{ id: 'A', title: term }],
    },
    messages: async () => history('A'),
    remove: async () => { removed = true },
  } })
  chat.keyword.value = '旧'
  const old = chat.searchSessions()
  chat.keyword.value = '新'
  await chat.searchSessions()
  slow.resolve({ page: 1, total: 0, items: [] })
  await old
  assert.equal(chat.sessions.value[0].title, '新')
  await chat.selectSession(chat.sessions.value[0])
  await chat.removeSession(chat.sessions.value[0])
  assert.equal(chat.currentSessionId.value, '')
  assert.equal(chat.messages.value.length, 0)
  assert.equal(chat.sessions.value.length, 0)
})

test('质量校验按库、关键词与问题类型筛选，重试后刷新统计', async t => {
  const rows = [], stats = [], retries = []
  const page = setupPage(t, 'ChunkManagePage', { documentApi: {
    chunks: async p => { rows.push(p); return { items: [{ id: 'c' }], total: 42 } },
    chunkStats: async p => { stats.push(p); return { failed: 42 } },
    retryVector: async id => { retries.push(id); return { vector_status: 'ready' } },
  } }, { governance: true })
  Object.assign(page.filters, { keyword: '  申请  ', kb_id: 'k' })
  page.issue.value = 'failed'
  await page.load()
  assert.equal(rows[0].issue, 'failed')
  assert.equal(stats[0].governance, 'true')
  assert.equal(stats[0].keyword, '申请')
  assert.equal(stats[0].kb_id, 'k')
  assert.equal(page.total.value, 42)
  await page.retry(page.rows.value[0])
  assert.deepEqual(retries, ['c'])
  assert.equal(stats.length, 2)
})

test('连接器编辑回填定时设置，停用计划发送 0，独立于手动同步', async t => {
  const calls = []
  const page = setupPage(t, 'ConnectorPage', { connectorApi: {
    list: async () => [], syncRuns: async () => [], syncStats: async () => ({}),
    update: async (id, body) => calls.push({ id, ...body }),
  } }, { mode: 'connectors' })
  page.open({ id: 'c', name: '来源', path: 'folder', interval_minutes: 30 })
  assert.equal(page.form.scheduled, true)
  assert.equal(page.form.minutes, 30)
  page.form.scheduled = false
  await page.save()
  assert.equal(calls[0].interval_minutes, 0)
  assert.equal(calls[0].id, 'c')
})

test('重排使用已保存策略，按分数排序仍对应原候选', async t => {
  const calls = []
  const runtime = { kind: 'rerank', enabled: true, batch_size: 8, state: 'loaded' }
  const page = setupPage(t, 'RetrievalModelPage', { modelsApi: {
    runtime: async () => runtime,
    tune: async (kind, data) => { calls.push({ kind, ...data }); return { ...runtime, ...data } },
    infer: async (kind, data) => { calls.push({ kind, ...data }); return { ok: true, scores: [0.1, 0.9] } },
  } }, { kind: 'rerank' })
  await page.load()
  page.batch.value = 12
  await page.save()
  assert.deepEqual(calls[0], { kind: 'rerank', batch_size: 12, enabled: true })
  page.passages.value = ' 候选一\n\n候选二 '
  await page.infer()
  assert.deepEqual(calls[1].passages, ['候选一', '候选二'])
  assert.equal(page.ranking.value[0].text, '候选二')
})

test('观测告警设置只保存当前规则，不提前修改采集快照', async t => {
  let config
  const metric = { metric: 'latency', threshold: 10000, enabled: true, checked_at: new Date().toISOString() }
  const page = setupPage(t, 'AlertsPage', { monitoringApi: {
    snapshot: async () => ({ metrics: [metric], active: [], history: [], total: 0 }),
    configure: async (name, data) => { config = { name, ...data } },
  } })
  await page.load()
  page.editing.value = true
  page.draft.value = { ...metric, threshold: 5000 }
  assert.equal(page.snapshot.value.metrics[0].threshold, 10000)
  await page.save()
  assert.deepEqual(config, { name: 'latency', threshold: 5000, enabled: true })
  assert.equal(page.editing.value, false)
  assert.equal(page.stale.value, false)
})

test('修改连接器名称不丢失 Cron，调度中心仅请求已授权的数据并按失败记录重试', async t => {
  const item = { id: 'source', name: '工资', path: 'fixtures', cron: '0 9 * * 1-5', interval_minutes: 0 }
  const calls = []
  const connectorApi = {
    list: async () => [item], syncStats: async () => ({}),
    syncRuns: async () => [{ id: 'failed', connector_id: item.id, status: 'failed', trigger_type: 'scheduled' }],
    update: async (id, body) => calls.push({ id, ...body }),
    sync: async (id, retry) => calls.push({ id, retry }),
  }
  const page = setupPage(t, 'ConnectorPage', { connectorApi }, { mode: 'connectors' })
  page.open(item)
  page.form.name = '更新名称'
  await page.save()
  assert.equal(calls[0].cron, item.cron)
  assert.equal(calls[0].interval_minutes, 0)
  const center = setupPage(t, 'SchedulerPage', { connectorApi }, {}, 'views', p => p === 'connectors')
  await center.load()
  center.open(item)
  assert.equal(center.mode.value, 'cron')
  center.mode.value = 'interval'
  await center.save()
  assert.deepEqual(calls[1], { id: item.id, interval_minutes: 60, cron: null })
  await center.retry(center.records.value[0])
  assert.deepEqual(calls[2], { id: item.id, retry: 'failed' })
})

test('成本统计区分免费和未知，修改草稿不覆盖历史单价', async t => {
  const rates = [{ model: 'm', input_price: 0, output_price: 3 }]
  let saved
  const page = setupPage(t, 'BillingPage', { billingApi: {
    report: async () => ({ rates, trend: [{ name: 'today', cost: null }] }), rate: async body => { saved = body },
  } })
  await page.load()
  assert.equal(page.money(null), '—')
  assert.equal(page.money(0), '¥0.000000')
  page.choose('m')
  page.draft.value.output_price = 5
  assert.equal(rates[0].output_price, 3)
  await page.save()
  assert.deepEqual(saved, { model: 'm', input_price: 0, output_price: 5 })
})

test('Embedding 候选测试不切换，确认切换走影子重建接口', async t => {
  const runtime = { profile: 'default', profiles: [{ id: 'candidate', name: '候选', dimension: 2 }] }
  const captured = []
  const page = setupPage(t, 'RetrievalModelPage', { modelsApi: {
    runtime: async () => runtime, infer: async (_, body) => { captured.push(body.profile); return {ok: true} },
  }, vectorApi: { rebuild: async body => captured.push(body) } }, {kind: 'embedding'})
  await page.load()
  page.selected.value = 'candidate'
  await page.infer()
  assert.deepEqual(captured, ['candidate'])
  await page.change()
  assert.deepEqual(captured[1], {profile: 'candidate'})
  assert.equal(page.model.value.profile, 'default')
})

test('向量库重试携带失败记录，轮询结束后刷新当前集合', async t => {
  let previous, checked = 0, running = true
  const page = setupPage(t, 'VectorPage', { vectorApi: {
    rebuild: async body => { previous = body },
    runs: async () => [{status: running ? 'running' : 'success'}],
    inventory: async () => ({active: `v${++checked}`}),
  } })
  await page.rebuild('idx-old')
  assert.deepEqual(previous, {retry_of: 'idx-old'})
  await page.load(true)
  assert.equal(checked, 1)
  running = false
  await page.load(true)
  assert.equal(page.data.value.active, 'v2')
})

test('应用授权：只回填当前应用与域的操作，清空授权提交空数组', async t => {
  const puts = []
  const request = async (url, options) => {
    if (options) puts.push([url, JSON.parse(options.body)])
    return { domains: [{code:'quality', answer_mode:'clauses'}, {code:'manual', answer_mode:'rag'}], grants: [{app:'qms', domain:'quality', operation:'answers', valid_to:'2030-01-01'},
      {app:'other', domain:'quality', operation:'search', valid_to:'2030-01-01'}] }
  }
  const page = setupPage(t, 'PlatformApps', { request })
  await page.load()
  Object.assign(page.grant, {app:'qms', domain:'quality'})
  await vue.nextTick()
  assert.deepEqual(page.grant.operations, ['answers'])
  assert.equal(page.canAnswer.value, true)
  page.grant.operations = []
  await page.save('grants', page.grant)
  page.grant.domain = 'manual'
  await vue.nextTick()
  assert.equal(page.canAnswer.value, false)
  assert.deepEqual(page.grant.operations, [])
  assert.deepEqual(puts, [['/platform/grants', {app:'qms',domain:'quality',operations:[],valid_to:'2030-01-01'}]])
})

test('修订审核：提交原因与修订 ID，完成后清空旧快照', async t => {
  const writes = []
  const page = setupPage(t, 'PlatformReview', { request: async (url, options) => {
    if (options) writes.push([url, JSON.parse(options.body)])
    return []
  } })
  page.selected.value = { id:'rev-1', version:'V1', title:'检验' }
  await page.decide('withdraw')
  assert.deepEqual(writes, [['/platform/revisions/rev-1', {action:'withdraw',reason:'应为 500 元'}]])
  assert.equal(page.selected.value, undefined)
})

test('台账：请求号过滤，未知成本覆盖率和零覆盖率分开显示', async t => {
  let sent
  const page = setupPage(t, 'PlatformUsage', { request: async (_, o) => { sent = o.query; return {} } })
  page.filters.request_id = 'req-12345678'
  await page.load()
  assert.equal(sent.request_id, 'req-12345678')
  assert.equal(page.pct(null), '未测')
  assert.equal(page.pct(0), '0.0%')
})

test('平台概览：只读取汇总状态，失败后不显示过期数字', async t => {
  const requests = []
  const page = setupPage(t, 'PlatformOverview', { request: async url => {
    requests.push(url)
    if (requests.length > 1) throw new Error('状态读取失败')
    return { applications: 2, domains: 0, pending: 3, calls: 8, open: false, answers: false }
  } }, {}, 'views', path => !path.endsWith('/review'))
  await page.load()
  assert.deepEqual(requests, ['/platform/status'])
  assert.deepEqual(page.metrics.value.map(m => m.value), [0, 3, 2, 8])
  assert.equal(page.actions.value.some(item => item.title === '修订审核'), false)
  await page.load()
  assert.equal(page.error.value, '状态读取失败')
  assert.deepEqual(page.metrics.value, [])
})

test('知识域绑定默认使用通用 RAG；暂停不改变模式，已绑定库不可复用', async t => {
  const writes = []
  const page = setupPage(t, 'PlatformDomains', { request: async (url, options) => {
    assert.equal(url, '/platform/domains')
    if (options) writes.push(JSON.parse(options.body))
    return [{ code: 'manual', kb_id: 'kb', active: true, answer_mode: 'rag' }]
  } })
  Object.assign(page.binding, { code: 'Manual', kb_id: 'kb' })
  assert.equal(page.valid.value, false)
  page.binding.code = 'manual'
  await page.save()
  Object.assign(page.binding, { code: 'other', kb_id: 'kb' })
  assert.equal(page.valid.value, false)
  await page.save(page.domains.value[0])
  assert.deepEqual(writes, [{code:'manual', kb_id:'kb', answer_mode:'rag'}, {code:'manual', kb_id:'kb', active:false}])
})

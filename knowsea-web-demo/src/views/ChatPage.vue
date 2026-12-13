<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { ChatDotRound, Promotion, Search, ArrowRight, Document, Star, Warning, RefreshRight } from '@element-plus/icons-vue'
import { iconMap } from '@/data/menu'
import { chatApi } from '@/api'
import { checkBackend } from '@/api/client'

interface Citation { doc: string; loc: string; quote: string; score: string; images?: string[] }
interface TraceStep { name: string; detail: string; cost: string }
interface Message {
  id: number
  role: 'user' | 'assistant'
  content: string
  time: string
  thinking?: boolean
  citations?: Citation[]
  feedback?: string
  refused?: boolean
  trace?: TraceStep[]
}

const kb = ref('客服 FAQ 库')
const kbOptions = ['客服 FAQ 库', '工装设备库', '制度规范库', '产品手册库', 'HR 政策库']
const kbIdByName: Record<string, string> = {
  '客服 FAQ 库': 'kb-customer-faq',
  '工装设备库': 'kb-equipment',
  '制度规范库': 'kb-policy',
}
const apiOnline = ref<boolean | null>(null)
const input = ref('')
const messagesRef = ref<HTMLElement | null>(null)
const drawer = ref(false)
const activeMessage = ref<Message | null>(null)
let msgId = 3

const sessions = ref<{ id: string | number; title: string; time: string; active: boolean }[]>([
  { id: 1, title: '工单升级规则咨询', time: '今天 13:47', active: true },
  { id: 2, title: '设备点检表下载', time: '今天 13:20', active: false },
  { id: 3, title: '差旅报销标准', time: '昨天 16:05', active: false },
])

const messages = ref<Message[]>([
  { id: 1, role: 'user', content: '工单超时如何升级处理？', time: '13:47:02' },
  {
    id: 2, role: 'assistant', time: '13:47:04',
    content: '工单超时按以下规则升级处理：\n\n1. 工单创建后 30 分钟内未响应，自动升级至客服组长；\n2. 60 分钟内仍未处理，升级至客服主管；\n3. 涉及生产停线的紧急工单，立即通知值班经理并在群内同步。\n\n处理前请先查看历史工单，避免重复询问用户已提供的信息。',
    citations: [
      { doc: '工单处理 SOP.md', loc: '第 4 章 · 升级规则', quote: '工单超时 30 分钟未响应自动升级至组长，60 分钟升级至主管……', score: '0.91' },
      { doc: '工单处理 SOP.md', loc: '第 3 章 · 响应规范', quote: '客服应在响应前先查看历史工单，避免重复询问……', score: '0.78' },
    ],
  },
])

const quickQuestions = ['设备点检表在哪里下载？', '差旅报销标准是多少？', '设备报警 E027 怎么处理？', '今年年假天数是多少？']

const traceStages = [
  { name: '意图识别', detail: '业务咨询 / 流程规范', cost: '32ms' },
  { name: '查询改写', detail: '同义扩展：超时 → 超时升级 / 响应时效', cost: '45ms' },
  { name: '权限裁剪', detail: '当前用户可见 6 个知识库，过滤 0 个切片', cost: '12ms' },
  { name: '混合召回', detail: '向量 Top-20 + BM25 Top-20 → 融合 32 条候选', cost: '186ms' },
  { name: 'Cross-Encoder 重排', detail: 'bge-reranker-v2-m3，保留 Top-8', cost: '180ms' },
  { name: '接地性校验', detail: 'Top-1 相似度 0.91 ≥ 阈值 0.62，通过', cost: '8ms' },
  { name: '答案生成', detail: 'qwen-plus，强制引用来源，token 726', cost: '1.1s' },
]

function now() {
  return new Date().toLocaleTimeString('zh-CN', { hour12: false })
}

function answerFor(q: string): { content: string; citations: Citation[]; refused?: boolean } {
  if (/年假|假期天数/.test(q)) {
    return {
      content: '抱歉，当前知识库中没有找到可以支持回答该问题的资料。年休假天数属于 HR 政策范畴，建议补充《员工休假管理制度》或转人工咨询人力资源部。',
      citations: [], refused: true,
    }
  }
  if (/点检|设备/.test(q)) {
    return {
      content: '设备点检表可在设备管理系统「资料下载」栏目获取，当前最新版本为 V3.2。\n\n点检按「日检—周检—月检」三级执行：日检由操作工班前完成，点检记录须在系统中留痕；发现异常立即上报班组长并挂起设备。',
      citations: [
        { doc: '设备点检表 V3.2.pdf', loc: 'P12 · 3.2 点检流程', quote: '设备点检应按「日检—周检—月检」三级执行，日检由操作工在班前完成……', score: '0.89' },
        { doc: '设备点检表 V3.2.pdf', loc: 'P13 · 3.3 异常处理', quote: '点检记录须在系统中留痕，发现异常立即上报班组长并挂起设备……', score: '0.82' },
      ],
    }
  }
  if (/差旅|报销|住宿/.test(q)) {
    return {
      content: '差旅住宿标准为：一线城市每晚不超过 500 元，其他城市 350 元。超过标准的部分需提供书面说明并经部门负责人审批后方可报销。',
      citations: [
        { doc: '差旅管理制度 V2.1.docx', loc: 'P5 · 4.1 住宿', quote: '差旅住宿标准：一线城市每晚不超过 500 元，其他城市 350 元……', score: '0.88' },
        { doc: '差旅管理制度 V2.1.docx', loc: 'P5 · 4.2 超标处理', quote: '超过标准部分需提供书面说明并经部门负责人审批后报销……', score: '0.81' },
      ],
    }
  }
  if (/E027|报警|故障/.test(q)) {
    return {
      content: '当前知识库中未找到 E027 报警代码的权威依据，无法给出可靠答案，避免误导现场操作。建议查阅设备原厂手册或联系设备工程师确认。',
      citations: [], refused: true,
    }
  }
  return {
    content: '根据知识库中的标准流程，建议您先在对应业务系统中查询相关操作指引，或提供更具体的问题描述（如设备型号、单据类型），我可以进一步检索定位。',
    citations: [
      { doc: '客服 FAQ 库 · 常见问题汇编', loc: '第 2 章 · 业务咨询', quote: '常见问题处理流程与标准话术……', score: '0.72' },
    ],
  }
}

async function scrollBottom() {
  await nextTick()
  if (messagesRef.value) messagesRef.value.scrollTop = messagesRef.value.scrollHeight
}

async function send(question?: string) {
  const q = (question ?? input.value).trim()
  if (!q) return
  input.value = ''
  messages.value.push({ id: msgId++, role: 'user', content: q, time: now() })
  const replyId = msgId++
  messages.value.push({ id: replyId, role: 'assistant', content: '正在检索知识库并生成答案…', time: now(), thinking: true })
  scrollBottom()

  const msg = messages.value.find(m => m.id === replyId)!
  try {
    // 优先调用真实后端：检索 → 接地性判断 → 引用 → 轨迹都来自接口
    const result = await chatApi.completions({
      question: q,
      knowledge_base_ids: kbIdByName[kb.value] ? [kbIdByName[kb.value]] : [],
      top_k: 8,
    })
    apiOnline.value = true
    msg.content = result.answer
    msg.refused = result.refused
    msg.citations = result.citations.map(c => ({
      doc: c.document_title,
      loc: c.loc,
      quote: c.content,
      score: c.score.toFixed(2),
      images: c.images || [],
    }))
    msg.trace = result.trace.map(t => ({ name: t.stage, detail: t.detail, cost: `${t.cost_ms}ms` }))
  } catch (e) {
    // 后端未启动时回退到本地模拟，保证页面仍能演示完整交互
    apiOnline.value = false
    const answer = answerFor(q)
    msg.content = answer.content
    msg.citations = answer.citations
    msg.refused = answer.refused
    ElMessage.warning('后端未连接，已使用本地演示回答')
    console.warn('[knowsea] chat API 调用失败：', e)
  } finally {
    msg.thinking = false
    scrollBottom()
  }
}

const feedbackMap: Record<string, 'like' | 'dislike' | 'correct' | 'miss'> = {
  '赞': 'like', '踩': 'dislike', '纠错': 'correct', '转人工': 'dislike',
}

async function feedback(msg: Message, type: string) {
  msg.feedback = type
  const idx = messages.value.findIndex(m => m.id === msg.id)
  const question = messages.value.slice(0, idx).reverse().find(m => m.role === 'user')?.content || ''

  if (type !== '收藏' && feedbackMap[type]) {
    try {
      await chatApi.feedback({
        question,
        answer: msg.content,
        feedback_type: feedbackMap[type],
        kb_id: kbIdByName[kb.value],
        issue_type: type === '转人工' ? '转人工' : undefined,
      })
      apiOnline.value = true
    } catch (e) {
      apiOnline.value = false
      console.warn('[knowsea] 反馈提交失败，仅保留本地状态：', e)
    }
  }
  ElMessage.success(type === '纠错' || type === '转人工' ? '已进入复核队列，感谢反馈' : `已记录反馈：${type}`)
}

function newSession() {
  messages.value = []
  sessions.value.forEach(s => { s.active = false })
  sessions.value.unshift({ id: Date.now(), title: '新会话', time: '刚刚', active: true } as any)
  ElMessage.success('已创建新会话')
}

/** 切换历史会话时从后端拉取消息；失败则保留当前演示会话 */
async function selectSession(session: { id: number | string; title: string }) {
  sessions.value.forEach(s => { s.active = s.id === session.id })
  try {
    const list = await chatApi.messages(String(session.id))
    if (!list.length) return
    messages.value = list.map((m, i) => ({
      id: i + 1,
      role: m.role,
      content: m.content,
      time: fmtTime(m.created_at),
      citations: (m.citations || []).map((c: any) => ({
        doc: c.document_title, loc: c.loc, quote: c.content, score: String(c.score),
        images: c.images || [],
      })),
      trace: (m.trace || []).map((t: any) => ({
        name: t.stage, detail: t.detail, cost: `${t.cost_ms}ms`,
      })),
      feedback: m.feedback,
    }))
    apiOnline.value = true
  } catch (e) {
    console.warn('[knowsea] 会话加载失败：', e)
  }
}

function fmtTime(value?: string) {
  if (!value) return now()
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? String(value)
    : date.toLocaleTimeString('zh-CN', { hour12: false })
}

/** <img> 无法带请求头，图片接口支持用查询参数传令牌 */
function imgUrl(path: string) {
  const token = localStorage.getItem('knowsea_token') || ''
  if (!token || !path.startsWith('/')) return path
  return `${path}${path.includes('?') ? '&' : '?'}token=${encodeURIComponent(token)}`
}

onMounted(async () => {
  apiOnline.value = await checkBackend()
  if (!apiOnline.value) return
  try {
    const list = await chatApi.sessions()
    if (list.length) {
      sessions.value = list.map((s: any, i: number) => ({
        id: s.id, title: s.title, time: i === 0 ? '今天' : '历史', active: i === 0,
      }))
      await selectSession(sessions.value[0])
    }
  } catch (e) {
    console.warn('[knowsea] 会话列表加载失败：', e)
  }
})

function openTrace(msg?: Message) {
  if (!msg) {
    ElMessage.info('当前会话暂无可查看的命中轨迹')
    return
  }
  activeMessage.value = msg
  drawer.value = true
}

function showLatestTrace() {
  const latest = [...messages.value].reverse().find(m => m.role === 'assistant' && !m.thinking)
  openTrace(latest)
}

const traceCitations = computed(() => activeMessage.value?.citations || [])
const activeTrace = computed(() => activeMessage.value?.trace || traceStages)
const activeQuestion = computed(() => {
  if (!activeMessage.value) return ''
  const idx = messages.value.findIndex(m => m.id === activeMessage.value!.id)
  return messages.value.slice(0, idx).reverse().find(m => m.role === 'user')?.content || ''
})
</script>

<template>
  <div class="chat-page">
    <div class="chat-toolbar card-surface">
      <div class="chat-toolbar-left">
        <span class="chat-title">对话工作台</span>
        <el-divider direction="vertical" />
        <span class="toolbar-label">知识库</span>
        <el-select v-model="kb" size="default" style="width: 180px">
          <el-option v-for="k in kbOptions" :key="k" :label="k" :value="k" />
        </el-select>
        <el-tag v-if="apiOnline !== null" :type="apiOnline ? 'success' : 'warning'" effect="light" size="small" class="kb-status">
          {{ apiOnline ? '后端已连接' : '演示模式' }}
        </el-tag>
      </div>
      <div>
        <el-button @click="showLatestTrace"><el-icon><component :is="iconMap.Search" /></el-icon> 命中轨迹</el-button>
        <el-button type="primary" @click="newSession"><el-icon><component :is="iconMap.Plus" /></el-icon> 新建会话</el-button>
      </div>
    </div>

    <div class="chat-body">
      <div class="chat-sessions card-surface">
        <div class="sessions-title">历史会话</div>
        <div v-for="s in sessions" :key="s.id" class="session-item" :class="{ active: s.active }" @click="selectSession(s)">
          <el-icon><component :is="iconMap.ChatDotRound" /></el-icon>
          <div class="session-info"><div class="session-name">{{ s.title }}</div><div class="session-time">{{ s.time }}</div></div>
        </div>
        <div class="sessions-tip">当前演示支持多轮上下文与引用溯源</div>
      </div>

      <div class="chat-main card-surface">
        <div ref="messagesRef" class="messages">
          <div v-if="!messages.length" class="chat-welcome">
            <div class="welcome-logo">知</div>
            <h3>你好，我是知海</h3>
            <p>基于企业知识库为你解答，答案会附带可点击的文档溯源</p>
            <div class="quick-list">
              <el-button v-for="q in quickQuestions" :key="q" round @click="send(q)">{{ q }}</el-button>
            </div>
          </div>

          <div v-for="m in messages" :key="m.id" class="message-row" :class="m.role">
            <div class="msg-avatar">{{ m.role === 'user' ? '我' : '知' }}</div>
            <div class="msg-content">
              <div class="msg-meta">{{ m.role === 'user' ? '我' : '知海助手' }} · {{ m.time }}</div>
              <div class="msg-bubble" :class="{ thinking: m.thinking, refused: m.refused }">
                <template v-if="m.thinking"><span class="typing"><i></i><i></i><i></i></span> 正在检索知识库并生成答案…</template>
                <template v-else>
                  <div class="answer-text">{{ m.content }}</div>
                  <div v-if="m.refused" class="refuse-badge"><el-icon><component :is="iconMap.WarningFilled" /></el-icon> 无依据拒答 · 未调用大模型硬编</div>
                  <div v-if="m.citations?.length" class="citations">
                    <div class="citations-label">引用来源（{{ m.citations.length }}）</div>
                    <div v-for="(c, i) in m.citations" :key="i" class="citation-chip" @click="openTrace(m)">
                      <el-icon><component :is="iconMap.Document" /></el-icon>
                      <span>{{ c.doc }}</span>
                      <small>{{ c.loc }}</small>
                    </div>
                    <div v-for="(c, i) in m.citations" :key="`img-${i}`" class="citation-images">
                      <img v-for="src in c.images || []" :key="src" :src="imgUrl(src)" :alt="`${c.doc} ${c.loc}`"
                        class="citation-image" loading="lazy" />
                    </div>
                  </div>
                </template>
              </div>
              <div v-if="m.role === 'assistant' && !m.thinking" class="msg-actions">
                <el-button link size="small" :type="m.feedback === '赞' ? 'success' : undefined" @click="feedback(m, '赞')">👍 有用</el-button>
                <el-button link size="small" :type="m.feedback === '踩' ? 'danger' : undefined" @click="feedback(m, '踩')">👎 没用</el-button>
                <el-button link size="small" @click="feedback(m, '纠错')">纠错</el-button>
                <el-button link size="small" @click="feedback(m, '转人工')">转人工</el-button>
                <el-button link size="small" @click="feedback(m, '收藏')">收藏</el-button>
                <el-button link size="small" @click="openTrace(m)">查看命中轨迹</el-button>
              </div>
            </div>
          </div>
        </div>

        <div class="composer">
          <div class="quick-row">
            <span>试试：</span>
            <el-button v-for="q in quickQuestions.slice(0, 3)" :key="q" link type="primary" size="small" @click="send(q)">{{ q }}</el-button>
          </div>
          <div class="input-row">
            <el-input v-model="input" type="textarea" :rows="2" resize="none" placeholder="输入问题，Enter 发送，Shift + Enter 换行"
              @keydown.enter.exact.prevent="send()" />
            <el-button type="primary" class="send-btn" @click="send()">
              <el-icon><component :is="iconMap.Promotion" /></el-icon> 发送
            </el-button>
          </div>
          <div class="composer-tip">答案由知识库检索生成，请核对引用来源后再用于业务决策</div>
        </div>
      </div>
    </div>

    <el-drawer v-model="drawer" title="本次命中轨迹与引用溯源" size="480px">
      <template v-if="activeMessage">
        <div class="drawer-block">
          <div class="drawer-title">原问题</div>
          <div class="drawer-question">{{ activeQuestion }}</div>
        </div>
        <div class="drawer-block">
          <div class="drawer-title">检索链路</div>
          <el-timeline>
            <el-timeline-item v-for="s in activeTrace" :key="s.name" :timestamp="s.cost" placement="top" type="primary">
              <div class="trace-name">{{ s.name }}</div>
              <div class="trace-detail">{{ s.detail }}</div>
            </el-timeline-item>
          </el-timeline>
        </div>
        <div class="drawer-block">
          <div class="drawer-title">召回切片（Top-2）</div>
          <div v-for="(c, i) in traceCitations" :key="i" class="trace-card">
            <div class="trace-card-head"><b>{{ c.doc }}</b><el-tag size="small" type="success" effect="light">{{ c.score }}</el-tag></div>
            <div class="trace-loc">{{ c.loc }}</div>
            <div class="trace-quote">“{{ c.quote }}”</div>
            <el-button link type="primary" size="small" @click="ElMessage.info('演示环境：将打开文档预览并定位到对应页码 / 章节')">打开原文预览</el-button>
          </div>
          <el-empty v-if="!traceCitations.length" description="本次为无依据拒答，无召回切片" :image-size="60" />
        </div>
      </template>
    </el-drawer>
  </div>
</template>

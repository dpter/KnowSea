<script setup lang="ts">
import KnowledgeSelect from '@/components/KnowledgeSelect.vue'
import { computed, nextTick, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { iconMap } from '@/data/menu'
import { chatApi } from '@/api'
import { checkBackend } from '@/api/client'
import { imgUrl } from '@/api/urls'

interface Citation { doc: string; loc: string; quote: string; score: string; images?: string[] }
interface TraceStep { name: string; detail: string; cost: string }
interface Message {
  id: string
  role: 'user' | 'assistant'
  content: string
  time: string
  thinking?: boolean
  citations?: Citation[]
  feedback?: string
  refused?: boolean
  trace?: TraceStep[]
  /** 请求失败时展示真实错误，不再用本地编造的答案兜底 */
  error?: string
}
interface SessionItem { id: string; title: string; time: string; active: boolean }

/** 空串代表「全部知识库」：请求时不携带 knowledge_base_ids 过滤 */
const kb = ref('')
const apiOnline = ref<boolean | null>(null)
const input = ref('')
const messagesRef = ref<HTMLElement | null>(null)
const drawer = ref(false)
const activeMessage = ref<Message | null>(null)
let nextLocalId = 0
const historyLoading = ref(false)
const busy = computed(() => historyLoading.value || messages.value.some(m => m.thinking))

/** 后端在首轮提问后才返回 session_id，之后同一会话的消息都带上它才有真正的多轮上下文 */
const currentSessionId = ref('')

/** 请求序号：切换 / 新建会话时递增，慢的旧响应回来后发现序号过期直接丢弃 */
let reqSeq = 0

// 初始为空：历史会话和消息全部来自后端接口，接口没数据就展示空状态，不冒充真实记录
const sessions = ref<SessionItem[]>([])
const sessionPage = ref(0)
const sessionTotal = ref(0)
const listing = ref(false)

async function loadSessions() {
  if (listing.value) return
  listing.value = true
  try {
    const page = await chatApi.sessionPage(sessionPage.value + 1, 20)
    const known = new Set(sessions.value.map(item => item.id))
    sessions.value.push(...page.items.filter(s => !known.has(s.id)).map(s => ({
      id: s.id, title: s.title, active: s.id === currentSessionId.value,
      time: s.created_at ? new Date(s.created_at).toLocaleDateString('zh-CN') : '—',
    })))
    sessionPage.value = page.page
    sessionTotal.value = page.total
  } catch (error: any) {
    ElMessage.error(`会话列表加载失败：${error.message}`)
  } finally {
    listing.value = false
  }
}
const messages = ref<Message[]>([])

const quickQuestions = ['设备点检表在哪里下载？', '差旅报销标准是多少？', '设备报警 E027 怎么处理？', '今年年假天数是多少？']

function now() {
  return new Date().toLocaleTimeString('zh-CN', { hour12: false })
}

async function scrollBottom() {
  await nextTick()
  if (messagesRef.value) messagesRef.value.scrollTop = messagesRef.value.scrollHeight
}

async function send(question?: string) {
  const q = (question ?? input.value).trim()
  if (!q || busy.value) return
  const seq = reqSeq
  input.value = ''
  // 临时键不与服务端消息共用命名空间，直接更新本轮占位对象。
  const user = reactive<Message>({ id: `local-${++nextLocalId}`, role: 'user', content: q, time: now() })
  const msg = reactive<Message>({ id: `local-${++nextLocalId}`, role: 'assistant', content: '', time: now(), thinking: true })
  messages.value.push(user, msg)
  scrollBottom()
  try {
    // 检索、接地性判断、引用和轨迹全部来自后端，失败时不再本地编造答案
    const result = await chatApi.completions({
      question: q,
      knowledge_base_ids: kb.value ? [kb.value] : [],
      session_id: currentSessionId.value || undefined,
      top_k: 8,
    })
    if (seq !== reqSeq) return // 等待期间用户已切换 / 新建会话，此响应已过期
    apiOnline.value = true
    user.id = result.user_message_id
    msg.id = result.assistant_message_id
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
    if (!currentSessionId.value && result.session_id) {
      // 首轮成功后后端才创建会话：记住真实 id，并把新会话补进左侧列表
      currentSessionId.value = result.session_id
      sessions.value.forEach(s => { s.active = false })
      sessionTotal.value++
      sessions.value.unshift({ id: result.session_id, title: q, time: '刚刚', active: true })
    }
  } catch (e: any) {
    if (seq !== reqSeq) return
    apiOnline.value = false
    msg.error = e?.message || '请求失败，请确认后端服务是否可用'
    ElMessage.error(`问答请求失败：${msg.error}`)
    console.warn('[knowsea] chat API 调用失败：', e)
  } finally {
    msg.thinking = false
    if (seq === reqSeq) scrollBottom()
  }
}

const feedbackMap: Record<string, 'like' | 'dislike' | 'correct' | 'miss'> = {
  '赞': 'like', '踩': 'dislike', '纠错': 'correct', '转人工': 'dislike',
}

async function feedback(msg: Message, type: string) {
  // 收藏只是本地标记，不调后端，其余类型必须等接口成功才提示已记录
  if (type === '收藏') {
    msg.feedback = type
    ElMessage.success(`已记录反馈：${type}`)
    return
  }
  const mapped = feedbackMap[type]
  const sessionId = currentSessionId.value
  if (!mapped || !sessionId) return
  let correction: string | undefined
  if (type === '纠错') {
    try {
      const { value } = await ElMessageBox.prompt('请填写建议的正确内容或指出问题，提交后由复核人员确认。', '纠错', {
        inputType: 'textarea', confirmButtonText: '提交复核', cancelButtonText: '取消',
        inputValidator: text => !!text?.trim() && text.length <= 4000 || '请填写 1 至 4000 字的纠错内容',
      })
      correction = value.trim()
    } catch { return }
  }
  const idx = messages.value.findIndex(m => m.id === msg.id)
  if (idx < 0 || sessionId !== currentSessionId.value) return
  const question = messages.value.slice(0, idx).reverse().find(m => m.role === 'user')?.content || ''

  try {
    await chatApi.feedback({
      question,
      answer: msg.content,
      feedback_type: mapped,
      session_id: sessionId,
      message_id: msg.id,
      correction,
      issue_type: type === '转人工' ? '转人工' : undefined,
    })
    apiOnline.value = true
    msg.feedback = type
    ElMessage.success(type === '纠错' || type === '转人工' ? '已进入复核队列，感谢反馈' : `已记录反馈：${type}`)
  } catch (e: any) {
    apiOnline.value = false
    // 失败时不点亮按钮、不弹成功提示，避免用户误以为反馈已被记录
    ElMessage.error(`反馈提交失败：${e?.message || '未知错误'}`)
    console.warn('[knowsea] 反馈提交失败：', e)
  }
}

/** 新建会话不伪造本地 id：清空上下文，等首轮提问后由后端返回真实 session_id */
function newSession() {
  reqSeq++ // 让旧会话仍在途的请求作废
  historyLoading.value = false
  drawer.value = false
  currentSessionId.value = ''
  messages.value = []
  sessions.value.forEach(s => { s.active = false })
}

/** 切换历史会话时从后端拉取消息；过期响应按序号丢弃，避免覆盖新会话内容 */
async function selectSession(session: SessionItem) {
  const seq = ++reqSeq
  historyLoading.value = true
  drawer.value = false
  sessions.value.forEach(s => { s.active = s.id === session.id })
  currentSessionId.value = session.id
  messages.value = [] // 先清空，避免加载期间仍显示上一个会话的消息
  try {
    const list = await chatApi.messages(session.id)
    if (seq !== reqSeq) return
    kb.value = list[list.length - 1]?.kb_id ?? ''
    messages.value = list.map(m => ({
      id: m.id,
      role: m.role,
      content: m.content,
      time: fmtTime(m.created_at),
      citations: (m.citations || []).map((c: any) => ({
        doc: c.document_title || c.doc, loc: c.loc, quote: c.content || '', score: String(c.score),
        images: c.images || [],
      })),
      trace: (m.trace || []).map((t: any) => ({
        name: t.stage, detail: t.detail, cost: `${t.cost_ms}ms`,
      })),
      feedback: ({ like: '赞', dislike: '踩', correct: '纠错', miss: '未命中' } as Record<string, string>)[m.feedback],
      refused: !!m.refuse_reason,
    }))
    apiOnline.value = true
  } catch (e: any) {
    if (seq !== reqSeq) return
    apiOnline.value = false
    ElMessage.error(`会话消息加载失败：${e?.message || '未知错误'}`)
    console.warn('[knowsea] 会话加载失败：', e)
  } finally {
    if (seq === reqSeq) historyLoading.value = false
  }
}

function fmtTime(value?: string) {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? String(value)
    : date.toLocaleTimeString('zh-CN', { hour12: false })
}

onMounted(async () => {
  const initialSeq = reqSeq
  historyLoading.value = true
  try {
    apiOnline.value = await checkBackend()
    if (!apiOnline.value) return
    await loadSessions()
    if (initialSeq !== reqSeq) return
    if (sessions.value.length) await selectSession(sessions.value[0])
  } catch (e: any) {
    apiOnline.value = false
    ElMessage.error(`会话列表加载失败：${e?.message || '未知错误'}`)
    console.warn('[knowsea] 会话列表加载失败：', e)
  } finally {
    if (initialSeq === reqSeq) historyLoading.value = false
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
// 没有真实轨迹时展示空状态，不再用手写的阶段和耗时冒充执行记录
const activeTrace = computed(() => activeMessage.value?.trace || [])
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
        <KnowledgeSelect action="ask" v-model="kb" :disabled="busy" size="default" style="width: 180px" active-only all-option />
        <el-tag v-if="apiOnline !== null" :type="apiOnline ? 'success' : 'danger'" effect="light" size="small" class="kb-status">
          {{ apiOnline ? '后端已连接' : '后端未连接' }}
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
        <div style="overflow-y: auto">
          <div v-for="s in sessions" :key="s.id" class="session-item" :class="{ active: s.active }" @click="selectSession(s)">
            <el-icon><component :is="iconMap.ChatDotRound" /></el-icon>
            <div class="session-info"><div class="session-name">{{ s.title }}</div><div class="session-time">{{ s.time }}</div></div>
          </div>
          <el-button v-if="sessions.length < sessionTotal || !sessionPage" text :loading="listing" @click="loadSessions">
            {{ sessionPage ? '加载更多' : '重新加载' }}
          </el-button>
        </div>
        <div v-if="sessionPage && !sessions.length" class="sessions-empty">暂无历史会话，从右侧提问开始</div>
        <div class="sessions-tip">当前演示支持多轮上下文与引用溯源</div>
      </div>

      <div class="chat-main card-surface">
        <div ref="messagesRef" v-loading="historyLoading" class="messages">
          <div v-if="!historyLoading && !messages.length" class="chat-welcome">
            <div class="welcome-logo">知</div>
            <h3>你好，我是知海</h3>
            <p>基于企业知识库为你解答，答案会附带可点击的文档溯源</p>
            <div class="quick-list">
              <el-button v-for="q in quickQuestions" :key="q" round :disabled="busy" @click="send(q)">{{ q }}</el-button>
            </div>
          </div>

          <div v-for="m in messages" :key="m.id" class="message-row" :class="m.role">
            <div class="msg-avatar">{{ m.role === 'user' ? '我' : '知' }}</div>
            <div class="msg-content">
              <div class="msg-meta">{{ m.role === 'user' ? '我' : '知海助手' }} · {{ m.time }}</div>
              <div class="msg-bubble" :class="{ thinking: m.thinking, refused: m.refused }">
                <template v-if="m.thinking"><span class="typing"><i></i><i></i><i></i></span> 正在检索知识库并生成答案…</template>
                <template v-else>
                  <el-alert v-if="m.error" class="msg-error" type="error" :closable="false" show-icon
                    title="本次回答失败" :description="m.error" />
                  <div v-if="m.content" class="answer-text">{{ m.content }}</div>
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
              <div v-if="m.role === 'assistant' && !m.thinking && !m.error" class="msg-actions">
                <el-button link size="small" :type="m.feedback === '赞' ? 'success' : undefined" @click="feedback(m, '赞')">👍 有用</el-button>
                <el-button link size="small" :type="m.feedback === '踩' ? 'danger' : undefined" @click="feedback(m, '踩')">👎 没用</el-button>
                <el-button link size="small" :type="m.feedback === '纠错' ? 'success' : undefined" @click="feedback(m, '纠错')">纠错</el-button>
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
            <el-button v-for="q in quickQuestions.slice(0, 3)" :key="q" link type="primary" size="small" :disabled="busy" @click="send(q)">{{ q }}</el-button>
          </div>
          <div class="input-row">
            <el-input v-model="input" type="textarea" :rows="2" resize="none" placeholder="输入问题，Enter 发送，Shift + Enter 换行"
              @keydown.enter.exact.prevent="send()" />
            <el-button type="primary" class="send-btn" :disabled="busy" @click="send()">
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
          <el-timeline v-if="activeTrace.length">
            <el-timeline-item v-for="s in activeTrace" :key="s.name" :timestamp="s.cost" placement="top" type="primary">
              <div class="trace-name">{{ s.name }}</div>
              <div class="trace-detail">{{ s.detail }}</div>
            </el-timeline-item>
          </el-timeline>
          <el-empty v-else description="本次问答未记录执行轨迹" :image-size="60" />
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

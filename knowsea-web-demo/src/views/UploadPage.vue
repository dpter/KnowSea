<script setup lang="ts">
import { catalog, principals } from '@/api/access'
import { auth } from '@/stores/auth'
import KnowledgeSelect from '@/components/KnowledgeSelect.vue'
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { iconMap } from '@/data/menu'
import { col } from '@/data/pages/shared'
import { documentApi, knowledgeApi } from '@/api'
import { imgUrl } from '@/api/urls'
import type { Chunk, DocumentItem, IngestJob, UploadCapabilities } from '@/api/types'

interface QueueItem {
  id: number
  name: string
  size: string
  status: string
  raw: File
  jobId?: string
  kbId?: string
  docId?: string
  error?: string
}

const kb = ref('')
const canTrack = (id?: string) => !!id && auth.can('retry', id) && auth.can('read', id)
const lostAccess = (error: any) => error?.status === 401 || error?.status === 403

const tags = ref<string[]>(['设备', '操作规范'])
const department=ref('')
const level=ref(auth.user.value?.securityLevels?.includes('内部')?'内部':auth.user.value?.securityLevels?.[0]||'公开')
const restriction=ref<string[]>([])
const options=ref<{value:string;label:string}[]>([])
watch(kb,async id=>{
  restriction.value=[]
  if(auth.can('manage',id)){
    try{options.value=principals(await catalog())}catch(e:any){ElMessage.error(e.message)}
  }
})
const queue = ref<QueueItem[]>([])
const recentRows = ref<Record<string, any>[]>([])
const uploading = ref(false)
const capabilities = ref<UploadCapabilities>()
let disposed = false
const resultVisible = ref(false)
const resultLoading = ref(false)
const resultTitle = ref('')
const resultChunks = ref<Chunk[]>([])
const pollTimers = new Map<number, number>()
const taskVisible = ref(false)
const taskLoading = ref(false)
const taskTitle = ref('')
const task = ref<IngestJob | null>(null)
const taskError = ref('')
const taskTab = ref('logs')
const logPanel = ref<HTMLElement>()
const followLog = ref(true)
const logLabels = { INFO: '信息', WARNING: '警告', ERROR: '错误' }

function trackLogScroll() {
  const panel = logPanel.value
  if (panel) followLog.value = panel.scrollHeight - panel.scrollTop - panel.clientHeight < 24
}

async function scrollToLatestLog() {
  followLog.value = true
  await nextTick()
  if (logPanel.value && followLog.value) logPanel.value.scrollTop = logPanel.value.scrollHeight
}

watch([
  () => task.value?.run_logs?.length,
  () => task.value?.run_logs?.at(-1)?.elapsed_ms,
  () => task.value?.attempt,
  taskTab,
  logPanel,
], () => {
  if (taskTab.value === 'logs' && followLog.value) void scrollToLatestLog()
})
let taskTimer: number | undefined
let taskView = 0

const stageLabels: Record<string, string> = {
  queued: '排队中', validating: '校验原件', parsing: '解析文档',
  image_enrichment: '图片增强', chunking: '切分文档', embedding: '生成向量',
  indexing: '写入索引', publishing: '发布文档', review: '待审核', rejected: '已驳回', inactive: '已停用', superseded: '已作废', ready: '入库完成',
}
const stageLabel = (stage: string) => stageLabels[stage] || stage
const jobRunning = (job: IngestJob) => ['queued', 'running'].includes(job.status)
const jobFailed = (job: IngestJob) => ['failed', 'cancelled'].includes(job.status)
const duration = (ms: number) => ms < 1000 ? `${ms} 毫秒` : `${(ms / 1000).toFixed(1)} 秒`

let seq = 1

const recentColumns = [
  col('name', '文件名', { minWidth: 240 }),
  col('kb', '目标知识库', { width: 130 }),
  col('size', '大小', { width: 90 }),
  col('hash', 'SHA-256', { width: 170, valueType: 'mono' }),
  col('status', '状态', { width: 110, valueType: 'tag', tagMap: {
    '已入库': 'success', '解析中': 'primary', '排队中': 'warning',
    '失败': 'danger', '重复文件': 'warning', '上传中': 'info',
  } as any }),
  col('time', '上传时间', { width: 160 }),
]


function formatTime(value?: string | null): string {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN', { hour12: false })
}

function shortHash(hash?: string | null): string {
  if (!hash) return '—'
  return hash.length > 12 ? `${hash.slice(0, 4)}••••••••${hash.slice(-4)}` : hash
}

function docStatus(status: string): string {
  const map: Record<string, string> = {
    uploaded: '待处理', parsing: '解析中', reprocessing: '处理中',
    review: '待审核', rejected: '已驳回', inactive: '已停用', superseded: '已作废', ready: '已入库', failed: '失败', expired: '已过期',
  }
  return map[status] || status
}

function formatBytes(bytes?: number | null): string {
  if (!bytes || bytes <= 0) return '—'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`
}

/** 以最新任务为准展示状态：文档状态只反映发布版本，任务状态才反映当前处理进度 */
function recentStatus(row: {
  status: string; job_status?: string | null; job_stage?: string | null;
}): string {
  if (row.job_status === 'success' && ['rejected', 'superseded', 'inactive'].includes(row.status)) return docStatus(row.status)
  if (row.job_status === 'success') return row.job_stage === 'review' ? '待审核' : '已入库'
  if (row.job_status === 'failed' || row.job_status === 'cancelled') return '失败'
  if (row.job_status === 'running') return stageLabel(row.job_stage || '')
  if (row.job_status === 'queued') return '排队中'
  return docStatus(row.status)
}

async function loadRecent() {
  const target = kb.value
  if (!target || !auth.can('read', target)) return
  try {
    const rows = await documentApi.recentUploads({ kb_id: target, limit: 10 })
    if (kb.value !== target || disposed) return
    recentRows.value = rows.map(row => {
      const jobFailed = row.job_status === 'failed' || row.job_status === 'cancelled'
      return {
        id: row.id,
        name: row.title,
        kb: row.kb_name,
        size: formatBytes(row.file_size),
        hash: shortHash(row.content_hash),
        status: recentStatus(row),
        time: formatTime(row.created_at),
        jobId: row.job_id || undefined,
        jobStatus: row.job_status || undefined,
        jobError: jobFailed ? (row.job_error_message || row.job_error_code || '任务未完成') : undefined,
        chunks: row.chunk_count,
        attempt: row.job_attempt,
      }
    })
  } catch (e: any) {
    ElMessage.warning(`加载最近上传记录失败：${e?.message || '未知错误'}`)
  }
}

async function openResult(docId: string, title: string) {
  if (!docId) return
  resultTitle.value = title
  resultChunks.value = []
  resultVisible.value = true
  resultLoading.value = true
  try {
    resultChunks.value = await knowledgeApi.listChunks(docId)
  } catch (e: any) {
    ElMessage.error(`加载解析结果失败：${e?.message || '未知错误'}`)
  } finally {
    resultLoading.value = false
  }
}

function stopTaskView() {
  taskView++
  window.clearTimeout(taskTimer)
}

function openTask(docId: string, title: string, jobId?: string) {
  stopTaskView()
  const view = taskView
  taskTitle.value = title
  task.value = null
  taskError.value = ''
  taskLoading.value = true
  taskTab.value = 'logs'
  followLog.value = true
  taskVisible.value = true

  const active = () => view === taskView && taskVisible.value && !disposed
  async function refresh() {
    if (!active()) return
    try {
      const job = jobId ? await documentApi.getJob(jobId) : await documentApi.getLatestJob(docId)
      if (!active()) return
      const wasRunning = task.value && jobRunning(task.value)
      task.value = job
      taskError.value = ''
      if (job && jobRunning(job)) taskTimer = window.setTimeout(refresh, 1200)
      else if (wasRunning) void loadRecent()
    } catch (error) {
      if (!active()) return
      if (lostAccess(error)) {
        task.value = null
        taskError.value = '当前无权查看任务详情。'
        return
      }
      taskError.value = '暂时无法读取任务，正在自动重试。'
      taskTimer = window.setTimeout(refresh, 3000)
    } finally {
      if (active()) taskLoading.value = false
    }
  }
  void refresh()
}

function handleChange(file: any) {
  const raw = (file.raw || file) as File
  if (!raw || !raw.name) return
  const size = (raw.size / 1024 / 1024).toFixed(2)
  queue.value.unshift({
    id: seq++, name: raw.name, size: `${size} MB`,
    status: '待上传', raw,
  })
}

function stopPolling(id: number) {
  const timer = pollTimers.get(id)
  if (timer !== undefined) {
    window.clearTimeout(timer)
    pollTimers.delete(id)
  }
}

function pollJob(item: QueueItem) {
  if (!item.jobId) return
  stopPolling(item.id)

  const jobId = item.jobId
  const schedule = (delay: number) => {
    if (disposed || item.jobId !== jobId || !queue.value.some(q => q.id === item.id)) return
    pollTimers.set(item.id, window.setTimeout(tick, delay))
  }
  async function tick() {
    try {
      const job = await documentApi.getJob(jobId!)
      if (disposed || item.jobId !== jobId || !pollTimers.has(item.id)) return
      if (job.status === 'success') {
        item.status = job.stage === 'review' ? '待审核' : '已入库'
        item.error = undefined
        stopPolling(item.id)
        await loadRecent()
        return
      }
      if (jobFailed(job)) {
        item.status = '失败'
        item.error = job.error_message || job.error_code || '任务未完成'
        stopPolling(item.id)
        void loadRecent()
        return
      }
      item.status = stageLabel(job.stage)
      item.error = undefined
      schedule(1200)
    } catch (error) {
      if (disposed || item.jobId !== jobId || !pollTimers.has(item.id)) return
      if (lostAccess(error)) {
        stopPolling(item.id)
        item.status = '已接收'
        item.error = '当前无权查看任务详情'
        return
      }
      item.status = '状态暂不可用'
      item.error = '暂时无法查询；正在自动重试'
      schedule(3000)
    }
  }
  schedule(1000)
}

async function startUpload() {
  const pending = queue.value.filter(q => q.status === '待上传' || q.status === '上传失败')
  if (!pending.length) {
    ElMessage.info('没有待上传的文件，可先在左侧拖入文件')
    return
  }
  if (!kb.value) {
    ElMessage.warning('请先选择目标知识库')
    return
  }

  if (capabilities.value && (pending.length > capabilities.value.max_files ||
      pending.reduce((total, item) => total + item.raw.size, 0) > capabilities.value.max_batch_mb * 1024 * 1024)) {
    ElMessage.warning(`单批最多 ${capabilities.value.max_files} 个文件、${capabilities.value.max_batch_mb} MB，请分批上传`)
    return
  }
  uploading.value = true
  pending.forEach(q => { q.status = '上传中'; q.error = undefined })

  const form = new FormData()
  pending.forEach(q => form.append('files', q.raw, q.name))
  form.append('tags', tags.value.join(','))
  form.append('security_level',level.value)
  form.append('department',department.value)
  restriction.value.forEach(k=>form.append('restricted_to',k))

  try {
    const target = kb.value
    const res = await documentApi.upload(target, form)
    // 服务端按提交顺序返回，不能以可能重复的文件名匹配。
    res.items.forEach((result, index) => {
      const item = pending[index]
      if (!item) return
      item.error = undefined
      item.docId = result.document_id || undefined
      item.kbId = target
      item.jobId = canTrack(target) ? result.job_id || undefined : undefined
      if (result.status === 'created' || (result.status === 'duplicate' && item.jobId)) {
        item.status = item.jobId ? '排队中' : '已接收'
        if (item.jobId) pollJob(item)
      } else if (result.status === 'duplicate') {
        item.status = '重复文件'
      } else {
        item.status = result.status === 'rejected' ? '已拒绝' : '上传失败'
        item.error = result.message || '未接收文件'
      }
    })
    const message = `已提交 ${res.created} 个，重复 ${res.duplicated} 个，未接收 ${res.rejected + res.failed} 个`
    if (res.rejected || res.failed) ElMessage.warning(message)
    else ElMessage.success(message)
    const [item] = pending
    if (!disposed && !taskVisible.value && !resultVisible.value && pending.length === 1 && item?.jobId && item.docId) {
      openTask(item.docId, item.name, item.jobId)
    }
    await loadRecent()
  } catch (e: any) {
    pending.forEach(q => { q.status = '上传失败'; q.error = e?.message || '上传失败' })
    ElMessage.error(`上传失败：${e?.message || '请检查后端服务'}`)
  } finally {
    uploading.value = false
  }
}

async function retryProcessing(item: QueueItem) {
  if (!item.jobId || item.status !== '失败') return
  item.status = '提交重试'
  try {
    await documentApi.retryJob(item.jobId)
    item.error = undefined
    item.status = '排队中'
    pollJob(item)
    if (!disposed && item.docId) openTask(item.docId, item.name, item.jobId)
  } catch (e: any) {
    item.status = '失败'
    item.error = e?.message || '无法提交重试'
  }
}

async function retryRecent(row: Record<string, any>) {
  if (!row.jobId || row.status !== '失败') return
  try {
    await documentApi.retryJob(row.jobId)
    ElMessage.success('已提交重试')
    await loadRecent()
    openTask(row.id, row.name, row.jobId)
  } catch (e: any) {
    ElMessage.error(`重试失败：${e?.message || '未知错误'}`)
  }
}

function removeItem(id: number) {
  stopPolling(id)
  queue.value = queue.value.filter(q => q.id !== id)
}

watch(kb, () => {
  recentRows.value = []
  void loadRecent()
})
watch(taskVisible, visible => { if (!visible) stopTaskView() })

onMounted(() => {
  documentApi.capabilities().then(value => { capabilities.value = value }).catch(() => {})
})
onBeforeUnmount(() => {
  disposed = true
  stopTaskView()
  pollTimers.forEach(timer => window.clearTimeout(timer))
  pollTimers.clear()
})
</script>

<template>
  <div class="upload-page">
    <div class="page-heading">
      <div>
        <h1>文件上传</h1>
        <p>上传后在后台处理；点击「处理详情」查看实际执行步骤、耗时和失败原因。</p>
      </div>
    </div>

    <div class="upload-grid">
      <el-card class="section-card" shadow="never">
        <template #header><span class="section-title">上传文件</span></template>
        <el-upload class="upload-drop" drag :auto-upload="false" :show-file-list="false" :on-change="handleChange"
          multiple :accept="capabilities?.extensions.join(',') || '.pdf,.md,.txt'">
          <el-icon class="upload-icon"><component :is="iconMap.UploadFilled" /></el-icon>
          <div class="upload-text">将文件拖到此处，或 <em>点击选择文件</em></div>
          <div class="upload-hint">支持 {{ capabilities?.extensions.join(' / ') || 'PDF / MD / TXT' }}<template v-if="capabilities">，单文件最大 {{ capabilities.max_file_mb }} MB</template></div>
        </el-upload>
        <el-form label-position="top" class="upload-form">
          <el-form-item label="目标知识库">
            <KnowledgeSelect action="edit" v-model="kb" style="width:100%" placeholder="请选择知识库" active-only select-first />
          </el-form-item>
          <el-form-item label="默认标签">
            <el-select v-model="tags" multiple allow-create filterable default-first-option style="width:100%">
              <el-option v-for="t in ['设备', '操作规范', '点检', '制度', '客服', '产品']" :key="t" :label="t" :value="t" />
            </el-select>
          </el-form-item>
          <el-form-item label="归属部门"><el-input v-model="department" maxlength="64" placeholder="仅作分类，不改变授权"/></el-form-item>
          <el-form-item label="文档密级"><el-select v-model="level"><el-option v-for="s in auth.user.value?.securityLevels" :key="s" :label="s" :value="s"/></el-select></el-form-item>
          <el-form-item v-if="auth.can('manage',kb)" label="文档访问范围"><el-select v-model="restriction" filterable multiple placeholder="默认继承知识库；选择后仅名单可用"><el-option v-for="o in options" :key="o.value" v-bind="o"/></el-select></el-form-item>
          <el-button type="primary" style="width:100%" :loading="uploading" @click="startUpload">
            {{ uploading ? '正在上传...' : '开始上传并提交解析' }}
          </el-button>
          <div class="form-footer-tip">上传后自动做 SHA-256 去重检测，重复文件会提示但不重复解析</div>
        </el-form>
      </el-card>

      <div class="upload-right">
        <el-card class="section-card" shadow="never">
          <template #header>
            <div class="section-header"><span class="section-title">本次上传队列</span>
              <el-button size="small" :loading="uploading" @click="startUpload">重试上传</el-button></div>
          </template>
          <el-table :data="queue" size="default" border>
            <el-table-column prop="name" label="文件名" min-width="200" show-overflow-tooltip />
            <el-table-column prop="size" label="大小" width="90" />
            <el-table-column prop="status" label="当前状态" min-width="135">
              <template #default="{ row }">
                <el-tag size="small" effect="light"
                  :type="row.status === '已入库' ? 'success' : row.status === '失败' ? 'danger' : Object.values(stageLabels).includes(row.status) ? 'primary' : row.status === '重复文件' ? 'warning' : 'info'">
                  {{ row.status }}
                </el-tag>
                <div v-if="row.error" class="upload-row-error">{{ row.error }}</div>
              </template>
            </el-table-column>
            <el-table-column label="操作" min-width="155">
              <template #default="{ row }">
                <el-button v-if="row.docId && canTrack(row.kbId)" link type="primary" size="small" @click="openTask(row.docId, row.name, row.jobId)">处理详情</el-button>
                <el-button v-if="row.status === '失败' && row.jobId && canTrack(row.kbId)" link type="primary" size="small" @click="retryProcessing(row)">重试处理</el-button>
              </template>
            </el-table-column>
            <el-table-column width="70" align="center">
              <template #default="{ row }"><el-button link type="danger" size="small" @click="removeItem(row.id)">移除</el-button></template>
            </el-table-column>
          </el-table>
          <div v-if="!queue.length" class="queue-empty">暂无上传任务，拖入文件后点击“开始上传并提交解析”。</div>
        </el-card>
      </div>
    </div>

    <el-card class="section-card" shadow="never">
      <template #header><span class="section-title">最近上传记录</span></template>
      <el-table :data="recentRows" stripe border style="width:100%">
        <el-table-column type="index" label="#" width="52" align="center" />
        <el-table-column v-for="c in recentColumns" :key="c.prop" :prop="c.prop" :label="c.label" :width="c.width" :min-width="c.minWidth" show-overflow-tooltip>
          <template #default="{ row }">
            <el-tag v-if="c.valueType === 'tag'" size="small" effect="light" :type="(c.tagMap as any)[String(row[c.prop])] || 'info'">{{ row[c.prop] }}</el-tag>
            <span v-else-if="c.valueType === 'mono'" class="mono">{{ row[c.prop] }}</span>
            <span v-else>{{ row[c.prop] }}</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="175" align="center" fixed="right">
          <template #default="{ row }">
            <el-button v-if="canTrack(kb)" link type="primary" size="small" @click="openTask(row.id, row.name, row.jobId)">处理详情</el-button>
            <el-button v-if="row.status === '已入库'" link type="primary" size="small" @click="openResult(row.id, row.name)">查看切片</el-button>
            <el-button v-if="row.status === '失败' && row.jobId && canTrack(kb)" link type="warning" size="small" @click="retryRecent(row)">重试</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="taskVisible" :title="`处理详情：${taskTitle}`" width="min(640px, 94vw)" top="6vh">
      <div v-loading="taskLoading" class="ingest-task-detail" aria-live="polite">
        <el-alert v-if="taskError" :title="taskError" type="warning" :closable="false" />
        <template v-if="task">
          <div class="ingest-task-summary">
            <el-tag :type="task.status === 'success' ? 'success' : jobFailed(task) ? 'danger' : 'primary'">
              {{ jobFailed(task) ? `未完成 · ${stageLabel(task.stage)}` : stageLabel(task.stage) }}
            </el-tag>
            <span>第 {{ task.attempt + 1 }} 次处理</span>
            <span v-if="!jobRunning(task)">总耗时 {{ duration(task.duration_ms) }}</span>
          </div>
          <el-alert v-if="jobFailed(task)" :closable="false" type="error"
            :title="task.error_message || '任务未完成'" :description="task.error_code || undefined" />
          <div v-if="task.status === 'queued'" class="queue-empty">文件已接收，等待后台开始处理。</div>
          <el-tabs v-model="taskTab">
            <el-tab-pane label="执行日志" name="logs">
              <template v-if="task.run_logs?.length">
                <div ref="logPanel" class="ingest-log" role="log" aria-label="入库执行日志"
                  tabindex="0" @scroll.passive="trackLogScroll">
                  <div v-for="(line, index) in task.run_logs" :key="index" class="ingest-log-line"
                    :class="`log-${line.level.toLowerCase()}`">
                    <span class="ingest-log-time">+{{ (line.elapsed_ms / 1000).toFixed(3) }}s</span>
                    <span class="ingest-log-level">{{ logLabels[line.level] }}</span>
                    <span class="ingest-log-message">[{{ stageLabel(line.stage) }}] {{ line.message }}</span>
                  </div>
                </div>
                <div class="ingest-log-controls">
                  <span>{{ jobRunning(task) ? '处理期间自动刷新' : '本次处理已结束' }}</span>
                  <el-button v-if="!followLog" link type="primary" @click="scrollToLatestLog">回到最新</el-button>
                </div>
              </template>
              <div v-else-if="task.status !== 'queued'" class="queue-empty">本次处理暂无执行日志；旧任务可切换到阶段时间线。</div>
            </el-tab-pane>
            <el-tab-pane label="阶段时间线" name="timeline">
              <el-timeline v-if="task.stage_history?.length">
                <el-timeline-item v-for="(event, index) in task.stage_history" :key="index"
                  :timestamp="`开始后 ${duration(event.elapsed_ms)}`"
                  :type="index < task.stage_history.length - 1 || task.status === 'success' ? 'success' : jobFailed(task) ? 'danger' : 'primary'"
                  :hollow="index === task.stage_history.length - 1 && jobRunning(task)">
                  <strong>{{ stageLabel(event.stage) }}</strong>
                  <div v-if="event.detail" class="ingest-event-detail">{{ event.detail }}</div>
                </el-timeline-item>
              </el-timeline>
              <div v-else-if="task.status !== 'queued'" class="queue-empty">此任务没有阶段历史，仅显示已保存的状态。</div>
            </el-tab-pane>
          </el-tabs>
          <div class="ingest-task-footer">
            <span class="ingest-task-id">任务 ID：{{ task.id }}</span>
            <el-button v-if="task.status === 'success' && task.stage === 'ready' && task.document_id" type="primary" size="small"
              @click="taskVisible = false; openResult(task.document_id, taskTitle)">查看已发布切片</el-button>
          </div>
        </template>
        <div v-else-if="!taskLoading && !taskError" class="queue-empty">这份文档没有入库任务记录。</div>
      </div>
    </el-dialog>

    <el-dialog v-model="resultVisible" :title="`解析结果：${resultTitle}`" width="860px" top="6vh">
      <div v-loading="resultLoading" class="result-dialog">
        <div class="result-summary">共 {{ resultChunks.length }} 个切片，按入库顺序展示</div>
        <el-table :data="resultChunks" size="small" border max-height="60vh">
          <el-table-column type="index" label="#" width="50" align="center" />
          <el-table-column label="页码" width="80">
            <template #default="{ row }">{{ row.page_no ?? '—' }}</template>
          </el-table-column>
          <el-table-column label="章节" min-width="180" show-overflow-tooltip>
            <template #default="{ row }">{{ row.section_path || '—' }}</template>
          </el-table-column>
          <el-table-column label="内容" min-width="420">
            <template #default="{ row }">
              <div class="chunk-content">{{ row.content }}</div>
              <div v-if="row.retrieval_note" class="chunk-note">检索辅助说明（机器生成）：{{ row.retrieval_note }}</div>
              <div v-if="row.images?.length" class="chunk-images">
                <img v-for="src in row.images" :key="src" :src="imgUrl(src)" class="chunk-image" loading="lazy" />
              </div>
            </template>
          </el-table-column>
          <el-table-column label="质量分" width="90">
            <template #default="{ row }">{{ row.quality_score?.toFixed(2) }}</template>
          </el-table-column>
        </el-table>
        <div v-if="!resultLoading && !resultChunks.length" class="queue-empty">该文档暂无解析切片，可能仍在解析中或解析失败。</div>
      </div>
    </el-dialog>
  </div>
</template>

<style scoped>
.ingest-task-detail { min-height: 80px; }
.ingest-task-summary, .ingest-task-footer { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; margin: 12px 0 18px; }
.ingest-task-footer { justify-content: space-between; margin-bottom: 0; }
.ingest-task-detail .el-timeline { margin: 16px 0 0; padding-left: 8px; }
.ingest-event-detail { margin-top: 4px; color: var(--el-text-color-secondary); }
.ingest-task-id { color: var(--el-text-color-secondary); font-size: 12px; overflow-wrap: anywhere; }
.ingest-log { max-height: min(38vh, 340px); overflow: auto; padding: 10px 12px; border-radius: 6px; background: #172033; color: #e4ebf7; }
.ingest-log-line { display: grid; grid-template-columns: minmax(70px, max-content) 2em minmax(0, 1fr); gap: 8px; padding: 3px 0; font-size: 12px; line-height: 1.6; }
.ingest-log-time { color: #b5c1d5; font-family: ui-monospace, Consolas, monospace; }
.ingest-log-level { color: #a7d7fe; }
.log-warning .ingest-log-level { color: #f8d481; }
.log-error .ingest-log-level { color: #ffa4ad; }
.ingest-log-message { overflow-wrap: anywhere; }
.ingest-log-controls { display: flex; align-items: center; justify-content: space-between; min-height: 28px; font-size: 12px; color: var(--el-text-color-secondary); }
.upload-row-error { color: var(--el-color-danger); font-size: 12px; margin-top: 4px; }
</style>

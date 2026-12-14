<script setup lang="ts">
/** 入库任务详情弹窗：执行日志 + 阶段时间线，处理中自动轮询。上传页与任务中心共用。 */
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { documentApi } from '@/api'
import type { IngestJob } from '@/api/types'

const props = defineProps<{
  modelValue: boolean
  jobId: string
  title: string
}>()
const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  'view-chunks': [docId: string, title: string]
}>()

const loading = ref(false)
const job = ref<IngestJob | null>(null)
const error = ref('')
const tab = ref('logs')
const logPanel = ref<HTMLElement>()
const followLog = ref(true)
const logLabels = { INFO: '信息', WARNING: '警告', ERROR: '错误' }

const stageLabels: Record<string, string> = {
  queued: '排队中', validating: '校验原件', parsing: '解析文档',
  image_enrichment: '图片增强', chunking: '切分文档', embedding: '生成向量',
  indexing: '写入索引', publishing: '发布文档', ready: '入库完成',
}
const stageLabel = (stage: string) => stageLabels[stage] || stage
const jobRunning = (j: IngestJob) => ['queued', 'running'].includes(j.status)
const jobFailed = (j: IngestJob) => ['failed', 'cancelled'].includes(j.status)
const duration = (ms: number) => ms < 1000 ? `${ms} 毫秒` : `${(ms / 1000).toFixed(1)} 秒`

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
  () => job.value?.run_logs?.length,
  () => job.value?.run_logs?.at(-1)?.elapsed_ms,
  () => job.value?.attempt,
  tab, logPanel,
], () => {
  if (tab.value === 'logs' && followLog.value) void scrollToLatestLog()
})

let timer: number | undefined
let view = 0
function stop() {
  view++
  if (timer) window.clearTimeout(timer)
  timer = undefined
}

async function refresh() {
  const current = view
  try {
    const data = await documentApi.getJob(props.jobId)
    if (current !== view || !props.modelValue) return
    const wasRunning = job.value && jobRunning(job.value)
    job.value = data
    error.value = ''
    followLog.value = true
    if (jobRunning(data)) timer = window.setTimeout(refresh, 1200)
    else if (wasRunning) ElMessage.success('任务已结束')
  } catch {
    if (current !== view || !props.modelValue) return
    error.value = '暂时无法读取任务，正在自动重试。'
    timer = window.setTimeout(refresh, 3000)
  } finally {
    loading.value = false
  }
}

watch(() => props.jobId, (id) => {
  stop()
  job.value = null
  error.value = ''
  tab.value = 'logs'
  followLog.value = true
  if (id && props.modelValue) { loading.value = true; view++; void refresh() }
}, { immediate: true })

watch(() => props.modelValue, (open) => {
  if (open) { loading.value = true; view++; void refresh() }
  else stop()
})

onBeforeUnmount(stop)

function close() { emit('update:modelValue', false) }
function viewChunks() {
  if (job.value?.document_id) {
    emit('view-chunks', job.value.document_id, props.title)
    close()
  }
}
</script>

<template>
  <el-dialog :model-value="modelValue" :title="`处理详情：${title}`" width="min(640px, 94vw)"
    top="6vh" @update:model-value="close">
    <div v-loading="loading" class="task-detail" aria-live="polite">
      <el-alert v-if="error" :title="error" type="warning" :closable="false" />
      <template v-if="job">
        <div class="task-summary">
          <el-tag :type="job.status === 'success' ? 'success' : jobFailed(job) ? 'danger' : 'primary'">
            {{ jobFailed(job) ? `未完成 · ${stageLabel(job.stage)}` : stageLabel(job.stage) }}
          </el-tag>
          <span>第 {{ job.attempt + 1 }} 次处理</span>
          <span v-if="!jobRunning(job)">总耗时 {{ duration(job.duration_ms || 0) }}</span>
          <el-tag v-if="job.source_type === 'connector'" size="small" effect="plain">业务系统接入</el-tag>
        </div>
        <el-alert v-if="jobFailed(job)" :closable="false" type="error"
          :title="job.error_message || '任务未完成'" :description="job.error_code || undefined" />
        <div v-if="job.status === 'queued'" class="empty-note">文件已接收，等待后台开始处理。</div>
        <el-tabs v-model="tab">
          <el-tab-pane label="执行日志" name="logs">
            <template v-if="job.run_logs?.length">
              <div ref="logPanel" class="log-panel" role="log" aria-label="入库执行日志"
                tabindex="0" @scroll.passive="trackLogScroll">
                <div v-for="(line, index) in job.run_logs" :key="index" class="log-line"
                  :class="`log-${String(line.level).toLowerCase()}`">
                  <span class="log-time">+{{ (Number(line.elapsed_ms) / 1000).toFixed(3) }}s</span>
                  <span class="log-level">{{ (logLabels as any)[String(line.level)] || line.level }}</span>
                  <span class="log-message">[{{ stageLabel(String(line.stage)) }}] {{ line.message }}</span>
                </div>
              </div>
              <div class="log-controls">
                <span>{{ jobRunning(job) ? '处理期间自动刷新' : '本次处理已结束' }}</span>
                <el-button v-if="!followLog" link type="primary" @click="scrollToLatestLog">回到最新</el-button>
              </div>
            </template>
            <div v-else-if="job.status !== 'queued'" class="empty-note">本次处理暂无执行日志；旧任务可切换到阶段时间线。</div>
          </el-tab-pane>
          <el-tab-pane label="阶段时间线" name="timeline">
            <el-timeline v-if="job.stage_history?.length">
              <el-timeline-item v-for="(event, index) in job.stage_history" :key="index"
                :timestamp="`开始后 ${duration(Number(event.elapsed_ms) || 0)}`"
                :type="index < job.stage_history.length - 1 || job.status === 'success' ? 'success' : jobFailed(job) ? 'danger' : 'primary'"
                :hollow="index === job.stage_history.length - 1 && jobRunning(job)">
                <strong>{{ stageLabel(String(event.stage)) }}</strong>
                <div v-if="event.detail" class="event-detail">{{ event.detail }}</div>
              </el-timeline-item>
            </el-timeline>
            <div v-else-if="job.status !== 'queued'" class="empty-note">此任务没有阶段历史，仅显示已保存的状态。</div>
          </el-tab-pane>
        </el-tabs>
        <div class="task-footer">
          <span class="task-id">任务 ID：{{ job.id }}</span>
          <el-button v-if="job.status === 'success' && job.document_id" type="primary" size="small"
            @click="viewChunks">查看已发布切片</el-button>
        </div>
      </template>
      <div v-else-if="!loading && !error" class="empty-note">没有找到这个任务。</div>
    </div>
  </el-dialog>
</template>

<style scoped>
.task-detail { min-height: 80px; }
.task-summary, .task-footer { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; margin: 12px 0 18px; }
.task-footer { justify-content: space-between; margin-bottom: 0; }
.task-detail :deep(.el-timeline) { margin: 16px 0 0; padding-left: 8px; }
.log-panel { max-height: min(38vh, 340px); overflow: auto; padding: 10px 12px; border-radius: 6px; background: #172033; color: #e4ebf7; }
.log-line { display: grid; grid-template-columns: minmax(70px, max-content) 2em minmax(0, 1fr); gap: 8px; padding: 3px 0; font-size: 12px; line-height: 1.6; }
.log-time { color: #b5c1d5; font-family: ui-monospace, Consolas, monospace; }
.log-level { color: #a7d7fe; }
:deep(.log-warning) .log-level { color: #f8d481; }
:deep(.log-error) .log-level { color: #ffa4ad; }
.log-message { overflow-wrap: anywhere; }
.log-controls { display: flex; align-items: center; justify-content: space-between; min-height: 28px; font-size: 12px; color: var(--el-text-color-secondary); }
.empty-note { color: var(--el-text-color-placeholder); font-size: 13px; padding: 16px 0; text-align: center; }
.event-detail { font-size: 12px; color: var(--el-text-color-secondary); }
.task-id { font-size: 12px; color: var(--el-text-color-secondary); font-family: monospace; }
</style>

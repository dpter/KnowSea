<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { connectorApi, documentApi, vectorApi } from '@/api'
import type { ConnectorItem, IndexRun, JobItem, SyncRunItem } from '@/api/types'
import { auth } from '@/stores/auth'

const sync = computed(() => auth.hasResource('connectors'))
const connectors = ref<ConnectorItem[]>([])
const logs = ref<SyncRunItem[]>([])
const jobs = ref<JobItem[]>([])
const indexes = ref<IndexRun[]>([])
const busy = ref(false)
const editing = ref<ConnectorItem>()
const cron = ref('')
const minutes = ref(60)
const mode = ref('interval')
const filter = ref('')
const failedOnly = ref(false)
const labels: Record<string, string> = { manual: '手动', scheduled: '定时', retry: '重试', success: '成功', failed: '失败', running: '运行中', queued: '排队中', cancelled: '已取消' }
const fmt = (v?: string | null) => v ? new Date(v).toLocaleString('zh-CN', { timeZone: 'Asia/Hong_Kong', hour12: false }) : '—'
const records = computed(() => [
  ...logs.value.map(r => ({ kind: '目录同步', name: r.connector_name || r.connector_id, trigger: labels[r.trigger_type], detail: r.message || `扫描 ${r.scanned} 个文件`, source: r.connector_id, row: r })),
  ...jobs.value.map(r => ({ kind: '文档入库', name: r.document_title || r.id, trigger: `第 ${r.attempt} 次`, detail: r.error_message || r.stage, source: r.document_id, row: r })),
  ...indexes.value.map(r => ({ kind: '索引重建', name: r.collection, trigger: r.profile, detail: `${r.written}/${r.total} · ${r.message || ''}`, source: r.profile, row: r })),
].filter(r => (!filter.value || filter.value === r.kind) && (!failedOnly.value || r.row.status === 'failed'))
  .sort((a,b) => Date.parse(b.row.created_at) - Date.parse(a.row.created_at)))
let timer: ReturnType<typeof setInterval>
async function load() {
  if (busy.value) return
  busy.value = true
  try {
    const [sources, runs, ingest, builds] = await Promise.all([
      sync.value ? connectorApi.list() : [], sync.value ? connectorApi.syncRuns() : [],
      auth.hasResource('retry') ? documentApi.jobs({ size: 50 }) : null,
      auth.can('vectors') ? vectorApi.runs() : [],
    ])
    connectors.value = sources
    logs.value = runs
    jobs.value = ingest?.items || []
    indexes.value = builds
  } catch (e: any) { ElMessage.error(e.message) }
  finally { busy.value = false }
}
function open(item: ConnectorItem) {
  editing.value = item
  cron.value = item.cron || '0 9 * * 1-5'
  minutes.value = item.interval_minutes || 60
  mode.value = item.cron ? 'cron' : item.interval_minutes ? 'interval' : 'off'
}
async function run(action: () => Promise<unknown>) {
  if (busy.value) return
  busy.value = true
  try {
    await action()
    editing.value = undefined
    ElMessage.success('已提交')
  } catch (e: any) { ElMessage.error(e.message) }
  finally { busy.value = false; await load() }
}
async function save() {
  if (!editing.value) return
  const id = editing.value.id
  if (mode.value === 'cron' && !cron.value.trim()) return ElMessage.warning('请填写 Cron')
  if (mode.value === 'interval' && !minutes.value) return ElMessage.warning('请填写分钟数')
  return run(() => connectorApi.update(id, { interval_minutes: mode.value === 'interval' ? minutes.value : 0, cron: mode.value === 'cron' ? cron.value.trim() : null }))
}
async function retry(item: typeof records.value[number]) {
  const { row, kind, source } = item
  if (row.status !== 'failed' || !source) return
  const prompt = kind === '索引重建' ? `按原模型 ${source} 重建全部索引，成功后会切换当前模型。` : `按当前配置重试${kind}任务？`
  if (!await ElMessageBox.confirm(prompt, '失败重试').then(() => true, () => false)) return
  return run(() => kind === '目录同步' ? connectorApi.sync(source, row.id) : kind === '文档入库' ? documentApi.retryJob(row.id) : vectorApi.rebuild({retry_of: row.id}))
}
onMounted(() => {
  load()
  timer = setInterval(() => { if (!document.hidden && !editing.value) load() }, 30000)
})
onBeforeUnmount(() => clearInterval(timer))
</script>

<template>
  <div class="page" v-loading="busy">
    <div class="page-heading"><div><h1>任务调度中心</h1><p>按权限展示目录同步计划与各类任务最近 50 条记录。时间均为 UTC+8，每 30 秒刷新。</p></div><el-button @click="load">刷新</el-button></div>
    <el-card v-if="sync" shadow="never" class="section-card">
      <template #header><b>目录同步计划</b></template>
      <el-table :data="connectors" empty-text="请先在连接器中添加同步来源">
        <el-table-column prop="name" label="连接器" min-width="140" /><el-table-column prop="kb_name" label="目标知识库" min-width="130" />
        <el-table-column label="调度规则" min-width="148"><template #default="{row}">{{ row.cron || (row.interval_minutes ? `每 ${row.interval_minutes} 分钟` : '仅手动') }}</template></el-table-column>
        <el-table-column label="下次执行" min-width="170"><template #default="{row}">{{ row.status === 'paused' ? '已暂停' : fmt(row.next_sync_at) }}</template></el-table-column>
        <el-table-column label="操作" width="230" fixed="right"><template #default="{row}">
          <el-button link type="primary" @click="open(row)">设置计划</el-button>
          <el-button link type="primary" @click="run(() => connectorApi.update(row.id, {status: row.status === 'active' ? 'paused' : 'active'}))">{{ row.status === 'active' ? '暂停' : '恢复' }}</el-button>
          <el-button link type="primary" :disabled="row.status !== 'active'" @click="run(() => connectorApi.sync(row.id))">立即执行</el-button>
        </template></el-table-column>
      </el-table>
    </el-card>
    <el-card shadow="never" class="section-card">
      <template #header><div class="toolbar"><b>执行记录</b><el-select v-model="filter" clearable placeholder="全部类型" style="width:145px"><el-option v-for="name in ['目录同步', '文档入库', '索引重建']" :key="name" :value="name" /></el-select><el-checkbox v-model="failedOnly">仅看失败</el-checkbox></div></template>
      <el-table :data="records" empty-text="没有符合条件的记录" max-height="560">
        <el-table-column label="创建时间" min-width="164"><template #default="{row}">{{ fmt(row.row.created_at) }}</template></el-table-column>
        <el-table-column prop="kind" label="类型" width="100" /><el-table-column prop="name" label="对象" min-width="155" show-overflow-tooltip />
        <el-table-column prop="trigger" label="触发 / 模型" min-width="110" show-overflow-tooltip />
        <el-table-column label="状态" width="100"><template #default="{row}"><el-tag :type="row.row.status === 'failed' ? 'danger' : row.row.status === 'success' ? 'success' : 'info'">{{ labels[row.row.status] || row.row.status }}</el-tag></template></el-table-column>
        <el-table-column prop="detail" label="执行详情" min-width="190" show-overflow-tooltip />
        <el-table-column label="操作" width="80" fixed="right"><template #default="{row}"><el-button v-if="row.row.status === 'failed' && row.source" link type="primary" @click="retry(row)">重试</el-button></template></el-table-column>
      </el-table>
    </el-card>
    <el-dialog :model-value="!!editing" @close="editing = undefined" :title="`设置计划 · ${editing?.name || ''}`" width="min(475px,95vw)">
      <el-radio-group v-model="mode"><el-radio-button value="off">仅手动</el-radio-button><el-radio-button value="interval">分钟间隔</el-radio-button><el-radio-button value="cron">Cron</el-radio-button></el-radio-group>
      <p v-if="mode === 'interval'">每 <el-input-number v-model="minutes" :min="1" :max="10080" :precision="0" /> 分钟</p>
      <template v-if="mode === 'cron'"><p>分 时 日 月 周（UTC+8） · 例如工作日 09:00 为 0 9 * * 1-5</p><el-input v-model="cron" maxlength="128" /></template>
      <p>保存或恢复后以你的权限重新排期。暂停连接器不会中断已开始的任务。</p>
      <template #footer><el-button @click="editing = undefined">取消</el-button><el-button type="primary" :loading="busy" @click="save">保存</el-button></template>
    </el-dialog>
  </div>
</template>
<style scoped>
.toolbar { display: flex; align-items: center; flex-wrap: wrap; gap: 16px; }
.section-card { margin-top: 18px; }
</style>

<script setup lang="ts">
import KnowledgeSelect from '@/components/KnowledgeSelect.vue'
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { connectorApi } from '@/api'
import type { ConnectorItem, SyncRunItem, SyncStats } from '@/api/types'

const props = defineProps<{ mode: 'connectors' | 'sync' }>()

const TITLES: Record<string, [string, string]> = {
  connectors: ['业务连接器', '配置一个外部来源，把其中的文件同步进知识库。目前支持服务器上的本地目录。'],
  sync: ['同步任务', '同步完成表示文件已扫描登记，入库结果请查看任务中心。新版发布前，旧版仍可检索。'],
}

const loading = ref(false)
const connectors = ref<ConnectorItem[]>([])
const runs = ref<SyncRunItem[]>([])
const stats = ref<SyncStats | null>(null)
const editing = ref<ConnectorItem | null>(null)
const form = reactive({
  cron: '', byCron: false, scheduled: false, minutes: 60, visible: false, name: '', kb_id: '', path: '', recursive: true, security_level: '内部', department: '', tags: '',
})

const anyRunning = computed(() => runs.value.some(r => r.status === 'running'))
const fmt = (v?: string | null) => v ? new Date(v).toLocaleString('zh-CN', { hour12: false }) : '尚未同步'
const seconds = (ms: number) => (ms ? `${(ms / 1000).toFixed(1)}s` : '—')

async function load() {
  try {
    const [c, r, s] = await Promise.all([
      connectorApi.list(), connectorApi.syncRuns(), connectorApi.syncStats(),
    ])
    connectors.value = c
    runs.value = r
    stats.value = s
  } catch (e: any) {
    ElMessage.error(`加载连接器失败：${e?.message || '未知错误'}`)
  }
}

async function reload() {
  loading.value = true
  try { await load() } finally { loading.value = false }
}

function open(item?: ConnectorItem) {
  editing.value = item || null
  Object.assign(form, {
    cron: item?.cron || '', byCron: !!item?.cron, scheduled: !!(item?.interval_minutes || item?.cron), minutes: item?.interval_minutes || 60,
    visible: true, name: item?.name || '', kb_id: item?.kb_id || '', path: item?.path || '',
    recursive: item ? item.recursive : true, security_level: item?.security_level || '内部',
    department: item?.department || '', tags: (item?.tags || []).join(', '),
  })
}

async function save() {
  if (!form.name.trim() || !form.path.trim()) return
  if (form.scheduled && !form.byCron && (!Number.isInteger(form.minutes) || form.minutes < 1 || form.minutes > 10080)) {
    ElMessage.warning('请填写 1～10080 分钟的整数间隔')
    return
  }
  const cron = form.scheduled && form.byCron ? form.cron.trim() : null
  if (cron === '') return ElMessage.warning('请填写五段 Cron 表达式')
  const interval_minutes = form.scheduled && !form.byCron ? form.minutes : 0
  try {
    if (editing.value) {
      await connectorApi.update(editing.value.id, { interval_minutes, cron, name: form.name.trim(), path: form.path.trim(), recursive: form.recursive })
    } else {
      await connectorApi.create({
        interval_minutes, cron, name: form.name.trim(), kb_id: form.kb_id, path: form.path.trim(), recursive: form.recursive,
        security_level: form.security_level, department: form.department.trim() || undefined,
        tags: form.tags.split(/[,，]/).map(s => s.trim()).filter(Boolean),
      })
    }
    form.visible = false
    ElMessage.success('已保存')
    await load()
  } catch (e: any) {
    ElMessage.error(`保存失败：${e?.message || '未知错误'}`)
  }
}

async function sync(row: ConnectorItem) {
  try {
    await connectorApi.sync(row.id)
    ElMessage.success('已开始同步')
    await reload()
  } catch (e: any) {
    ElMessage.error(`同步失败：${e?.message || '未知错误'}`)
  }
}

async function toggle(row: ConnectorItem) {
  try {
    await connectorApi.update(row.id, { status: row.status === 'active' ? 'paused' : 'active' })
    await load()
  } catch (e: any) {
    ElMessage.error(`操作失败：${e?.message || '未知错误'}`)
  }
}

async function remove(row: ConnectorItem) {
  try {
    await ElMessageBox.confirm(`删除连接器「${row.name}」？已同步进来的文档会保留。`, '删除连接器', { type: 'warning' })
  } catch { return }
  try {
    await connectorApi.remove(row.id)
    await load()
  } catch (e: any) {
    ElMessage.error(`删除失败：${e?.message || '未知错误'}`)
  }
}

let timer: ReturnType<typeof setInterval> | null = null
onMounted(() => {
  reload()
  let ticks = 0
  timer = setInterval(() => {
    if (loading.value) return
    if (anyRunning.value || (++ticks % 6 === 0 && connectors.value.some(c => c.next_sync_at))) reload()
  }, 5000)
})
onBeforeUnmount(() => { if (timer) clearInterval(timer) })
</script>

<template>
  <div class="page" v-loading="loading">
    <div class="page-heading">
      <div><h1>{{ TITLES[props.mode][0] }}</h1><p>{{ TITLES[props.mode][1] }}</p></div>
      <div class="header-actions">
        <el-button @click="reload">刷新</el-button>
        <el-button v-if="props.mode === 'connectors'" type="primary" @click="open()">新建连接器</el-button>
      </div>
    </div>

    <template v-if="props.mode === 'connectors'">
      <el-card class="section-card" shadow="never">
        <template #header><span class="section-title">连接器</span></template>
        <el-table :data="connectors" size="small" border>
          <el-table-column label="名称" min-width="160"><template #default="{ row }"><span class="name">{{ row.name }}</span></template></el-table-column>
          <el-table-column label="类型" width="100"><template #default="{ row }">本地目录</template></el-table-column>
          <el-table-column label="同步到" min-width="140"><template #default="{ row }">{{ row.kb_name || row.kb_id }}</template></el-table-column>
          <el-table-column label="来源目录" min-width="240" show-overflow-tooltip>
            <template #default="{ row }"><span class="mono">{{ row.path }}</span><span v-if="!row.recursive" class="sub">（不含子目录）</span></template>
          </el-table-column>
          <el-table-column label="密级" width="80"><template #default="{ row }">{{ row.security_level }}</template></el-table-column>
          <el-table-column label="文档数" width="80"><template #default="{ row }">{{ row.document_count }}</template></el-table-column>
          <el-table-column label="定时同步" min-width="185">
            <template #default="{ row }">
              <template v-if="row.interval_minutes || row.cron">
                {{ row.cron ? `${row.cron} (UTC+8)` : `每 ${row.interval_minutes} 分钟` }}
                <div class="sub">{{ row.next_sync_at ? `下次：${fmt(row.next_sync_at)}` : '已暂停' }}</div>
              </template>
              <span v-else class="sub">仅手动</span>
            </template>
          </el-table-column>
          <el-table-column label="上次同步" width="160">
            <template #default="{ row }">{{ fmt(row.last_sync_at) }}
              <el-tag v-if="row.last_sync_status" size="small" :type="row.last_sync_status === 'success' ? 'success' : 'danger'">{{ row.last_sync_status === 'success' ? '登记完成' : '失败' }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="80">
            <template #default="{ row }"><el-tag size="small" :type="row.status === 'active' ? 'success' : 'info'">{{ row.status === 'active' ? '启用' : '停用' }}</el-tag></template>
          </el-table-column>
          <el-table-column label="操作" width="200" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" size="small" :disabled="row.status !== 'active'" @click="sync(row)">立即同步</el-button>
              <el-button link size="small" @click="open(row)">编辑</el-button>
              <el-button link size="small" @click="toggle(row)">{{ row.status === 'active' ? '停用' : '启用' }}</el-button>
              <el-button link type="danger" size="small" @click="remove(row)">删除</el-button>
            </template>
          </el-table-column>
        </el-table>
        <div v-if="!connectors.length && !loading" class="empty">还没有连接器。点击右上角「新建连接器」，选择一个存放文档的目录。</div>
      </el-card>
    </template>

    <template v-else>
      <div class="stat-grid" v-if="stats">
        <div class="stat-item"><div class="stat-body"><div class="stat-label">今日同步次数</div><div class="stat-value">{{ stats.runs_today }}</div></div></div>
        <div class="stat-item"><div class="stat-body"><div class="stat-label">今日新增 / 更新文档</div><div class="stat-value">{{ stats.created_today }} / {{ stats.updated_today }}</div></div></div>
        <div class="stat-item"><div class="stat-body"><div class="stat-label">今日失败</div><div class="stat-value">{{ stats.failed_today }}</div></div></div>
        <div class="stat-item"><div class="stat-body"><div class="stat-label">进行中</div><div class="stat-value">{{ stats.running }}</div></div></div>
      </div>
      <el-card class="section-card" shadow="never">
        <template #header><span class="section-title">同步记录</span></template>
        <el-table :data="runs" size="small" border>
          <el-table-column label="连接器" min-width="150"><template #default="{ row }">{{ row.connector_name || row.connector_id }}</template></el-table-column>
          <el-table-column label="触发" width="70">
            <template #default="{ row }">{{ row.trigger_type === 'scheduled' ? '定时' : row.trigger_type === 'retry' ? '重试' : '手动' }}</template>
          </el-table-column>
          <el-table-column label="状态" width="90">
            <template #default="{ row }"><el-tag size="small" :type="row.status === 'success' ? 'success' : row.status === 'failed' ? 'danger' : 'primary'">{{ ({ success: '登记完成', failed: '失败', running: '同步中' } as Record<string, string>)[row.status] || row.status }}</el-tag></template>
          </el-table-column>
          <el-table-column label="扫描" width="70"><template #default="{ row }">{{ row.scanned }}</template></el-table-column>
          <el-table-column label="新增" width="70"><template #default="{ row }">{{ row.created }}</template></el-table-column>
          <el-table-column label="更新" width="70"><template #default="{ row }">{{ row.updated }}</template></el-table-column>
          <el-table-column label="未变化" width="80"><template #default="{ row }">{{ row.unchanged }}</template></el-table-column>
          <el-table-column label="重复" width="70"><template #default="{ row }">{{ row.duplicates }}</template></el-table-column>
          <el-table-column label="跳过" width="70"><template #default="{ row }">{{ row.rejected }}</template></el-table-column>
          <el-table-column label="说明" min-width="200" show-overflow-tooltip><template #default="{ row }">{{ row.message || '—' }}</template></el-table-column>
          <el-table-column label="耗时" width="80"><template #default="{ row }">{{ seconds(row.duration_ms) }}</template></el-table-column>
          <el-table-column label="开始时间" width="150"><template #default="{ row }">{{ fmt(row.created_at) }}</template></el-table-column>
        </el-table>
        <div v-if="!runs.length && !loading" class="empty">还没有同步记录</div>
      </el-card>
    </template>

    <el-dialog v-model="form.visible" :title="editing ? '编辑连接器' : '新建连接器'" width="560px">
      <el-form label-width="96px" label-position="left">
        <el-form-item label="名称"><el-input v-model="form.name" placeholder="例如：制度文件目录" /></el-form-item>
        <el-form-item label="同步到">
          <KnowledgeSelect action="connectors" v-model="form.kb_id" :disabled="!!editing" style="width: 100%" active-only select-first />
        </el-form-item>
        <el-form-item label="来源目录"><el-input v-model="form.path" placeholder="服务器上的文件夹路径，例如 D:\\docs\\policy" /></el-form-item>
        <el-form-item label="包含子目录"><el-switch v-model="form.recursive" /></el-form-item>
        <el-form-item label="定时同步">
          <el-switch v-model="form.scheduled" />
          <el-checkbox v-if="form.scheduled" v-model="form.byCron" style="margin-left:16px">使用 Cron（UTC+8）</el-checkbox>
          <el-input v-if="form.scheduled && form.byCron" v-model="form.cron" maxlength="128" placeholder="分 时 日 月 周，例如 0 9 * * 1-5" />
          <span v-if="form.scheduled && !form.byCron" style="margin-left: 16px">每
            <el-input-number v-model="form.minutes" :min="1" :max="10080" :precision="0" /> 分钟
          </span>
          <p v-if="form.scheduled" class="hint">保存后按你的权限重新计时。停用连接器会暂停计划，重新启用后恢复计时。</p>
        </el-form-item>
        <template v-if="!editing">
          <el-form-item label="文档密级">
            <el-select v-model="form.security_level" style="width: 100%">
              <el-option label="公开" value="公开" /><el-option label="内部" value="内部" /><el-option label="机密" value="机密" />
            </el-select>
          </el-form-item>
          <el-form-item label="归属部门"><el-input v-model="form.department" /></el-form-item>
          <el-form-item label="标签"><el-input v-model="form.tags" placeholder="多个用逗号分隔" /></el-form-item>
        </template>
      </el-form>
      <p class="hint">同步只处理上传页支持的格式，Office 临时文件和隐藏文件会跳过。目录里删除的文件不会自动下线。</p>
      <template #footer>
        <el-button @click="form.visible = false">取消</el-button>
        <el-button type="primary" :disabled="!form.name.trim() || !form.path.trim()" @click="save">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.name { font-weight: 500; }
.mono { font-family: monospace; font-size: 12px; }
.sub { font-size: 12px; color: var(--el-text-color-secondary); }
.empty { color: var(--el-text-color-placeholder); font-size: 13px; padding: 16px 0; text-align: center; }
.hint { margin: 0; font-size: 12px; color: var(--el-text-color-secondary); line-height: 1.6; }
</style>

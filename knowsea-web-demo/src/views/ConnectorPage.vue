<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { connectorApi, knowledgeApi } from '@/api'
import type { ConnectorItem, KnowledgeBase, SyncRunItem, SyncStats } from '@/api/types'

const props = defineProps<{ mode: 'connectors' | 'sync' }>()

const TITLES: Record<string, [string, string]> = {
  connectors: ['业务连接器', '配置一个外部来源，把其中的文件同步进知识库。目前支持服务器上的本地目录。'],
  sync: ['同步任务', '每次同步扫描到的文件，以及新增、更新、未变化的数量。同步进来的文档会出现在任务中心，来源显示为「业务系统」。'],
}

const loading = ref(false)
const connectors = ref<ConnectorItem[]>([])
const kbs = ref<KnowledgeBase[]>([])
const runs = ref<SyncRunItem[]>([])
const stats = ref<SyncStats | null>(null)
const editing = ref<ConnectorItem | null>(null)
const form = reactive({
  visible: false, name: '', kb_id: '', path: '', recursive: true, security_level: '内部', department: '', tags: '',
})

const anyRunning = computed(() => runs.value.some(r => r.status === 'running'))
const fmt = (v?: string | null) => v ? new Date(v).toLocaleString('zh-CN', { hour12: false }) : '尚未同步'
const kbName = (id: string) => kbs.value.find(k => k.id === id)?.name || id
const seconds = (ms: number) => (ms ? `${(ms / 1000).toFixed(1)}s` : '—')

async function load() {
  try {
    const [c, k, r, s] = await Promise.all([
      connectorApi.list(), knowledgeApi.listKb({ size: 100 }), connectorApi.syncRuns(), connectorApi.syncStats(),
    ])
    connectors.value = c
    kbs.value = k.items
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
    visible: true, name: item?.name || '', kb_id: item?.kb_id || kbs.value[0]?.id || '', path: item?.path || '',
    recursive: item ? item.recursive : true, security_level: item?.security_level || '内部',
    department: item?.department || '', tags: (item?.tags || []).join(', '),
  })
}

async function save() {
  if (!form.name.trim() || !form.path.trim()) return
  try {
    if (editing.value) {
      await connectorApi.update(editing.value.id, { name: form.name.trim(), path: form.path.trim(), recursive: form.recursive })
    } else {
      await connectorApi.create({
        name: form.name.trim(), kb_id: form.kb_id, path: form.path.trim(), recursive: form.recursive,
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
onMounted(async () => {
  await reload()
  // 有同步在跑时每 5 秒刷新一次
  timer = setInterval(() => { if (anyRunning.value) load() }, 5000)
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
          <el-table-column label="同步到" min-width="140"><template #default="{ row }">{{ row.kb_name || kbName(row.kb_id) }}</template></el-table-column>
          <el-table-column label="来源目录" min-width="240" show-overflow-tooltip>
            <template #default="{ row }"><span class="mono">{{ row.path }}</span><span v-if="!row.recursive" class="sub">（不含子目录）</span></template>
          </el-table-column>
          <el-table-column label="密级" width="80"><template #default="{ row }">{{ row.security_level }}</template></el-table-column>
          <el-table-column label="文档数" width="80"><template #default="{ row }">{{ row.document_count }}</template></el-table-column>
          <el-table-column label="上次同步" width="160">
            <template #default="{ row }">{{ fmt(row.last_sync_at) }}
              <el-tag v-if="row.last_sync_status" size="small" :type="row.last_sync_status === 'success' ? 'success' : 'danger'">{{ row.last_sync_status === 'success' ? '成功' : '失败' }}</el-tag>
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
          <el-table-column label="状态" width="90">
            <template #default="{ row }"><el-tag size="small" :type="row.status === 'success' ? 'success' : row.status === 'failed' ? 'danger' : 'primary'">{{ ({ success: '成功', failed: '失败', running: '同步中' } as Record<string, string>)[row.status] || row.status }}</el-tag></template>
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
          <el-select v-model="form.kb_id" :disabled="!!editing" style="width: 100%">
            <el-option v-for="k in kbs" :key="k.id" :label="k.name" :value="k.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="来源目录"><el-input v-model="form.path" placeholder="服务器上的文件夹路径，例如 D:\\docs\\policy" /></el-form-item>
        <el-form-item label="包含子目录"><el-switch v-model="form.recursive" /></el-form-item>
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

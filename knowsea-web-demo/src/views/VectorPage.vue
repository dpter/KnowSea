<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { vectorApi } from '@/api'
import type { IndexRun, VectorInventory } from '@/api/types'

const data = ref<VectorInventory>()
const runs = ref<IndexRun[]>([])
const busy = ref(false)
const running = computed(() => runs.value.some(r => r.status === 'running'))
const states: Record<string, string> = { Loaded: '已加载', NotLoad: '未加载', Loading: '加载中', Unknown: '读取失败', Finished: '就绪', Failed: '失败', InProgress: '构建中', running: '运行中', success: '成功', failed: '失败' }
let timer: ReturnType<typeof setInterval>
async function load(progressOnly = false) {
  if (busy.value) return
  busy.value = true
  try {
    runs.value = await vectorApi.runs()
    if (!progressOnly || !running.value) data.value = await vectorApi.inventory()
  } catch (e: any) { ElMessage.error(e.message) }
  finally { busy.value = false }
}
async function perform(action: () => Promise<unknown>, prompt?: string) {
  if (prompt && !await ElMessageBox.confirm(prompt, '确认操作', {type: 'warning'}).then(() => true, () => false)) return
  busy.value = true
  try { await action(); ElMessage.success('操作已提交') }
  catch (e: any) { ElMessage.error(e.message) }
  finally { busy.value = false; await load() }
}
function rebuild(id?: string) {
  return perform(() => vectorApi.rebuild(id ? {retry_of: id} : {}),
    `${id ? '按失败任务的原模型重建，成功后将切换至该模型。' : '使用当前模型构建新集合。'}将处理所有库的有效和可恢复版本，旧集合保留，请确保有足够空间。`)
}
onMounted(() => {
  load()
  timer = setInterval(() => { if (running.value && !document.hidden) load(true) }, 5000)
})
onBeforeUnmount(() => clearInterval(timer))
</script>

<template>
  <div class="page" v-loading="busy">
    <div class="page-heading"><div><h1>向量库管理</h1><p>仅显示本部署管理的 Milvus 集合。向量数取自集合统计，可能包含历史版本或有刷新延迟。</p></div>
      <div><el-button @click="load()">检测连接</el-button><el-button type="primary" :disabled="!data?.connected || running" @click="rebuild()">重建索引</el-button></div>
    </div>
    <template v-if="data">
      <el-alert v-if="!data.connected" :closable="false" :type="data.connected === null ? 'info' : 'error'" :title="data.connected === null ? `当前后端为 ${data.backend}，未启用 Milvus` : '连接 Milvus 失败，请检查服务与部署配置'" />
      <template v-else>
        <el-alert type="success" :closable="false" :title="`Milvus 已连接 · ${data.model} / ${data.dimension} 维 · ${data.hybrid ? '混合检索' : '稠密检索'}`" />
        <el-alert v-if="!data.collections.some(c => c.name === data?.active)" type="warning" :closable="false" :title="`当前集合 ${data.active} 尚不存在，可通过重建创建`" />
        <el-card class="section-card" shadow="never">
          <template #header><b>Collection 与索引</b></template>
          <el-table :data="data.collections" empty-text="暂无集合">
            <el-table-column label="集合" min-width="210"><template #default="{ row }"><el-tag v-if="row.name === data?.active" size="small">当前</el-tag><el-tag v-if="row.building" type="warning" size="small">构建中</el-tag> {{ row.name }}</template></el-table-column>
            <el-table-column label="状态" width="100"><template #default="{row}">{{ states[row.state] || row.state }}</template></el-table-column>
            <el-table-column label="向量数 / 维度" min-width="130"><template #default="{row}">{{ row.count ?? '—' }} / {{ row.dimension ?? '—' }}</template></el-table-column>
            <el-table-column label="索引 · 距离 · 状态" min-width="265"><template #default="{row}"><div v-for="i in row.indexes" :key="i.name">{{ i.field }} · {{ i.type }} · {{ i.metric }} · {{ states[i.state] || i.state || '未知' }}<span v-if="i.pending">（待索引 {{ i.pending }}）</span></div><span v-if="!row.indexes.length">—</span></template></el-table-column>
            <el-table-column label="操作" width="120" fixed="right"><template #default="{row}">
              <el-button link type="primary" :disabled="row.building || row.state === 'Loaded'" @click="perform(() => vectorApi.manage(row.name, 'load'))">加载</el-button>
              <el-button link type="warning" :disabled="row.building || row.name === data?.active || row.state !== 'Loaded'" @click="perform(() => vectorApi.manage(row.name, 'release'), '释放此集合的内存？不会删除数据。')">释放</el-button>
            </template></el-table-column>
          </el-table>
        </el-card>
      </template>
    </template>
    <el-card class="section-card" shadow="never">
      <template #header><b>重建记录 · 最近 50 次</b></template>
      <el-table :data="runs" empty-text="暂无重建记录">
        <el-table-column label="发起时间" min-width="165"><template #default="{row}">{{ new Date(row.created_at).toLocaleString() }}</template></el-table-column>
        <el-table-column prop="collection" label="目标集合" min-width="212" />
        <el-table-column label="进度" min-width="132"><template #default="{row}">{{ states[row.status] }} · {{ row.written }}/{{ row.total }}</template></el-table-column>
        <el-table-column prop="message" label="详情" min-width="210" />
        <el-table-column label="操作" width="80"><template #default="{row}"><el-button v-if="row.status === 'failed'" link type="primary" :disabled="!data?.connected || running" @click="rebuild(row.id)">重试</el-button></template></el-table-column>
      </el-table>
    </el-card>
  </div>
</template>
<style scoped>
.section-card,.el-alert { margin-top: 16px; }
</style>

<script setup lang="ts">
import { reactive, ref, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import { request } from '@/api/client'
interface Usage {
  count: number; errors: number; backlog: number; p95_ms: number | null; degradation: number | null
  coverage: number | null; known_cost: number | null; records: Record<string, unknown>[]
}
const filters = reactive({ app: '', domain: '', request_id: '' })
const data = ref<Usage>()
const busy = ref(false)
const pct = (value?: number | null) => value == null ? '未测' : `${(value * 100).toFixed(1)}%`
async function load() {
  busy.value = true
  try { data.value = await request<Usage>('/platform/usage', { query: { ...filters } }) }
  catch (e:any) { data.value = undefined; ElMessage.error(e.message) }
  finally { busy.value = false }
}
onMounted(load)
</script>
<template>
  <section v-loading="busy"><h2>调用台账 · 近 24 小时</h2>
    <form @submit.prevent="load"><el-input v-model.trim="filters.app" clearable placeholder="应用编码" /><el-input v-model.trim="filters.domain" clearable placeholder="知识域编码" /><el-input v-model.trim="filters.request_id" clearable placeholder="请求号" /><el-button type="primary" native-type="submit">查询</el-button></form>
    <template v-if="data"><div class="metrics"><div v-for="(value,key) in { 调用数: data.count, 错误数: data.errors, 'P95 (ms)': data.p95_ms ?? '未测', 域内入库积压: data.backlog, 检索降级率: pct(data.degradation), 计费覆盖率: pct(data.coverage), '已知费用 (元)': data.known_cost ?? '未知' }" :key="key">{{ key }}<strong>{{ value }}</strong></div></div>
      <p>显示最近 200 条。计费覆盖率按有价格记录占比计算。离线规则无模型调用费，不代表包含基础设施成本。</p>
      <el-table :data="data.records"><el-table-column label="请求号" prop="id" width="165" fixed />
        <el-table-column label="时间" width="175"><template #default="{row}">{{ new Date(row.created).toLocaleString() }}</template></el-table-column>
        <el-table-column label="应用" prop="app" /><el-table-column label="员工" prop="employee" min-width="130" /><el-table-column label="域" prop="domain" />
        <el-table-column label="操作" prop="operation" width="100"/><el-table-column label="HTTP" prop="status" /><el-table-column label="结果" prop="outcome" min-width="180" />
        <el-table-column label="通道" width="110"><template #default="{row}">{{ row.channels.join(' / ') || '—' }}</template></el-table-column>
        <el-table-column label="耗时 ms" prop="elapsed_ms" /><el-table-column label="策略" prop="policy" />
      </el-table>
    </template>
  </section>
</template>
<style scoped>
section{padding:20px}form,.metrics{display:flex;gap:12px;flex-wrap:wrap;margin:20px 0}form>.el-input{width:210px}.metrics>div{min-width:110px;flex:1;background:var(--el-fill-color-light);border-radius:10px;padding:16px;color:var(--el-text-color-secondary)}strong{display:block;margin-top:12px;color:var(--el-text-color-primary);font-size:24px}p{color:var(--el-text-color-secondary)}
</style>

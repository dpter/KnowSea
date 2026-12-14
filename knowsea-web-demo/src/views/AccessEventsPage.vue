<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import { get } from '@/api/client'
interface EventRow {
  id: string
  actor: string
  target: string
  action: string
  created_at: string
  detail: Record<string, unknown>
}
const rows = ref<EventRow[]>([]),
  total = ref(0),
  page = ref(1),
  action = ref(''),
  loading = ref(false)
const categories: Record<string, string> = {
  login: '登录',
  migration: '旧账号迁移',
  user: '用户',
  node: '组织及用户组',
  role: '角色',
  grant: '授权',
  kb: '知识库',
  document: '文档',
  chunk: '切片',
  job: '任务',
  chat: '问答',
  feedback: '反馈复核',
  retrieval: '检索',
}
async function load() {
  loading.value = true
  try {
    const data = await get<{ total: number; items: EventRow[] }>('/access/events', {
      page: page.value,
      action: action.value,
    })
    rows.value = data.items
    total.value = data.total
  } catch (e: any) {
    ElMessage.error(e.message)
  } finally {
    loading.value = false
  }
}
function filterEvents() {
  page.value = 1
  load()
}
onMounted(load)
</script>
<template>
  <div class="page">
    <h1>访问与变更记录</h1>
    <el-card shadow="never">
      <el-select
        v-model="action"
        clearable
        placeholder="全部操作类型"
        style="width: 215px"
        @change="filterEvents"
        ><el-option v-for="(v, k) in categories" :key="k" :value="k" :label="v"
      /></el-select>
      <el-button style="margin-left: 12px" @click="load">刷新</el-button>
      <el-table v-loading="loading" :data="rows" style="margin: 16px 0">
        <el-table-column label="时间" width="190"
          ><template #default="{ row }">{{ new Date(row.created_at).toLocaleString() }}</template></el-table-column
        >
        <el-table-column label="操作" width="155"
          ><template #default="{ row }"
            ><el-tag>{{ row.action }}</el-tag></template
          ></el-table-column
        >
        <el-table-column prop="actor" label="操作人 ID" min-width="150" show-overflow-tooltip />
        <el-table-column prop="target" label="对象" min-width="180" show-overflow-tooltip />
        <el-table-column label="详情" min-width="240" show-overflow-tooltip
          ><template #default="{ row }">{{ JSON.stringify(row.detail) }}</template></el-table-column
        >
      </el-table>
      <el-pagination
        v-model:current-page="page"
        layout="total,prev,pager,next"
        :total="total"
        :page-size="30"
        @current-change="load"
      />
    </el-card>
  </div>
</template>
<style scoped>
h1 {
  font-size: 22px;
  margin: 0 0 16px;
}
</style>

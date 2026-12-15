<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import AnswerMarkdown from '@/components/AnswerMarkdown.vue'
import { chatApi } from '@/api'
import type { SessionSummary } from '@/api/types'

const rows = ref<SessionSummary[]>([])
const keyword = ref('')
const page = ref(1)
const total = ref(0)
const loading = ref(false)
const visible = ref(false)
const reading = ref(false)
const messages = ref<{ id: string; role: string; content: string }[]>([])
const feedback: Record<string, string> = { like: '赞', dislike: '踩', correct: '纠错', miss: '未命中' }
let listSeq = 0
let detailSeq = 0

async function load(target = 1) {
  const seq = ++listSeq
  loading.value = true
  try {
    const result = await chatApi.sessionPage(target, 20, true, keyword.value.trim() || undefined)
    if (seq !== listSeq) return
    page.value = target
    total.value = result.total
    rows.value = result.items
  } catch (error: any) {
    if (seq === listSeq) ElMessage.error(`会话列表加载失败：${error.message}`)
  } finally {
    if (seq === listSeq) loading.value = false
  }
}

async function show(id: string) {
  const seq = ++detailSeq
  messages.value = []
  visible.value = reading.value = true
  try {
    const result = await chatApi.messages(id)
    if (seq === detailSeq) messages.value = result
  } catch (error: any) {
    if (seq === detailSeq) ElMessage.error(`会话详情加载失败：${error.message}`)
  } finally {
    if (seq === detailSeq) reading.value = false
  }
}
onMounted(() => load())
</script>

<template>
  <div class="page">
    <div class="page-heading">
      <div><h1>会话记录</h1><p>列表展示每个会话的首轮问答指标，点击问题查看完整对话。</p></div>
      <el-input v-model="keyword" clearable style="max-width:320px" placeholder="搜索标题或对话内容" @clear="load()" @keyup.enter="load()">
        <template #append><el-button :loading="loading" @click="load()">搜索</el-button></template>
      </el-input>
    </div>
    <el-card shadow="never">
      <el-table :data="rows" v-loading="loading" stripe>
        <el-table-column label="会话标题" prop="title" min-width="140" show-overflow-tooltip />
        <el-table-column label="首个问题" min-width="240" show-overflow-tooltip>
          <template #default="{ row }"><el-link type="primary" @click="show(row.id)">{{ row.question }}</el-link></template>
        </el-table-column>
        <el-table-column label="知识库" min-width="145"><template #default="{ row }">{{ row.kb_name || row.kb_id || '全部知识库' }}</template></el-table-column>
        <el-table-column label="引用数" prop="hits" width="82" />
        <el-table-column label="模型" prop="model" min-width="135" show-overflow-tooltip />
        <el-table-column label="Token" prop="token" width="80" />
        <el-table-column label="耗时 (ms)" prop="latency_ms" width="100" />
        <el-table-column label="反馈" width="85"><template #default="{ row }">{{ feedback[row.feedback] || '—' }}</template></el-table-column>
        <el-table-column label="创建时间" width="185"><template #default="{ row }">{{ new Date(row.created_at).toLocaleString('zh-CN') }}</template></el-table-column>
      </el-table>
      <el-pagination :total="total" :current-page="page" :page-size="20" layout="total, prev, pager, next" @current-change="load" />
    </el-card>
    <el-drawer v-model="visible" title="会话详情" size="48%">
      <div v-loading="reading" style="min-height: 80px">
        <div v-for="m in messages" :key="m.id"><strong>{{ m.role === 'user' ? '提问' : '回答' }}</strong>
          <AnswerMarkdown v-if="m.role === 'assistant'" :content="m.content" /><p v-else>{{ m.content }}</p></div>
        <el-empty v-if="!reading && !messages.length" description="暂无消息" />
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
.el-pagination { margin-top: 18px; justify-content: flex-end; }
.el-drawer p { white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.7; }
</style>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import KnowledgeSelect from '@/components/KnowledgeSelect.vue'
import { request } from '@/api/client'
import type { PlatformDomain } from '@/api/types'
import { allowed } from '@/stores/navigation'

const domains = ref<PlatformDomain[]>([])
const busy = ref(false)
const modes = { rag: '通用 RAG', clauses: '条款核验' }
const binding = reactive({ code: '', kb_id: '', answer_mode: 'rag' as PlatformDomain['answer_mode'] })
const valid = computed(() => !!binding.kb_id && /^[a-z][a-z0-9_]{0,31}$/.test(binding.code)
  && !domains.value.some(d => d.code === binding.code || d.kb_id === binding.kb_id))
async function load() {
  try { domains.value = await request<PlatformDomain[]>('/platform/domains') }
  catch (e: any) { domains.value = []; ElMessage.error(e.message) }
}
async function save(row?: PlatformDomain) {
  if (busy.value || (!row && !valid.value)) return
  busy.value = true
  const body = row ? { code: row.code, kb_id: row.kb_id, active: !row.active } : { ...binding }
  try {
    if (!row) await ElMessageBox.confirm(`将空库绑定至 ${binding.code}（${modes[binding.answer_mode]}）。绑定后不能更换知识库或问答模式，资料必须审核后才能发布。`, '确认绑定')
    await request('/platform/domains', { method: 'PUT', body: JSON.stringify(body) })
    if (!row) Object.assign(binding, { code: '', kb_id: '', answer_mode: 'rag' })
    ElMessage.success(row ? '已更新开放状态' : '知识域已绑定')
    await load()
  } catch (e) { if (e instanceof Error) ElMessage.error(e.message) }
  finally { busy.value = false }
}
onMounted(load)
</script>
<template>
  <section v-loading="busy">
    <header class="page-heading">
      <div><h1>知识域管理</h1><p>知识域为知识库增加发布审核和按应用授权。未绑定的知识库继续按原流程使用。</p></div>
      <router-link v-if="allowed('/data/knowledge/list')" to="/data/knowledge/list">管理知识库 →</router-link>
    </header>
    <el-card shadow="never" class="section-card">
      <template #header><span class="section-title">绑定知识域</span></template>
      <el-alert type="info" :closable="false" title="仅可绑定已启用、未配置连接器且具备管理权限的空库。绑定后不能更换知识库或问答模式。" />
      <el-form label-position="top" @submit.prevent="save()">
        <el-form-item label="域编码"><el-input v-model.trim="binding.code" placeholder="例如 service_docs" maxlength="32" /></el-form-item>
        <el-form-item label="知识库"><KnowledgeSelect v-model="binding.kb_id" active-only action="manage" placeholder="选择空库" /></el-form-item>
        <el-form-item label="问答模式"><el-select v-model="binding.answer_mode"><el-option v-for="(name, key) in modes" :key="key" :value="key" :label="name" /></el-select></el-form-item>
        <el-form-item><el-button type="primary" native-type="submit" :disabled="!valid">绑定知识域</el-button></el-form-item>
      </el-form>
      <p>域编码以小写字母开头，仅支持小写字母、数字和下划线。域编码和知识库均不可重复绑定。</p>
      <p>{{ binding.answer_mode === 'rag' ? '通用 RAG：工作台基于已发布资料检索生成答案，对外仅提供检索等非问答操作。' : '条款核验：只对已支持的结构化字段核验原文，证据不足时拒答。可单独授权对外问答。' }}</p>
    </el-card>
    <el-card shadow="never" class="section-card">
      <template #header><div class="section-header"><span class="section-title">可管理知识域</span><el-button size="small" @click="load">刷新</el-button></div></template>
      <el-table :data="domains" empty-text="暂无可管理的知识域">
        <el-table-column label="域编码" prop="code" /><el-table-column label="知识库" prop="name" />
        <el-table-column label="问答模式"><template #default="{row}">{{ row.answer_mode === 'rag' ? modes.rag : modes.clauses }}</template></el-table-column>
        <el-table-column label="域级对外访问"><template #default="{row}"><el-tag :type="row.active ? 'success' : 'info'">{{ row.active ? '允许' : '暂停' }}</el-tag></template></el-table-column>
        <el-table-column label="操作"><template #default="{row}"><el-button link type="primary" @click="save(row)">{{ row.active ? '暂停开放' : '恢复开放' }}</el-button></template></el-table-column>
      </el-table>
      <p>域级开关只控制外部应用，还需开启对外 API 并授予应用权限。暂停开放不会取消审核。</p>
    </el-card>
  </section>
</template>
<style scoped>
a { color: var(--el-color-primary); text-decoration: none; }
.el-form { display: flex; gap: 16px; align-items: flex-end; flex-wrap: wrap; margin-top: 16px; }
.el-form-item { flex: 1 1 180px; margin-bottom: 0; }
.el-form-item:last-child { flex: 0 0 auto; }
.section-card p { color: var(--ks-muted); font-size: 13px; margin: 12px 0 0; }
</style>

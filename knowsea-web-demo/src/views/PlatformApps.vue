<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { request } from '@/api/client'

import type { PlatformCatalog, PlatformClient } from '@/api/types'

const catalog = ref<PlatformCatalog>()
const busy = ref(false)
const fresh = (): PlatformClient => ({ code: '', name: '', quota: 500, members: [], active: true })
const client = ref(fresh())
const grant = reactive({ app: '', domain: '', operations: [] as string[], valid_to: '' })
const labels = { search: '检索', answers: '问答', evidence: '回看', feedback: '反馈' }
const canAnswer = computed(() => catalog.value?.domains.find(d => d.code === grant.domain)?.answer_mode === 'clauses')
function sync() {
  const rows = catalog.value?.grants.filter(g => g.domain === grant.domain && g.app === grant.app) || []
  grant.operations = rows.map(r => r.operation)
  grant.valid_to = rows[0]?.valid_to || ''
}
watch(() => [grant.app, grant.domain], sync)
async function load() {
  try { catalog.value = await request<PlatformCatalog>('/platform/catalog'); sync() }
  catch (e: any) { ElMessage.error(e.message) }
}
async function save(path: string, value: object) {
  if (busy.value) return
  busy.value = true
  try {
    await request('/platform/' + path, { method: 'PUT', body: JSON.stringify(value) })
    ElMessage.success('配置已生效')
    if (path === 'applications') client.value = fresh()
    await load()
  } catch (e: any) { ElMessage.error(e.message) }
  finally { busy.value = false }
}
onMounted(load)
</script>
<template>
  <section v-loading="busy" class="integration">
    <header><h2>应用与授权</h2><el-tag v-if="catalog" :type="catalog.open ? 'success' : 'info'">{{ catalog.open ? (catalog.answers ? '检索与问答已开放' : '对外检索已开放') : '对外 API 已关闭' }}</el-tag>
      <router-link to="/data/knowledge/domains">管理知识域 →</router-link></header>
    <el-alert type="info" :closable="false" title="应用权限与员工本人的知识权限取交集。关闭对外 API 时可以预先配置授权，但外部应用不能调用。" />
    <el-card shadow="never">
      <h3>01　业务应用</h3>
      <div class="row"><el-input v-model="client.code" placeholder="应用编码，如 qms" maxlength="32" />
        <el-input v-model="client.name" placeholder="应用名称" maxlength="80" />
        <el-select v-model="client.members" multiple filterable collapse-tags placeholder="受托员工"><el-option v-for="u in catalog?.users" :key="u.id" :label="u.name" :value="u.id" /></el-select>
        日额度 <el-input-number v-model="client.quota" :min="1" :max="1000000" />
        <el-button type="primary" :disabled="!client.code || !client.name" @click="save('applications', client)">保存应用</el-button></div>
      <el-table :data="catalog?.applications"><el-table-column label="编码" prop="code" /><el-table-column label="应用" prop="name" />
        <el-table-column label="每日成功调用上限" prop="quota" /><el-table-column label="授权员工"><template #default="{row}">{{ row.members.length }} 人</template></el-table-column>
        <el-table-column label="操作"><template #default="{row}"><el-button link @click="client = { ...row, members: [...row.members] }">编辑</el-button>
          <el-button link :type="row.active ? 'danger' : 'primary'" @click="save('applications', { ...row, active: !row.active })">{{ row.active ? '停用' : '启用' }}</el-button></template></el-table-column>
      </el-table>
    </el-card>
    <el-card shadow="never"><h3>02　按域授权</h3>
      <div class="row"><el-select v-model="grant.app" placeholder="选择应用"><el-option v-for="a in catalog?.applications" :key="a.code" :value="a.code" :label="a.name" /></el-select>
        <el-select v-model="grant.domain" placeholder="选择域"><el-option v-for="d in catalog?.domains" :key="d.code" :value="d.code" /></el-select>
        <el-date-picker v-model="grant.valid_to" type="date" value-format="YYYY-MM-DD" placeholder="有效期至（含当日）" /></div>
      <div class="row"><el-checkbox-group v-model="grant.operations"><el-checkbox v-for="(name,key) in labels" :key="key" :value="key" :disabled="key === 'answers' && !canAnswer">{{ name }}</el-checkbox></el-checkbox-group>
        <el-button :disabled="!grant.app || !grant.domain || !grant.valid_to" type="primary" @click="save('grants', grant)">{{ grant.operations.length ? '更新授权' : '清空授权' }}</el-button></div>
      <small>对外问答仅支持条款核验域。应用或授权更新后，员工需重新获取委托。停用应用不影响工作台。</small>
    </el-card>
  </section>
</template>
<style scoped>
.integration{display:grid;gap:16px;padding:20px;min-width:0;grid-template-columns:minmax(0,1fr)}
header,.row{display:flex;align-items:center;flex-wrap:wrap;gap:14px}.row{margin:14px 0}h2,h3{margin:0}header a{margin-left:auto;color:var(--el-color-primary)}
.row :deep(.el-select),.row>.el-input{width:210px}small{color:var(--el-text-color-secondary)}
</style>

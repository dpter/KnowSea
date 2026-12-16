<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { request } from '@/api/client'
interface Revision {
  id: string; domain: string; title: string; version: string; source: string; status: string; author: string
  expired: boolean; valid_to?: string; created: string; fingerprint: string; text: string; before?: string
  events: {created: string; actor: string; action: string; reason: string}[]
}
const labels: Record<string,string> = { submitted: '已提交', pending: '待审核', live: '已发布', rejected: '已驳回',
  replaced: '已替换', superseded: '已作废', withdrawn: '已撤回', approve: '批准发布', withdraw: '撤回', reject: '驳回',
  edit: '人工修订', upload: '上传', reingest: '重新入库' }
const rows = ref<Revision[]>([])
const selected = ref<Revision>()
const busy = ref(false)
const time = (v: string) => new Date(v).toLocaleString()
async function load() {
  selected.value = undefined
  try { rows.value = await request<Revision[]>('/platform/revisions') }
  catch (e:any) { rows.value = []; ElMessage.error(e.message) }
}
async function decide(action: string) {
  const rev = selected.value
  if (!rev || busy.value) return
  busy.value = true
  try {
    const { value } = await ElMessageBox.prompt(`${rev.title} · ${rev.version}，请填写原因`, labels[action],
      { inputPattern: /\S/, inputErrorMessage: '原因不能为空', confirmButtonText: labels[action] })
    await request('/platform/revisions/' + rev.id, { method: 'POST', body: JSON.stringify({ action, reason: value.trim() }) })
    ElMessage.success('处理成功'); await load()
  } catch (e:any) { if (e instanceof Error) ElMessage.error(e.message) }
  finally { busy.value = false }
}
onMounted(load)
</script>
<template>
  <section><header><h2>修订审核</h2><el-button @click="load">刷新</el-button></header>
    <p>审核前继续使用现行版本。撤回后，工作台和业务端同时停止提供该版本，不自动恢复旧版。</p>
    <el-table :data="rows" empty-text="暂无可审核资料" @row-click="(row:Revision) => selected = row">
      <el-table-column prop="domain" label="知识域" /><el-table-column prop="title" min-width="180" label="文件" />
      <el-table-column prop="version" label="版本" /><el-table-column label="来源"><template #default="{row}">{{ labels[row.source] }}</template></el-table-column>
      <el-table-column label="提交时间" min-width="175"><template #default="{row}">{{ time(row.created) }}</template></el-table-column>
      <el-table-column label="状态"><template #default="{row}"><el-tag :type="row.expired ? 'danger' : row.status === 'pending' ? 'warning' : row.status === 'live' ? 'success' : 'info'">{{ row.expired ? '已过期' : labels[row.status] }}</el-tag></template></el-table-column>
      <el-table-column label="操作"><template #default="{row}"><el-button link type="primary" @click="selected = row">对比与审核</el-button></template></el-table-column>
    </el-table>
    <el-drawer :model-value="!!selected" size="min(900px,95vw)" title="修订与发布记录" @close="selected = undefined">
      <article v-if="selected"><h3>{{ selected.title }} · {{ selected.version }}</h3>
        <p>{{ selected.author }} · {{ labels[selected.source] }} · {{ labels[selected.status] }} · 有效至 {{ selected.valid_to || '长期' }}</p>
        <small>SHA-256　{{ selected.fingerprint }}</small>
        <div class="compare"><div><h4>前一生效版</h4><pre>{{ selected.before || '无可对比的前版' }}</pre></div>
          <div><h4>本次修订</h4><pre><span v-for="(line,i) in selected.text.split('\n')" :key="i" :class="{change: line !== selected.before?.split('\n')[i]}">{{ line }}{{ '\n' }}</span></pre></div></div>
        <p v-for="event in selected.events" :key="event.created + event.action">{{ time(event.created) }} · {{ event.actor }} · {{ labels[event.action] }}：{{ event.reason }}</p>
        <footer v-if="selected.status === 'pending'"><el-button :disabled="busy" @click="decide('reject')">驳回</el-button><el-button :disabled="busy || selected.expired" type="primary" @click="decide('approve')">批准发布</el-button></footer>
        <el-button v-if="selected.status === 'live'" type="danger" :disabled="busy" @click="decide('withdraw')">撤回此版</el-button>
      </article>
    </el-drawer>
  </section>
</template>
<style scoped>
section{padding:20px}header,.compare{display:flex;align-items:center;justify-content:space-between;gap:16px}h2{margin:0}p,small{color:var(--el-text-color-secondary);overflow-wrap:anywhere}.compare{align-items:stretch}.compare>div{flex:1;min-width:0}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--el-fill-color-light);padding:16px;line-height:1.8;max-height:42vh;overflow:auto}.change{background:var(--el-color-success-light-8)}
</style>

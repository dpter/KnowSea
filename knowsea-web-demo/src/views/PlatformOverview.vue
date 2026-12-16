<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { allowed } from '@/stores/navigation'
import { iconMap } from '@/data/menu'
import { request } from '@/api/client'
import type { PlatformStatus } from '@/api/types'

defineProps<{ environment?: boolean }>()
const status = ref<PlatformStatus>()
const busy = ref(false)
const error = ref('')
const metrics = computed(() => {
  const data = status.value
  return data ? [
    { title: '可管理知识域', value: data.domains, icon: 'FolderOpened', tone: 'primary' },
    { title: '待审核修订', value: data.pending, icon: 'DocumentChecked', tone: 'warning' },
    { title: '已启用应用', value: data.applications, icon: 'Grid', tone: 'success' },
    { title: '近 24 小时外部调用', value: data.calls, icon: 'DataLine', tone: 'info' },
  ] : []
})
const actions = computed(() => [
  { title: '知识库列表', path: '/data/knowledge/list', text: '创建知识库，设置使用范围和负责人。', icon: 'FolderOpened' },
  { title: '知识域管理', path: '/data/knowledge/domains', text: '绑定空库，选择通用 RAG 或条款核验。', icon: 'Collection' },
  { title: '文件上传', path: '/data/sources/upload', text: '上传资料，跟踪解析和索引进度。', icon: 'UploadFilled' },
  { title: '修订审核', path: '/overview/workbench/review', text: '对比内容，批准、驳回或撤回版本。', icon: 'DocumentChecked' },
  { title: '应用与授权', path: '/overview/workbench/apps', text: '管理成员、授权操作和调用额度。', icon: 'Grid' },
  { title: '调用台账', path: '/overview/workbench/usage', text: '按应用、知识域或请求号追踪调用。', icon: 'DataLine' },
].filter(item => allowed(item.path)))
async function load() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try { status.value = await request<PlatformStatus>('/platform/status') }
  catch (e) {
    status.value = undefined
    error.value = e instanceof Error ? e.message : '请稍后重试'
  } finally { busy.value = false }
}
onMounted(load)
</script>

<template>
  <section v-loading="busy">
    <header class="page-heading">
      <div>
        <h1>{{ environment ? '平台环境' : '平台概览' }}</h1>
        <p>{{ environment ? '以下为当前后端配置，只读展示，不代表服务健康检查结果。' : '查看知识资产、发布审核和应用调用情况。' }}</p>
      </div>
      <el-button :disabled="busy" @click="load">{{ error ? '重新加载' : '刷新状态' }}</el-button>
    </header>
    <el-alert v-if="error" type="error" :title="`无法获取平台状态：${error}`" :closable="false" />
    <template v-if="!environment">
      <div v-if="status" class="stat-grid">
        <div v-for="item in metrics" :key="item.title" class="stat-item" :class="`tone-${item.tone}`">
          <div class="stat-icon"><el-icon><component :is="iconMap[item.icon]" /></el-icon></div>
          <div><div class="stat-label">{{ item.title }}</div><div class="stat-value">{{ item.value }}</div></div>
        </div>
      </div>
      <el-card class="section-card" shadow="never">
        <template #header><span class="section-title">常用操作</span></template>
        <div class="actions">
          <router-link v-for="item in actions" :key="item.path" :to="item.path" class="info-card">
            <div class="info-card-title"><el-icon><component :is="iconMap[item.icon]" /></el-icon>{{ item.title }}<span>→</span></div>
            <div class="info-card-desc">{{ item.text }}</div>
          </router-link>
        </div>
      </el-card>
    </template>
    <el-card v-if="status" class="section-card" shadow="never">
      <template #header><span class="section-title">服务配置</span></template>
      <div class="config">
        <div>业务数据库<strong>{{ status.database }}</strong></div>
        <div>检索后端<strong>{{ status.vector_store }}</strong></div>
        <div>对外 API<el-tag :type="status.open ? 'success' : 'info'">{{ status.open ? '已开放' : '已关闭' }}</el-tag></div>
        <div>对外问答<el-tag :type="status.answers ? 'success' : 'info'">{{ status.answers ? '已开放' : '已关闭' }}</el-tag></div>
      </div>
      <p>关闭对外服务不影响内部工作台。对外问答仅支持已授权的条款核验域。</p>
      <a v-if="status.quality_demo && status.open" href="/quality.html" target="_blank" rel="noopener">制造业示范应用 · 质检客户端 ↗</a>
    </el-card>
  </section>
</template>

<style scoped>
.stat-grid, .config, .actions { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; }
.stat-grid, .el-alert { margin-bottom: 16px; }
.actions { grid-template-columns: repeat(3, minmax(0, 1fr)); }
a { text-decoration: none; color: var(--el-color-primary); }
.info-card { padding: 18px; color: var(--el-text-color-primary); }
.info-card:hover { border-color: var(--el-color-primary); background: #f8faff; }
.info-card-title { display: flex; align-items: center; gap: 9px; margin-bottom: 10px; }
.info-card-title span { margin-left: auto; }
.info-card-title .el-icon, .info-card-title span { color: var(--el-color-primary); font-size: 18px; }
.info-card-desc { min-height: 0; font-size: 13px; }
.config div { display: flex; flex-direction: column; gap: 8px; align-items: flex-start; font-size: 13px; color: var(--ks-muted); }
strong { font-size: 15px; line-height: 24px; color: var(--el-text-color-primary); }
.section-card p { margin: 18px 0 0; border-top: 1px solid var(--ks-border); padding-top: 14px; color: var(--ks-muted); font-size: 13px; }
@media (max-width: 1100px) { .stat-grid, .config, .actions { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 680px) { .stat-grid, .config, .actions { grid-template-columns: 1fr; } }
</style>

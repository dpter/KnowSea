<script setup lang="ts">
import { auth } from '@/stores/auth'
import { get, put } from '@/api/client'
import { catalog, principals } from '@/api/access'
import DocumentPreview from '@/components/DocumentPreview.vue'
import KnowledgeSelect from '@/components/KnowledgeSelect.vue'
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { documentApi } from '@/api'
import type { DocumentItem, DocumentStats, Page } from '@/api/types'

const preview = ref<InstanceType<typeof DocumentPreview>>()
const versions = ref<DocumentItem[]>([])
const versionDoc = ref<DocumentItem>()
const versionOpen = ref(false)
const versionsLoading = ref(false)
const uploading = ref(false)
const versionLabel = ref('')
const file = ref<File>()
const fileInput = ref<HTMLInputElement>()
const activeVersion = computed(() => versions.value.find(v => v.status === 'ready'))
const versionPending = computed(() => versions.value.some(v => v.status === 'reprocessing'))
const statusLabels: Record<string, string> = {
  review: '待审核', rejected: '已驳回', superseded: '已作废', ready: '已生效', inactive: '已停用', reprocessing: '处理中', failed: '处理失败',
  uploaded: '已上传', expired: '已过期', parsed: '已解析',
}
let versionSeq = 0

async function showVersions(doc: DocumentItem) {
  const seq = ++versionSeq
  versionDoc.value = doc
  versionOpen.value = versionsLoading.value = true
  versionLabel.value = ''
  file.value = undefined
  versions.value = []
  try {
    const list = await documentApi.versions(doc.id)
    if (seq === versionSeq) versions.value = list
  } catch (e: any) { ElMessage.error(e.message) }
  finally { if (seq === versionSeq) versionsLoading.value = false }
}

function pickVersion(event: Event) {
  file.value = (event.target as HTMLInputElement).files?.[0]
}

async function uploadVersion() {
  const doc = activeVersion.value
  if (!doc || !file.value || !versionLabel.value.trim() || uploading.value) return
  const data = new FormData()
  data.append('file', file.value)
  data.append('version', versionLabel.value.trim())
  uploading.value = true
  try {
    await documentApi.uploadVersion(doc.id, data)
    ElMessage.success(doc.requires_review ? '新版已提交，审核通过后才生效' : '新版已提交处理，索引成功后自动替换旧版')
    if (fileInput.value) fileInput.value.value = ''
    if (versionOpen.value) await showVersions(doc)
    await load()
  } catch (e: any) { ElMessage.error(e.message) }
  finally { uploading.value = false }
}

async function changeStatus(row: DocumentItem, status: 'ready' | 'inactive' | 'deleted') {
  const action = { ready: '启用', inactive: '停用', deleted: '删除' }[status]
  const detail = {
    ready: '如已有生效版本，它将被停用。', inactive: '该版本将不再参与问答。',
    deleted: '仅移除这个版本，保留后台原件和审计记录。不会自动恢复旧版。',
  }[status]
  try {
    await ElMessageBox.confirm(`确定${action}《${row.title}》${row.version}？${detail}`, `${action}文档`, {
      confirmButtonText: action, cancelButtonText: '取消', type: 'warning',
    })
    await documentApi.status(row.id, status)
    ElMessage.success(`已${action}文档`)
    if (versionOpen.value) await showVersions(row)
    if (rows.value.length === 1 && page.value > 1 && (status === 'deleted' || filters.status)) page.value--
    await load()
  } catch (e: any) { if (e?.message) ElMessage.error(e.message) }
}

const loading = ref(false)
const rows = ref<DocumentItem[]>([])
const total = ref(0)
const stats = ref<DocumentStats | null>(null)
const page = ref(1)
const size = ref(20)

const filters = reactive({ keyword: '', kb_id: '', status: '' })

const statusType = (s: string) => {
  if (s === 'ready') return 'success'
  if (s === 'expired') return 'danger'
  if (s === 'uploaded' || s === 'parsed') return 'warning'
  return 'info'
}
const levelType = (level: string) => level === '机密' ? 'danger' : level === '公开' ? 'success' : 'info'

async function load() {
  loading.value = true
  try {
    const [result, s] = await Promise.all([
      documentApi.manage({
        keyword: filters.keyword || undefined,
        kb_id: filters.kb_id || undefined,
        status: filters.status || undefined,
        page: page.value, size: size.value,
      }),
      documentApi.manageStats(),
    ])
    rows.value = (result as Page<DocumentItem>).items
    total.value = (result as Page<DocumentItem>).total
    stats.value = s
  } catch (e: any) {
    ElMessage.error(`加载文档失败：${e?.message || '未知错误'}`)
  } finally {
    loading.value = false
  }
}

function search() { page.value = 1; load() }
function onPage(p: number) { page.value = p; load() }
function validText(v?: string | null) { return v || '长期' }

onMounted(load)
const options=ref<{value:string;label:string}[]>([])
const policy=reactive({id:'',title:'',level:'',keys:[] as string[],visible:false,saving:false})
async function copyId(id: string) {
  try {
    await navigator.clipboard.writeText(id)
    ElMessage.success('已复制文档 ID，可在权限查询中粘贴')
  } catch {
    ElMessage.info(`请手动复制文档 ID：${id}`)
  }
}
async function editPolicy(row:DocumentItem){
  try{
    const [rule,people]=await Promise.all([get<{principals:string[]|null;security_level:string}>('/access/documents/'+row.id),catalog()])
    options.value=principals(people)
    Object.assign(policy,{id:row.id,title:row.title,level:rule.security_level,keys:rule.principals||[],visible:true})
  }catch(e:any){ElMessage.error(e.message)}
}
async function savePolicy(){
  policy.saving=true
  try{
    await put('/access/documents/'+policy.id,{principals:policy.keys.length?policy.keys:null,security_level:policy.level})
    policy.visible=false;ElMessage.success('文档权限已更新');await load()
  }catch(e:any){ElMessage.error(e.message)}finally{policy.saving=false}
}
</script>

<template>
  <div class="page" v-loading="loading">
    <div class="page-heading">
      <div>
        <h1>文档管理</h1>
        <p>跨知识库查看文档的版本、有效期、密级与状态；列表已按当前用户的知识库、密级和部门权限过滤。</p>
      </div>
      <el-button @click="load">刷新</el-button>
    </div>

    <div class="stats-grid" v-if="stats">
      <div class="stat-item"><span>文档总数</span><strong>{{ stats.total }}</strong></div>
      <div class="stat-item"><span>已生效</span><strong class="ok">{{ stats.ready }}</strong></div>
      <div class="stat-item"><span>处理中</span><strong class="warn">{{ stats.draft }}</strong></div>
      <div class="stat-item"><span>即将到期</span><strong class="warn">{{ stats.expiring }}</strong></div>
      <div class="stat-item"><span>已过期</span><strong class="bad">{{ stats.expired }}</strong></div>
      <div class="stat-item"><span>切片总数</span><strong>{{ stats.total_chunks }}</strong></div>
    </div>

    <el-card class="section-card" shadow="never">
      <template #header><span class="section-title">文档列表</span></template>
      <div class="filters">
        <el-input v-model="filters.keyword" placeholder="搜索文档名称或上传人" clearable style="width: 260px"
          @keyup.enter="search" />
        <KnowledgeSelect v-model="filters.kb_id" clearable placeholder="全部知识库" style="width: 190px" @change="search" />
        <el-select v-model="filters.status" clearable placeholder="全部状态" style="width: 150px" @change="search">
          <el-option label="已生效" value="ready" />
          <el-option label="待审核" value="review" />
          <el-option label="上传中" value="uploaded" />
          <el-option label="解析中" value="parsed" />
          <el-option label="已停用" value="inactive" />
          <el-option label="处理中" value="reprocessing" />
          <el-option label="处理失败" value="failed" />
          <el-option label="已过期" value="expired" />
        </el-select>
        <el-button type="primary" @click="search">搜索</el-button>
      </div>

      <el-table :data="rows" size="small" border>
        <el-table-column label="文档名称" min-width="230" show-overflow-tooltip>
          <template #default="{ row }">{{ row.title }}</template>
        </el-table-column>
        <el-table-column v-if="auth.hasResource('manage')" label="文档 ID" min-width="160" show-overflow-tooltip>
          <template #default="{ row }">
            <el-button v-if="auth.can('manage', row.kb_id)" link type="primary" @click="copyId(row.id)">{{ row.id }}</el-button>
          </template>
        </el-table-column>
        <el-table-column label="知识库" min-width="130" show-overflow-tooltip>
          <template #default="{ row }">{{ row.kb_name || row.kb_id }}</template>
        </el-table-column>
        <el-table-column label="版本" width="85">
          <template #default="{ row }">{{ row.version }}</template>
        </el-table-column>
        <el-table-column label="有效期至" width="120">
          <template #default="{ row }">{{ validText(row.valid_to) }}</template>
        </el-table-column>
        <el-table-column label="状态" width="95">
          <template #default="{ row }">
            <el-tag size="small" effect="light" :type="statusType(row.status)">{{ statusLabels[row.status] || row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="切片" width="75">
          <template #default="{ row }">{{ row.chunk_count }}</template>
        </el-table-column>
        <el-table-column label="部门" width="110" show-overflow-tooltip>
          <template #default="{ row }">{{ row.department || '—' }}</template>
        </el-table-column>
        <el-table-column label="密级" width="85">
          <template #default="{ row }">
            <el-tag size="small" effect="light" :type="levelType(row.security_level)">{{ row.security_level }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="标签" min-width="150" show-overflow-tooltip>
          <template #default="{ row }">{{ (row.tags || []).join(', ') || '—' }}</template>
        </el-table-column>
        <el-table-column label="上传人" width="90" show-overflow-tooltip>
          <template #default="{ row }">{{ row.uploader || '—' }}</template>
        </el-table-column>
        <el-table-column label="更新时间" width="150">
          <template #default="{ row }">{{ String(row.updated_at).replace('T', ' ').slice(0, 19) }}</template>
        </el-table-column>
        <el-table-column label="权限" width="85" fixed="right" v-if="auth.hasResource('manage')"><template #default="{row}">
          <el-button v-if="auth.can('manage',row.kb_id) && row.source_type!=='connector'" link type="primary" @click="editPolicy(row)">设置</el-button>
        </template></el-table-column>
        <el-table-column label="操作" fixed="right" width="250">
          <template #default="{ row }">
            <el-button link type="primary" @click="preview?.open(row.id, row.title)">预览</el-button>
            <el-button link type="primary" @click="preview?.download(row.id, row.title)">下载</el-button>
            <el-button link type="primary" @click="showVersions(row)">版本</el-button>
            <el-button v-if="!row.requires_review && row.status === 'ready' && auth.can('edit', row.kb_id)" link @click="changeStatus(row, 'inactive')">停用</el-button>
            <el-button v-if="!row.requires_review && row.status === 'inactive' && auth.can('manage', row.kb_id)" link @click="changeStatus(row, 'ready')">启用</el-button>
            <router-link v-if="row.requires_review && auth.can('manage', row.kb_id)" to="/overview/workbench/review">修订审核</router-link>
            <el-button v-if="!row.requires_review && auth.can('manage', row.kb_id)" link type="danger" @click="changeStatus(row, 'deleted')">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <DocumentPreview ref="preview" />
      <el-dialog v-model="versionOpen" title="文档版本" width="min(760px,95vw)" destroy-on-close>
        <div class="filters">
          <strong>{{ versionDoc?.title }}</strong>
          <el-button link type="primary" :disabled="versionsLoading || uploading" @click="versionDoc && showVersions(versionDoc)">刷新版本</el-button>
        </div>
        <el-table v-loading="versionsLoading" :data="versions" max-height="340">
          <el-table-column prop="version" label="版本" width="90" />
          <el-table-column prop="title" label="文件名" min-width="140" show-overflow-tooltip />
          <el-table-column label="上传日期" width="120"><template #default="{ row }">{{ row.created_at.slice(0,10) }}</template></el-table-column>
          <el-table-column label="状态" width="100"><template #default="{ row }">{{ statusLabels[row.status] || row.status }}</template></el-table-column>
          <el-table-column label="操作" width="170"><template #default="{ row }">
            <el-button link type="primary" @click="preview?.download(row.id, row.title)">下载</el-button>
            <el-button v-if="!row.requires_review && row.status === 'inactive' && row.source_type === 'upload' && auth.can('manage',row.kb_id)" link type="primary" :disabled="versionPending" @click="changeStatus(row, 'ready')">恢复此版</el-button>
          </template></el-table-column>
        </el-table>
        <p v-if="versionDoc?.source_type === 'connector'">连接器文档请在来源目录更新后重新同步。</p>
        <p v-else-if="versionPending">新版正在处理，完成后请刷新。处理失败不会替换原生效版本。</p>
        <template v-else-if="activeVersion && auth.can('manage', activeVersion.kb_id) && auth.can('edit', activeVersion.kb_id)">
          <p>新版继承当前版本的密级、访问名单和有效期，{{ activeVersion.requires_review ? '审核发布后生效' : '入库成功后自动切换' }}。</p>
          <div class="filters">
            <el-input v-model="versionLabel" maxlength="32" placeholder="新版本号，如 V2.0" style="width: 175px" />
            <input ref="fileInput" type="file" aria-label="选择新版文件" @change="pickVersion" />
            <el-button type="primary" :loading="uploading" :disabled="!file || !versionLabel.trim()" @click="uploadVersion">上传新版</el-button>
          </div>
        </template>
      </el-dialog>
      <el-dialog v-model="policy.visible" title="文档权限" width="min(500px,95vw)">
        <p>{{policy.title}}</p><el-form label-position="top">
          <el-form-item label="密级"><el-select v-model="policy.level"><el-option v-for="s in auth.user.value?.securityLevels" :key="s" :value="s" :label="s"/></el-select></el-form-item>
          <el-form-item label="可见名单（留空恢复继承知识库权限）"><el-select v-model="policy.keys" multiple filterable placeholder="继承知识库"><el-option v-for="o in options" :key="o.value" v-bind="o"/></el-select></el-form-item>
          <small>名单只会收窄权限，请保留自己的访问资格。</small>
        </el-form><template #footer><el-button @click="policy.visible=false">取消</el-button><el-button type="primary" :loading="policy.saving" @click="savePolicy">保存</el-button></template>
      </el-dialog>

      <div class="pager">
        <el-pagination background layout="total, prev, pager, next" :total="total"
          v-model:current-page="page" :page-size="size" @current-change="onPage" />
      </div>
      <div v-if="!rows.length && !loading" class="empty">没有符合条件的文档</div>
    </el-card>
  </div>
</template>

<style scoped>
.stats-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 12px; margin-bottom: 16px; }
.stat-item { border: 1px solid var(--el-border-color-light); border-radius: 8px; padding: 12px 14px; background: var(--el-bg-color); display: flex; flex-direction: column; gap: 6px; }
.stat-item span { font-size: 12px; color: var(--el-text-color-secondary); }
.stat-item strong { font-size: 20px; font-weight: 500; }
.filters { display: flex; gap: 10px; margin-bottom: 14px; flex-wrap: wrap; }
.pager { display: flex; justify-content: flex-end; margin-top: 14px; }
.empty { color: var(--el-text-color-placeholder); font-size: 13px; padding: 16px 0; text-align: center; }
.ok { color: var(--el-color-success); }
.warn { color: var(--el-color-warning); }
.bad { color: var(--el-color-danger); }
</style>

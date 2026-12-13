<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { modelsApi } from '@/api'
import type { ModelChange, ModelInstance, ModelProvider, ModelRoute } from '@/api/types'

const loading = ref(false)
const providers = ref<ModelProvider[]>([])
const instances = ref<ModelInstance[]>([])
const routes = ref<ModelRoute[]>([])
const changes = ref<ModelChange[]>([])
const testing = ref<Record<string, boolean>>({})
const testResults = ref<Record<string, { ok: boolean; text: string }>>({})

const llmInstances = computed(() => instances.value.filter(i => i.capability === 'llm' && i.status === 'active'))
const kindLabel = (kind?: string) => (kind === 'local' ? '本地' : '远程')
const instanceKind = (id?: string | null) =>
  instances.value.find(i => i.id === id)?.provider_kind || 'remote'
/** 下拉里必须一眼看出是本地还是远程，否则用户分不清自己切到了哪一侧 */
const optionLabel = (i: ModelInstance) => `【${kindLabel(i.provider_kind)}】${i.name} · ${i.model_id}`

const instanceFilter = ref<'all' | 'remote' | 'local'>('all')
const filteredInstances = computed(() => {
  if (instanceFilter.value === 'all') return instances.value
  return instances.value.filter(i => (i.provider_kind || 'remote') === instanceFilter.value)
})

const summary = computed(() => ({
  remoteProviders: providers.value.filter(p => p.kind === 'remote').length,
  localProviders: providers.value.filter(p => p.kind === 'local').length,
  instances: llmInstances.value.length,
  routed: routes.value.filter(r => r.instance_id).length,
  total: routes.value.length,
}))

async function loadAll() {
  loading.value = true
  try {
    const [p, i, r, c] = await Promise.all([
      modelsApi.providers(), modelsApi.instances('llm'), modelsApi.routes(), modelsApi.changes(15),
    ])
    providers.value = p
    instances.value = i
    routes.value = r
    changes.value = c
    syncDraft()
  } catch (e: any) {
    ElMessage.error(`加载模型配置失败：${e?.message || '未知错误'}`)
  } finally {
    loading.value = false
  }
}

/* ---------- 场景路由 ---------- */

const routeDraft = reactive<Record<string, { primary: string; fallback: string }>>({})

function syncDraft() {
  routes.value.forEach(r => {
    // 模板直接绑定 routeDraft[r.scene].primary，必须保证每个场景都有草稿对象
    routeDraft[r.scene] = {
      primary: r.instance_id || '',
      fallback: r.fallback_instance_id || '',
    }
  })
}

async function saveRoute(scene: string) {
  const draft = routeDraft[scene]
  if (draft.primary && draft.primary === draft.fallback) {
    ElMessage.warning('主用与降级不能是同一个实例')
    return
  }
  try {
    await modelsApi.setRoute({
      scene,
      instance_id: draft.primary || null,
      fallback_instance_id: draft.fallback || null,
    })
    ElMessage.success('已切换，立即生效')
    await loadAll()
  } catch (e: any) {
    ElMessage.error(`切换失败：${e?.message || '未知错误'}`)
  }
}

/* ---------- 提供方 ---------- */

const providerDialog = ref(false)
const providerForm = reactive({
  id: '', name: '', kind: 'remote' as 'remote' | 'local', base_url: '',
  api_key_env: '', api_key: '', timeout: 60, remark: '',
})
const editingProvider = ref(false)

function openProvider(row?: ModelProvider) {
  editingProvider.value = !!row
  Object.assign(providerForm, row ? {
    id: row.id, name: row.name, kind: row.kind, base_url: row.base_url,
    api_key_env: row.api_key_env || '', api_key: '', timeout: row.timeout, remark: row.remark || '',
  } : { id: '', name: '', kind: 'remote', base_url: '', api_key_env: '', api_key: '', timeout: 60, remark: '' })
  providerDialog.value = true
}

async function submitProvider() {
  if (!providerForm.name || !providerForm.base_url) {
    ElMessage.warning('请填写名称与接口地址')
    return
  }
  const body: any = {
    name: providerForm.name, kind: providerForm.kind, base_url: providerForm.base_url,
    api_key_env: providerForm.api_key_env || null, timeout: providerForm.timeout,
    remark: providerForm.remark || null,
  }
  if (providerForm.api_key) body.api_key = providerForm.api_key
  try {
    if (editingProvider.value) await modelsApi.updateProvider(providerForm.id, body)
    else await modelsApi.createProvider(body)
    providerDialog.value = false
    ElMessage.success('已保存')
    await loadAll()
  } catch (e: any) {
    ElMessage.error(`保存失败：${e?.message || '未知错误'}`)
  }
}

async function removeProvider(row: ModelProvider) {
  await ElMessageBox.confirm(`确定删除提供方「${row.name}」？`, '删除确认', { type: 'warning' })
  try {
    await modelsApi.deleteProvider(row.id)
    ElMessage.success('已删除')
    await loadAll()
  } catch (e: any) {
    ElMessage.error(e?.message || '删除失败')
  }
}

/* ---------- 实例 ---------- */

const instanceDialog = ref(false)
const editingInstance = ref(false)
const instanceForm = reactive({
  id: '', kind: '' as '' | 'remote' | 'local', provider_id: '', name: '', model_id: '',
  max_tokens: 1200, temperature: 0.1, remark: '',
})

/** 按部署方式过滤提供方：先选本地还是远程，再选端点，避免默认落到远程 */
const providerOptions = computed(() =>
  providers.value.filter(p => p.kind === instanceForm.kind))
const providerMismatch = computed(() =>
  !!instanceForm.provider_id &&
  (providers.value.find(p => p.id === instanceForm.provider_id)?.kind || 'remote') !== instanceForm.kind)

function openInstance(row?: ModelInstance) {
  editingInstance.value = !!row
  Object.assign(instanceForm, row ? {
    id: row.id, kind: row.provider_kind || 'remote', provider_id: row.provider_id,
    name: row.name, model_id: row.model_id,
    max_tokens: row.max_tokens, temperature: row.temperature, remark: row.remark || '',
  } : {
    // 新建必须显式选择部署方式与提供方，不做任何默认
    id: '', kind: '', provider_id: '', name: '', model_id: '',
    max_tokens: 1200, temperature: 0.1, remark: '',
  })
  instanceDialog.value = true
}

function onKindChange() {
  if (providerMismatch.value) instanceForm.provider_id = ''
}

async function submitInstance() {
  if (!instanceForm.kind) {
    ElMessage.warning('请先选择部署方式：本地推理或远程 API')
    return
  }
  if (!instanceForm.provider_id || !instanceForm.name || !instanceForm.model_id) {
    ElMessage.warning('请选择提供方并填写名称与模型标识')
    return
  }
  const body = {
    kind: instanceForm.kind,
    provider_id: instanceForm.provider_id, name: instanceForm.name, model_id: instanceForm.model_id,
    max_tokens: instanceForm.max_tokens, temperature: instanceForm.temperature,
    remark: instanceForm.remark || null,
  }
  try {
    if (editingInstance.value) await modelsApi.updateInstance(instanceForm.id, body)
    else await modelsApi.createInstance(body)
    instanceDialog.value = false
    ElMessage.success('已保存')
    await loadAll()
  } catch (e: any) {
    ElMessage.error(`保存失败：${e?.message || '未知错误'}`)
  }
}

async function removeInstance(row: ModelInstance) {
  await ElMessageBox.confirm(`确定删除实例「${row.name}」？`, '删除确认', { type: 'warning' })
  try {
    await modelsApi.deleteInstance(row.id)
    ElMessage.success('已删除')
    await loadAll()
  } catch (e: any) {
    ElMessage.error(e?.message || '删除失败')
  }
}

async function testInstance(row: ModelInstance) {
  testing.value[row.id] = true
  try {
    const result = await modelsApi.testInstance(row.id)
    testResults.value[row.id] = {
      ok: result.ok,
      text: result.ok ? `连通正常 · ${result.latency_ms}ms` : `不可用 · ${result.message}`,
    }
    ElMessage[result.ok ? 'success' : 'warning'](testResults.value[row.id].text)
    await loadAll()
  } catch (e: any) {
    testResults.value[row.id] = { ok: false, text: e?.message || '测试失败' }
  } finally {
    testing.value[row.id] = false
  }
}

onMounted(async () => {
  await loadAll()
  syncDraft()
})
</script>

<template>
  <div class="page" v-loading="loading">
    <div class="page-heading">
      <div>
        <h1>大模型接入</h1>
        <p>按场景切换主用与降级模型，切换后立即生效、无需重启；密钥只存环境变量名或加密密文。</p>
      </div>
      <el-button type="primary" @click="loadAll">刷新</el-button>
    </div>

    <div class="summary-bar">
      <div class="summary-item remote">
        <span class="summary-label">远程端点</span>
        <span class="summary-value">{{ summary.remoteProviders }}</span>
      </div>
      <div class="summary-item local">
        <span class="summary-label">本地端点</span>
        <span class="summary-value">{{ summary.localProviders }}</span>
      </div>
      <div class="summary-item">
        <span class="summary-label">可用实例</span>
        <span class="summary-value">{{ summary.instances }}</span>
      </div>
      <div class="summary-item">
        <span class="summary-label">已指定场景</span>
        <span class="summary-value">{{ summary.routed }} / {{ summary.total }}</span>
      </div>
    </div>

    <el-card class="section-card" shadow="never">
      <template #header>
        <div class="card-head">
          <span class="section-title">场景路由</span>
          <span class="card-tip">每个场景先走主用，不可用时自动降级；不指定则回落环境变量</span>
        </div>
      </template>
      <div class="route-grid">
        <div v-for="r in routes" :key="r.scene" class="route-card">
          <div class="route-head">
            <span class="route-name">{{ r.scene_label }}</span>
            <el-tag size="small" effect="light" :type="r.instance_id ? 'success' : 'info'">
              {{ r.instance_id ? '已指定' : '回落环境变量' }}
            </el-tag>
          </div>
          <div class="route-field">
            <label>主用</label>
            <el-select v-model="routeDraft[r.scene].primary" clearable placeholder="不指定则用环境变量" style="width:100%">
              <el-option v-for="i in llmInstances" :key="i.id" :label="optionLabel(i)" :value="i.id" />
            </el-select>
            <el-tag v-if="routeDraft[r.scene].primary" size="small" effect="plain"
              :type="instanceKind(routeDraft[r.scene].primary) === 'local' ? 'success' : 'primary'">
              {{ kindLabel(instanceKind(routeDraft[r.scene].primary)) }}
            </el-tag>
          </div>
          <div class="route-field">
            <label>降级</label>
            <el-select v-model="routeDraft[r.scene].fallback" clearable placeholder="主用不可用时使用" style="width:100%">
              <el-option v-for="i in llmInstances" :key="i.id" :label="optionLabel(i)" :value="i.id" />
            </el-select>
            <el-tag v-if="routeDraft[r.scene].fallback" size="small" effect="plain"
              :type="instanceKind(routeDraft[r.scene].fallback) === 'local' ? 'success' : 'primary'">
              {{ kindLabel(instanceKind(routeDraft[r.scene].fallback)) }}
            </el-tag>
          </div>
          <div class="route-foot">
            <span v-if="r.effective_model" class="route-effective">当前生效：{{ r.effective_model }}</span>
            <span v-else-if="r.updated_by" class="route-effective">最近修改：{{ r.updated_by }}</span>
            <el-button size="small" type="primary" @click="saveRoute(r.scene)">保存切换</el-button>
          </div>
        </div>
      </div>
    </el-card>

    <el-card class="section-card" shadow="never">
      <template #header>
        <div class="card-head">
          <span class="section-title">模型实例</span>
          <div class="card-actions">
            <el-radio-group v-model="instanceFilter" size="small">
              <el-radio-button value="all">全部</el-radio-button>
              <el-radio-button value="remote">远程</el-radio-button>
              <el-radio-button value="local">本地</el-radio-button>
            </el-radio-group>
            <el-button size="small" type="primary" @click="openInstance()">新增实例</el-button>
          </div>
        </div>
      </template>
      <el-table :data="filteredInstances" size="small" border>
        <el-table-column label="部署" width="80">
          <template #default="{ row }">
            <el-tag size="small" effect="light" :type="row.provider_kind === 'local' ? 'success' : 'primary'">
              {{ kindLabel(row.provider_kind) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="名称" min-width="170" show-overflow-tooltip>
          <template #default="{ row }">{{ row.name }}</template>
        </el-table-column>
        <el-table-column label="模型标识" min-width="150" show-overflow-tooltip>
          <template #default="{ row }"><span class="mono">{{ row.model_id }}</span></template>
        </el-table-column>
        <el-table-column label="提供方" min-width="150" show-overflow-tooltip>
          <template #default="{ row }">{{ row.provider_name }}</template>
        </el-table-column>
        <el-table-column label="上限 / 温度" width="120">
          <template #default="{ row }">{{ row.max_tokens }} / {{ row.temperature }}</template>
        </el-table-column>
        <el-table-column label="连通性" min-width="180">
          <template #default="{ row }">
            <span v-if="testResults[row.id]" :class="testResults[row.id].ok ? 'ok' : 'bad'">
              {{ testResults[row.id].text }}
            </span>
            <span v-else class="muted">未测试</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="190" align="center">
          <template #default="{ row }">
            <el-button link type="primary" size="small" :loading="testing[row.id]" @click="testInstance(row)">测试</el-button>
            <el-button link type="primary" size="small" @click="openInstance(row)">编辑</el-button>
            <el-button link type="danger" size="small" @click="removeInstance(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-card class="section-card" shadow="never">
      <template #header>
        <div class="card-head">
          <span class="section-title">提供方</span>
          <el-button size="small" type="primary" @click="openProvider()">新增提供方</el-button>
        </div>
      </template>
      <el-table :data="providers" size="small" border>
        <el-table-column label="名称" min-width="160" show-overflow-tooltip>
          <template #default="{ row }">{{ row.name }}</template>
        </el-table-column>
        <el-table-column label="方式" width="90">
          <template #default="{ row }">
            <el-tag size="small" effect="light" :type="row.kind === 'local' ? 'success' : 'primary'">
              {{ row.kind === 'local' ? '本地推理' : '远程 API' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="接口地址" min-width="260" show-overflow-tooltip>
          <template #default="{ row }"><span class="mono">{{ row.base_url }}</span></template>
        </el-table-column>
        <el-table-column label="密钥" min-width="150" show-overflow-tooltip>
          <template #default="{ row }">
            <span v-if="row.api_key_env" class="mono">{{ row.api_key_env }}</span>
            <span v-else-if="row.has_key" class="muted">已加密入库</span>
            <span v-else class="muted">无密钥</span>
          </template>
        </el-table-column>
        <el-table-column label="超时" width="80">
          <template #default="{ row }">{{ row.timeout }}s</template>
        </el-table-column>
        <el-table-column label="操作" width="130" align="center">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="openProvider(row)">编辑</el-button>
            <el-button link type="danger" size="small" @click="removeProvider(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-card class="section-card" shadow="never">
      <template #header><span class="section-title">变更记录</span></template>
      <el-table :data="changes" size="small" border max-height="300">
        <el-table-column label="时间" width="170">
          <template #default="{ row }">{{ String(row.created_at).replace('T', ' ').slice(0, 19) }}</template>
        </el-table-column>
        <el-table-column label="动作" width="90">
          <template #default="{ row }">{{ row.action }}</template>
        </el-table-column>
        <el-table-column label="对象" width="100">
          <template #default="{ row }">{{ row.target }}</template>
        </el-table-column>
        <el-table-column label="场景" width="110">
          <template #default="{ row }">{{ row.scene_label || '—' }}</template>
        </el-table-column>
        <el-table-column label="操作人" width="100">
          <template #default="{ row }">{{ row.operator || '—' }}</template>
        </el-table-column>
        <el-table-column label="详情" min-width="220" show-overflow-tooltip>
          <template #default="{ row }"><span class="mono">{{ JSON.stringify(row.detail) }}</span></template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="providerDialog" :title="editingProvider ? '编辑提供方' : '新增提供方'" width="560px">
      <el-form label-width="110px">
        <el-form-item label="名称"><el-input v-model="providerForm.name" placeholder="如：阿里云百炼" /></el-form-item>
        <el-form-item label="接入方式">
          <el-radio-group v-model="providerForm.kind">
            <el-radio value="remote">远程 API</el-radio>
            <el-radio value="local">本地推理</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="接口地址">
          <el-input v-model="providerForm.base_url" placeholder="OpenAI 兼容根地址，如 http://127.0.0.1:11434/v1" />
        </el-form-item>
        <el-form-item label="密钥环境变量">
          <el-input v-model="providerForm.api_key_env" placeholder="只存变量名，如 KNOWSEA_LLM_API_KEY" />
        </el-form-item>
        <el-form-item label="或直接填密钥">
          <el-input v-model="providerForm.api_key" type="password" show-password placeholder="填写后加密入库，留空表示不改" />
        </el-form-item>
        <el-form-item label="超时（秒）"><el-input-number v-model="providerForm.timeout" :min="1" :max="600" /></el-form-item>
        <el-form-item label="备注"><el-input v-model="providerForm.remark" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="providerDialog = false">取消</el-button>
        <el-button type="primary" @click="submitProvider">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="instanceDialog" :title="editingInstance ? '编辑实例' : '新增实例'" width="520px">
      <el-form label-width="110px">
        <el-form-item label="部署方式">
          <el-radio-group v-model="instanceForm.kind" @change="onKindChange">
            <el-radio-button value="remote">远程 API</el-radio-button>
            <el-radio-button value="local">本地推理</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="提供方">
          <el-select v-model="instanceForm.provider_id" style="width:100%"
            :placeholder="instanceForm.kind ? '请选择提供方' : '请先选择部署方式'"
            :disabled="!instanceForm.kind">
            <el-option v-for="p in providerOptions" :key="p.id" :label="p.name" :value="p.id" />
          </el-select>
        </el-form-item>
        <el-alert v-if="instanceForm.kind && !providerOptions.length" type="warning" :closable="false"
          :title="`还没有${instanceForm.kind === 'local' ? '本地推理' : '远程 API'}类型的提供方`"
          description="请先在下方「提供方」中新增对应类型的端点。" />
        <el-alert v-if="providerMismatch" type="error" :closable="false"
          title="所选提供方与部署方式不一致，请重新选择" />
        <el-form-item label="显示名称"><el-input v-model="instanceForm.name" placeholder="如：qwen-plus（生产）" /></el-form-item>
        <el-form-item label="模型标识"><el-input v-model="instanceForm.model_id" placeholder="接口实际使用的 model 值" /></el-form-item>
        <el-form-item label="生成上限"><el-input-number v-model="instanceForm.max_tokens" :min="1" :max="32000" /></el-form-item>
        <el-form-item label="温度"><el-input-number v-model="instanceForm.temperature" :min="0" :max="2" :step="0.1" /></el-form-item>
        <el-form-item label="备注"><el-input v-model="instanceForm.remark" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="instanceDialog = false">取消</el-button>
        <el-button type="primary" @click="submitInstance">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.summary-bar { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; margin-bottom: 16px; }
.summary-item { border: 1px solid var(--el-border-color-light); border-radius: 8px; padding: 12px 14px; background: var(--el-bg-color); display: flex; justify-content: space-between; align-items: center; }
.summary-item.remote { border-left: 3px solid var(--el-color-primary); }
.summary-item.local { border-left: 3px solid var(--el-color-success); }
.summary-label { font-size: 12px; color: var(--el-text-color-secondary); }
.summary-value { font-size: 20px; font-weight: 500; }
.card-tip { font-size: 12px; color: var(--el-text-color-secondary); }
.card-actions { display: flex; align-items: center; gap: 10px; }
.route-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 14px; }
.route-card { border: 1px solid var(--el-border-color-light); border-radius: 8px; padding: 14px; background: var(--el-bg-color); }
.route-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; }
.route-name { font-size: 14px; font-weight: 500; }
.route-field { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
.route-field label { width: 36px; font-size: 12px; color: var(--el-text-color-secondary); }
.route-foot { display: flex; justify-content: space-between; align-items: center; margin-top: 10px; }
.route-effective { font-size: 12px; color: var(--el-text-color-secondary); }
.card-head { display: flex; justify-content: space-between; align-items: center; }
.ok { color: var(--el-color-success); font-size: 12px; }
.bad { color: var(--el-color-danger); font-size: 12px; }
.muted { color: var(--el-text-color-placeholder); font-size: 12px; }
.mono { font-family: var(--el-font-family-monospace, monospace); font-size: 12px; }
</style>

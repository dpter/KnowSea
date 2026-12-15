<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { auth } from '@/stores/auth'
import { modelsApi, vectorApi } from '@/api'
import type { InferenceResult, RetrievalModelKind, RuntimeModel } from '@/api/types'

const props = defineProps<{ kind: RetrievalModelKind }>()
const embedding = computed(() => props.kind === 'embedding')
const states = { configured: '本地档案', unloaded: '尚未加载', loaded: '已加载', unavailable: '加载失败', disabled: '部署已关闭', sidecar: '外部进程适配器' }
const model = ref<RuntimeModel>()
const batch = ref(1)
const enabled = ref(true)
const query = ref('如何申请年假？')
const passages = ref('工作满一年后，可在考勤系统提交休假申请。\n差旅费用需在返程后一个月内报销。')
const candidates = computed(() => passages.value.split('\n').map(t => t.trim()).filter(Boolean))
const result = ref<InferenceResult>()
const ranking = ref<{ text: string; score: number }[]>([])
const busy = ref(false)
const testing = ref(false)

const selected = ref('')
const adding = ref(false)
const draft = ref({ name: '', folder: '', dimension: 1024 })
const candidate = computed(() => model.value?.profiles.find(p => p.id === selected.value))
async function addProfile() {
  const { name, folder, dimension } = draft.value
  if (!name.trim() || !folder.trim() || (embedding.value && !dimension)) return ElMessage.warning('请完整填写档案')
  busy.value = true
  try {
    const item = await modelsApi.createProfile(props.kind, { name: name.trim(), folder: folder.trim(), dimension: embedding.value ? dimension : undefined })
    adding.value = false
    await load()
    selected.value = item.id
  } catch (e: any) { ElMessage.error(e.message) }
  finally { busy.value = false }
}
async function change(remove = false) {
  const id = selected.value
  if (!id || id === model.value?.profile) return
  const text = remove ? '只移除档案，不删除本地文件。' : embedding.value
    ? '将为所有知识库重建索引，即使维度一致也不会复用旧向量。仅校验成功后切换。'
    : '将运行实际推理，校验通过后切换全局重排模型。'
  if (!await ElMessageBox.confirm(text, candidate.value?.name || '确认操作').then(() => true, () => false)) return
  busy.value = true
  try {
    if (remove) await modelsApi.deleteProfile(props.kind, id)
    else if (embedding.value) await vectorApi.rebuild({ profile: id })
    else await modelsApi.activateRank(id)
    ElMessage.success(remove ? '已移除' : embedding.value ? '已提交，请在向量库管理中查看进度' : '已切换重排模型')
    await load()
  } catch (e: any) { ElMessage.error(e.message) }
  finally { busy.value = false }
}
function apply(data: RuntimeModel) {
  model.value = data
  selected.value = data.profile
  batch.value = data.batch_size
  enabled.value = data.enabled
  result.value = undefined
}
async function load() {
  busy.value = true
  try { apply(await modelsApi.runtime(props.kind)) }
  catch (e: any) { ElMessage.error(e.message) }
  finally { busy.value = false }
}
async function save() {
  if (!Number.isInteger(batch.value) || batch.value < 1) return ElMessage.warning('请设置正整数批次')
  busy.value = true
  try {
    apply(await modelsApi.tune(props.kind, { batch_size: batch.value, enabled: enabled.value }))
    ElMessage.success('已保存，后续任务将使用新策略')
  } catch (e: any) { ElMessage.error(e.message) }
  finally { busy.value = false }
}
async function infer() {
  if (testing.value || !query.value.trim()) return
  const texts = embedding.value ? [] : candidates.value
  if (!embedding.value && (!texts.length || texts.length > 8 || texts.some(t => t.length > 2000))) {
    return ElMessage.warning('请提供 1～8 条候选文本，每条不超过 2000 字')
  }
  testing.value = true
  result.value = undefined
  try {
    const data = await modelsApi.infer(props.kind, { query: query.value.trim(), passages: texts, profile: selected.value })
    result.value = data
    ranking.value = (data.scores || []).map((score, i) => ({ score, text: texts[i] })).sort((a, b) => b.score - a.score)
    model.value = await modelsApi.runtime(props.kind)
  } catch (e: any) { ElMessage.error(e.message) }
  finally { testing.value = false }
}
onMounted(load)
</script>

<template>
  <div class="page" v-loading="busy">
    <div class="page-heading">
      <div>
        <h1>{{ embedding ? 'Embedding 向量模型' : '重排模型' }}</h1>
        <p>{{ embedding ? '文档入库与查询使用相同的向量空间。' : '对召回候选进行相关性打分，再按得分排序。' }}加载状态只反映当前服务进程，请通过推理测试确认输出。</p>
      </div>
      <el-button :disabled="testing" @click="load">刷新</el-button>
    </div>
    <template v-if="model">
      <el-card shadow="never" class="section-card">
        <template #header><span class="section-title">{{ model.model }}</span>
          <el-tag class="state" :type="model.state === 'unavailable' ? 'danger' : 'info'">{{ states[model.state] }}</el-tag>
        </template>
        <el-descriptions :column="3">
          <el-descriptions-item label="配置设备">{{ model.device }}</el-descriptions-item>
          <el-descriptions-item v-if="embedding" label="配置维度">{{ model.dimension }}</el-descriptions-item>
          <el-descriptions-item v-if="embedding" label="检索后端">{{ model.vector_store }}{{ model.vector_store === 'milvus' && model.hybrid ? ' · 混合检索' : '' }}</el-descriptions-item>
          <el-descriptions-item v-else label="全局重排">{{ model.enabled ? '开启' : '关闭' }}</el-descriptions-item>
          <el-descriptions-item label="当前批次">{{ model.batch_size }}</el-descriptions-item>
          <el-descriptions-item v-if="model.updated_at" label="最后配置">{{ model.updated_by }} · {{ new Date(model.updated_at).toLocaleString() }}</el-descriptions-item>
        </el-descriptions>
        <el-alert :closable="false" type="info" :title="embedding
          ? '批次作用于文档入库和 Milvus 索引重建。更换模型必须重建索引，校验通过前仍使用原集合。'
          : '全局关闭后所有知识库都跳过重排；开启时仍遵循各知识库的检索策略。部署关闭时无法在线启用。'" />
        <div class="controls">
          <label>每批条数 <el-input-number v-model="batch" :min="1" :max="embedding ? 32 : 128" :precision="0" /></label>
          <label v-if="!embedding">启用重排 <el-switch v-model="enabled" :disabled="model.state === 'disabled'" /></label>
          <el-button type="primary" :disabled="testing || (batch === model.batch_size && enabled === model.enabled)" @click="save">保存全局策略</el-button>
        </div>
      </el-card>
      <el-card shadow="never" class="section-card">
        <template #header><span class="section-title">模型档案与推理测试</span></template>
        <div class="controls" style="margin:0 0 18px">
          <el-select v-model="selected" style="width:280px" :disabled="testing" @change="result = undefined">
            <el-option v-for="p in model.profiles" :key="p.id" :value="p.id" :label="`${p.name}${p.dimension ? ` · ${p.dimension} 维` : ''}${p.id === model.profile ? '（当前）' : ''}`" />
          </el-select>
          <el-button :disabled="testing" @click="draft = { name: '', folder: '', dimension: model.dimension || 1024 }; adding = true">新增档案</el-button>
          <el-button v-if="selected !== model.profile && selected !== 'default'" :disabled="testing" link type="danger" @click="change(true)">移除</el-button>
          <el-button v-if="selected !== model.profile" type="primary" :disabled="testing || !model.enabled || (embedding && (!auth.can('vectors') || model.vector_store !== 'milvus'))" @click="change()">{{ embedding ? '重建并切换' : '校验并切换' }}</el-button>
          <router-link v-if="embedding && auth.can('vectors')" to="/model/models/vectorstore">查看重建记录</router-link>
        </div>
        <el-alert v-if="embedding && selected !== model.profile" :closable="false" type="info" title="切换需要向量库管理权限和 Milvus 后端。推理测试只检查候选模型，不改变当前索引。" />
        <el-dialog v-model="adding" title="新增本地模型档案" width="min(470px, 95vw)">
          <el-form label-position="top">
            <el-form-item label="显示名称"><el-input v-model="draft.name" maxlength="80" /></el-form-item>
            <el-form-item label="RETRIEVAL_MODELS_ROOT 下的预置子目录名"><el-input v-model="draft.folder" maxlength="120" :placeholder="embedding ? 'bge-m3-v2' : 'bge-reranker-v2-m3'" /></el-form-item>
            <el-form-item v-if="embedding" label="稠密向量维度"><el-input-number v-model="draft.dimension" :min="2" :max="32768" :precision="0" /></el-form-item>
            仅支持本地预置的 {{ embedding ? 'BGE-M3 兼容' : 'FlagReranker 兼容' }} 权重，不会自动下载。新增后请先运行测试。
          </el-form>
          <template #footer><el-button @click="adding=false">取消</el-button><el-button type="primary" :loading="busy" @click="addProfile">新增</el-button></template>
        </el-dialog>
        <el-form label-position="top" :disabled="testing">
          <el-form-item label="查询内容"><el-input v-model="query" maxlength="512" show-word-limit @input="result = undefined" /></el-form-item>
          <el-form-item v-if="!embedding" label="候选文本（每行一条，最多八条）">
            <el-input v-model="passages" type="textarea" :rows="4" @input="result = undefined" />
          </el-form-item>
          <el-button type="primary" plain :disabled="!model.enabled || !query.trim()" :loading="testing" @click="infer">运行测试</el-button>
        </el-form>
        <div v-if="result" class="result">
          <el-alert :closable="false" :type="result.ok ? 'success' : 'error'" :title="`${result.message} · ${result.latency_ms} ms`" />
          <p v-if="result.dimension !== undefined">实际维度 {{ result.dimension }} <span v-if="result.sparse_terms !== undefined"> · 稀疏项 {{ result.sparse_terms }}</span></p>
          <el-table v-if="ranking.length" :data="ranking" size="small">
            <el-table-column type="index" label="排名" width="70" />
            <el-table-column prop="text" label="候选文本" />
            <el-table-column label="相关性" width="120"><template #default="{ row }">{{ row.score.toFixed(4) }}</template></el-table-column>
          </el-table>
        </div>
      </el-card>
    </template>
  </div>
</template>

<style scoped>
.state { margin-left: 12px; }
.controls { display: flex; gap: 18px; align-items: center; flex-wrap: wrap; margin-top: 20px; }
.controls label { display: flex; align-items: center; gap: 10px; }
.section-card + .section-card, .result { margin-top: 18px; }
</style>

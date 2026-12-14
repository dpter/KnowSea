<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { evaluationApi, retrievalApi } from '@/api'
import { evaluationStatusText, isPendingEvaluation, useEvaluationRuns } from '@/composables/useEvaluationRuns'
import { auth } from '@/stores/auth'
import type {
  EvalRunItem, EvaluationSetItem, RetrievalConfigItem, RetrievalDepth, SearchResult,
} from '@/api/types'

const loading = ref(false)
const configs = ref<RetrievalConfigItem[]>([])
const options = ref<RetrievalDepth[]>([])
const sets = ref<EvaluationSetItem[]>([])
const { runs, refresh: loadRuns, track, pollingError } = useEvaluationRuns()
const hasPendingRun = computed(() => runs.value.some(isPendingEvaluation))

const kbId = ref('')
const canManage = computed(() => !!kbId.value && auth.can('manage', kbId.value))
const canEvaluate = computed(() => !!kbId.value && auth.can('evaluate', kbId.value))
const canPreview = computed(() => canManage.value && auth.can('read', kbId.value))
const draftDepth = ref<'fast' | 'standard' | 'deep'>('standard')
const previewQuery = ref('工单超时如何升级处理？')
const previewResult = ref<SearchResult | null>(null)
const previewing = ref(false)
let previewSeq = 0
const saving = ref(false)
const running = ref(false)

const current = computed(() => configs.value.find(c => c.kb_id === kbId.value))
const displayedOptions = computed(() => options.value.map(option =>
  current.value?.depth === option.depth ? current.value : option))
const selectedOption = computed(() => displayedOptions.value.find(o => o.depth === draftDepth.value))
// 跨库评测不代表当前库的配置效果，只匹配当前库专用的评测集。
const evalSet = computed(() => canEvaluate.value
  ? sets.value.find(s => s.kb_ids?.length === 1 && s.kb_ids[0] === kbId.value) : undefined)
const changed = computed(() => !!current.value && current.value.depth !== draftDepth.value)

async function load() {
  loading.value = true
  try {
    const [c, o, s] = await Promise.all([
      retrievalApi.configs(), retrievalApi.depthOptions(), auth.hasResource('evaluate') ? evaluationApi.listSets() : [],
    ])
    configs.value = c
    options.value = o
    sets.value = s
    if (!kbId.value && c.length) selectKb(c[0].kb_id)
  } catch (e: any) {
    ElMessage.error(`加载配置失败：${e?.message || '未知错误'}`)
  } finally {
    loading.value = false
  }
}

watch(() => evalSet.value?.id, async id => {
  try { await loadRuns(id || '') }
  catch (e: any) { ElMessage.error(`加载评测记录失败：${e?.message || '未知错误'}`) }
})

watch([kbId, draftDepth, previewQuery], () => {
  ++previewSeq
  previewing.value = false
  previewResult.value = null
}, { flush: 'sync' })

function selectKb(id: string) {
  kbId.value = id
  draftDepth.value = current.value?.depth || 'standard'
}

async function save() {
  if (!changed.value) { ElMessage.info('档位没有变化'); return }
  if (!canManage.value || saving.value) return
  const payload = { kb_id: kbId.value, depth: draftDepth.value }
  try {
    await ElMessageBox.confirm(
      `把「${current.value?.kb_name}」的检索策略切到「${selectedOption.value?.label}」？保存后立即可用。`,
      '保存检索策略', { type: 'warning' },
    )
  } catch { return }
  saving.value = true
  try {
    const saved = await retrievalApi.saveConfig(payload)
    const i = configs.value.findIndex(c => c.kb_id === saved.kb_id)
    if (i >= 0) configs.value[i] = saved
    ElMessage.success(`「${saved.kb_name}」已保存，立即生效`)
  } catch (e: any) {
    ElMessage.error(e?.message || '保存失败')
  } finally {
    saving.value = false
  }
}

async function preview() {
  if (!canPreview.value || previewing.value) return
  if (!previewQuery.value.trim()) { ElMessage.warning('请输入试搜问题'); return }
  const seq = ++previewSeq
  previewing.value = true
  previewResult.value = null
  try {
    const result = await retrievalApi.preview({
      kb_id: kbId.value, query: previewQuery.value, depth: draftDepth.value,
    })
    if (seq === previewSeq) previewResult.value = result
  } catch (e: any) {
    if (seq === previewSeq) ElMessage.error(e?.message || '试搜失败')
  } finally {
    if (seq === previewSeq) previewing.value = false
  }
}

async function runEval() {
  if (!evalSet.value) { ElMessage.warning('没有可用的评测集'); return }
  running.value = true
  try {
    const run = await evaluationApi.run(evalSet.value.id, { depth: draftDepth.value, evaluation_mode: 'retrieval' })
    track(run)
    ElMessage.success('评测已排队，可以离开此页')
  } catch (e: any) {
    ElMessage.error(e?.message || '提交评测失败')
  } finally {
    running.value = false
  }
}

function depthOf(run: EvalRunItem) {
  return String(run.config_snapshot?.effective?.depth || run.config_snapshot?.depth || '—')
}
function labelOf(depth: string) {
  return options.value.find(o => o.depth === depth)?.label || depth
}
function metric(v: number | null | undefined) { return v == null ? '—' : Number(v).toFixed(3) }

onMounted(load)
</script>

<template>
  <div class="page" v-loading="loading">
    <div class="page-heading">
      <div>
        <h1>检索配置</h1>
        <p>按知识库选检索深度，不用手填正则、TopK 和阈值；先试搜检查命中，再用评测集验证效果。</p>
      </div>
    </div>

    <el-alert type="info" :closable="false" show-icon
      title="为什么没有切分正则和相似度阈值？"
      description="这些参数由系统按档位管理，手动调它们的投入产出比很低。真正影响效果的是检索深度和评测反馈——试搜看命中、评测看指标。" />

    <el-card class="section-card" shadow="never">
      <template #header><span class="section-title">选择知识库</span></template>
      <div class="kb-row">
        <el-select :model-value="kbId" @update:model-value="selectKb" style="width: 260px">
          <el-option v-for="c in configs" :key="c.kb_id" :label="c.kb_name" :value="c.kb_id" />
        </el-select>
        <el-tag v-if="current" size="small" effect="light" :type="current.configured ? 'success' : 'info'">
          {{ current.configured ? '已配置' : '使用默认' }}
        </el-tag>
        <span v-if="current" class="muted">当前：{{ current.label }} · {{ current.top_k }} 条 / 召回 {{ current.recall_depth }} · {{ current.rerank_enabled ? '重排开' : '重排关' }}</span>
      </div>
    </el-card>

    <el-card class="section-card" shadow="never">
      <template #header><span class="section-title">检索深度</span></template>
      <div class="depth-grid">
        <div v-for="o in displayedOptions" :key="o.depth" class="depth-card"
          :class="{ active: draftDepth === o.depth }" @click="draftDepth = o.depth">
          <div class="depth-head">
            <span class="depth-name">{{ o.label }}</span>
            <el-tag v-if="current?.depth === o.depth" size="small" type="success" effect="light">当前</el-tag>
          </div>
          <p class="depth-desc">{{ o.description }}</p>
          <div class="depth-params">
            <span>返回 {{ o.top_k }} 条</span><span>召回 {{ o.recall_depth }} 条</span>
            <span>{{ o.rerank_enabled ? '重排开' : '重排关' }}</span><span>阈值 {{ o.threshold }}</span>
          </div>
        </div>
      </div>
      <div class="save-row">
        <el-button v-if="canManage" type="primary" :disabled="!changed" :loading="saving" @click="save">保存并生效</el-button>
        <span v-if="!canManage" class="muted">保存配置需要当前库的管理权限</span>
        <span v-else-if="changed" class="warn">有未保存的变更</span>
        <span v-else class="muted">与当前配置一致</span>
      </div>
    </el-card>

    <el-card v-if="canPreview" class="section-card" shadow="never">
      <template #header>
        <div class="card-head">
          <span class="section-title">试搜检查</span>
          <span class="card-tip">按草稿档位真实检索，不调大模型</span>
        </div>
      </template>
      <div class="preview-input">
        <el-input v-model="previewQuery" placeholder="输入一个问题看检索命中" @keyup.enter="preview" />
        <el-button type="primary" :disabled="!current" :loading="previewing" @click="preview">试搜</el-button>
      </div>
      <template v-if="previewResult">
        <div class="preview-meta">
          命中 {{ previewResult.total }} 条 · 耗时 {{ previewResult.took_ms }}ms ·
          通道：{{ (previewResult.routes || []).map(r => r.name).join(' / ') || '—' }} ·
          重排{{ previewResult.rerank_applied ? '已应用' : '未应用' }}
        </div>
        <div v-for="(c, i) in previewResult.chunks" :key="c.chunk_id" class="hit">
          <div class="hit-head">
            <span class="rank">{{ i + 1 }}</span>
            <span class="hit-title">{{ c.document_title }}</span>
            <span v-if="c.page_no" class="muted">P{{ c.page_no }}</span>
            <el-tag size="small" effect="plain" v-for="r in c.routes" :key="r">{{ r }}</el-tag>
          </div>
          <div class="hit-content">{{ c.content }}</div>
          <div v-if="c.retrieval_note" class="hit-note">检索说明：{{ c.retrieval_note }}</div>
        </div>
        <div v-if="!previewResult.chunks.length" class="empty">没有命中，试试换一个问题或更深的档位</div>
      </template>
      <div v-else class="empty">输入问题并点"试搜"，查看实际会进入答案的证据</div>
    </el-card>

    <el-card v-if="canEvaluate" class="section-card" shadow="never">
      <template #header>
        <div class="card-head">
          <span class="section-title">评测验证</span>
          <div class="card-actions">
            <span class="muted" v-if="evalSet">当前评测集：{{ evalSet.name }}</span>
            <span v-else class="muted">请先在评测中心创建只关联当前知识库的评测集</span>
            <el-button size="small" type="primary" :loading="running" :disabled="!evalSet || hasPendingRun" @click="runEval">用「{{ selectedOption?.label }}」档跑纯检索评测</el-button>
          </div>
        </div>
      </template>
      <el-alert v-if="pollingError" title="暂时无法查询进度，后台任务不受影响" type="warning" :closable="false" />
      <el-table :data="runs" size="small" border>
        <el-table-column label="状态" min-width="145">
          <template #default="{ row }"><span :title="row.error_message || ''">{{ evaluationStatusText(row) }}</span></template>
        </el-table-column>
        <el-table-column label="模式" width="100"><template #default="{ row }">{{ row.config_snapshot.evaluation_mode === 'retrieval' ? '纯检索' : row.config_snapshot.evaluation_mode === 'end_to_end' ? '端到端' : '历史评测' }}</template></el-table-column>
        <el-table-column label="时间" width="170">
          <template #default="{ row }">{{ String(row.created_at).replace('T', ' ').slice(0, 19) }}</template>
        </el-table-column>
        <el-table-column label="档位" width="100">
          <template #default="{ row }"><el-tag size="small" effect="light">{{ labelOf(depthOf(row)) }}</el-tag></template>
        </el-table-column>
        <el-table-column label="Recall@5" width="110">
          <template #default="{ row }">{{ metric(row.recall_at_5) }}</template>
        </el-table-column>
        <el-table-column label="MRR" width="90">
          <template #default="{ row }">{{ metric(row.mrr) }}</template>
        </el-table-column>
        <el-table-column label="命中率" width="100">
          <template #default="{ row }">{{ metric(row.hit_rate) }}</template>
        </el-table-column>
        <el-table-column label="忠实度" width="100">
          <template #default="{ row }">{{ metric(row.groundedness) }}</template>
        </el-table-column>
        <el-table-column label="拒答准确率" width="120">
          <template #default="{ row }">{{ metric(row.refusal_accuracy) }}</template>
        </el-table-column>
        <el-table-column label="有效来源标注 / 覆盖率" width="165">
          <template #default="{ row }">{{ row.metric_stats?.recall_at_5 ? `${row.metric_stats.recall_at_5.count} / ${metric(row.metric_stats.recall_at_5.coverage)}` : '—' }}</template>
        </el-table-column>
        <el-table-column label="用例数" width="90">
          <template #default="{ row }">{{ row.case_count }}</template>
        </el-table-column>
      </el-table>
      <div v-if="evalSet && !runs.length" class="empty">还没有评测结果。点右上角按钮跑一次，之后每次改档位都能对比指标。</div>
    </el-card>
  </div>
</template>

<style scoped>
.card-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
.card-actions { display: flex; align-items: center; gap: 12px; }
.card-tip { font-size: 12px; color: var(--el-text-color-secondary); }
.kb-row { display: flex; align-items: center; gap: 12px; }
.depth-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 14px; }
.depth-card { border: 1px solid var(--el-border-color-light); border-radius: 10px; padding: 14px; cursor: pointer; background: var(--el-bg-color); }
.depth-card.active { border-color: var(--el-color-primary); }
.depth-head { display: flex; justify-content: space-between; align-items: center; }
.depth-name { font-size: 14px; font-weight: 500; }
.depth-desc { font-size: 12px; color: var(--el-text-color-secondary); line-height: 1.6; min-height: 38px; }
.depth-params { display: flex; gap: 10px; flex-wrap: wrap; font-size: 12px; color: var(--el-text-color-secondary); }
.save-row { display: flex; align-items: center; gap: 12px; margin-top: 14px; }
.preview-input { display: flex; gap: 10px; margin-bottom: 12px; }
.preview-meta { font-size: 12px; color: var(--el-text-color-secondary); margin-bottom: 10px; }
.hit { border: 1px solid var(--el-border-color-lighter); border-radius: 8px; padding: 10px 12px; margin-bottom: 8px; }
.hit-head { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; margin-bottom: 6px; }
.rank { font-size: 12px; color: var(--el-text-color-secondary); }
.hit-title { font-size: 13px; font-weight: 500; }
.hit-content { font-size: 12px; line-height: 1.6; }
.hit-note { font-size: 12px; color: var(--el-text-color-secondary); margin-top: 6px; }
.empty { color: var(--el-text-color-placeholder); font-size: 13px; padding: 16px 0; text-align: center; }
.muted { font-size: 12px; color: var(--el-text-color-secondary); }
.warn { font-size: 12px; color: var(--el-color-warning); }
</style>

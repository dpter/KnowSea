<script setup lang="ts">
import KnowledgeSelect from '@/components/KnowledgeSelect.vue'
import { computed, defineAsyncComponent, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { evaluationApi } from '@/api'
import { evaluationStatusText, isPendingEvaluation, useEvaluationRuns } from '@/composables/useEvaluationRuns'
import { auth } from '@/stores/auth'
import type { EvalCase, EvalCaseDetail, EvalRunDetail, EvalRunItem, EvalSetDetail } from '@/api/types'

const EChart = defineAsyncComponent(() => import('@/components/EChart.vue'))
const props = defineProps<{ mode: 'sets' | 'retrieval' | 'generation' | 'reports' }>()

const TITLES: Record<string, [string, string]> = {
  sets: ['评测集', '维护黄金测试集：问题、期望答案和期望命中的文档。应拒答题用来检验系统会不会乱答。'],
  retrieval: ['检索评测', '跑一遍真实检索，看正确资料有没有被召回、排在第几位。'],
  generation: ['生成评测', '跑一遍真实问答，由评测裁判给答案打分：是否忠于资料、是否切题。'],
  reports: ['评测报告', '历次评测的指标对比。每次改动切分、检索配置或模型后都应重跑一次，确认没有退化。'],
}

const loading = ref(false)
const running = ref(false)
const sets = ref<EvalSetDetail[]>([])
const { runs, refresh: loadRuns, track, pollingError } = useEvaluationRuns()
const canEvaluate = computed(() => auth.hasResource('evaluate'))
const cases = ref<EvalCase[]>([])
const selectedSet = ref('')
const depth = ref<'fast' | 'standard' | 'deep'>('standard')
const detail = ref<EvalRunDetail | null>(null)
const detailVisible = ref(false)

const caseDialog = reactive({ visible: false, question: '', expected_answer: '', expected_docs: '', should_refuse: false })
const setDialog = reactive({ visible: false, name: '', kb_ids: [] as string[] })

const pct = (v: number | null | undefined) => v === null || v === undefined ? '—' : (Number(v) * 100).toFixed(1) + '%'
const setOf = (id: string) => sets.value.find(s => s.id === id)
const current = computed(() => setOf(selectedSet.value))
const evaluationMode = computed(() => props.mode === 'retrieval' ? 'retrieval' : 'end_to_end')
const modeLabel = (run: EvalRunItem) => ({ retrieval: '纯检索', end_to_end: '端到端' }[String(run.config_snapshot.evaluation_mode)] || '历史评测')
const currentRuns = computed(() => runs.value.filter(r =>
  (r.set_id === selectedSet.value || (props.mode === 'reports' && !selectedSet.value)) &&
  (props.mode === 'sets' || props.mode === 'reports' || r.config_snapshot.evaluation_mode === evaluationMode.value)))
const metricLabels: Record<string, string> = {
  recall_at_5: 'Recall@5', mrr: 'MRR', hit_rate: '命中率', faithfulness: '答案忠实度',
  answer_relevancy: '答案相关性', context_precision: '上下文精确率', context_recall: '上下文召回率',
  refusal_accuracy: '拒答准确率',
}
function sample(run: EvalRunItem, key: string) {
  const stats = run.metric_stats?.[key === 'faithfulness' ? 'groundedness' : key]
  if (!stats) return '未记录覆盖率'
  if (stats.eligible === 0) return '不适用'
  if (stats.eligible == null || stats.missing == null) {
    return `有效 ${stats.count}/${run.case_count ?? '—'} · 缺测未记录`
  }
  return `应测 ${stats.eligible} · 有效 ${stats.count} · 缺测 ${stats.missing}`
}

function sourceGap(row: EvalCaseDetail) {
  if (row.missed_docs === undefined) return '未记录'
  if (row.missed_docs === null) return row.should_refuse ? '不适用' : '未标注来源'
  return row.missed_docs.join('、') || '无遗漏'
}

function actionDiff(row: EvalCaseDetail) {
  const expected = row.should_refuse ? '拒答' : '作答'
  const actual = row.actual_action && { answer: '作答', refuse: '拒答', clarify: '澄清', excerpt: '原文回放' }[row.actual_action]
  const legacy = row.refused == null ? '未记录' : (row.refused ? '拒答（旧口径）' : '未拒答（旧口径）')
  return `期望${expected} / 实际${actual || legacy}`
}

function judgeNote(row: EvalCaseDetail) {
  const state = row.judge_status && {
    unavailable: '裁判不可用', failed: '裁判未返回有效分数', partial: '部分缺分', complete: '评分完整',
  }[row.judge_status]
  return [state || '评分状态未记录', row.scores?.reason].filter(Boolean).join(' · ')
}
const latestRun = computed(() => currentRuns.value[0])
const latest = computed(() => currentRuns.value.find(r => r.status === 'completed') || null)
const hasPendingRun = computed(() => currentRuns.value.some(isPendingEvaluation))
const latestDetails = computed(() => detail.value && detail.value.id === latest.value?.id ? detail.value.details : [])

const trend = computed<any>(() => {
  const history = currentRuns.value.filter(r => r.status === 'completed' && r.config_snapshot.evaluation_mode).slice(0, 20).reverse()
  const labels = history.map((r, i) => `${setOf(r.set_id)?.name || r.set_id} #${i + 1}`)
  return {
    tooltip: { trigger: 'axis' }, legend: { data: ['纯检索 Recall@5', '端到端 Recall@5', '答案忠实度'], bottom: 0 },
    grid: { left: 48, right: 16, top: 24, bottom: 48 },
    xAxis: { type: 'category', data: labels },
    yAxis: { type: 'value', max: 1, axisLabel: { formatter: (v: number) => `${Math.round(v * 100)}%` } },
    series: [
      ...['纯检索', '端到端'].map(label => ({ name: `${label} Recall@5`, type: 'line', connectNulls: true,
        data: history.map(r => modeLabel(r) === label ? r.recall_at_5 : null) })),
      { name: '答案忠实度', type: 'line', smooth: true, data: history.map(r => modeLabel(r) === '端到端' ? r.groundedness : null) },
    ],
  }
})

async function load() {
  if (!canEvaluate.value) return
  loading.value = true
  try {
    const s = await evaluationApi.listSets()
    sets.value = s
    if (props.mode !== 'reports' && !setOf(selectedSet.value)) selectedSet.value = s[0]?.id || ''
  } catch (e: any) {
    ElMessage.error(`加载评测数据失败：${e?.message || '未知错误'}`)
  } finally {
    loading.value = false
  }
}

async function loadCases() {
  if (!selectedSet.value) { cases.value = []; return }
  const id = selectedSet.value
  cases.value = []
  try {
    const next = await evaluationApi.listCases(id)
    if (id === selectedSet.value) cases.value = next
  } catch (e: any) {
    if (id !== selectedSet.value) return
    ElMessage.error(`加载评测题目失败：${e?.message || '未知错误'}`)
  }
}

watch([selectedSet, () => props.mode], () => {
  if (props.mode === 'sets') void loadCases()
  if (canEvaluate.value) {
    const filter = props.mode === 'reports' && !selectedSet.value ? undefined : selectedSet.value
    void loadRuns(filter).catch(() => ElMessage.warning('评测记录加载失败'))
  }
}, { immediate: true })

// 检索 / 生成页的逐条结果来自最近一次评测的明细，选中评测集或评测完成后自动加载
watch(() => latest.value?.id, async (runId, _previous, onCleanup) => {
  detail.value = null
  if (!runId || props.mode === 'sets' || props.mode === 'reports') return
  let stale = false
  onCleanup(() => { stale = true })
  try {
    const next = await evaluationApi.getRun(runId)
    if (!stale) detail.value = next
  } catch { /* 明细加载失败时不显示其他运行的结果 */ }
})

async function runEval() {
  if (!current.value) return
  if (!current.value.case_count) { ElMessage.warning('该评测集还没有题目，请先添加'); return }
  running.value = true
  try {
    const run = await evaluationApi.run(current.value.id, { depth: depth.value, evaluation_mode: evaluationMode.value })
    track(run)
    ElMessage.success('评测已排队，可以离开此页')
  } catch (e: any) {
    ElMessage.error(`提交评测失败：${e?.message || '未知错误'}`)
  } finally {
    running.value = false
  }
}

async function openDetail(run: EvalRunItem) {
  try {
    detail.value = await evaluationApi.getRun(run.id)
    detailVisible.value = true
  } catch (e: any) {
    ElMessage.error(`加载评测明细失败：${e?.message || '未知错误'}`)
  }
}

function openCaseDialog() {
  Object.assign(caseDialog, { visible: true, question: '', expected_answer: '', expected_docs: '', should_refuse: false })
}

async function saveCase() {
  if (!current.value) return
  try {
    await evaluationApi.addCase(current.value.id, {
      question: caseDialog.question.trim(),
      expected_answer: caseDialog.expected_answer.trim() || null,
      expected_docs: caseDialog.expected_docs.split(/[,，\n]/).map(s => s.trim()).filter(Boolean),
      should_refuse: caseDialog.should_refuse,
    })
    caseDialog.visible = false
    ElMessage.success('已添加评测题目')
    await Promise.all([load(), loadCases()])
  } catch (e: any) {
    ElMessage.error(`添加失败：${e?.message || '未知错误'}`)
  }
}

async function removeCase(row: EvalCase) {
  try {
    await ElMessageBox.confirm(`删除这道题目？`, '删除评测题目', { type: 'warning' })
  } catch { return }
  try {
    await evaluationApi.deleteCase(row.id)
    await Promise.all([load(), loadCases()])
  } catch (e: any) {
    ElMessage.error(`删除失败：${e?.message || '未知错误'}`)
  }
}

async function saveSet() {
  if (!setDialog.name.trim()) return
  try {
    const created = await evaluationApi.createSet({ name: setDialog.name.trim(), kb_ids: setDialog.kb_ids })
    setDialog.visible = false
    await load()
    selectedSet.value = created.id
  } catch (e: any) {
    ElMessage.error(`新建失败：${e?.message || '未知错误'}`)
  }
}

async function removeSet(row: EvalSetDetail) {
  try {
    await ElMessageBox.confirm(`删除评测集「${row.name}」及其 ${row.case_count} 道题目？历次评测记录会保留。`, '删除评测集', { type: 'warning' })
  } catch { return }
  try {
    await evaluationApi.deleteSet(row.id)
    await load()
  } catch (e: any) {
    ElMessage.error(`删除失败：${e?.message || '未知错误'}`)
  }
}

const retrievalResult = (c: EvalCaseDetail) => {
  if (!c.expected_docs.length) return { text: c.should_refuse ? '不适用' : '未标注', type: 'info' as const }
  if (c.rank && c.missed_docs?.length) return { text: '部分命中', type: 'warning' as const }
  if (c.rank && c.missed_docs === undefined && c.expected_docs.length > 1) {
    return { text: `首命中第 ${c.rank}`, type: 'info' as const }
  }
  if (c.rank === 1) return { text: '命中', type: 'success' as const }
  if (c.rank) return { text: `排序第 ${c.rank}`, type: 'warning' as const }
  return { text: '未召回', type: 'danger' as const }
}

onMounted(load)
</script>

<template>
  <div v-if="!canEvaluate" class="page"><el-alert title="当前没有已授权的评测知识库" type="info" :closable="false" /></div>
  <div v-else class="page" v-loading="loading">
    <div class="page-heading">
      <div><h1>{{ TITLES[props.mode][0] }}</h1><p>{{ TITLES[props.mode][1] }}</p></div>
      <div class="header-actions">
        <el-select v-model="selectedSet" placeholder="选择评测集" style="width: 240px">
          <el-option v-if="props.mode === 'reports'" value="" label="全部评测集（含已删除）" />
          <el-option v-for="s in sets" :key="s.id" :label="`${s.name}（${s.case_count} 题）`" :value="s.id" />
        </el-select>
        <template v-if="props.mode !== 'reports'">
          <el-select v-model="depth" style="width: 110px">
            <el-option label="快速档" value="fast" /><el-option label="标准档" value="standard" /><el-option label="深度档" value="deep" />
          </el-select>
          <el-button type="primary" :loading="running" :disabled="!current || hasPendingRun" @click="runEval">{{ evaluationMode === 'retrieval' ? '运行纯检索评测' : '运行端到端评测' }}</el-button>
        </template>
      </div>
    </div>

    <el-alert v-if="pollingError" title="暂时无法查询进度，后台任务不受影响" type="warning" :closable="false" />
    <el-alert v-if="latestRun && latestRun.status !== 'completed' && props.mode !== 'reports'"
      :title="evaluationStatusText(latestRun)" :description="latestRun.error_message || undefined"
      :type="latestRun.status === 'failed' ? 'error' : 'info'" :closable="false" />

    <template v-if="props.mode === 'sets'">
      <el-card class="section-card" shadow="never">
        <template #header>
          <div class="section-header"><span class="section-title">评测集</span>
            <el-button type="primary" size="small" @click="setDialog.visible = true">新建评测集</el-button></div>
        </template>
        <el-table :data="sets" size="small" border highlight-current-row @current-change="(r: any) => r && (selectedSet = r.id)">
          <el-table-column label="名称" min-width="180"><template #default="{ row }"><a class="link">{{ row.name }}</a></template></el-table-column>
          <el-table-column label="覆盖知识库" min-width="160">
            <template #default="{ row }">{{ (row.kb_names || row.kb_ids).join('、') || '全部可见知识库' }}</template>
          </el-table-column>
          <el-table-column label="题目数" width="80"><template #default="{ row }">{{ row.case_count }}</template></el-table-column>
          <el-table-column label="应拒答" width="80"><template #default="{ row }">{{ row.refuse_count }}</template></el-table-column>
          <el-table-column label="维护人" width="100"><template #default="{ row }">{{ row.owner || '—' }}</template></el-table-column>
          <el-table-column label="操作" width="80">
            <template #default="{ row }"><el-button link type="danger" size="small" @click.stop="removeSet(row)">删除</el-button></template>
          </el-table-column>
        </el-table>
      </el-card>

      <el-card class="section-card" shadow="never">
        <template #header>
          <div class="section-header">
            <span class="section-title">评测题目<span v-if="current" class="section-desc">{{ current.name }}</span></span>
            <el-button type="primary" size="small" :disabled="!current" @click="openCaseDialog">新增题目</el-button>
          </div>
        </template>
        <el-table :data="cases" size="small" border>
          <el-table-column prop="question" label="问题" min-width="240" />
          <el-table-column label="期望答案" min-width="220" show-overflow-tooltip>
            <template #default="{ row }">{{ row.expected_answer || '—' }}</template>
          </el-table-column>
          <el-table-column label="期望命中文档" min-width="160" show-overflow-tooltip>
            <template #default="{ row }">{{ row.expected_docs.join('、') || '—' }}</template>
          </el-table-column>
          <el-table-column label="应拒答" width="80">
            <template #default="{ row }"><el-tag size="small" :type="row.should_refuse ? 'danger' : 'info'">{{ row.should_refuse ? '是' : '否' }}</el-tag></template>
          </el-table-column>
          <el-table-column label="操作" width="80">
            <template #default="{ row }"><el-button link type="danger" size="small" @click="removeCase(row)">删除</el-button></template>
          </el-table-column>
        </el-table>
      </el-card>

      <el-dialog v-model="caseDialog.visible" title="新增评测题目" width="560px">
        <el-form label-width="96px" label-position="left">
          <el-form-item label="问题"><el-input v-model="caseDialog.question" type="textarea" :rows="2" /></el-form-item>
          <el-form-item label="期望答案"><el-input v-model="caseDialog.expected_answer" type="textarea" :rows="2" placeholder="可留空" /></el-form-item>
          <el-form-item label="期望命中文档"><el-input v-model="caseDialog.expected_docs" placeholder="文档标题或文档 ID，多个用逗号分隔" /></el-form-item>
          <el-form-item label="应拒答"><el-switch v-model="caseDialog.should_refuse" /><span class="hint">库里没有依据，正确做法是拒答</span></el-form-item>
        </el-form>
        <template #footer>
          <el-button @click="caseDialog.visible = false">取消</el-button>
          <el-button type="primary" :disabled="!caseDialog.question.trim()" @click="saveCase">保存</el-button>
        </template>
      </el-dialog>

      <el-dialog v-model="setDialog.visible" title="新建评测集" width="480px">
        <el-form label-width="96px" label-position="left">
          <el-form-item label="名称"><el-input v-model="setDialog.name" /></el-form-item>
          <el-form-item label="覆盖知识库">
            <KnowledgeSelect action="evaluate" v-model="setDialog.kb_ids" multiple style="width: 100%" />
          </el-form-item>
        </el-form>
        <template #footer>
          <el-button @click="setDialog.visible = false">取消</el-button>
          <el-button type="primary" :disabled="!setDialog.name.trim()" @click="saveSet">保存</el-button>
        </template>
      </el-dialog>
    </template>

    <template v-else-if="props.mode === 'retrieval'">
      <div class="stat-grid" v-if="latest">
        <div class="stat-item"><div class="stat-body"><div class="stat-label">Recall@5</div><div class="stat-value">{{ pct(latest.recall_at_5) }}</div><small>{{ sample(latest, 'recall_at_5') }}</small></div></div>
        <div class="stat-item"><div class="stat-body"><div class="stat-label">MRR（平均倒数排名）</div><div class="stat-value">{{ pct(latest.mrr) }}</div><small>{{ sample(latest, 'mrr') }}</small></div></div>
        <div class="stat-item"><div class="stat-body"><div class="stat-label">命中率</div><div class="stat-value">{{ pct(latest.hit_rate) }}</div><small>{{ sample(latest, 'hit_rate') }}</small></div></div>
        <div class="stat-item"><div class="stat-body"><div class="stat-label">标注覆盖率</div><div class="stat-value">{{ pct(latest.metric_stats?.recall_at_5?.coverage) }}</div></div></div>
      </div>
      <el-alert v-else-if="!loading" class="section-alert" type="info" :closable="false" title="该评测集还没有评测记录，点击右上角「运行评测」开始" />
      <el-card class="section-card" shadow="never">
        <template #header>
          <div class="section-header"><span class="section-title">逐条结果</span>
            <el-button v-if="latest" size="small" @click="openDetail(latest)">查看完整明细</el-button></div>
        </template>
        <el-table :data="latestDetails" size="small" border v-loading="running">
          <el-table-column prop="question" label="问题" min-width="220" />
          <el-table-column label="期望来源数" width="100"><template #default="{ row }">{{ row.expected_docs.length || '—' }}</template></el-table-column>
          <el-table-column label="实际 Top-1" min-width="160" show-overflow-tooltip>
            <template #default="{ row }">{{ row.hits?.[0]?.document_title || '—' }}</template>
          </el-table-column>
          <el-table-column label="前五条遗漏来源" min-width="155" show-overflow-tooltip>
            <template #default="{ row }">{{ sourceGap(row) }}</template>
          </el-table-column>
          <el-table-column label="判定" width="110">
            <template #default="{ row }"><el-tag size="small" :type="retrievalResult(row).type">{{ retrievalResult(row).text }}</el-tag></template>
          </el-table-column>
        </el-table>
      </el-card>
    </template>

    <template v-else-if="props.mode === 'generation'">
      <div class="stat-grid" v-if="latest">
        <div class="stat-item"><div class="stat-body"><div class="stat-label">答案忠实度</div><div class="stat-value">{{ pct(latest.groundedness) }}</div><small>{{ sample(latest, 'groundedness') }}</small></div></div>
        <div class="stat-item"><div class="stat-body"><div class="stat-label">答案相关性</div><div class="stat-value">{{ pct(latest.answer_relevancy) }}</div><small>{{ sample(latest, 'answer_relevancy') }}</small></div></div>
        <div class="stat-item"><div class="stat-body"><div class="stat-label">上下文召回</div><div class="stat-value">{{ pct(latest.context_recall) }}</div><small>{{ sample(latest, 'context_recall') }}</small></div></div>
        <div class="stat-item"><div class="stat-body"><div class="stat-label">拒答准确率</div><div class="stat-value">{{ pct(latest.refusal_accuracy) }}</div><small>{{ sample(latest, 'refusal_accuracy') }}</small></div></div>
      </div>
      <el-alert v-else-if="!loading" class="section-alert" type="info" :closable="false" title="该评测集还没有评测记录，点击右上角「运行评测」开始" />
      <el-card class="section-card" shadow="never">
        <template #header>
          <div class="section-header"><span class="section-title">逐条评分<span class="section-desc">缺分不计入均值，零分计入</span></span>
            <el-button v-if="latest" size="small" @click="openDetail(latest)">查看完整明细</el-button></div>
        </template>
        <el-table :data="latestDetails" size="small" border v-loading="running">
          <el-table-column prop="question" label="问题" min-width="200" show-overflow-tooltip />
          <el-table-column label="忠实度" width="90"><template #default="{ row }">{{ pct(row.scores?.faithfulness as number) }}</template></el-table-column>
          <el-table-column label="相关性" width="90"><template #default="{ row }">{{ pct(row.scores?.answer_relevancy as number) }}</template></el-table-column>
          <el-table-column label="动作对照" min-width="180">
            <template #default="{ row }">{{ actionDiff(row) }}</template>
          </el-table-column>
          <el-table-column label="裁判状态与评语" min-width="220" show-overflow-tooltip>
            <template #default="{ row }">{{ judgeNote(row) }}</template>
          </el-table-column>
        </el-table>
      </el-card>
    </template>

    <template v-else>
      <el-card class="section-card" shadow="never">
        <template #header><span class="section-title">指标趋势<span class="section-desc">按时间先后，最近 20 次评测</span></span></template>
        <EChart :option="trend" height="300px" />
      </el-card>
      <el-card class="section-card" shadow="never">
        <template #header><span class="section-title">历次评测</span></template>
        <el-table :data="currentRuns" size="small" border>
          <el-table-column label="状态" min-width="145">
            <template #default="{ row }"><span :title="row.error_message || ''">{{ evaluationStatusText(row) }}</span></template>
          </el-table-column>
          <el-table-column label="模式" width="105"><template #default="{ row }">{{ modeLabel(row) }}</template></el-table-column>
          <el-table-column label="评测集" min-width="160"><template #default="{ row }">{{ setOf(row.set_id)?.name || row.set_id }}</template></el-table-column>
          <el-table-column label="检索档位" width="100">
            <template #default="{ row }">{{ { fast: '快速', standard: '标准', deep: '深度' }[row.config_snapshot?.effective?.depth as string] || '—' }}</template>
          </el-table-column>
          <el-table-column label="题目数" width="80"><template #default="{ row }">{{ row.case_count ?? '—' }}</template></el-table-column>
          <el-table-column label="Recall@5" width="100"><template #default="{ row }">{{ pct(row.recall_at_5) }}</template></el-table-column>
          <el-table-column label="MRR" width="90"><template #default="{ row }">{{ pct(row.mrr) }}</template></el-table-column>
          <el-table-column label="忠实度" width="90"><template #default="{ row }">{{ pct(row.groundedness) }}</template></el-table-column>
          <el-table-column label="拒答准确率" width="100"><template #default="{ row }">{{ pct(row.refusal_accuracy) }}</template></el-table-column>
          <el-table-column label="耗时" width="90"><template #default="{ row }">{{ row.duration_ms != null ? `${(row.duration_ms / 1000).toFixed(1)}s` : '—' }}</template></el-table-column>
          <el-table-column label="时间" width="150"><template #default="{ row }">{{ new Date(row.created_at).toLocaleString('zh-CN', { hour12: false }) }}</template></el-table-column>
          <el-table-column label="操作" width="90">
            <template #default="{ row }"><el-button v-if="row.status === 'completed'" link type="primary" size="small" @click="openDetail(row)">明细</el-button></template>
          </el-table-column>
        </el-table>
      </el-card>
    </template>

    <el-dialog v-model="detailVisible" title="评测明细" width="min(1160px, 94vw)">
      <div v-if="detail" class="metrics">
        <span>运行号：{{ detail.id }}</span><span>评测集版本：{{ detail.config_snapshot.set_version || '未记录' }}</span>
        <span>{{ modeLabel(detail) }} · 共 {{ detail.case_count ?? '—' }} 题</span>
      </div>
      <div v-if="detail" class="metrics">
        <span v-for="(v, k) in detail.metrics" :key="k" class="metric">{{ metricLabels[k] || k }}：{{ pct(v) }} · {{ sample(detail, String(k)) }}</span>
      </div>
      <el-table :data="detail?.details || []" size="small" border max-height="440">
        <el-table-column prop="question" label="问题" min-width="200" />
        <el-table-column label="实际查询" prop="query" min-width="160" show-overflow-tooltip />
        <el-table-column v-if="detail?.config_snapshot.evaluation_mode !== 'retrieval'" label="系统答案" min-width="240" show-overflow-tooltip>
          <template #default="{ row }"><span :class="{ refused: row.refused }">{{ row.answer }}</span><div>{{ row.model }} · {{ row.notes?.join('；') }}</div></template>
        </el-table-column>
        <el-table-column label="判定" width="110"><template #default="{ row }"><el-tag size="small" :type="retrievalResult(row).type">{{ retrievalResult(row).text }}</el-tag></template></el-table-column>
        <el-table-column label="前五条遗漏来源" min-width="155" show-overflow-tooltip>
          <template #default="{ row }">{{ sourceGap(row) }}</template>
        </el-table-column>
        <template v-if="detail?.config_snapshot.evaluation_mode !== 'retrieval'">
          <el-table-column label="动作对照" min-width="180"><template #default="{ row }">{{ actionDiff(row) }}</template></el-table-column>
          <el-table-column label="裁判状态与评语" min-width="180" show-overflow-tooltip><template #default="{ row }">{{ judgeNote(row) }}</template></el-table-column>
        </template>
      </el-table>
    </el-dialog>
  </div>
</template>

<style scoped>
.link { color: var(--el-color-primary); cursor: pointer; }
.hint { margin-left: 10px; font-size: 12px; color: var(--el-text-color-secondary); }
.metrics { display: flex; flex-wrap: wrap; gap: 8px 18px; margin-bottom: 12px; font-size: 12px; color: var(--el-text-color-secondary); }
.refused { color: var(--el-text-color-secondary); font-style: italic; }
</style>

<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { chatApi, evaluationApi } from '@/api'
import { auth } from '@/stores/auth'
import type { EvalSetDetail, FeedbackDetail, FeedbackStats } from '@/api/types'

const props = defineProps<{ mode: 'queue' | 'calibrate' | 'backflow' }>()

const TITLES: Record<string, [string, string]> = {
  queue: ['待复核队列', '用户的赞踩、纠错和未命中反馈先进入这里。反馈只是线索：先人工判定问题类型，再选择回流动作。'],
  calibrate: ['校准动作', '每条反馈的人工判定、执行的处理和当前状态。'],
  backflow: ['回流入库', '处理完成的反馈流向了哪里：评测集、重新入库的文档，或线下处理。'],
}

const ISSUE_TYPES = ['缺资料', '资料过期', '切片质量差', '检索没召回', '模型答错', '问题歧义', '确实无法回答']
const TYPE_LABEL: Record<string, string> = { like: '赞', dislike: '踩', correct: '纠错', miss: '未命中', handoff: '转人工' }
const TYPE_TONE: Record<string, any> = { like: 'success', dislike: 'danger', correct: 'warning', miss: 'danger' }
const STATUS: Record<string, string> = { pending: '待复核', processing: '处理中', backflowed: '已回流', ignored: '已忽略' }
const STATUS_TONE: Record<string, any> = { pending: 'warning', processing: 'primary', backflowed: 'success', ignored: 'info' }
const CHANNEL: Record<string, string> = { evalset: '评测集', document: '重新入库文档', manual: '线下处理' }

const loading = ref(false)
const saving = ref(false)
const items = ref<FeedbackDetail[]>([])
const stats = ref<FeedbackStats | null>(null)
const sets = ref<EvalSetDetail[]>([])
const issueFilter = ref('')
const priorityFilter = ref('')
const dialog = reactive({
  visible: false, row: null as FeedbackDetail | null, issue_type: '', priority: '中',
  action: 'evalset' as 'evalset' | 'document' | 'manual' | 'ignore',
  set_id: '', expected_answer: '', should_refuse: false, resolution: '',
})

const canEvaluate = computed(() => !!dialog.row?.kb_id && auth.can('evaluate', dialog.row.kb_id))
const canRetry = computed(() => !!dialog.row?.kb_id && auth.can('retry', dialog.row.kb_id))
const targets = computed(() => canEvaluate.value ? sets.value.filter(s => s.kb_ids.includes(dialog.row!.kb_id!)) : [])
const list = computed(() => {
  if (props.mode === 'queue') return items.value.filter(f => f.status === 'pending' || f.status === 'processing')
  if (props.mode === 'backflow') return items.value.filter(f => f.status === 'backflowed')
  return items.value.filter(f => f.status !== 'pending')
})
const kbName = (id?: string | null) => (id && stats.value?.kb_names?.[id]) || id || '—'
const fmt = (v?: string | null) => v ? new Date(v).toLocaleString('zh-CN', { hour12: false }) : '—'

async function load() {
  loading.value = true
  try {
    const [f, s, e] = await Promise.all([chatApi.listFeedback(), chatApi.feedbackStats(),
      auth.hasResource('evaluate') ? evaluationApi.listSets() : []])
    items.value = f
    stats.value = s
    sets.value = e
  } catch (e: any) {
    ElMessage.error(`加载反馈失败：${e?.message || '未知错误'}`)
  } finally {
    loading.value = false
  }
}

function open(row: FeedbackDetail) {
  dialog.row = row
  const target = targets.value.find(s => s.kb_ids.length === 1)
  Object.assign(dialog, {
    visible: true, issue_type: row.issue_type || '', priority: row.priority,
    action: targets.value.length && (row.feedback_type === 'correct' || row.feedback_type === 'miss') ? 'evalset' : 'manual',
    set_id: target?.id || '',
    expected_answer: '', should_refuse: false, resolution: row.resolution || '',
  })
}

async function save() {
  const row = dialog.row
  if (!row) return
  const body: Record<string, any> = {
    issue_type: dialog.issue_type || undefined, priority: dialog.priority as any, resolution: dialog.resolution || undefined,
  }
  if (dialog.action === 'evalset') {
    if (!dialog.set_id) { ElMessage.warning('请选择目标评测集'); return }
    const expected = dialog.should_refuse ? undefined : dialog.expected_answer.trim() || undefined
    if (row.feedback_type === 'correct' && !dialog.should_refuse && !expected) {
      ElMessage.warning('请先确认并填写正确答案'); return
    }
    Object.assign(body, { backflow: 'evalset', set_id: dialog.set_id, expected_answer: expected, should_refuse: dialog.should_refuse })
  } else if (dialog.action === 'document') {
    body.backflow = 'document'
  } else if (dialog.action === 'ignore') {
    body.status = 'ignored'
  } else {
    body.status = 'backflowed'
  }
  saving.value = true
  try {
    const result = await chatApi.updateFeedback(row.id, body)
    dialog.visible = false
    const jobs = result.started_jobs?.length || 0
    ElMessage.success(jobs ? `已处理，${jobs} 个文档已重新排队入库` : '已处理')
    await load()
  } catch (e: any) {
    ElMessage.error(`处理失败：${e?.message || '未知错误'}`)
  } finally {
    saving.value = false
  }
}

async function claim(row: FeedbackDetail) {
  try {
    await chatApi.updateFeedback(row.id, { status: 'processing' })
    await load()
  } catch (e: any) {
    ElMessage.error(`认领失败：${e?.message || '未知错误'}`)
  }
}

async function ignore(row: FeedbackDetail) {
  try {
    await ElMessageBox.confirm('忽略这条反馈？忽略后不再出现在待复核队列。', '忽略反馈', { type: 'warning' })
  } catch { return }
  try {
    await chatApi.updateFeedback(row.id, { status: 'ignored' })
    await load()
  } catch (e: any) {
    ElMessage.error(`操作失败：${e?.message || '未知错误'}`)
  }
}

const filtered = computed(() => list.value.filter(f =>
  (!issueFilter.value || f.issue_type === issueFilter.value) && (!priorityFilter.value || f.priority === priorityFilter.value)))

watch(() => props.mode, load)
onMounted(load)
</script>

<template>
  <div class="page" v-loading="loading">
    <div class="page-heading">
      <div><h1>{{ TITLES[props.mode][0] }}</h1><p>{{ TITLES[props.mode][1] }}</p></div>
      <el-button @click="load">刷新</el-button>
    </div>

    <div class="stat-grid" v-if="stats">
      <div class="stat-item"><div class="stat-body"><div class="stat-label">待处理</div><div class="stat-value">{{ stats.pending }}</div></div></div>
      <div class="stat-item"><div class="stat-body"><div class="stat-label">处理中</div><div class="stat-value">{{ stats.processing }}</div></div></div>
      <div class="stat-item"><div class="stat-body"><div class="stat-label">近 7 天已回流</div><div class="stat-value">{{ stats.backflowed_7d }}</div></div></div>
      <div class="stat-item"><div class="stat-body"><div class="stat-label">高优先级待处理</div><div class="stat-value">{{ stats.high_priority }}</div></div></div>
    </div>

    <el-card v-if="props.mode === 'backflow' && stats" class="section-card" shadow="never">
      <template #header><span class="section-title">回流通道</span></template>
      <div class="channels">
        <div class="channel"><strong>{{ stats.by_channel.evalset }}</strong><span>评测集</span><small>写成评测题目，之后的回归评测会覆盖</small></div>
        <div class="channel"><strong>{{ stats.by_channel.document }}</strong><span>重新入库文档</span><small>答案引用到的文档重新解析和切分</small></div>
        <div class="channel"><strong>{{ stats.by_channel.manual }}</strong><span>线下处理</span><small>在系统外修正，这里只留处理记录</small></div>
      </div>
    </el-card>

    <el-card class="section-card" shadow="never">
      <template #header>
        <div class="section-header">
          <span class="section-title">{{ props.mode === 'queue' ? '反馈队列' : props.mode === 'calibrate' ? '处理记录' : '回流记录' }}</span>
          <div class="filters">
            <el-select v-model="issueFilter" clearable placeholder="全部判定类型" style="width: 160px">
              <el-option v-for="t in ISSUE_TYPES" :key="t" :label="t" :value="t" />
            </el-select>
            <el-select v-model="priorityFilter" clearable placeholder="全部优先级" style="width: 130px">
              <el-option label="高" value="高" /><el-option label="中" value="中" /><el-option label="低" value="低" />
            </el-select>
          </div>
        </div>
      </template>

      <el-table :data="filtered" size="small" border>
        <el-table-column label="原始问题" min-width="220" show-overflow-tooltip>
          <template #default="{ row }"><span class="q">{{ row.question }}</span></template>
        </el-table-column>
        <el-table-column label="类型" width="80">
          <template #default="{ row }"><el-tag size="small" :type="TYPE_TONE[row.feedback_type] || 'info'">{{ TYPE_LABEL[row.feedback_type] || row.feedback_type }}</el-tag></template>
        </el-table-column>
        <el-table-column label="判定" width="130">
          <template #default="{ row }">{{ row.issue_type || '待分类' }}</template>
        </el-table-column>
        <el-table-column label="优先级" width="80">
          <template #default="{ row }"><el-tag size="small" :type="row.priority === '高' ? 'danger' : row.priority === '中' ? 'warning' : 'info'">{{ row.priority }}</el-tag></template>
        </el-table-column>
        <el-table-column label="知识库" width="130" show-overflow-tooltip>
          <template #default="{ row }">{{ kbName(row.kb_id) }}</template>
        </el-table-column>
        <el-table-column v-if="props.mode !== 'queue'" label="处理说明" min-width="220" show-overflow-tooltip>
          <template #default="{ row }">{{ row.resolution || '—' }}</template>
        </el-table-column>
        <el-table-column v-if="props.mode === 'backflow'" label="回流去向" width="130">
          <template #default="{ row }"><el-tag size="small" :type="row.backflow_target === 'manual' ? 'info' : 'success'">{{ CHANNEL[row.backflow_target || 'manual'] }}</el-tag></template>
        </el-table-column>
        <el-table-column v-if="props.mode !== 'queue'" label="处理人" width="90">
          <template #default="{ row }">{{ row.handler || '—' }}</template>
        </el-table-column>
        <el-table-column v-if="props.mode !== 'queue'" label="处理时间" width="150">
          <template #default="{ row }">{{ fmt(row.handled_at) }}</template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }"><el-tag size="small" :type="STATUS_TONE[row.status] || 'info'">{{ STATUS[row.status] || row.status }}</el-tag></template>
        </el-table-column>
        <el-table-column v-if="props.mode === 'queue'" label="操作" width="170" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="open(row)">{{ row.status === 'processing' ? '继续处理' : '处理' }}</el-button>
            <el-button v-if="row.status === 'pending'" link size="small" @click="claim(row)">认领</el-button>
            <el-button link type="danger" size="small" @click="ignore(row)">忽略</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="!filtered.length && !loading" class="empty">{{ props.mode === 'queue' ? '没有待处理的反馈' : '暂无记录' }}</div>
    </el-card>

    <el-dialog v-model="dialog.visible" title="处理反馈" width="620px" :close-on-click-modal="false">
      <template v-if="dialog.row">
        <p class="quote">{{ dialog.row.question }}</p>
        <p v-if="dialog.row.answer" class="answer">原答案：{{ dialog.row.answer.slice(0, 200) }}</p>
        <p v-if="dialog.row.correction" class="answer">用户纠正建议：{{ dialog.row.correction }}</p>
        <p v-if="dialog.row.citations.length" class="hint">引用：{{ dialog.row.citations.map(c => c.document_title || c.doc || c.chunk_id).join('、') }}</p>
        <el-form label-width="88px" label-position="left">
          <el-form-item label="问题判定">
            <el-select v-model="dialog.issue_type" placeholder="选择问题类型" style="width: 100%">
              <el-option v-for="t in ISSUE_TYPES" :key="t" :label="t" :value="t" />
            </el-select>
          </el-form-item>
          <el-form-item label="优先级">
            <el-radio-group v-model="dialog.priority"><el-radio-button value="高">高</el-radio-button><el-radio-button value="中">中</el-radio-button><el-radio-button value="低">低</el-radio-button></el-radio-group>
          </el-form-item>
          <el-form-item label="回流动作">
            <el-radio-group v-model="dialog.action" class="actions">
              <el-radio v-if="canEvaluate" value="evalset" :disabled="!targets.length">转为评测题目</el-radio>
              <el-radio v-if="canRetry" value="document" :disabled="!dialog.row.citations.length">重新入库引用的文档</el-radio>
              <el-radio value="manual">线下已处理，仅记录</el-radio>
              <el-radio value="ignore">忽略</el-radio>
            </el-radio-group>
          </el-form-item>
          <template v-if="dialog.action === 'evalset'">
            <el-form-item label="目标评测集">
              <el-select v-model="dialog.set_id" style="width: 100%">
                <el-option v-for="s in targets" :key="s.id" :label="s.name" :value="s.id" />
              </el-select>
            </el-form-item>
            <el-form-item v-if="!dialog.should_refuse" label="正确答案" :required="dialog.row.feedback_type === 'correct'">
              <el-input v-model="dialog.expected_answer" type="textarea" maxlength="4000" :rows="2" :placeholder="dialog.row.feedback_type === 'correct' ? '请核实后填写，不会自动采用原答案' : '可留空'" />
            </el-form-item>
            <el-form-item label="应拒答"><el-switch v-model="dialog.should_refuse" /><span class="hint">资料补齐之前，正确做法是拒答</span></el-form-item>
          </template>
          <el-form-item label="处理说明"><el-input v-model="dialog.resolution" type="textarea" :rows="2" placeholder="做了什么，便于日后复查" /></el-form-item>
        </el-form>
      </template>
      <template #footer>
        <el-button @click="dialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.filters { display: flex; gap: 10px; flex-wrap: wrap; }
.empty { color: var(--el-text-color-placeholder); font-size: 13px; padding: 16px 0; text-align: center; }
.q { color: var(--el-text-color-primary); }
.channels { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; }
.channel { display: flex; flex-direction: column; gap: 4px; padding: 12px 14px; border: 1px solid var(--el-border-color-light); border-radius: 8px; }
.channel strong { font-size: 22px; font-weight: 500; }
.channel span { font-size: 13px; }
.channel small { font-size: 12px; color: var(--el-text-color-secondary); line-height: 1.5; }
.quote { margin: 0 0 8px; font-weight: 500; }
.answer { margin: 0 0 14px; font-size: 12px; color: var(--el-text-color-secondary); line-height: 1.6; }
.actions { display: flex; flex-wrap: wrap; gap: 4px 16px; }
.hint { margin-left: 10px; font-size: 12px; color: var(--el-text-color-secondary); }
</style>

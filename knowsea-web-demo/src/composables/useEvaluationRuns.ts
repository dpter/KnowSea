import { onScopeDispose, ref } from 'vue'
import { evaluationApi } from '@/api'
import { ApiError } from '@/api/client'
import type { EvalRunItem } from '@/api/types'

export const isPendingEvaluation = (run: EvalRunItem) => run.status === 'queued' || run.status === 'running'

export function evaluationStatusText(run: EvalRunItem) {
  const progress = `${run.completed_cases ?? 0}/${run.case_count ?? '—'}`
  if (run.status === 'queued') return '排队中'
  if (run.status === 'running') return `执行中 · ${progress}`
  if (run.status === 'failed') return `失败 · ${progress}`
  return '已完成'
}

/** 只在列表存在未完成任务时轮询；切换范围或离开页面会取消旧请求。 */
export function useEvaluationRuns() {
  const runs = ref<EvalRunItem[]>([])
  const pollingError = ref(false)
  let controller: AbortController | undefined
  let timer: ReturnType<typeof setTimeout> | undefined
  let activeSet: string | undefined
  let disposed = false

  function cancel() {
    if (timer !== undefined) clearTimeout(timer)
    timer = undefined
    controller?.abort()
    controller = undefined
  }

  function schedule() {
    if (timer !== undefined) clearTimeout(timer)
    timer = undefined
    if (disposed || !runs.value.some(isPendingEvaluation)) return
    timer = setTimeout(async () => {
      try { await refresh(activeSet) }
      catch (error) {
        pollingError.value = true
        if (!(error instanceof ApiError) || (error.status !== 401 && error.status !== 403)) schedule()
      }
    }, pollingError.value ? 6000 : 2000)
  }

  async function refresh(setId?: string) {
    if (disposed) return
    cancel()
    if (activeSet !== setId || setId === '') runs.value = []
    activeSet = setId
    pollingError.value = false
    if (setId === '') return
    const request = new AbortController()
    controller = request
    try {
      const next = await evaluationApi.listRuns(setId, request.signal)
      if (!request.signal.aborted) {
        runs.value = next
        schedule()
      }
    } catch (error) {
      if (!request.signal.aborted) throw error
    } finally {
      if (controller === request) controller = undefined
    }
  }

  function track(run: EvalRunItem) {
    if (disposed || (activeSet !== undefined && activeSet !== run.set_id)) return
    // 避免在提交前已开始的列表请求用旧快照覆盖刚创建的任务。
    cancel()
    runs.value = [run, ...runs.value.filter(item => item.id !== run.id)]
    schedule()
  }

  onScopeDispose(() => { disposed = true; cancel() })
  return { runs, refresh, track, pollingError }
}

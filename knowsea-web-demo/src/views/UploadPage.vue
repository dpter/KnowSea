<script setup lang="ts">
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import { UploadFilled, Document, CircleCheck, WarningFilled, Clock } from '@element-plus/icons-vue'
import { iconMap } from '@/data/menu'
import { col, rows } from '@/data/pages/shared'

interface QueueItem {
  id: number
  name: string
  size: string
  progress: number
  status: string
}

const kb = ref('工装设备库')
const tags = ref(['设备', '操作规范'])
const scope = ref('生产部可见')
const queue = ref<QueueItem[]>([
  { id: 1, name: '设备点检表 V3.2.pdf', size: '4.2 MB', progress: 100, status: '已入库' },
  { id: 2, name: '设备维护记录.xlsx', size: '1.8 MB', progress: 100, status: '解析中' },
])
let seq = 3
let timer: number | null = null

const recentColumns = [
  col('name', '文件名', { minWidth: 240 }),
  col('kb', '目标知识库', { width: 130 }),
  col('size', '大小', { width: 90 }),
  col('hash', 'SHA-256', { width: 170, valueType: 'mono' }),
  col('status', '状态', { width: 110, valueType: 'tag', tagMap: { '已入库': 'success', '解析中': 'primary', '失败': 'danger', '重复文件': 'warning' } as any }),
  col('time', '上传时间', { width: 160 }),
]
const recentRows = rows(
  ['name', 'kb', 'size', 'hash', 'status', 'time'],
  [
    '设备点检表 V3.2.pdf|工装设备库|4.2 MB|9f3a••••••••c21|已入库|2026-12-11 13:56',
    '设备维护记录.xlsx|工装设备库|1.8 MB|aa10••••••••7fe|解析中|2026-12-11 13:50',
    '2026 产品手册.pdf|产品手册库|28.6 MB|b821••••••••09c|已入库|2026-12-11 13:42',
    '客服话术汇总.docx|客服 FAQ 库|860 KB|40dc••••••••e13|已入库|2026-12-11 13:47',
    '扫描件合同.pdf|制度规范库|12.4 MB|77ab••••••••f02|失败|2026-12-11 11:22',
    '设备点检表 V3.2 副本.pdf|工装设备库|4.2 MB|9f3a••••••••c21|重复文件|2026-12-11 10:15',
  ]
)

function handleChange(file: any) {
  const raw = file.raw || file
  const size = (raw.size / 1024 / 1024).toFixed(2)
  if (!queue.value.some(q => q.name === raw.name)) {
    queue.value.unshift({ id: seq++, name: raw.name, size: `${size} MB`, progress: 0, status: '待上传' })
  }
}

function startUpload() {
  const pending = queue.value.filter(q => q.status === '待上传')
  if (!pending.length) {
    ElMessage.info('没有待上传的文件，可先在左侧拖入文件')
    return
  }
  if (timer) return
  pending.forEach(q => { q.status = '上传中' })
  timer = window.setInterval(() => {
    let allDone = true
    queue.value.forEach(q => {
      if (q.status === '上传中') {
        q.progress = Math.min(100, q.progress + 8)
        if (q.progress >= 100) q.status = '解析排队中'
        else allDone = false
      }
    })
    if (allDone) {
      if (timer) window.clearInterval(timer)
      timer = null
      ElMessage.success(`已提交 ${pending.length} 个文件的异步处理任务`)
    }
  }, 180)
}

function removeItem(id: number) {
  queue.value = queue.value.filter(q => q.id !== id)
}
</script>

<template>
  <div class="upload-page">
    <div class="page-heading">
      <div>
        <h1>文件上传</h1>
        <p>批量上传 PDF / Word / Excel / PPT / TXT / 扫描件，上传即进入异步解析管线</p>
      </div>
    </div>

    <div class="upload-grid">
      <el-card class="section-card" shadow="never">
        <template #header><span class="section-title">上传文件</span></template>
        <el-upload class="upload-drop" drag :auto-upload="false" :show-file-list="false" :on-change="handleChange"
          accept=".pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.txt,.png,.jpg">
          <el-icon class="upload-icon"><component :is="iconMap.UploadFilled" /></el-icon>
          <div class="upload-text">将文件拖到此处，或 <em>点击选择文件</em></div>
          <div class="upload-hint">支持 PDF / Word / Excel / PPT / TXT / 图片扫描件，单文件最大 200MB</div>
        </el-upload>
        <el-form label-position="top" class="upload-form">
          <el-form-item label="目标知识库">
            <el-select v-model="kb" style="width:100%">
              <el-option v-for="k in ['工装设备库', '客服 FAQ 库', '制度规范库', '产品手册库', 'HR 政策库']" :key="k" :label="k" :value="k" />
            </el-select>
          </el-form-item>
          <el-form-item label="默认标签">
            <el-select v-model="tags" multiple allow-create filterable default-first-option style="width:100%">
              <el-option v-for="t in ['设备', '操作规范', '点检', '制度', '客服', '产品']" :key="t" :label="t" :value="t" />
            </el-select>
          </el-form-item>
          <el-form-item label="可见范围">
            <el-select v-model="scope" style="width:100%">
              <el-option v-for="s in ['全公司可见', '生产部可见', '客服部可见', '仅管理员']" :key="s" :label="s" :value="s" />
            </el-select>
          </el-form-item>
          <el-button type="primary" style="width:100%" @click="startUpload">开始上传并提交解析</el-button>
          <div class="form-footer-tip">上传后自动做 SHA-256 去重检测，重复文件会提示但不重复解析</div>
        </el-form>
      </el-card>

      <div class="upload-right">
        <el-card class="section-card" shadow="never">
          <template #header><span class="section-title">入库管线（异步执行）</span></template>
          <div class="pipeline-flow">
            <div v-for="(s, i) in ['解析', '清洗', '标签抽取', '上下文增强', '切分', '向量化', '入库']" :key="s" class="pipeline-node">
              <div class="pipeline-index">{{ i + 1 }}</div>
              <span>{{ s }}</span>
            </div>
          </div>
          <el-alert type="info" :closable="false" title="前端不等待处理完成"
            description="上传仅创建版本与任务记录；解析、切分、向量化由 Worker 异步执行，可在「处理任务 → 管线监控」查看进度与失败重试。" />
        </el-card>

        <el-card class="section-card" shadow="never">
          <template #header>
            <div class="section-header"><span class="section-title">本次上传队列</span>
              <el-button size="small" @click="startUpload">重新提交</el-button></div>
          </template>
          <el-table :data="queue" size="default" border>
            <el-table-column prop="name" label="文件名" min-width="200" show-overflow-tooltip />
            <el-table-column prop="size" label="大小" width="90" />
            <el-table-column label="进度" width="180">
              <template #default="{ row }">
                <el-progress :percentage="row.progress" :stroke-width="8"
                  :status="row.status === '已入库' ? 'success' : row.status === '失败' ? 'exception' : undefined" />
              </template>
            </el-table-column>
            <el-table-column prop="status" label="状态" width="120">
              <template #default="{ row }">
                <el-tag size="small" :type="row.status === '已入库' ? 'success' : row.status === '解析排队中' ? 'warning' : 'info'" effect="light">{{ row.status }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column width="70" align="center">
              <template #default="{ row }"><el-button link type="danger" size="small" @click="removeItem(row.id)">移除</el-button></template>
            </el-table-column>
          </el-table>
        </el-card>
      </div>
    </div>

    <el-card class="section-card" shadow="never">
      <template #header><span class="section-title">最近上传记录</span></template>
      <el-table :data="recentRows" stripe border style="width:100%">
        <el-table-column type="index" label="#" width="52" align="center" />
        <el-table-column v-for="c in recentColumns" :key="c.prop" :prop="c.prop" :label="c.label" :width="c.width" :min-width="c.minWidth" show-overflow-tooltip>
          <template #default="{ row }">
            <el-tag v-if="c.valueType === 'tag'" size="small" effect="light" :type="(c.tagMap as any)[String(row[c.prop])] || 'info'">{{ row[c.prop] }}</el-tag>
            <span v-else-if="c.valueType === 'mono'" class="mono">{{ row[c.prop] }}</span>
            <span v-else>{{ row[c.prop] }}</span>
          </template>
        </el-table-column>
      </el-table>
    </el-card>
  </div>
</template>

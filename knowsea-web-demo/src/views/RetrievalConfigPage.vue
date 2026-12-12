<script setup lang="ts">
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { iconMap } from '@/data/menu'

const kb = ref('客服 FAQ 库')
const activeTab = ref('chunk')

const chunkMode = ref('section')
const chunkSize = ref(800)
const overlap = ref(100)
const regexPreset = ref('第N章')
const customRegex = ref('^第[一二三四五六七八九十\\d]+章')

const contextEnhance = ref(true)
const contextTemplate = ref('文档：{doc_title}\n章节：{section_path}\n摘要：{section_summary}\n\n{chunk_content}')

const vectorWeight = ref(0.6)
const topK = ref(8)
const threshold = ref(0.62)
const metadataFilter = ref('status = 生效 AND valid_to >= now()')

const rerankEnabled = ref(true)
const rerankModel = ref('bge-reranker-v2-m3')
const keepCount = ref(8)

const graphEnabled = ref(false)

const sampleText = ref(`第1章 工单处理流程\n工单创建后需在 5 分钟内完成分派，分派至对应业务组后开始计时。处理人员应在响应前查看历史工单，避免重复询问用户已提供的信息。\n\n第2章 升级规则\n工单超时 30 分钟未响应自动升级至组长，60 分钟升级至主管。涉及生产停线的紧急工单，立即通知值班经理并在群内同步。\n\n第3章 关闭与复盘\n问题解决后由处理人填写处理结论并关闭工单，典型问题每周汇总进入知识库。`)

const chunks = computed(() => {
  if (chunkMode.value === 'section') {
    return sampleText.value.split(/\n(?=第\d章)/).map(s => s.trim()).filter(Boolean)
  }
  if (chunkMode.value === 'regex') {
    return sampleText.value.split(/\n\n+/).map(s => s.trim()).filter(Boolean)
  }
  const size = chunkSize.value || 800
  const text = sampleText.value
  const result: string[] = []
  for (let i = 0; i < text.length; i += Math.max(1, size - overlap.value)) {
    result.push(text.slice(i, i + size))
    if (i + size >= text.length) break
  }
  return result
})

const bm25Weight = computed(() => Number((1 - vectorWeight.value).toFixed(2)))

function save() {
  ElMessage.success(`「${kb.value}」检索配置已保存，新版本已生成（演示）`)
}

function preview() {
  ElMessage.info(`已重新预览：按当前规则生成 ${chunks.value.length} 个切片`)
}
</script>

<template>
  <div class="retrieval-page">
    <div class="page-heading">
      <div>
        <h1>检索配置</h1>
        <p>按知识库配置切分、增强、召回与重排策略，修改后生成新配置版本并触发回归评测</p>
      </div>
      <div>
        <el-button @click="preview">重新预览</el-button>
        <el-button type="primary" @click="save">保存配置</el-button>
      </div>
    </div>

    <el-card class="section-card" shadow="never">
      <div class="config-kb-row">
        <span>配置知识库</span>
        <el-select v-model="kb" style="width:220px">
          <el-option v-for="k in ['客服 FAQ 库', '工装设备库', '制度规范库', '产品手册库', 'HR 政策库']" :key="k" :label="k" :value="k" />
        </el-select>
        <el-tag type="success" effect="light">当前生效版本：V7</el-tag>
        <span class="config-meta">Embedding：bge-m3 · 切分版本：chunk-v4 · 最近更新：2026-12-11 09:12</span>
      </div>
    </el-card>

    <el-card class="section-card" shadow="never">
      <el-tabs v-model="activeTab" tab-position="left" class="config-tabs">
        <el-tab-pane name="chunk" label="切分策略">
          <div class="tab-content">
            <el-form label-position="top">
              <el-form-item label="切分方式">
                <el-radio-group v-model="chunkMode">
                  <el-radio-button value="length">通用长度切分</el-radio-button>
                  <el-radio-button value="section">章节结构化切分</el-radio-button>
                  <el-radio-button value="regex">自定义正则规则</el-radio-button>
                </el-radio-group>
              </el-form-item>
              <template v-if="chunkMode === 'length'">
                <el-row :gutter="20">
                  <el-col :span="8"><el-form-item label="切片长度（字符）"><el-input-number v-model="chunkSize" :min="100" :max="2000" style="width:100%" /></el-form-item></el-col>
                  <el-col :span="8"><el-form-item label="重叠长度（字符）"><el-input-number v-model="overlap" :min="0" :max="500" style="width:100%" /></el-form-item></el-col>
                </el-row>
              </template>
              <template v-else-if="chunkMode === 'regex'">
                <el-form-item label="预置规则">
                  <el-select v-model="regexPreset" style="width:280px">
                    <el-option v-for="r in ['按换行', '章节号', '第N章', '自定义分隔符']" :key="r" :label="r" :value="r" />
                  </el-select>
                </el-form-item>
                <el-form-item label="正则表达式">
                  <el-input v-model="customRegex" />
                </el-form-item>
              </template>
              <el-form-item label="示例文本（可直接编辑预览）">
                <el-input v-model="sampleText" type="textarea" :rows="5" />
              </el-form-item>
            </el-form>
            <div class="preview-title">
              <span>实时预览 · 共 {{ chunks.length }} 个切片</span>
              <el-button size="small" @click="preview">重新预览调试</el-button>
            </div>
            <div class="chunk-preview">
              <div v-for="(c, i) in chunks" :key="i" class="chunk-card">
                <div class="chunk-head"><el-tag size="small" type="primary" effect="light">切片 {{ i + 1 }}</el-tag><span>{{ c.length }} 字符</span></div>
                <div class="chunk-content">{{ c }}</div>
              </div>
            </div>
          </div>
        </el-tab-pane>

        <el-tab-pane name="context" label="上下文增强">
          <div class="tab-content narrow">
            <el-form label-position="top">
              <el-form-item label="启用上下文增强">
                <el-switch v-model="contextEnhance" />
                <div class="field-tip">给切片补充所属文档标题、章节路径与摘要，避免单段语义残缺</div>
              </el-form-item>
              <el-form-item label="增强模板">
                <el-input v-model="contextTemplate" type="textarea" :rows="8" :disabled="!contextEnhance" />
              </el-form-item>
              <div class="template-vars">
                可用变量：
                <el-tag v-for="v in ['{doc_title}', '{section_path}', '{section_summary}', '{chunk_content}']" :key="v" size="small" effect="plain">{{ v }}</el-tag>
              </div>
            </el-form>
            <el-alert type="info" :closable="false" title="版本说明"
              description="修改增强模板会生成新的切分版本，已有切片保留旧版本可回溯，建议先在小范围知识库验证效果。" />
          </div>
        </el-tab-pane>

        <el-tab-pane name="recall" label="召回配置">
          <div class="tab-content narrow">
            <el-form label-position="top">
              <el-form-item :label="`向量权重 ${vectorWeight.toFixed(2)} / BM25 权重 ${bm25Weight.toFixed(2)}`">
                <el-slider v-model="vectorWeight" :min="0" :max="1" :step="0.05" show-input />
              </el-form-item>
              <el-row :gutter="20">
                <el-col :span="12"><el-form-item label="Top-K"><el-input-number v-model="topK" :min="1" :max="50" style="width:100%" /></el-form-item></el-col>
                <el-col :span="12"><el-form-item label="相似度阈值"><el-input-number v-model="threshold" :min="0" :max="1" :step="0.01" style="width:100%" /></el-form-item></el-col>
              </el-row>
              <el-form-item label="元数据过滤条件">
                <el-input v-model="metadataFilter" />
                <div class="field-tip">检索期按状态、有效期、密级与部门过滤，过期文档自动降权</div>
              </el-form-item>
              <el-form-item label="查询改写与扩召回">
                <el-switch v-model="contextEnhance" />
                <div class="field-tip">同义扩展、指代消解、多问题拆分；已接入术语词典 126 条</div>
              </el-form-item>
            </el-form>
          </div>
        </el-tab-pane>

        <el-tab-pane name="rerank" label="重排配置">
          <div class="tab-content narrow">
            <el-form label-position="top">
              <el-form-item label="启用 Cross-Encoder 重排">
                <el-switch v-model="rerankEnabled" />
              </el-form-item>
              <el-form-item label="重排模型">
                <el-select v-model="rerankModel" style="width:100%" :disabled="!rerankEnabled">
                  <el-option v-for="m in ['bge-reranker-v2-m3', 'mxbai-rerank-large', 'cohere-rerank-3.5']" :key="m" :label="m" :value="m" />
                </el-select>
              </el-form-item>
              <el-form-item label="重排后保留数量">
                <el-input-number v-model="keepCount" :min="1" :max="20" style="width:100%" :disabled="!rerankEnabled" />
              </el-form-item>
            </el-form>
            <el-alert type="success" :closable="false" title="效果数据"
              description="在当前知识库黄金集上，开启重排后 Recall@5 由 89.7% 提升至 92.4%，平均增加 180ms 时延。" />
          </div>
        </el-tab-pane>

        <el-tab-pane name="graph" label="图谱增强">
          <div class="tab-content narrow">
            <el-form label-position="top">
              <el-form-item label="启用图谱增强层">
                <el-switch v-model="graphEnabled" />
              </el-form-item>
            </el-form>
            <el-alert type="warning" :closable="false" title="V1.5 后置能力"
              description="图谱增强不作为 V1 独立模块。仅当评测数据显示多跳 / 关系密集问题占比显著时，才作为检索配置中的可选增强层叠加。" />
          </div>
        </el-tab-pane>
      </el-tabs>
    </el-card>
  </div>
</template>

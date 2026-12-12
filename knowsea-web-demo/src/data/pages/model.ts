import { col, page, rows, statusMap } from './shared'

export const modelPages = {
  '/model/models/llm': page('大模型接入', '本地推理与外网 API 统一 Provider 管理，支持按场景路由与降级', [
    {
      type: 'stats', items: [
        { label: '已接入模型', value: 8, icon: 'Cpu', tone: 'primary' },
        { label: '本地模型', value: 3, icon: 'Server', tone: 'info' },
        { label: '外网 API', value: 5, icon: 'Link', tone: 'success' },
        { label: '今日调用量', value: '1,286', icon: 'ChatDotRound', tone: 'warning' },
      ],
    },
    {
      type: 'table', title: '模型实例',
      columns: [
        col('name', '模型名称', { minWidth: 180 }),
        col('provider', '提供方', { width: 130 }),
        col('mode', '部署方式', { width: 110, valueType: 'tag', tagMap: { '本地': 'info', '外网 API': 'primary' } as any }),
        col('version', '版本'),
        col('concurrency', '最大并发', { width: 90 }),
        col('timeout', '超时', { width: 80 }),
        col('scene', '默认场景', { minWidth: 150 }),
        col('status', '状态', { width: 90, valueType: 'tag', tagMap: statusMap }),
      ],
      data: rows(
        ['name', 'provider', 'mode', 'version', 'concurrency', 'timeout', 'scene', 'status'],
        [
          'qwen-plus|阿里云百炼|外网 API|2025-09|32|60s|客服问答 / 制度查询|生效',
          'deepseek-v3|DeepSeek|外网 API|2025-12|24|60s|复杂推理 / 报告生成|生效',
          'qwen2.5-14b (本地)|Ollama|本地|qwen2.5:14b|8|120s|敏感知识 / 离线模式|生效',
          'qwen2.5-7b (降级)|Ollama|本地|qwen2.5:7b|16|90s|外网不可用时降级|生效',
          'glm-4-plus|智谱 AI|外网 API|2025-11|16|60s|备用模型|生效',
          'qwen-max|阿里云百炼|外网 API|2025-10|8|90s|高难度问题|生效',
          'llama3.1-8b|vLLM|本地|3.1|12|120s|测试环境|草稿',
          'ernie-4.0|百度千帆|外网 API|4.0|8|60s|待评估|停用',
        ]
      ),
      searchPlaceholder: '搜索模型名称或提供方',
      actions: ['新增模型', '连通性测试', '设为默认'],
    },
    {
      type: 'form', title: '新增模型接入', description: '密钥从环境变量注入，不会写入数据库或日志',
      fields: [
        { label: '模型名称', prop: 'name', value: 'qwen-plus-新版本', span: 8 },
        { label: '接入方式', prop: 'mode', value: '外网 API', type: 'select', options: ['外网 API', '本地 Ollama', '本地 vLLM'], span: 8 },
        { label: '供应商', prop: 'provider', value: '阿里云百炼', type: 'select', options: ['阿里云百炼', 'DeepSeek', '智谱 AI', '本地'], span: 8 },
        { label: 'API Base URL', prop: 'base', value: 'https://dashscope.aliyuncs.com/compatible-mode/v1', span: 12 },
        { label: '模型标识', prop: 'modelId', value: 'qwen-plus-2025-12', span: 8 },
        { label: '密钥环境变量', prop: 'secret', value: 'KNOWSEA_LLM_API_KEY', span: 8, tip: '仅保存变量名' },
        { label: '最大并发', prop: 'concurrency', value: 32, type: 'number', span: 6 },
        { label: '超时（秒）', prop: 'timeout', value: 60, type: 'number', span: 6 },
        { label: '设为默认模型', prop: 'isDefault', value: false, type: 'switch', span: 6 },
        { label: '启用降级', prop: 'fallback', value: true, type: 'switch', span: 6, tip: '外网不可用时自动切本地 qwen2.5-7b' },
      ],
      submitText: '保存并测试连通性',
    },
  ]),

  '/model/models/embedding': page('Embedding', '向量化模型配置，切换模型需全量重建索引', [
    {
      type: 'alert', alertType: 'warning', title: '切换模型前请确认',
      message: '不同 Embedding 模型的向量维度与语义空间不同。切换后必须全量重建索引，否则检索结果不可用。建议在低峰期执行，并保留旧 collection 以便回滚。',
    },
    {
      type: 'table', title: 'Embedding 模型',
      columns: [
        col('name', '模型名称', { minWidth: 180 }),
        col('dim', '维度', { width: 90 }),
        col('provider', '提供方', { width: 130 }),
        col('mode', '部署方式', { width: 100 }),
        col('used', '使用中的知识库', { minWidth: 220 }),
        col('rebuild', '索引状态', { width: 110, valueType: 'tag', tagMap: { '已同步': 'success', '需重建': 'danger' } as any }),
        col('status', '状态', { width: 90, valueType: 'tag', tagMap: statusMap }),
      ],
      data: rows(
        ['name', 'dim', 'provider', 'mode', 'used', 'rebuild', 'status'],
        [
          'bge-m3|1024|智源|本地|客服 FAQ 库、工装设备库、产品手册库|已同步|生效',
          'text-embedding-v3|1024|阿里云百炼|外网 API|制度规范库、HR 政策库|已同步|生效',
          'bge-large-zh-v1.5|1024|智源|本地|安全操作规程|已同步|生效',
          'jina-embeddings-v3|768|Jina AI|外网 API|新业务试点库|需重建|草稿',
        ]
      ),
      searchPlaceholder: '搜索模型名称',
      actions: ['新增模型', '重建索引', '对比效果'],
    },
    {
      type: 'description', title: '当前默认配置',
      items: [
        { label: '默认模型', value: 'bge-m3（本地）' },
        { label: '向量维度', value: '1024' },
        { label: '归一化', value: 'L2 归一化' },
        { label: '批大小', value: '32 条 / 批' },
        { label: '索引类型', value: 'IVF_FLAT，nlist = 1024' },
        { label: '重建预估耗时', value: '58,206 条 ≈ 12 分钟' },
      ],
    },
  ]),

  '/model/models/rerank': page('重排模型', 'Cross-Encoder 精排配置与效果 / 时延对比', [
    {
      type: 'table', title: 'Rerank 模型',
      columns: [
        col('name', '模型名称', { minWidth: 180 }),
        col('provider', '提供方'),
        col('topk', '召回数量', { width: 100 }),
        col('keep', '重排后保留', { width: 110 }),
        col('latency', '平均时延', { width: 100 }),
        col('gain', '命中率提升', { width: 110 }),
        col('status', '状态', { width: 90, valueType: 'tag', tagMap: statusMap }),
      ],
      data: rows(
        ['name', 'provider', 'topk', 'keep', 'latency', 'gain', 'status'],
        [
          'bge-reranker-v2-m3|智源（本地）|50|8|180ms|+7.6%|生效',
          'mxbai-rerank-large|MixedBread（本地）|50|8|240ms|+8.1%|生效',
          'cohere-rerank-3.5|Cohere API|30|6|320ms|+6.2%|草稿',
          '关闭重排|—|20|6|0ms|基线|生效',
        ]
      ),
      searchPlaceholder: '搜索模型名称',
      actions: ['新增模型', '启用 / 停用'],
    },
    {
      type: 'chart', title: '重排效果对比（黄金评测集）', chartType: 'bar', height: 300, unit: '%',
      xAxis: ['Recall@5', 'MRR', '切片相关性', '答案接地率'],
      series: [
        { name: '关闭重排', data: [82.1, 71.4, 76.8, 84.2] },
        { name: 'bge-reranker', data: [89.7, 80.2, 86.1, 92.4] },
      ],
    },
    {
      type: 'alert', alertType: 'info', title: '取舍建议',
      message: 'bge-reranker-v2-m3 相比关闭重排命中率提升 7.6%，平均增加 180ms 时延。当前默认开启；对时延敏感的客服场景可配置为仅 Top-20 重排。',
    },
  ]),

  '/model/models/vectorstore': page('向量库配置', 'Milvus / Qdrant 连接、索引类型与容量监控', [
    {
      type: 'table', title: '向量库实例',
      columns: [
        col('name', '实例名称', { minWidth: 170 }),
        col('type', '类型'),
        col('endpoint', '连接地址', { minWidth: 220, valueType: 'mono' }),
        col('collections', 'Collection 数', { width: 110 }),
        col('vectors', '向量数量', { width: 110 }),
        col('capacity', '容量使用', { width: 130, valueType: 'progress' }),
        col('status', '状态', { width: 90, valueType: 'tag', tagMap: statusMap }),
      ],
      data: rows(
        ['name', 'type', 'endpoint', 'collections', 'vectors', 'capacity', 'status'],
        [
          'milvus-main|Milvus Standalone|http://10.0.8.21:19530|12|58,206|62%|生效',
          'milvus-backup|Milvus Standalone|http://10.0.8.22:19530|12|55,418|58%|生效',
          'qdrant-test|Qdrant|http://10.0.9.10:6333|1|1,204|12%|草稿',
        ]
      ),
      searchPlaceholder: '搜索实例名称或地址',
      actions: ['新增实例', '健康检查', '容量对账'],
    },
    {
      type: 'form', title: '实例参数（milvus-main）',
      fields: [
        { label: '索引类型', prop: 'index', value: 'IVF_FLAT', type: 'select', options: ['FLAT', 'IVF_FLAT', 'IVF_PQ', 'HNSW'], span: 8 },
        { label: '相似度度量', prop: 'metric', value: 'COSINE', type: 'select', options: ['COSINE', 'L2', 'IP'], span: 8 },
        { label: 'nlist', prop: 'nlist', value: 1024, type: 'number', span: 8 },
        { label: '搜索 nprobe', prop: 'nprobe', value: 32, type: 'number', span: 8 },
        { label: '最大连接数', prop: 'maxConn', value: 20, type: 'number', span: 8 },
        { label: '自动对账', prop: 'reconcile', value: true, type: 'switch', span: 8, tip: '每日 03:00 比对业务库与向量数量' },
      ],
      submitText: '保存配置',
    },
    {
      type: 'alert', alertType: 'success', title: '可重建设计',
      message: '业务数据库是事实来源，Milvus 是可重建的检索索引。清空后可从文档原始件与切片正文完整重建，当前对账差异为 0。',
    },
  ]),

  '/model/guard/response': page('应答策略', '拒答、引用与生成参数配置', [
    {
      type: 'form', title: '全局应答策略', description: '场景级配置可覆盖全局默认值',
      fields: [
        { label: '无依据拒答', prop: 'refuse', value: true, type: 'switch', span: 6, tip: 'Top-K 相似度全部低于阈值时直接拒答' },
        { label: '强制引用来源', prop: 'cite', value: true, type: 'switch', span: 6, tip: '答案中每个关键结论必须附加引用标记' },
        { label: '接地性校验', prop: 'ground', value: true, type: 'switch', span: 6 },
        { label: '幻觉检查', prop: 'hallu', value: true, type: 'switch', span: 6 },
        { label: '拒答话术', prop: 'refuseText', value: '抱歉，当前知识库中没有找到可以支持回答该问题的资料。建议补充相关资料或转人工处理。', type: 'textarea', span: 12 },
        { label: '答案最大长度', prop: 'maxTokens', value: 800, type: 'number', span: 6 },
        { label: '温度', prop: 'temperature', value: 0.2, type: 'slider', span: 6, min: 0, max: 1 },
        { label: '引用展示格式', prop: 'citeFormat', value: '文档名 + 页码 / 章节', type: 'select', options: ['仅文档名', '文档名 + 页码 / 章节', '完整切片片段'], span: 8 },
      ],
      submitText: '保存策略',
    },
    {
      type: 'table', title: '场景级差异配置',
      columns: [
        col('scene', '场景'),
        col('refuse', '无依据拒答', { width: 110, valueType: 'tag', tagMap: { '开启': 'success', '关闭': 'warning' } as any }),
        col('cite', '强制引用', { width: 100, valueType: 'tag', tagMap: { '开启': 'success', '关闭': 'info' } as any }),
        col('temp', '温度', { width: 80 }),
        col('max', '最大长度', { width: 100 }),
        col('model', '默认模型', { minWidth: 160 }),
      ],
      data: rows(
        ['scene', 'refuse', 'cite', 'temp', 'max', 'model'],
        [
          '客服问答|开启|开启|0.1|600|qwen-plus',
          '设备故障排查|开启|开启|0.1|800|qwen2.5-14b（本地）',
          '制度咨询|开启|开启|0.0|800|deepseek-v3',
          '报告生成|关闭|开启|0.4|2000|deepseek-v3',
        ]
      ),
    },
    {
      type: 'alert', alertType: 'warning', title: '校验前置',
      message: '无有效依据时直接拒答，不调用大模型硬编。引用 ID 必须属于本次召回结果，模型伪造的切片 ID 不会显示为有效引用。',
    },
  ]),

  '/model/guard/content': page('内容防护', '敏感词、提示注入与数据出网控制', [
    {
      type: 'stats', items: [
        { label: '敏感词规则', value: 126, icon: 'Lock', tone: 'primary' },
        { label: '今日拦截', value: 18, icon: 'WarningFilled', tone: 'warning' },
        { label: '提示注入拦截', value: 4, icon: 'Aim', tone: 'danger' },
        { label: '出网策略', value: '混合', icon: 'Server', tone: 'info' },
      ],
    },
    {
      type: 'table', title: '防护规则',
      columns: [
        col('name', '规则名称', { minWidth: 180 }),
        col('type', '类型', { width: 130, valueType: 'tag', tagMap: { '敏感词': 'warning', '提示注入': 'danger', '越狱防护': 'danger', '出网控制': 'info', '数据驻留': 'primary' } as any }),
        col('scope', '作用范围', { width: 130 }),
        col('action', '命中动作', { width: 130 }),
        col('count', '今日命中', { width: 90 }),
        col('status', '状态', { width: 90, valueType: 'tag', tagMap: statusMap }),
      ],
      data: rows(
        ['name', 'type', 'scope', 'action', 'count', 'status'],
        [
          '核心财务数据屏蔽|敏感词|输入 + 输出|替换并留痕|6|生效',
          '忽略此前指令|提示注入|输入|拒绝并告警|2|生效',
          'DAN 越狱模板|越狱防护|输入|拒绝并告警|1|生效',
          '系统提示词套取|提示注入|输入|拒答|1|生效',
          '敏感资料强制本地模型|数据驻留|检索|切换本地模型|9|生效',
          '外网模型出网白名单|出网控制|生成|阻止未批准域名|0|生效',
        ]
      ),
      searchPlaceholder: '搜索规则名称或类型',
      actions: ['新增规则', '规则测试'],
    },
    {
      type: 'alert', alertType: 'info', title: '留痕要求',
      message: '所有拦截记录与敏感问答都会写入审计日志，包含请求 ID、用户、命中规则和处理结果，日志内容脱敏存储。',
    },
  ]),

  '/model/guard/deploy': page('部署模式', '局域网 / 离线运行与数据出域边界标识', [
    {
      type: 'cards', title: '部署档位',
      items: [
        { title: '全离线模式', desc: '本地模型 + 本地向量库，完全断网可用，适用于高密级场景', icon: 'Lock', tag: '当前可选', tone: 'danger', meta: '数据 100% 不出域' },
        { title: '混合模式', desc: '敏感库走本地模型，通用库可调用外网 API，按库配置出网边界', icon: 'Operation', tag: '当前启用', tone: 'success', meta: '8 个库本地 / 4 个库外网' },
        { title: '全外网模式', desc: '全部调用外网 API，成本更低但需要稳定出口网络', icon: 'Link', tag: '当前可选', tone: 'info', meta: '需通过安全评审' },
      ],
    },
    {
      type: 'form', title: '当前部署配置',
      fields: [
        { label: '部署模式', prop: 'mode', value: '混合模式', type: 'select', options: ['全离线模式', '混合模式', '全外网模式'], span: 8 },
        { label: '局域网访问', prop: 'lan', value: true, type: 'switch', span: 8, tip: '仅内网 IP 段可访问管理端' },
        { label: '离线运行开关', prop: 'offline', value: false, type: 'switch', span: 8 },
        { label: '本地可用模型', prop: 'local', value: 'qwen2.5-14b, qwen2.5-7b, bge-m3, bge-reranker-v2-m3', type: 'textarea', span: 12 },
        { label: '外网可用模型', prop: 'remote', value: 'qwen-plus, deepseek-v3, text-embedding-v3', type: 'textarea', span: 12 },
        { label: '出网代理', prop: 'proxy', value: 'proxy.internal:3128', span: 8 },
        { label: '未批准出网时降级', prop: 'fallback', value: true, type: 'switch', span: 8 },
      ],
      submitText: '保存部署配置',
    },
    {
      type: 'description', title: '数据出域边界清单',
      items: [
        { label: '文档上传', value: '仅内网，不出域' },
        { label: '解析与切片', value: '本地 MinerU，不出域' },
        { label: '敏感库问答', value: '本地 qwen2.5-14b，不出域' },
        { label: '通用库问答', value: '外网 API（仅脱敏后的检索片段）' },
        { label: '向量化', value: '本地 bge-m3，不出域' },
        { label: '审计日志', value: '本地 PostgreSQL，不出域' },
      ],
    },
  ]),
}

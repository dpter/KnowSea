import { col, page, rows, statusMap } from './shared'

export const scenePages = {
  '/scene/chat/history': page('会话记录', '历史问答、命中切片、token 与时延，未命中问题可提交复核', [
    {
      type: 'stats', items: [
        { label: '今日会话', value: 428, icon: 'ChatDotRound', tone: 'primary' },
        { label: '今日问答', value: '1,286', icon: 'Collection', tone: 'success' },
        { label: '未命中问题', value: 37, icon: 'Aim', tone: 'danger' },
        { label: '平均 token / 次', value: 842, icon: 'Coin', tone: 'info' },
      ],
    },
    {
      type: 'table', title: '问答记录',
      columns: [
        col('id', '会话 ID', { width: 140, valueType: 'mono' }),
        col('question', '问题', { minWidth: 260 }),
        col('kb', '路由知识库', { width: 130 }),
        col('hits', '命中切片', { width: 100 }),
        col('model', '调用模型', { width: 140 }),
        col('token', 'Token', { width: 80 }),
        col('latency', '时延', { width: 80 }),
        col('feedback', '反馈', { width: 90, valueType: 'tag', tagMap: { '赞': 'success', '踩': 'danger', '未命中': 'danger', '无': 'info' } as any }),
        col('time', '时间', { width: 150 }),
      ],
      data: rows(
        ['id', 'question', 'kb', 'hits', 'model', 'token', 'latency', 'feedback', 'time'],
        [
          'Q-0881|设备点检表在哪里下载？|工装设备库|3|qwen-plus|726|1.2s|赞|2026-12-11 13:58',
          'Q-0880|差旅报销标准是多少？|制度规范库|2|deepseek-v3|812|1.6s|无|2026-12-11 13:52',
          'Q-0879|工单超时如何升级处理？|客服 FAQ 库|4|qwen-plus|690|1.9s|赞|2026-12-11 13:47',
          'Q-0878|产线 A 设备报警代码 E027|工装设备库|0|qwen2.5-14b|128|0.8s|未命中|2026-12-11 13:41',
          'Q-0877|新员工试用期多久？|HR 政策库|2|deepseek-v3|758|2.1s|无|2026-12-11 13:35',
          'Q-0876|如何申请设备维修？|工装设备库|3|qwen-plus|804|1.4s|踩|2026-12-11 13:22',
          'Q-0875|产品质保期是多久？|产品手册库|2|qwen-plus|642|1.1s|赞|2026-12-11 12:58',
          'Q-0874|报销发票丢失怎么办？|制度规范库|1|deepseek-v3|588|1.7s|无|2026-12-11 12:44',
        ]
      ),
      searchPlaceholder: '搜索问题、会话 ID 或模型',
      actions: ['复盘再检索', '提交到复核队列', '导出记录'],
    },
    {
      type: 'alert', alertType: 'warning', title: '隐式信号',
      message: '系统自动记录未命中、二次追问、未采纳、转人工、低置信等隐式信号。Q-0878 与 Q-0876 已进入待复核优先级队列。',
    },
  ]),

  '/scene/integration/scenarios': page('接入场景', '客服 / 工单 / OA 嵌入配置，业务系统内免切页获取答案', [
    {
      type: 'cards', title: '典型接入方式',
      items: [
        { title: '页面内嵌组件', desc: '在业务系统页面嵌入问答气泡，用户无需跳转即可提问并查看溯源', icon: 'ChatDotRound', tag: '推荐', tone: 'success', meta: '客服工作台已上线' },
        { title: '单据自动推送', desc: '按工单 / 审批单内容自动检索相关知识并推送到侧边栏', icon: 'Tickets', tag: 'V1.5', tone: 'warning', meta: '工单系统规划中' },
        { title: '开放 API 调用', desc: '业务系统后端直接调用问答 / 检索接口，自定义展示模板', icon: 'Code', tag: '通用', tone: 'primary', meta: '已接入 3 个系统' },
      ],
    },
    {
      type: 'table', title: '已配置场景',
      columns: [
        col('name', '场景名称', { minWidth: 180 }),
        col('system', '业务系统'),
        col('mode', '接入方式', { width: 130 }),
        col('kb', '绑定知识库', { minWidth: 160 }),
        col('model', '默认模型', { width: 140 }),
        col('auth', '权限继承', { width: 100, valueType: 'tag', tagMap: { '开启': 'success', '关闭': 'info' } as any }),
        col('calls', '今日调用', { width: 90 }),
        col('status', '状态', { width: 90, valueType: 'tag', tagMap: statusMap }),
      ],
      data: rows(
        ['name', 'system', 'mode', 'kb', 'model', 'auth', 'calls', 'status'],
        [
          '客服工作台侧边栏|客服系统|页面内嵌|客服 FAQ 库|qwen-plus|开启|482|生效',
          '工单处理助手|工单系统|开放 API|客服 FAQ 库 + 产品手册库|qwen-plus|开启|216|生效',
          'OA 制度查询|OA 系统|页面内嵌|制度规范库|deepseek-v3|开启|145|生效',
          '设备维修建议|MES 系统|开放 API|工装设备库|qwen2.5-14b（本地）|开启|98|生效',
          '新人入职问答|人事系统|页面内嵌|HR 政策库|deepseek-v3|关闭|36|生效',
          '设备报警推送|MES 系统|单据推送|安全操作规程|qwen2.5-14b（本地）|开启|—|草稿',
        ]
      ),
      searchPlaceholder: '搜索场景或业务系统',
      actions: ['新建场景', '获取嵌入代码'],
    },
    {
      type: 'form', title: '场景参数（客服工作台侧边栏）',
      fields: [
        { label: '场景名称', prop: 'name', value: '客服工作台侧边栏', span: 8 },
        { label: '接入方式', prop: 'mode', value: '页面内嵌组件', type: 'select', options: ['页面内嵌组件', '单据自动推送', '开放 API'], span: 8 },
        { label: '默认知识库', prop: 'kb', value: '客服 FAQ 库', type: 'select', options: ['客服 FAQ 库', '产品手册库', '制度规范库'], span: 8 },
        { label: '默认模型', prop: 'model', value: 'qwen-plus', type: 'select', options: ['qwen-plus', 'deepseek-v3', 'qwen2.5-14b（本地）'], span: 8 },
        { label: '权限继承方式', prop: 'auth', value: '按登录用户继承', type: 'select', options: ['按登录用户继承', '按单据归属部门', '固定服务账号'], span: 8 },
        { label: '展示模板', prop: 'template', value: '紧凑卡片（答案 + 引用）', type: 'select', options: ['紧凑卡片（答案 + 引用）', '完整对话', '仅答案'], span: 8 },
        { label: '显示反馈入口', prop: 'feedback', value: true, type: 'switch', span: 8 },
      ],
      submitText: '保存场景配置',
    },
  ]),

  '/scene/integration/api': page('开放 API', 'API Key 管理、鉴权、配额与在线调试', [
    {
      type: 'stats', items: [
        { label: '有效 API Key', value: 9, icon: 'Key', tone: 'primary' },
        { label: '今日调用', value: '2,841', icon: 'Operation', tone: 'success' },
        { label: '限额使用率', value: '68%', icon: 'Coin', tone: 'warning' },
        { label: '调用错误率', value: '0.8%', icon: 'WarningFilled', tone: 'info' },
      ],
    },
    {
      type: 'table', title: 'API Key',
      columns: [
        col('name', '名称', { minWidth: 160 }),
        col('key', 'Key（脱敏）', { width: 190, valueType: 'mono' }),
        col('system', '绑定系统'),
        col('scope', '允许接口', { minWidth: 210 }),
        col('quota', '每日配额', { width: 100 }),
        col('used', '今日已用', { width: 100 }),
        col('status', '状态', { width: 90, valueType: 'tag', tagMap: statusMap }),
      ],
      data: rows(
        ['name', 'key', 'system', 'scope', 'quota', 'used', 'status'],
        [
          '客服系统生产|ks_live_8f3a••••••••|客服系统|问答检索, 纯检索|5000|1284|生效',
          '工单系统生产|ks_live_21b7••••••••|工单系统|问答检索, 文档入库|3000|892|生效',
          'MES 生产|ks_live_9c04••••••••|MES 系统|纯检索|2000|416|生效',
          'OA 生产|ks_live_77e1••••••••|OA 系统|问答检索|2000|149|生效',
          '联调测试|ks_test_04a2••••••••|开发环境|全部|500|86|生效',
          '旧版客服 Key|ks_live_aa19••••••••|客服系统|问答检索|5000|0|停用',
        ]
      ),
      searchPlaceholder: '搜索名称或系统',
      actions: ['新建 API Key', '轮换密钥', '查看调用日志'],
    },
    {
      type: 'code', title: '问答接口调用示例', language: 'bash',
      code: `curl -X POST https://knowsea.example.com/api/v1/chat/completions \\
  -H "Authorization: Bearer $KNOWSEA_API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{
    "knowledge_base_ids": ["kb-customer-faq"],
    "question": "工单超时如何升级处理？",
    "session_id": "sess-881",
    "top_k": 8,
    "with_citations": true
  }'`,
    },
    {
      type: 'description', title: '接口清单',
      items: [
        { label: 'POST /api/v1/chat/completions', value: '问答检索，返回答案与溯源引用' },
        { label: 'POST /api/v1/retrieval/search', value: '纯检索，返回候选切片与分数' },
        { label: 'POST /api/v1/documents', value: '文档入库，异步返回任务 ID' },
        { label: 'GET /api/v1/chat/sessions', value: '会话记录查询' },
        { label: '鉴权方式', value: 'Bearer API Key；支持 IP 白名单与配额限流' },
      ],
    },
  ]),

  '/scene/integration/routing': page('检索路由', '按意图 / 单据类型路由知识库，配置检索模式', [
    {
      type: 'table', title: '路由规则',
      columns: [
        col('id', '规则 ID', { width: 100, valueType: 'mono' }),
        col('name', '规则名称', { minWidth: 180 }),
        col('condition', '匹配条件', { minWidth: 240 }),
        col('kb', '目标知识库', { minWidth: 200 }),
        col('mode', '检索模式', { width: 120, valueType: 'tag', tagMap: { '混合检索': 'success', '纯向量': 'info', '图谱增强': 'warning' } as any }),
        col('priority', '优先级', { width: 80 }),
        col('status', '状态', { width: 90, valueType: 'tag', tagMap: statusMap }),
      ],
      data: rows(
        ['id', 'name', 'condition', 'kb', 'mode', 'priority', 'status'],
        [
          'R-01|设备故障类|意图 = 设备故障 / 报警代码|工装设备库, 安全操作规程|混合检索|10|生效',
          'R-02|客服工单类|来源系统 = 客服系统|客服 FAQ 库, 产品手册库|混合检索|20|生效',
          'R-03|制度咨询类|意图 = 制度 / 报销 / 假期|制度规范库, HR 政策库|混合检索|30|生效',
          'R-04|产品咨询类|意图 = 产品 / 参数 / 质保|产品手册库|混合检索|40|生效',
          'R-05|跨库兜底|以上均未命中|全部生效库|混合检索|99|生效',
          'R-06|图谱增强试点|问题类型 = 多跳关系|产品手册库|图谱增强|50|草稿',
        ]
      ),
      searchPlaceholder: '搜索规则名称或条件',
      actions: ['新建规则', '路由测试'],
    },
    {
      type: 'form', title: '全局检索设置',
      fields: [
        { label: '默认检索模式', prop: 'mode', value: '混合检索（向量 + BM25）', type: 'select', options: ['纯向量', 'BM25', '混合检索（向量 + BM25）', '图谱增强（V1.5）'], span: 8 },
        { label: '跨库联合检索', prop: 'cross', value: true, type: 'switch', span: 6, tip: '未命中单库时自动扩大到其他库' },
        { label: '查询改写', prop: 'rewrite', value: true, type: 'switch', span: 6, tip: '同义扩展、指代消解与多问题拆分' },
        { label: '意图识别模型', prop: 'intent', value: 'qwen2.5-7b（本地）', type: 'select', options: ['qwen2.5-7b（本地）', 'qwen-plus', '规则匹配'], span: 8 },
        { label: '最大联合库数', prop: 'maxKb', value: 3, type: 'number', span: 8 },
      ],
      submitText: '保存路由配置',
    },
    {
      type: 'alert', alertType: 'info', title: '权限裁剪',
      message: '路由选库后、混合召回前会按当前用户身份进行权限裁剪，答案与溯源都不会泄露无权访问的知识库、文档或切片。',
    },
  ]),
}

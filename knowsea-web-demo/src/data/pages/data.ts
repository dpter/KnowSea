import { col, page, rows, statusMap } from './shared'

export const dataPages = {
  '/data/sources/connectors': page('业务连接器', '共享盘 / 文档平台 / 数据库 / 工单 OA / 网页抓取', [
    {
      type: 'cards', title: '预置对接模板',
      items: [
        { title: '共享盘', desc: '按目录增量拉取文件，继承目录权限与更新人信息', icon: 'Folder', tag: '文件类', tone: 'primary', meta: '已配置 3 个' },
        { title: '文档协作平台', desc: '拉取空间与文档树，支持在线文档导出', icon: 'Document', tag: '文件类', tone: 'primary', meta: '已配置 1 个' },
        { title: '数据库', desc: '按 SQL 查询结果生成结构化知识条目', icon: 'Coin', tag: '结构化', tone: 'success', meta: '待配置' },
        { title: '工单 / OA', desc: '同步已解决工单与审批制度，沉淀标准答案', icon: 'Tickets', tag: '业务类', tone: 'warning', meta: 'V1.5 规划' },
        { title: '网页抓取', desc: '按站点与规则抓取帮助中心页面', icon: 'Link', tag: '网页类', tone: 'info', meta: '已配置 2 个' },
      ],
    },
    {
      type: 'table', title: '连接器实例',
      columns: [
        col('name', '连接器名称', { minWidth: 190 }),
        col('type', '类型'),
        col('scope', '拉取范围', { minWidth: 200 }),
        col('inherit', '权限继承', { width: 100, valueType: 'tag', tagMap: { '开启': 'success', '关闭': 'info' } as any }),
        col('count', '文档数', { width: 90 }),
        col('status', '状态', { width: 100, valueType: 'tag', tagMap: statusMap }),
        col('last', '上次同步', { width: 150 }),
      ],
      data: rows(
        ['name', 'type', 'scope', 'inherit', 'count', 'status', 'last'],
        [
          '制度文件共享盘|共享盘|\\\\nas\\policy\\*|开启|486|生效|2026-12-11 12:30',
          '产品规格文档库|文档协作平台|产品中心 / 全部空间|开启|312|生效|2026-12-11 11:45',
          '帮助中心站点|网页抓取|help.example.com/docs/**|关闭|158|生效|2026-12-11 10:12',
          '客服知识共享盘|共享盘|\\\\nas\\support\\faq|开启|226|生效|2026-12-10 18:20',
          '设备手册目录|共享盘|\\\\nas\\equipment\\manual|开启|94|生效|2026-12-10 16:05',
          '内部 FAQ 站点|网页抓取|intranet.example.com/faq|关闭|63|停用|2026-12-08 09:30',
        ]
      ),
      searchPlaceholder: '搜索连接器名称或类型',
      actions: ['新建连接器'],
    },
    {
      type: 'form', title: '新建连接器（示例配置）', description: '保存后仅创建配置，实际拉取由后台同步任务执行',
      fields: [
        { label: '连接器名称', prop: 'name', value: '财务制度共享盘', span: 8 },
        { label: '连接器类型', prop: 'type', value: '共享盘', type: 'select', options: ['共享盘', '文档协作平台', '数据库', '网页抓取'], span: 8 },
        { label: '目标知识库', prop: 'kb', value: '制度规范库', type: 'select', options: ['制度规范库', '客服 FAQ 库', '工装设备库'], span: 8 },
        { label: '连接地址', prop: 'url', value: '\\\\nas\\finance\\policy', span: 12 },
        { label: '拉取范围', prop: 'scope', value: '仅 .pdf / .docx，排除 ~$ 临时文件', span: 12 },
        { label: '权限继承', prop: 'inherit', value: true, type: 'switch', span: 6, tip: '将源系统的部门、密级、可见范围写入文档元数据' },
        { label: '同步频率', prop: 'freq', value: '每日 02:00', type: 'select', options: ['实时', '每小时', '每日 02:00', '手动'], span: 6 },
      ],
      submitText: '保存连接器',
    },
  ]),

  '/data/sources/sync': page('同步任务', '增量同步、变更检测与失效文档下线', [
    {
      type: 'stats', items: [
        { label: '今日同步任务', value: 28, icon: 'Refresh', tone: 'primary' },
        { label: '新增 / 更新文档', value: '46 / 12', icon: 'Document', tone: 'success' },
        { label: '失败任务', value: 2, icon: 'WarningFilled', tone: 'danger' },
        { label: '下次同步', value: '02:00', icon: 'Clock', tone: 'info' },
      ],
    },
    {
      type: 'table', title: '同步任务记录',
      columns: [
        col('id', '任务 ID', { width: 130, valueType: 'mono' }),
        col('source', '来源连接器'),
        col('mode', '同步模式', { width: 110 }),
        col('changed', '变更检测', { width: 130 }),
        col('added', '新增', { width: 80 }),
        col('updated', '更新', { width: 80 }),
        col('offline', '下线', { width: 80 }),
        col('status', '状态', { width: 100, valueType: 'tag', tagMap: statusMap }),
        col('time', '执行时间', { width: 150 }),
      ],
      data: rows(
        ['id', 'source', 'mode', 'changed', 'added', 'updated', 'offline', 'status', 'time'],
        [
          'S-1208|制度文件共享盘|增量|Hash + 修改时间|4|2|1|成功|2026-12-11 12:30',
          'S-1207|产品规格文档库|增量|Hash + 修改时间|8|3|0|成功|2026-12-11 11:45',
          'S-1206|帮助中心站点|全量|页面 ETag|12|5|2|成功|2026-12-11 10:12',
          'S-1205|客服知识共享盘|增量|Hash + 修改时间|2|1|0|成功|2026-12-11 08:30',
          'S-1204|设备手册目录|增量|修改时间|0|0|0|成功|2026-12-10 16:05',
          'S-1203|内部 FAQ 站点|增量|Hash|—|—|—|失败|2026-12-10 02:00',
        ]
      ),
      searchPlaceholder: '搜索任务或连接器',
      actions: ['立即同步', '查看失败详情'],
    },
    {
      type: 'alert', alertType: 'info', title: '下线策略',
      message: '源端文档删除或移出拉取范围时，平台会先将库内对应版本标记为「过期」并停止召回，原始版本保留可回溯，7 天后按留存策略归档。',
    },
  ]),

  '/data/knowledge/list': page('知识库列表', '多库隔离，按业务线 / 项目划分知识域', [
    {
      type: 'stats', items: [
        { label: '知识库总数', value: 12, icon: 'FolderOpened', tone: 'primary' },
        { label: '生效中', value: 10, icon: 'CircleCheck', tone: 'success' },
        { label: '已停用', value: 2, icon: 'WarningFilled', tone: 'danger' },
        { label: '本月新增', value: 2, icon: 'Plus', tone: 'info' },
      ],
    },
    {
      type: 'table', title: '全部知识库',
      columns: [
        col('name', '知识库名称', { minWidth: 180 }),
        col('domain', '业务域'),
        col('docs', '文档数', { width: 90 }),
        col('chunks', '切片数', { width: 100 }),
        col('models', '关联模型', { minWidth: 200 }),
        col('scope', '可见范围', { width: 120 }),
        col('status', '状态', { width: 100, valueType: 'tag', tagMap: statusMap }),
        col('owner', '创建人', { width: 90 }),
      ],
      data: rows(
        ['name', 'domain', 'docs', 'chunks', 'models', 'scope', 'status', 'owner'],
        [
          '客服 FAQ 库|客户服务|1,026|18,420|qwen-plus / bge-m3 / bge-reranker|全公司|生效|李娜',
          '工装设备库|生产制造|864|14,206|qwen-plus / bge-m3 / bge-reranker|生产部|生效|张伟',
          '制度规范库|行政合规|486|9,312|deepseek-v3 / bge-m3|全公司|生效|李娜',
          '产品手册库|产品研发|612|8,940|qwen-plus / bge-m3 / bge-reranker|产品中心|生效|王强',
          'HR 政策库|人力资源|238|3,108|deepseek-v3 / bge-m3|全公司|生效|陈静',
          '售后服务库|客户服务|326|2,884|qwen-plus / bge-m3|客服部|生效|李娜',
          '安全操作规程|生产制造|142|1,206|本地 qwen2.5 / bge-m3|生产部|生效|张伟',
          '新业务试点库|战略|48|126|deepseek-v3 / bge-m3|试点组|草稿|王强',
          '旧版产品库|产品研发|—|—|—|产品中心|停用|王强',
        ]
      ),
      searchPlaceholder: '搜索知识库名称或业务域',
      actions: ['新建知识库', '复制', '归档'],
    },
    {
      type: 'alert', alertType: 'success', title: '检索优先级',
      message: '同等相关度下优先召回「生效 + 最新版本 + 未过期」的文档；过期版本自动降权但保留可回溯。',
    },
  ]),

  '/data/knowledge/documents': page('文档管理', '版本、有效期、标签与密级治理核心', [
    {
      type: 'stats', items: [
        { label: '文档总数', value: '3,842', icon: 'Document', tone: 'primary' },
        { label: '生效中', value: '3,516', icon: 'CircleCheck', tone: 'success' },
        { label: '即将到期', value: 24, icon: 'Clock', tone: 'warning' },
        { label: '已过期', value: 8, icon: 'WarningFilled', tone: 'danger' },
      ],
    },
    {
      type: 'table', title: '文档列表',
      columns: [
        col('name', '文档名称', { minWidth: 250 }),
        col('kb', '所属知识库', { width: 130 }),
        col('version', '版本', { width: 80 }),
        col('valid', '有效期至', { width: 120 }),
        col('status', '状态', { width: 90, valueType: 'tag', tagMap: statusMap }),
        col('dept', '部门', { width: 100 }),
        col('level', '密级', { width: 90, valueType: 'tag', tagMap: { '公开': 'success', '内部': 'info', '机密': 'danger' } as any }),
        col('tags', '标签', { minWidth: 170 }),
        col('uploader', '上传人', { width: 90 }),
        col('time', '更新时间', { width: 150 }),
      ],
      data: rows(
        ['name', 'kb', 'version', 'valid', 'status', 'dept', 'level', 'tags', 'uploader', 'time'],
        [
          '设备点检表 V3.2.pdf|工装设备库|V3.2|2027-12-31|生效|生产部|内部|点检,设备,操作规范|张伟|2026-12-11 13:58',
          '差旅管理制度 V2.1.docx|制度规范库|V2.1|2027-06-30|生效|财务部|内部|差旅,报销,制度|李娜|2026-12-11 13:41',
          '工单处理 SOP.md|客服 FAQ 库|V1.8|长期|生效|客服部|公开|工单,升级,时效|系统|2026-12-11 13:53',
          '2026 产品手册.pdf|产品手册库|V2.0|2027-01-31|生效|产品中心|内部|产品,参数,手册|王强|2026-12-11 13:56',
          '员工手册 2026.pdf|HR 政策库|V4.1|2026-12-31|生效|人力资源部|内部|员工,假期,福利|陈静|2026-12-11 13:35',
          '设备维护记录.xlsx|工装设备库|V1.3|2026-12-20|草稿|生产部|内部|维护,记录|张伟|2026-12-11 13:50',
          '质量管理规范.pdf|制度规范库|V3.0|2026-12-18|生效|质量部|内部|质量,规范|王强|2026-12-11 13:44',
          '安全操作规程 V1.2.pdf|安全操作规程|V1.2|2027-03-31|生效|生产部|机密|安全,操作|张伟|2026-12-10 16:12',
          '旧版差旅制度 V1.9.pdf|制度规范库|V1.9|2026-12-10|过期|财务部|内部|差旅,历史|李娜|2026-06-30 10:20',
          '客服话术汇总.docx|客服 FAQ 库|V2.4|长期|停用|客服部|内部|话术,客服|李娜|2026-12-11 13:47',
        ]
      ),
      searchPlaceholder: '搜索文档名称、标签或上传人',
      actions: ['上传文档', '调整标签', '版本管理', '导出列表'],
    },
    {
      type: 'alert', alertType: 'warning', title: '有效期规则',
      message: '到期前 30 天触发预警；到期后自动降权并在 7 天后停止召回。请及时处理《质量管理规范》（6 天后到期）等 24 份文档。',
    },
  ]),

  '/data/knowledge/chunks': page('切片管理', '查看、编辑与校准切片，修改后触发局部重切分与重新向量化', [
    {
      type: 'stats', items: [
        { label: '切片总量', value: '58,206', icon: 'Files', tone: 'primary' },
        { label: '低质量切片', value: 186, icon: 'WarningFilled', tone: 'warning' },
        { label: '未命中切片', value: '1,204', icon: 'Aim', tone: 'info' },
        { label: '重复切片', value: 42, icon: 'Collection', tone: 'danger' },
      ],
    },
    {
      type: 'table', title: '切片列表',
      columns: [
        col('id', '切片 ID', { width: 120, valueType: 'mono' }),
        col('content', '内容摘要', { minWidth: 300 }),
        col('doc', '所属文档', { minWidth: 180 }),
        col('loc', '页码 / 章节', { width: 130 }),
        col('tags', '标签', { width: 140 }),
        col('quality', '质量分', { width: 90 }),
        col('hits', '命中次数', { width: 90 }),
        col('status', '向量状态', { width: 100, valueType: 'tag', tagMap: statusMap }),
      ],
      data: rows(
        ['id', 'content', 'doc', 'loc', 'tags', 'quality', 'hits', 'status'],
        [
          'C-88321|设备点检应按「日检—周检—月检」三级执行，日检由操作工在班前完成……|设备点检表 V3.2.pdf|P12 / 3.2 点检流程|点检,日检|92|186|生效',
          'C-88320|点检记录须在系统中留痕，发现异常立即上报班组长并挂起设备……|设备点检表 V3.2.pdf|P12 / 3.2 点检流程|点检,异常|88|142|生效',
          'C-88102|员工|员工手册 2026.pdf|P3 / 2.1|—|23|0|失败',
          'C-87940|差旅住宿标准：一线城市每晚不超过 500 元，其他城市 350 元……|差旅管理制度 V2.1.docx|P5 / 4.1 住宿|差旅,报销|95|231|生效',
          'C-87939|超过标准部分需提供书面说明并经部门负责人审批后方可报销……|差旅管理制度 V2.1.docx|P5 / 4.1 住宿|差旅,审批|90|118|生效',
          'C-86210|工单超时 30 分钟未响应自动升级至组长，60 分钟升级至主管……|工单处理 SOP.md|第 4 章 / 升级规则|工单,升级|94|302|生效',
          'C-86109|客服应在响应前先查看历史工单，避免重复询问用户已提供的信息……|工单处理 SOP.md|第 3 章 / 响应规范|客服|61|12|生效',
          'C-84033|E027 报警通常与安全门限位开关有关，需检查门磁与接线端子……|设备故障排查指南.pdf|P28 / 报警代码|设备,报警|86|4|生效',
        ]
      ),
      searchPlaceholder: '搜索切片内容、ID 或文档',
      actions: ['合并切片', '拆分切片', '编辑内容', '屏蔽'],
    },
    {
      type: 'alert', alertType: 'warning', title: '质量提示',
      message: '切片 C-88102 仅 23 字符且内容残缺，建议与相邻切片合并；另有 42 个切片重复度超过 85%，可在「重复切片」视图中批量处理。',
    },
  ]),

  '/data/jobs/pipeline': page('管线监控', '解析 → 清洗 → 标签抽取 → 上下文增强 → 切分 → 向量化 → 入库', [
    {
      type: 'steps', title: '当前文档处理进度：2026 产品手册.pdf',
      steps: [
        { title: '解析', desc: 'MinerU 4.2 · 214 页 · 耗时 3m12s', status: 'finish' },
        { title: '清洗', desc: '去除页眉页脚 1,284 处', status: 'finish' },
        { title: '标签抽取', desc: '自动标签 18 个 · 实体 36 个', status: 'finish' },
        { title: '上下文增强', desc: '注入标题与章节摘要 1,806 处', status: 'finish' },
        { title: '切分', desc: '章节结构化切分 · 2,418 个切片', status: 'process' },
        { title: '向量化', desc: 'bge-m3 · 等待中', status: 'wait' },
        { title: '入库索引', desc: 'Milvus · 等待中', status: 'wait' },
      ],
    },
    {
      type: 'table', title: '阶段产物明细',
      columns: [
        col('stage', '阶段'),
        col('duration', '耗时'),
        col('count', '产物数量', { width: 100 }),
        col('output', '产物说明', { minWidth: 260 }),
        col('status', '状态', { width: 100, valueType: 'tag', tagMap: statusMap }),
        col('detail', '产物 ID', { width: 130, valueType: 'mono' }),
      ],
      data: rows(
        ['stage', 'duration', 'count', 'output', 'status', 'detail'],
        [
          '解析|03:12|214|Markdown 正文 + 页码定位 + 表格结构|成功|PA-88414',
          '清洗|00:48|1,284|去页眉页脚、乱码与重复空白|成功|CL-88414',
          '标签抽取|01:06|54|自动标签 18 个，实体 36 个|成功|TG-88414',
          '上下文增强|00:37|1,806|注入文档标题 / 章节路径 / 摘要|成功|EN-88414',
          '切分|00:52|2,418|按章节层级切分，长度上限 800 字符|运行中|CK-88414',
          '向量化|—|—|bge-m3 · 1024 维|排队中|—',
          '入库索引|—|—|Milvus collection: kb_product_v2|排队中|—',
        ]
      ),
      searchPlaceholder: '搜索阶段或产物 ID',
      actions: ['查看产物明细'],
    },
    {
      type: 'progress', title: '总体进度',
      items: [
        { label: '解析与清洗', percent: 100, tone: 'success' },
        { label: '元数据与增强', percent: 100, tone: 'success' },
        { label: '切分', percent: 68, tone: 'primary' },
        { label: '向量化与入库', percent: 0, tone: 'info' },
      ],
    },
  ]),

  '/data/jobs/retry': page('失败重试', '按阶段查看失败原因，支持重试、跳过与人工介入', [
    {
      type: 'stats', items: [
        { label: '失败任务', value: 7, icon: 'WarningFilled', tone: 'danger' },
        { label: '可安全重试', value: 5, icon: 'RefreshRight', tone: 'success' },
        { label: '需人工介入', value: 2, icon: 'User', tone: 'warning' },
        { label: '今日已重试', value: 12, icon: 'Operation', tone: 'info' },
      ],
    },
    {
      type: 'table', title: '失败任务列表',
      columns: [
        col('id', '任务 ID', { width: 130, valueType: 'mono' }),
        col('doc', '文档', { minWidth: 220 }),
        col('stage', '失败阶段', { width: 110 }),
        col('reason', '失败原因', { minWidth: 260 }),
        col('code', '错误码', { width: 120, valueType: 'mono' }),
        col('attempt', '重试次数', { width: 90 }),
        col('action', '建议操作', { width: 110 }),
        col('time', '时间', { width: 150 }),
      ],
      data: rows(
        ['id', 'doc', 'stage', 'reason', 'code', 'attempt', 'action', 'time'],
        [
          'J-88416|员工手册 2026.pdf|切分|章节标题层级异常，第 7 章解析为空|PARSER_SECTION_EMPTY|2|人工介入|2026-12-11 13:48',
          'J-88392|扫描件合同.pdf|解析|OCR 置信度过低（0.51），表格区域无法识别|OCR_LOW_CONFIDENCE|1|人工介入|2026-12-11 11:22',
          'J-88388|设备维护记录.xlsx|标签抽取|实体抽取服务超时（30s）|EXTRACT_TIMEOUT|1|重试|2026-12-11 10:56',
          'J-88371|客服话术汇总.docx|向量化|Embedding 服务 429 限流|EMBEDDING_RATE_LIMIT|2|重试|2026-12-11 09:40',
          'J-88322|质量管理规范.pdf|入库索引|Milvus 连接短暂不可用|MILVUS_UNAVAILABLE|1|重试|2026-12-10 18:12',
          'J-88210|内部 FAQ 站点|同步|源站返回 403，凭证已过期|CONNECTOR_AUTH_EXPIRED|3|更新凭证|2026-12-10 02:00',
        ]
      ),
      searchPlaceholder: '搜索任务 ID、错误码或文档',
      actions: ['批量重试', '跳过任务', '查看日志'],
    },
    {
      type: 'alert', alertType: 'info', title: '幂等与隔离',
      message: '重试使用同一幂等键，不会产生重复版本或重复切片；解析产物与索引按版本隔离，失败重试不会污染已生效数据。',
    },
  ]),

  '/data/jobs/quality': page('质量校验', '切片长度、覆盖率、空切片与向量落库率校验', [
    {
      type: 'stats', items: [
        { label: '校验文档数', value: 246, icon: 'Document', tone: 'primary' },
        { label: '切片长度合规率', value: '96.8%', icon: 'Files', tone: 'success' },
        { label: '向量落库率', value: '99.7%', icon: 'Aim', tone: 'success' },
        { label: '异常切片', value: 186, icon: 'WarningFilled', tone: 'warning' },
      ],
    },
    {
      type: 'chart', title: '切片长度分布（字符数）', chartType: 'bar', height: 280, unit: '个',
      xAxis: ['0-100', '100-300', '300-500', '500-800', '800-1200', '1200+'],
      series: [{ name: '切片数量', data: [186, 3210, 18640, 24680, 8740, 750] }],
    },
    {
      type: 'table', title: '校验问题清单',
      columns: [
        col('id', '文档 / 切片', { width: 140, valueType: 'mono' }),
        col('type', '问题类型', { width: 130, valueType: 'tag', tagMap: { '空切片': 'danger', '乱码': 'danger', '过短': 'warning', '过长': 'warning', '重复': 'warning', '向量缺失': 'danger' } as any }),
        col('detail', '问题描述', { minWidth: 280 }),
        col('kb', '知识库', { width: 130 }),
        col('level', '严重程度', { width: 90, valueType: 'tag', tagMap: { '高': 'danger', '中': 'warning', '低': 'info' } as any }),
        col('status', '状态', { width: 100, valueType: 'tag', tagMap: statusMap }),
      ],
      data: rows(
        ['id', 'type', 'detail', 'kb', 'level', 'status'],
        [
          'C-88102|过短|切片仅 23 字符，语义不完整|HR 政策库|中|待处理',
          'C-87988|乱码|解析结果含不可见控制字符 12 处|制度规范库|高|处理中',
          'C-87340|重复|与 C-87339 内容重复度 92%|客服 FAQ 库|中|待处理',
          'C-87011|向量缺失|Milvus 中未找到对应向量 ID|工装设备库|高|成功',
          'C-86420|过长|切片 1,486 字符，超过上限 800|产品手册库|中|待处理',
          'C-86002|空切片|清洗后内容为空|客服 FAQ 库|高|成功',
        ]
      ),
      searchPlaceholder: '搜索切片 ID 或问题类型',
      actions: ['重新校验', '批量处理'],
    },
  ]),
}

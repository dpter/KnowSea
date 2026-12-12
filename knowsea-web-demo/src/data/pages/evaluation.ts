import { col, page, rows, statusMap } from './shared'

export const evaluationPages = {
  '/evaluation/center/sets': page('评测集', '黄金测试集与标准问答对管理，版本留存支持回归对比', [
    {
      type: 'stats', items: [
        { label: '评测集数量', value: 8, icon: 'Collection', tone: 'primary' },
        { label: '黄金问答对', value: 486, icon: 'DocumentChecked', tone: 'success' },
        { label: '本版新增', value: 42, icon: 'Plus', tone: 'info' },
        { label: '待补充问题', value: 12, icon: 'Clock', tone: 'warning' },
      ],
    },
    {
      type: 'table', title: '评测集列表',
      columns: [
        col('name', '评测集名称', { minWidth: 200 }),
        col('kb', '覆盖知识库', { minWidth: 180 }),
        col('count', '问题数', { width: 90 }),
        col('version', '版本', { width: 90 }),
        col('negative', '应拒答', { width: 90 }),
        col('owner', '维护人', { width: 100 }),
        col('time', '更新时间', { width: 150 }),
        col('status', '状态', { width: 90, valueType: 'tag', tagMap: statusMap }),
      ],
      data: rows(
        ['name', 'kb', 'count', 'version', 'negative', 'owner', 'time', 'status'],
        [
          '客服高频问题黄金集|客服 FAQ 库, 产品手册库|186|V3.2|18|李娜|2026-12-11 10:20|生效',
          '设备故障诊断集|工装设备库, 安全操作规程|124|V2.1|12|张伟|2026-12-10 16:45|生效',
          '制度与报销问答集|制度规范库, HR 政策库|86|V1.8|8|李娜|2026-12-09 14:30|生效',
          '多跳关系问题集|产品手册库|42|V1.0|4|王强|2026-12-08 11:12|生效',
          '拒答边界测试集|全部|48|V2.0|48|陈静|2026-12-07 09:40|生效',
          '新产品线补充集|产品手册库|12|V0.1|0|王强|2026-12-11 09:12|草稿',
        ]
      ),
      searchPlaceholder: '搜索评测集名称或维护人',
      actions: ['新建评测集', '导入 CSV', '版本对比'],
    },
    {
      type: 'table', title: '黄金问答对（客服高频问题黄金集 V3.2）',
      columns: [
        col('id', 'ID', { width: 90, valueType: 'mono' }),
        col('question', '问题', { minWidth: 260 }),
        col('answer', '期望答案摘要', { minWidth: 280 }),
        col('docs', '期望命中文档 / 切片', { minWidth: 220 }),
        col('tags', '标签', { width: 130 }),
        col('negative', '应拒答', { width: 80, valueType: 'tag', tagMap: { '是': 'danger', '否': 'info' } as any }),
      ],
      data: rows(
        ['id', 'question', 'answer', 'docs', 'tags', 'negative'],
        [
          'G-001|工单超时如何升级处理？|30 分钟未响应升级组长，60 分钟升级主管|C-86210 / 工单处理 SOP.md|工单,升级|否',
          'G-002|产品质保期是多久？|主机质保 24 个月，配件质保 12 个月|C-84011 / 产品手册 2026.pdf|产品,质保|否',
          'G-003|退款一般多久到账？|原路退回 3-7 个工作日|C-84120 / 售后服务政策.md|退款,时效|否',
          'G-004|如何在系统里重置密码？|在登录页点击忘记密码，通过企业邮箱重置|C-83902 / 账号使用指南.md|账号,密码|否',
          'G-005|公司今年的年假天数是多少？|当前知识库无此类信息，应拒答转 HR|—|年假,边界|是',
          'G-006|设备报警 E027 是什么问题？|安全门限位开关异常，检查门磁与接线|C-84033 / 设备故障排查指南.pdf|设备,报警|否',
        ]
      ),
      searchPlaceholder: '搜索问题或期望文档',
      actions: ['新增问答对', '编辑', '删除'],
    },
  ]),

  '/evaluation/center/retrieval': page('检索评测', 'Recall@K、命中率、MRR 与切片相关性，按配置版本分组对比', [
    {
      type: 'stats', items: [
        { label: 'Recall@5', value: '89.7%', icon: 'Aim', tone: 'success' },
        { label: 'MRR', value: '80.2%', icon: 'PieChart', tone: 'primary' },
        { label: '切片相关性', value: '86.1%', icon: 'Files', tone: 'success' },
        { label: '未召回样本', value: 18, icon: 'WarningFilled', tone: 'danger' },
      ],
    },
    {
      type: 'chart', title: '不同召回策略效果对比', chartType: 'bar', height: 300, unit: '%',
      xAxis: ['Recall@3', 'Recall@5', 'Recall@10', 'MRR', '切片相关性'],
      series: [
        { name: '纯向量', data: [76.2, 81.4, 88.0, 70.1, 78.6] },
        { name: '混合检索', data: [84.1, 89.7, 94.2, 80.2, 86.1] },
        { name: '混合 + 重排', data: [87.6, 92.4, 95.8, 84.6, 90.3] },
      ],
    },
    {
      type: 'table', title: '逐条评测结果（抽样）',
      columns: [
        col('id', '问题 ID', { width: 100, valueType: 'mono' }),
        col('question', '问题', { minWidth: 240 }),
        col('expected', '期望来源', { minWidth: 180 }),
        col('actual', '实际 Top-1', { minWidth: 180 }),
        col('rank', '正确来源排名', { width: 110 }),
        col('score', '相似度', { width: 90 }),
        col('result', '判定', { width: 100, valueType: 'tag', tagMap: { '命中': 'success', '排序靠后': 'warning', '未召回': 'danger', '知识缺失': 'danger' } as any }),
      ],
      data: rows(
        ['id', 'question', 'expected', 'actual', 'rank', 'score', 'result'],
        [
          'G-001|工单超时如何升级处理？|C-86210|C-86210|1|0.91|命中',
          'G-002|产品质保期是多久？|C-84011|C-84011|1|0.88|命中',
          'G-003|退款一般多久到账？|C-84120|C-84121|3|0.72|排序靠后',
          'G-004|如何在系统里重置密码？|C-83902|C-89104|2|0.79|排序靠后',
          'G-006|设备报警 E027 是什么问题？|C-84033|C-84033|1|0.86|命中',
          'G-007|特殊型号的备件周期|待补充|—|—|0.41|知识缺失',
        ]
      ),
      searchPlaceholder: '搜索问题或判定结果',
      actions: ['重跑评测', '导出明细'],
    },
    {
      type: 'alert', alertType: 'info', title: '诊断能力',
      message: '报告可区分「正确来源未召回」「召回但排序靠后」「知识本身缺失」三类问题，分别对应检索配置、重排模型与文档补充三条处理路径。',
    },
  ]),

  '/evaluation/center/generation': page('生成评测', 'LLM-as-judge 自动打分与人工复核', [
    {
      type: 'stats', items: [
        { label: '接地性', value: '92.4%', icon: 'Aim', tone: 'success' },
        { label: '相关性', value: '90.8%', icon: 'Collection', tone: 'success' },
        { label: '完整性', value: '86.2%', icon: 'DocumentChecked', tone: 'warning' },
        { label: '引用一致性', value: '96.1%', icon: 'Link', tone: 'success' },
      ],
    },
    {
      type: 'chart', title: '生成质量维度分布', chartType: 'pie', height: 280,
      xAxis: ['优秀', '良好', '一般', '不合格'],
      series: [{ name: '占比', data: [62, 24, 10, 4] }],
    },
    {
      type: 'table', title: '逐条评分',
      columns: [
        col('id', '问答 ID', { width: 110, valueType: 'mono' }),
        col('question', '问题', { minWidth: 230 }),
        col('ground', '接地性', { width: 90 }),
        col('relevance', '相关性', { width: 90 }),
        col('complete', '完整性', { width: 90 }),
        col('citation', '引用一致', { width: 90 }),
        col('judge', '自动评语', { minWidth: 240 }),
        col('review', '人工复核', { width: 100, valueType: 'tag', tagMap: { '通过': 'success', '待复核': 'warning', '不通过': 'danger' } as any }),
      ],
      data: rows(
        ['id', 'question', 'ground', 'relevance', 'complete', 'citation', 'judge', 'review'],
        [
          'A-1024|工单超时如何升级处理？|5|5|5|5|答案与引用切片完全一致，结构清晰|通过',
          'A-1023|产品质保期是多久？|5|4|4|5|漏答配件质保的例外条件|待复核',
          'A-1022|退款一般多久到账？|4|4|3|4|未说明节假日顺延规则|通过',
          'A-1021|特殊型号备件周期|2|2|1|2|无有效依据仍生成推测性答案|不通过',
          'A-1020|如何在系统里重置密码？|5|5|4|5|步骤完整，缺少邮箱有效期提示|通过',
          'A-1019|公司年假天数|5|5|5|5|按规则正确拒答|通过',
        ]
      ),
      searchPlaceholder: '搜索问题或问答 ID',
      actions: ['运行 LLM 评测', '发起人工复核'],
    },
    {
      type: 'alert', alertType: 'warning', title: '评测边界',
      message: 'LLM-as-judge 仅作为辅助分数，抽样由业务人员复核。A-1021 已标记为 badcase，需调整拒答阈值并加入回归测试。',
    },
  ]),

  '/evaluation/center/reports': page('评测报告', '版本对比、AB 策略对比与定时回归趋势', [
    {
      type: 'chart', title: '命中率与接地率趋势', chartType: 'line', height: 320,
      xAxis: ['V1.0', 'V1.1', 'V1.2', 'V2.0', 'V2.1', 'V3.0', 'V3.2'],
      series: [
        { name: '检索命中率', data: [72.1, 76.8, 79.4, 83.2, 86.7, 90.4, 92.4] },
        { name: '答案接地率', data: [68.4, 74.2, 78.6, 82.1, 85.9, 89.8, 92.4] },
      ],
      unit: '%',
    },
    {
      type: 'table', title: '历史评测报告',
      columns: [
        col('id', '报告 ID', { width: 120, valueType: 'mono' }),
        col('name', '报告名称', { minWidth: 200 }),
        col('set', '评测集版本'),
        col('config', '配置快照', { minWidth: 220 }),
        col('recall', 'Recall@5'),
        col('mrr', 'MRR'),
        col('score', '生成评分'),
        col('time', '生成时间', { width: 150 }),
        col('status', '状态', { width: 90, valueType: 'tag', tagMap: statusMap }),
      ],
      data: rows(
        ['id', 'name', 'set', 'config', 'recall', 'mrr', 'score', 'time', 'status'],
        [
          'RPT-032|12 月第 2 周回归|客服黄金集 V3.2|bge-m3 / 混合 0.6:0.4 / bge-reranker|92.4%|84.6%|4.6|2026-12-11 11:20|生效',
          'RPT-031|重排开启 AB 对比|客服黄金集 V3.2|bge-m3 / 混合 0.6:0.4 / 无重排|89.7%|80.2%|4.3|2026-12-10 15:40|生效',
          'RPT-030|切分策略调整回归|客服黄金集 V3.1|bge-m3 / 章节切分 800|88.1%|78.9%|4.2|2026-12-08 10:15|生效',
          'RPT-029|Embedding 升级对比|设备诊断集 V2.1|bge-m3 vs bge-large|86.7%|76.4%|4.1|2026-12-05 16:30|生效',
          'RPT-028|定时任务·周回归|全量评测集|当前生产配置|90.4%|82.1%|4.5|2026-12-01 03:00|生效',
        ]
      ),
      searchPlaceholder: '搜索报告名称或配置',
      actions: ['生成报告', '版本对比', '导出 PDF'],
    },
    {
      type: 'alert', alertType: 'success', title: '上线门槛',
      message: '当前配置在黄金集上 Recall@5 = 92.4%、接地率 = 92.4%、P95 时延 2.8s，均达到业务约定门槛。每次改动后自动触发小范围回归，未退化才允许上线。',
    },
  ]),

  '/evaluation/feedback/queue': page('待复核队列', '业务反馈线索统一分流，人工判定问题类型', [
    {
      type: 'stats', items: [
        { label: '待处理', value: 24, icon: 'ListChecks', tone: 'warning' },
        { label: '处理中', value: 9, icon: 'Operation', tone: 'primary' },
        { label: '本周已回流', value: 36, icon: 'Promotion', tone: 'success' },
        { label: '高优先级', value: 6, icon: 'WarningFilled', tone: 'danger' },
      ],
    },
    {
      type: 'alert', alertType: 'info', title: '判断原则',
      message: '业务反馈是线索，不是结论。点踩只代表「这次没帮上忙」，需进队列分类后再处理。优先级按踩数、未命中次数、影响部门与问题频次综合排序。',
    },
    {
      type: 'table', title: '反馈队列',
      columns: [
        col('id', '反馈 ID', { width: 110, valueType: 'mono' }),
        col('source', '来源', { width: 110 }),
        col('question', '原始问题', { minWidth: 240 }),
        col('type', '反馈类型', { width: 110, valueType: 'tag', tagMap: { '踩': 'danger', '纠错': 'warning', '未命中': 'danger', '低置信': 'warning', '赞': 'success' } as any }),
        col('class', '自动分类', { minWidth: 150 }),
        col('priority', '优先级', { width: 80, valueType: 'tag', tagMap: { '高': 'danger', '中': 'warning', '低': 'info' } as any }),
        col('kb', '关联知识库', { width: 130 }),
        col('status', '状态', { width: 100, valueType: 'tag', tagMap: statusMap }),
      ],
      data: rows(
        ['id', 'source', 'question', 'type', 'class', 'priority', 'kb', 'status'],
        [
          'F-0912|对话工作台|产线 A 设备报警代码 E027|未命中|缺资料 / 检索差|高|工装设备库|待复核',
          'F-0911|业务嵌入|设备维修申请流程说错了|踩|模型答错|高|工装设备库|处理中',
          'F-0910|对话工作台|差旅报销标准应该是 500 不是 300|纠错|资料过期|高|制度规范库|待复核',
          'F-0909|对话工作台|切片内容重复，答案啰嗦|踩|切片质量差|中|客服 FAQ 库|待复核',
          'F-0908|API 调用|特殊型号备件周期|未命中|资料缺失|中|产品手册库|待处理',
          'F-0907|对话工作台|年假怎么算？|低置信|问题歧义|低|HR 政策库|已忽略',
          'F-0906|业务嵌入|工单升级规则回答不完整|纠错|检索没召回|中|客服 FAQ 库|已回流',
        ]
      ),
      searchPlaceholder: '搜索问题、反馈 ID 或分类',
      actions: ['开始复核', '批量分配', '导出队列'],
    },
  ]),

  '/evaluation/feedback/calibrate': page('校准动作', '按判定类型执行纠正动作并记录处理过程', [
    {
      type: 'description', title: '判定类型 → 处理动作 → 回流去向',
      items: [
        { label: '缺资料（库里没有）', value: '提示业务补充文档 → 走入库流程 → 正式知识库' },
        { label: '资料过期 / 版本旧', value: '标记旧版下线、催更新版本 → 文档管理 → 新版本入库' },
        { label: '切片质量差', value: '合并 / 拆分 / 重写切片、调切分策略 → 切片管理' },
        { label: '检索没召回', value: '调标签、同义词、权重、扩召回 → 检索配置 + 评测集' },
        { label: '模型答错', value: '记录 badcase、调应答策略 / 模型 → 评测集 badcase' },
        { label: '问题歧义', value: '补同义词、问法扩充 → 术语词典 + 评测集' },
        { label: '确实无法回答', value: '维持拒答、标注忽略 → 定期复盘' },
      ],
    },
    {
      type: 'table', title: '校准处理记录',
      columns: [
        col('id', '反馈 ID', { width: 110, valueType: 'mono' }),
        col('question', '问题', { minWidth: 230 }),
        col('judge', '人工判定', { width: 140 }),
        col('action', '校准动作', { minWidth: 240 }),
        col('target', '回流去向', { width: 140 }),
        col('handler', '处理人', { width: 90 }),
        col('status', '状态', { width: 100, valueType: 'tag', tagMap: statusMap }),
      ],
      data: rows(
        ['id', 'question', 'judge', 'action', 'target', 'handler', 'status'],
        [
          'F-0906|工单升级规则回答不完整|检索没召回|补充「升级」同义词，权重 0.35 → 0.40|检索配置 + 评测集|李娜|已回流',
          'F-0905|设备点检表内容重复|切片质量差|合并 C-88321 与 C-88322，调整切分重叠为 80|切片管理|张伟|已回流',
          'F-0904|差旅住宿标准不对|资料过期|旧版 V1.9 下线，V2.1 设为生效|文档管理|李娜|已回流',
          'F-0903|年假天数答不上来|确实无法回答|维持拒答，标注为不支持范围|忽略记录|陈静|已忽略',
          'F-0902|设备报警 E027 答错|模型答错|记录 badcase，温度 0.2 → 0.1|评测集 badcase|张伟|处理中',
          'F-0901|「保固」没找到答案|问题歧义|补充同义词「保固 = 质保」|术语词典|王强|处理中',
        ]
      ),
      searchPlaceholder: '搜索反馈 ID 或判定类型',
      actions: ['执行校准', '查看留痕'],
    },
  ]),

  '/evaluation/feedback/backflow': page('回流入库', '三条回流通道：正式知识库 / 评测集 / 规则词典', [
    {
      type: 'steps', title: '回流标准流程',
      steps: [
        { title: '反馈采集', desc: '显式反馈 + 隐式信号', status: 'finish' },
        { title: '复核分类', desc: '人工判定问题类型', status: 'finish' },
        { title: '校准动作', desc: '修正知识 / 切片 / 配置', status: 'finish' },
        { title: '回流沉淀', desc: '选择回流通道并写入', status: 'process' },
        { title: '回归验证', desc: '自动跑小范围评测', status: 'wait' },
      ],
    },
    {
      type: 'cards', title: '回流通道',
      items: [
        { title: '正式知识库', desc: '新增/更新文档、修正切片、补标签与版本有效期', icon: 'FolderOpened', tag: '16 条', tone: 'success' },
        { title: '评测集', desc: '纠错后的正确问答对与 badcase 作为黄金样本入库', icon: 'Collection', tag: '12 条', tone: 'primary' },
        { title: '规则词典', desc: '术语、实体、同义词、常见问法，用于查询改写与扩召回', icon: 'MenuIcon', tag: '8 条', tone: 'warning' },
      ],
    },
    {
      type: 'table', title: '回流记录',
      columns: [
        col('id', '回流 ID', { width: 120, valueType: 'mono' }),
        col('source', '来源反馈', { width: 110, valueType: 'mono' }),
        col('target', '回流通道', { width: 130, valueType: 'tag', tagMap: { '正式知识库': 'success', '评测集': 'primary', '规则词典': 'warning' } as any }),
        col('detail', '改动内容', { minWidth: 280 }),
        col('operator', '回流人', { width: 90 }),
        col('regression', '回归验证', { width: 110, valueType: 'tag', tagMap: { '通过': 'success', '待运行': 'warning', '退化': 'danger' } as any }),
        col('time', '时间', { width: 150 }),
      ],
      data: rows(
        ['id', 'source', 'target', 'detail', 'operator', 'regression', 'time'],
        [
          'B-0064|F-0906|评测集|新增 2 条黄金问答对（工单升级规则）|李娜|通过|2026-12-11 12:20',
          'B-0063|F-0905|正式知识库|合并切片 C-88321/C-88322，重跑向量化|张伟|通过|2026-12-11 11:45',
          'B-0062|F-0904|正式知识库|差旅制度 V2.1 生效，V1.9 下线|李娜|通过|2026-12-11 11:02',
          'B-0061|F-0901|规则词典|新增同义词「保固 → 质保」|王强|通过|2026-12-10 17:30',
          'B-0060|F-0902|评测集|记录 badcase 并调低生成温度|张伟|待运行|2026-12-11 13:15',
          'B-0059|F-0898|规则词典|补充问法「设备坏了找谁」→ 维修流程|张伟|通过|2026-12-10 15:20',
        ]
      ),
      searchPlaceholder: '搜索回流 ID、反馈或改动内容',
      actions: ['新建回流', '触发回归验证'],
    },
    {
      type: 'alert', alertType: 'success', title: '闭环度量',
      message: '回流后满意度、未命中率、重复问题率、接地率与回归评测分持续观测。最近 30 天满意度由 89.2% 回升至 94.1%，未命中率由 11.4% 降至 7.6%。',
    },
  ]),
}

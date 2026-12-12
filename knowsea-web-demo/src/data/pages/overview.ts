import { col, page, rows, statusMap } from './shared'

export const overviewPages = {
  '/overview/workbench/overview': page('核心看板', '平台运营全景 · 知识资产、检索效果与成本趋势', [
    {
      type: 'stats', title: '核心指标（近 24 小时）',
      items: [
        { label: '知识库数量', value: 12, unit: '个', trend: '+2 本月', icon: 'FolderOpened', tone: 'primary' },
        { label: '文档总数', value: '3,842', unit: '份', trend: '+128 今日', icon: 'Document', tone: 'primary' },
        { label: '切片总量', value: '58,206', unit: '条', trend: '+2,104 今日', icon: 'Files', tone: 'info' },
        { label: '今日问答量', value: '1,286', unit: '次', trend: '+12.6%', icon: 'ChatDotRound', tone: 'success' },
        { label: '检索命中率', value: '92.4', unit: '%', trend: '+1.8%', icon: 'Aim', tone: 'success' },
        { label: '问答满意度', value: '94.1', unit: '%', trend: '+0.7%', icon: 'Collection', tone: 'success' },
        { label: '平均响应时延', value: '1.8', unit: 's', trend: '-0.3s', icon: 'Timer', tone: 'info' },
        { label: '今日模型成本', value: '236.50', unit: '元', trend: '+8.2%', icon: 'Coin', tone: 'warning' },
      ],
    },
    {
      type: 'chart', title: '问答量与命中率趋势', description: '按天统计，命中率 = 有效召回问答 / 总问答',
      chartType: 'line', height: 300,
      xAxis: ['12-05', '12-06', '12-07', '12-08', '12-09', '12-10', '12-11'],
      series: [
        { name: '问答量', data: [986, 1102, 1045, 1230, 1188, 1274, 1286] },
        { name: '有效命中', data: [880, 1001, 952, 1140, 1102, 1175, 1188] },
      ],
    },
    {
      type: 'chart', title: '热门知识库调用分布', chartType: 'bar', height: 280, unit: '次',
      xAxis: ['客服FAQ', '工装设备', '制度规范', '产品手册', 'HR政策'],
      series: [{ name: '调用次数', data: [482, 361, 245, 128, 70] }],
    },
    {
      type: 'chart', title: '问题类型构成', chartType: 'pie', height: 280,
      xAxis: ['业务咨询', '设备故障', '制度查询', '操作指引', '其他'],
      series: [{ name: '问题占比', data: [38, 26, 18, 12, 6] }],
    },
    {
      type: 'table', title: '最近问答', description: '点击指标可钻取到会话记录、文档或评测报告',
      columns: [
        col('id', '会话 ID', { width: 130, valueType: 'mono' }),
        col('question', '问题', { minWidth: 260 }),
        col('kb', '命中知识库', { width: 140 }),
        col('docs', '溯源文档', { width: 180 }),
        col('status', '状态', { width: 100, valueType: 'tag', tagMap: statusMap }),
        col('latency', '时延', { width: 90 }),
        col('time', '时间', { width: 150 }),
      ],
      data: rows(
        ['id', 'question', 'kb', 'docs', 'status', 'latency', 'time'],
        [
          'Q-20261211-0881|设备点检表在哪里下载？|工装设备库|设备点检表 V3.2.pdf|生效|1.2s|2026-12-11 13:58',
          'Q-20261211-0880|差旅报销标准是多少？|制度规范库|差旅管理制度 V2.1.docx|生效|1.6s|2026-12-11 13:52',
          'Q-20261211-0879|工单超时如何升级处理？|客服 FAQ 库|工单处理 SOP.md|生效|1.9s|2026-12-11 13:47',
          'Q-20261211-0878|产线 A 设备报警代码 E027|工装设备库|—|未命中|0.8s|2026-12-11 13:41',
          'Q-20261211-0877|新员工试用期多久？|HR 政策库|员工手册 2026.pdf|生效|2.1s|2026-12-11 13:35',
        ]
      ),
      searchPlaceholder: '搜索问题、会话 ID 或文档',
      actions: ['导出报表'],
    },
  ]),

  '/overview/workbench/tasks': page('任务监控', '解析 / 切分 / 向量化 / 入库任务全链路进度', [
    {
      type: 'stats', items: [
        { label: '排队中', value: 18, icon: 'Clock', tone: 'info' },
        { label: '运行中', value: 6, icon: 'Operation', tone: 'primary' },
        { label: '今日成功', value: 246, icon: 'CircleCheck', tone: 'success' },
        { label: '今日失败', value: 7, icon: 'WarningFilled', tone: 'danger' },
      ],
    },
    {
      type: 'steps', title: '入库管线当前阶段',
      steps: [
        { title: '解析', desc: 'MinerU 4.2 · 3 个任务', status: 'finish' },
        { title: '清洗', desc: '3 个任务', status: 'finish' },
        { title: '标签抽取', desc: '3 个任务', status: 'finish' },
        { title: '上下文增强', desc: '2 个任务', status: 'finish' },
        { title: '切分', desc: '2 个任务', status: 'process' },
        { title: '向量化', desc: '等待中', status: 'wait' },
        { title: '入库索引', desc: '等待中', status: 'wait' },
      ],
    },
    {
      type: 'table', title: '任务列表',
      columns: [
        col('id', '任务 ID', { width: 140, valueType: 'mono' }),
        col('doc', '文档', { minWidth: 230 }),
        col('stage', '阶段'),
        col('status', '状态', { width: 100, valueType: 'tag', tagMap: statusMap }),
        col('retry', '重试次数', { width: 90 }),
        col('duration', '耗时', { width: 90 }),
        col('operator', '操作人', { width: 100 }),
        col('time', '开始时间', { width: 150 }),
      ],
      data: rows(
        ['id', 'doc', 'stage', 'status', 'retry', 'duration', 'operator', 'time'],
        [
          'J-88421|设备点检表 V3.2.pdf|切分|运行中|0|00:42|张伟|2026-12-11 13:56',
          'J-88420|差旅管理制度 V2.1.docx|向量化|运行中|0|01:18|李娜|2026-12-11 13:55',
          'J-88419|工单处理 SOP.md|入库索引|成功|0|02:05|系统|2026-12-11 13:53',
          'J-88418|2026 产品手册.pdf|解析|排队中|0|—|王强|2026-12-11 13:58',
          'J-88417|设备维护记录.xlsx|标签抽取|成功|1|00:56|张伟|2026-12-11 13:50',
          'J-88416|员工手册 2026.pdf|切分|失败|2|00:31|李娜|2026-12-11 13:48',
          'J-88415|客服话术汇总.docx|清洗|成功|0|00:19|系统|2026-12-11 13:47',
          'J-88414|质量管理规范.pdf|解析|成功|0|03:12|王强|2026-12-11 13:44',
        ]
      ),
      searchPlaceholder: '搜索任务 ID / 文档名',
      actions: ['批量重试', '导出任务明细'],
    },
    {
      type: 'progress', title: '今日各阶段成功率',
      items: [
        { label: '解析', percent: 98, tone: 'success' },
        { label: '清洗', percent: 100, tone: 'success' },
        { label: '标签抽取', percent: 96, tone: 'success' },
        { label: '切分', percent: 94, tone: 'warning' },
        { label: '向量化', percent: 99, tone: 'success' },
        { label: '入库索引', percent: 100, tone: 'success' },
      ],
    },
  ]),

  '/overview/workbench/todos': page('待办中心', '需要人工介入的复核、过期与低置信问题统一入口', [
    {
      type: 'stats', items: [
        { label: '待复核切片', value: 24, icon: 'Files', tone: 'warning' },
        { label: '点踩未解决', value: 13, icon: 'ChatDotRound', tone: 'danger' },
        { label: '过期待处理文档', value: 8, icon: 'Document', tone: 'warning' },
        { label: '待补评测集', value: 5, icon: 'Collection', tone: 'info' },
      ],
    },
    {
      type: 'alert', alertType: 'warning', title: '处理优先级提示',
      message: '有 3 条高频问题被多次点踩且命中失败，建议优先进入「复核回流 → 待复核队列」处理。',
    },
    {
      type: 'table', title: '我的待办',
      columns: [
        col('id', '编号', { width: 120, valueType: 'mono' }),
        col('type', '待办类型', { width: 130, valueType: 'tag', tagMap: { '切片复核': 'primary', '负反馈': 'danger', '有效期预警': 'warning', '评测集补充': 'info' } as any }),
        col('content', '内容', { minWidth: 280 }),
        col('kb', '关联知识库'),
        col('priority', '优先级', { width: 90, valueType: 'tag', tagMap: { '高': 'danger', '中': 'warning', '低': 'info' } as any }),
        col('assignee', '处理人', { width: 100 }),
        col('time', '产生时间', { width: 150 }),
      ],
      data: rows(
        ['id', 'type', 'content', 'kb', 'priority', 'assignee', 'time'],
        [
          'T-2101|负反馈|「设备报警 E027」连续 4 次点踩且未命中|工装设备库|高|张伟|2026-12-11 13:41',
          'T-2100|切片复核|切片 C-88321 内容与相邻切片重复度 92%|客服 FAQ 库|高|李娜|2026-12-11 12:58',
          'T-2099|有效期预警|《差旅管理制度 V1.9》已于 12-10 过期|制度规范库|中|李娜|2026-12-11 09:30',
          'T-2098|评测集补充|新增产品线的 12 个高频问题待录入|产品手册库|中|王强|2026-12-11 09:12',
          'T-2097|负反馈|回答引用slice与答案不一致，需人工判定|客服 FAQ 库|高|张伟|2026-12-10 18:22',
          'T-2096|切片复核|切片 C-88102 内容残缺，仅 23 字符|工装设备库|中|张伟|2026-12-10 17:05',
          'T-2095|有效期预警|《安全操作规程》30 天后到期|制度规范库|低|李娜|2026-12-10 16:40',
        ]
      ),
      searchPlaceholder: '搜索待办内容',
      actions: ['一键跳转处理页'],
    },
  ]),

  '/overview/workbench/activity': page('实时动态', '最近入库、问答与反馈回流流水，每 10 秒自动刷新', [
    {
      type: 'alert', alertType: 'info', title: '演示说明',
      message: '本页为模拟实时流水。实际环境中通过后端事件推送或轮询获取，刷新状态会同步到任务与审计日志。',
    },
    {
      type: 'timeline', title: '今日动态流',
      items: [
        { time: '13:58:22', title: '文档入库完成', desc: '《设备点检表 V3.2.pdf》完成向量化并写入 Milvus，共产生 186 个切片', tone: 'success' },
        { time: '13:56:10', title: '新问答会话', desc: '用户 张伟 提问「设备点检表在哪里下载？」，命中 3 个切片，时延 1.2s', tone: 'primary' },
        { time: '13:52:41', title: '反馈回流', desc: '问答 Q-20261210-0612 经复核后回流至评测集，标记为黄金样本', tone: 'success' },
        { time: '13:47:08', title: '未命中告警', desc: '「产线 A 设备报警代码 E027」Top-K 相似度均低于阈值 0.62，触发待复核', tone: 'danger' },
        { time: '13:41:33', title: '文档版本更新', desc: '《差旅管理制度》V2.1 生效，V1.9 自动降权并标记过期', tone: 'warning' },
        { time: '13:28:19', title: '连接器同步', desc: '共享盘连接器「制度文件共享盘」增量同步完成，新增 4 个文档', tone: 'primary' },
        { time: '12:58:04', title: '切片校准', desc: '复核员 李娜 合并 2 个重复切片，触发局部重新向量化', tone: 'info' },
        { time: '11:36:12', title: '检索配置变更', desc: '客服 FAQ 库 BM25 权重由 0.35 调整为 0.40，已生成新配置版本', tone: 'info' },
      ],
    },
    {
      type: 'table', title: '最近问答流水',
      columns: [
        col('id', '会话 ID', { width: 140, valueType: 'mono' }),
        col('question', '问题', { minWidth: 260 }),
        col('user', '提问人', { width: 100 }),
        col('source', '来源', { width: 110 }),
        col('feedback', '反馈', { width: 90, valueType: 'tag', tagMap: { '赞': 'success', '踩': 'danger', '无': 'info' } as any }),
        col('time', '时间', { width: 150 }),
      ],
      data: rows(
        ['id', 'question', 'user', 'source', 'feedback', 'time'],
        [
          'Q-0881|设备点检表在哪里下载？|张伟|对话工作台|赞|13:58',
          'Q-0880|差旅报销标准是多少？|李娜|业务嵌入|无|13:52',
          'Q-0879|工单超时如何升级处理？|API 调用|客服系统|赞|13:47',
          'Q-0878|产线 A 设备报警代码 E027|王强|对话工作台|踩|13:41',
          'Q-0877|新员工试用期多久？|陈静|对话工作台|无|13:35',
        ]
      ),
    },
  ]),
}

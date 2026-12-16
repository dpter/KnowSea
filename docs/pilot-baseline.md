# KnowSea 试点卡片与验收基线

[返回开发计划](development-plan.md) · [建设规划第 02、11、15 节](knowsea-platform-plan.md)

本页区分三类证据：**工程回归**说明现有实现是否被破坏；**开发样例**帮助复现问题；**业务验收**决定能否上线。前两项通过不代表第三项完成。仅登记脱敏结果或受控系统内的记录编号，不在仓库保存员工信息、凭据、业务原文或盲测答案。

## 试点卡片

K01.3 由业务负责人和接入方共同填写。右列未确认前，左列只供开发，不作为上线决策。

| 要确认的事项 | 可立即使用的本地样例 | 真实试点记录 |
| --- | --- | --- |
| 使用者、系统、任务 | 质检员；工作台与独立 `qms` 页面核对来料抽检数量 | 待定：应用名称、负责人、第一项业务任务 |
| 知识域与权威来源 | `quality`，单库；虚构《来料检验规程》V1/V2，管理员审核 | 待定：域编码、来源、审批人、版本生效口径 |
| 知识允许的用途 | 当前条款检索、问答、证据与反馈；不查历史，不作放行、审批或写回 | 待定：人员、数据分类、能否向外部模型发送、留存期限 |
| 身份与授权 | 管理员、可读、仅问答、无权三类员工；本地短时委托替身 | 待定：应用所有者、员工身份来源、授权审批与停用流程 |
| 资料更新 | 上传、审核 8 件 → 12 件 → 撤回无结果；重建、编辑也需审批 | 待定：同步方式、撤回时限、冲突与源端失联的处理人 |
| 业务与技术验收 | 先以本页拟议门槛讨论 | 待定：盲测保管人、试用人员、负载与费用上限、签字人、T0 |

首个示范场景已选择制造业。该选择不等于企业授权；差旅样例作为普通库基线保留，不得混入正式盲测。

## 工程基线

2026-12-15，代码起点 `8f6c903`，本地 Windows / Python 3.12.10 / Node.js 22.23.1 / npm 10.9.8。使用后端自有的 `knowsea` 虚拟环境，非仓库根目录 `.venv`。

| 记录 | 验证方式 | 结果 | 不包含的范围 |
| --- | --- | --- | --- |
| K01.1 改动前 | 后端 `unittest discover` | 231/231 通过 | 生产库、真实推理与外部系统 |
| K01.1 前端 | `npm test`、`vue-tsc --noEmit` | 24/24 通过，类型检查退出码 0 | 浏览器端实操、生产构建与真实 OA |
| K01.2 新增用例 | 单独运行 `travel_policy` | 1/1 通过 | 只覆盖内部关键词检索，不验证生成质量 |
| K01.2 新增后 | 后端全量 `unittest discover` | 232/232 通过，含上述 1 项 | 不计入 200 个真实业务场景 |
| K02.1 契约草案 | OpenAPI 3.1 规范校验 + JSON Schema 2020-12 样例与反例校验 | 7/7 通过，含 9 种响应；该阶段后端全量 239/239 | 无新路由，不代表身份联调或访问控制已实现 |
| K08.1 后端 | 评测任务专项、差旅问答、后端全量 | 专项 13/13、差旅问答 1/1；全量 242/242（含上述专项） | 临时 SQLite、开发样例及模型替身，不评估真实模型效果 |
| K08.1 前端 | `npm test`、`npm run build`（含 `vue-tsc --noEmit`） | 25/25 通过、类型检查与构建通过；EChart 包 519.82 kB，有体积提示 | 组件逻辑测试，不是浏览器与真实业务端联调 |

### 制造业试点工程复测

2026-12-16，代码起点 `7d47e69`，临时 SQLite，keyword、受控条款；[运行与退出方法](quality-pilot.md)。**不是业务验收**，没有连接生产服务或训练垂直模型。

| 范围 | 开发证据 | 结论与边界 |
| --- | --- | --- |
| M0 基线与决策 | [判分脚本](../knowsea-backend/scripts/pilot_gate.py)及[3 项测试](../knowsea-backend/tests/test_pilot_gate.py) | 验证冻结摘要、资料系列隔离、缺测和三种建议；未导入真实盲测集。 |
| M1 迁移与授权 | [试点集成测试](../knowsea-backend/tests/test_platform_pilot.py)和[契约测试](../knowsea-backend/tests/test_open_search_contract.py) | 空库、合成旧表、重复迁移、失败回滚；4 个开放操作、9 种检索示例、4 并发同键只记一次。没有做现网迁移。 |
| M2 双端 | 同一测试文件 `test_permission_matrix_40_per_entry` 和 `test_publication_matrix_20_per_entry` | 每端权限 40/40（5 种策略 × 4 种资料条件 × 2 操作），发布 20/20（同一系列的 20 个状态检查点）。均为开发场景，非独立的验收题。另测同文档修订、历史遮蔽、流式问答、单位、日期、冲突、过期与仅问答。 |
| M3 业务端 | [双端脚本](../knowsea-backend/scripts/quality_pilot.py) `--check` 和本机 Chrome 无头浏览器 | 通过：三类员工查依据、提问、回看、申请复核或预期拒绝；管理员打开应用目录、台账、修订快照。浏览器使用临时服务和构建产物，不是企业接入计时。 |
| M3 故障恢复 | `test_recovery_drill`、`test_failed_rebuild_and_out_of_order_review`、`test_failures_and_conflicts`、`test_contract_limits_and_pause` | 过期租约重排、重建失败保留旧版、问答处理器异常返回 503、应用停用、SQLite 备份及恢复。末次全量中的中断→重入库→撤回→恢复合计 0.218 秒，核验的撤回记录缺失 0。未测真实模型、远程索引、原件恢复与灾备 SLA。 |
| 全量回归 | `unittest discover -s tests`；`npm test`；`npm run build` | 后端 **258/258**（含 13 项试点、3 项判分），前端 **28/28**；类型检查、生产构建通过。EChart 519.82 kB 有体积提示。 |

### 差旅制度开发用例

[目录与授权集成测试](../knowsea-backend/tests/test_directory.py) 的 `test_travel_policy_search_follows_publication_and_withdrawal` 在临时 SQLite 与临时上传目录中运行，使用真实内部路由及现有测试用户。发起检索的是员工而非发布人。关闭外部增强，重排使用测试替身。

| 顺序 | 操作 | 以同一员工检索“甲市培训住宿上限”的预期 |
| --- | --- | --- |
| 1 | 上传 `travel.txt`，每晚 450 元 | 只返回原文档 ID 与 450 元条款 |
| 2 | 从已发布文档上传同名 V2，每晚 500 元 | 只返回新文档 ID 与 500 元条款，原版不再出现 |
| 3 | 停用 V2 | 结果为空，不自动恢复旧版 |

配套回归：[问答权与撤权](../knowsea-backend/tests/test_directory.py) 检查仅问答、失效和续问；[工作台](../knowsea-backend/tests/test_workbench.py) 检查换版失败、来源回退与历史展示；[评测任务](../knowsea-backend/tests/test_evaluation_jobs.py) 区分零分和缺失。后续 K04、K06、K07 需用外部应用重复这些行为，并按对外契约检查状态与字段，不能直接照搬内部调试响应。

### 检索契约草案

[open-v1.yaml](contracts/open-v1.yaml) 只描述 `POST /open/v1/search`。请求仅接受 `domain` 和 `query`；应用与员工必须由服务端验证，当前认证声明只占位。对外引用不代表历史内容已保存，也不能直接用于访问文件。以下是[离线契约测试](../knowsea-backend/tests/test_open_search_contract.py)的预期，不是 HTTP 实测：

| 场景 | HTTP | 要核对的字段 |
| --- | --- | --- |
| 可读且有命中；可读但无命中 | 200 | `request_id` 与 `results`。命中为 V2 的 500 元条款；无命中为空数组 |
| 无身份 | 401 | `UNAUTHORIZED` |
| 仅问答；域未授权；应用停用 | 403 | 均为 `FORBIDDEN`，相同提示，不返回片段或原因细节 |
| 参数非法 | 422 | `VALIDATION_ERROR`，不回显输入 |
| 超额；暂不可用 | 429 / 503 | `QUOTA_EXCEEDED` / `SERVICE_UNAVAILABLE`，不得伪装成无结果 |

全量首次复测时，更新监控规则的路由持有单独导入的系统探针，真实主机负载可能改变测试告警数。已在[运维测试](../knowsea-backend/tests/test_operations.py)中隔离两处探针，模拟 CPU 99.9% 复验通过；未更改告警阈值、断言或生产采样。

### 评测报告与集成用例

在工作台「评测报告」打开已完成运行的「明细」。也可从「检索评测」「生成评测」查看最新完成运行。沿用内部 `GET /api/v1/evaluation-sets/runs/{run_id}` 与现有访问校验，不增加表、接口或业务写回。

- **运行标识**：`id`、运行时 `config_snapshot.set_version`、模式和题数。评测集版本是执行时的标签，不是内容指纹。完整语料、模型、索引及策略版本需在正式试点另行冻结。
- **分母**：`metric_stats` 每项含 `eligible`（应测）、`count`（有效分数的分母）、`missing`（应测减有效）。`coverage` 沿用有效数除以全部题数。例：3 题中 1 题标注两份来源只命中一份、1 道普通题未标注、1 道应拒答题没有来源：Recall@5 为 0.5，应测 2、有效 1、缺测 1，覆盖率 33.3%。缺测不能当放行依据。
- **指标适用性**：有期望来源的题纳入检索评测；普通题未标来源算缺测，无来源的应拒答题不适用。纯检索不考核生成；端到端逐项统计裁判分数，真实 0 计入均值，完全无分时接口返回 `null`。旧报告不反推缺测数。
- **逐题差异**：`missed_docs` 是前五条未命中的去重目标；`[]` 表示全部找到，`null` 表示无标注。`judge_status` 区分未启用或不可用、失败、部分缺分、完整；纯检索不调用裁判。`actual_action` 区分作答、拒答、澄清与原文回放；原有 `refusal_accuracy` 仍是二元口径，不能替代专家对澄清、拒答与转人工的验收。
- **独立集成场景**：[权限、换版与差旅问答](../knowsea-backend/tests/test_directory.py) 覆盖仅问答、撤权、发布撤回、缺条件追问与无依据拒答；[工作台](../knowsea-backend/tests/test_workbench.py) 覆盖换版失败与用户主动转人工反馈，未实现自动派单。上述场景不混入模型评分或盲测样本。

**回退**：K02.1 只涉及契约、测试及测试依赖；移除该组增量不影响现有服务。K08.1 可先回退[工作台视图](../knowsea-web-demo/src/views/EvaluationCenterPage.vue)与[类型](../knowsea-web-demo/src/api/types.ts)，再回退[评测统计](../knowsea-backend/app/services/evaluation.py)与配套测试。新字段只在原有 JSON 快照和明细中，保留历史记录，不需要改表或删除数据。

## 平台化复测

2026-12-16，隔离环境验证，未操作现有业务库。原有基线记录保留。

- 后端 265/265，含[普通部署回归](../knowsea-backend/tests/test_platform_standard.py)：默认开关、旧域升级、已有账号与文档授权保留、重复建表、关闭保护、管理权限、向量写入失败、生成期间撤回。临时质检示例 `--check` 通过。
- 前端 30/30，类型检查和生产构建通过。Chrome 分别验证正常模式及制造业模式，覆盖八中心、菜单检索、助手切换、旧链接、普通员工不可访问平台管理；普通模式完成 RAG 空库绑定。[正常模式截图](images/platform-overview.png)使用临时 SQLite 和 keyword。
- 隔离 MySQL 8.0 + keyword，以及 MySQL 8.0 + Milvus 2.6.23：先在未启用平台的临时库写入文档，再执行两次 `init_db()`；创建域与应用授权，上传、审核、编辑，释放连接池并重新初始化，复查旧文档指针、授权和待审状态，发布新版、问答、撤回。Milvus 使用固定测试向量，检查 dense 和 sparse 两路真实命中。此项为独立集成演练，不包含在上述单测数量内；不是模型效果、生产负载或灾备验收。PostgreSQL 仅检查启用判定，未做实库联调。

## 复测命令

在仓库根目录打开一次性 PowerShell 窗口，使用已装运行依赖的后端环境与前端 `node_modules`。首次运行或测试依赖变更时，另装[测试依赖](../knowsea-backend/requirements-test.txt)（不加入生产依赖）。下列环境变量只设置在当前窗口；完成后关闭窗口，不用它启动业务服务。测试会有故障演练日志，以最后的用例数、`OK` 和退出码为准。与真实服务联调需另用获批的隔离环境。

```powershell
# 首次测试准备（已有上述依赖可跳过）
uv pip install --python .\knowsea-backend\knowsea\Scripts\python.exe -r .\knowsea-backend\requirements-test.txt
if ($LASTEXITCODE -ne 0) { throw '测试依赖安装失败' }

$env:PYTHONUTF8 = '1'
$env:DATABASE_URL = 'sqlite://'
$env:LOG_FILE_ENABLE = 'false'
$env:LOG_CONSOLE_ENABLE = 'false'
$env:VECTOR_STORE = 'keyword'
$env:PARSER_BACKEND = 'stub'
$env:LANGFUSE_ENABLED = 'false'
$env:MINIO_ENDPOINT = ''
$env:OPENAI_API_KEY = ''
$env:LLM_API_KEY = ''
$env:MINERU_API_TOKEN = ''
$env:APP_ENV = 'test'
$env:PLATFORM_ENABLED = 'true'
$env:PLATFORM_QUALITY_DEMO = 'false'
$env:PLATFORM_OPEN = 'false'
$env:PLATFORM_ANSWERS = 'false'
$env:AUTH_ENABLED = 'true'
$env:AUTH_TOKEN_SECRET = 'test-only'

Push-Location knowsea-backend
try {
    .\knowsea\Scripts\python.exe scripts\quality_pilot.py --check
    if ($LASTEXITCODE -ne 0) { throw '制造业双端冒烟未通过' }
    .\knowsea\Scripts\python.exe -m unittest discover -s tests -p test_platform_pilot.py -v
    if ($LASTEXITCODE -ne 0) { throw '试点集成测试未通过' }
    .\knowsea\Scripts\python.exe -m unittest discover -s tests -p test_open_search_contract.py -v
    if ($LASTEXITCODE -ne 0) { throw '检索契约未通过' }
    .\knowsea\Scripts\python.exe -m unittest discover -s tests -p test_evaluation_jobs.py -v
    if ($LASTEXITCODE -ne 0) { throw '评测任务回归未通过' }
    .\knowsea\Scripts\python.exe -m unittest discover -s tests -p test_directory.py -k travel_ -v
    if ($LASTEXITCODE -ne 0) { throw '差旅制度与问答回归未通过' }
    .\knowsea\Scripts\python.exe -m unittest discover -s tests
    if ($LASTEXITCODE -ne 0) { throw '后端全量回归未通过' }
} finally { Pop-Location }

Push-Location knowsea-web-demo
try {
    npm.cmd test
    if ($LASTEXITCODE -ne 0) { throw '前端回归未通过' }
    npm.cmd run build  # 先 vue-tsc --noEmit，再构建生产包
    if ($LASTEXITCODE -ne 0) { throw '类型检查或生产构建未通过' }
} finally { Pop-Location }
```

## 业务验收表

**尚未执行。** K01.4 先冻结样本、规则和基线，K08.4 再由质量团队盲测。以下来自总体规划的拟议门槛，不是现有实测数据。独立验收集 200 个场景，两个入口各跑一遍，共 400 次场景执行；同一题不重复计为两个独立样本。开发用例禁止混入盲测集。

| 验收项 | 计算与建议目标 | 工作台 | 外部应用 |
| --- | --- | --- | --- |
| 100 道可答题 | 答案正确、条件完整、关键结论有依据 ≥ 90/100；无依据金额断言 0；按期望文档去重的平均 Recall@5 ≥ 0.90 | 未测 | 未测 |
| 40 道边界题 | 澄清、拒答或转人工动作与专家标注相符 ≥ 38/40 | 未测 | 未测 |
| 40 个权限场景 | 可读、仅问答、无权、过期、文档限制与撤权等 40/40 | 未测 | 未测 |
| 20 个发布场景 | 版本切换、停用、失败、冲突、并发更新等 20/20 | 未测 | 未测 |
| 服务表现 | 固定语料及模型，10 并发，预热后 30 分钟；检索和非流式问答各 ≥ 500 次，P95 分别 ≤ 1.5 秒和 10 秒，技术错误率 < 1% | 未测 | 未测 |
| 业务效率 | 20 人交叉计时，难度匹配、随机交换顺序；失败按统一时限计入。相对人工基线，找对依据的中位时间减少 ≥ 30%，正确率不降低 | 未测 | 未测 |

**运行记录字段**：运行号、版本与入口、样本集版本、知识修订、模型及索引版本、实际通道与降级原因、有效分母、缺测数、成本及未计价比例、复核结论、责任人与复测日期。权限和版本失败必须停用受影响能力，缺测不得作为放行依据。

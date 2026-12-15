# KnowSea 文档入库

上传接口为每个受管原件创建 `Document` 和 `IngestJob`。入库图在 `app/import_process/main_graph.py`：

```text
校验原件 → PDF（MinerU）/ Office（本地）/ 文本（本地）解析 → （可选）图片增强 → 结构化切片
        → 向量化（关键词模式跳过）→ 建索引 → 发布
```

- `PARSER_BACKEND=mineru` 时可处理 PDF。`.md` / `.txt` 始终按 UTF-8 本地解析，`.docx` / `.xlsx` / `.pptx` 同样在本地解析（见下文「Office 文档」）。MinerU 优先读取结构化块以保留页码，只有 Markdown 时不填页码。官方 `https://mineru.net/api/v4` 默认允许从 `cdn-mineru.openxlab.org.cn` 下载结果 ZIP（不向该域名上传原件）。如显式配置 `MINERU_BLOB_HOSTS`，则以配置的存储主机列表为准。
- `VECTOR_STORE=keyword` 不依赖模型，可用于本地冒烟；`VECTOR_STORE=milvus` 需要可用的 BGE-M3 和 Milvus。只有索引确认写入数等于切片数，任务才会成功。稀疏召回不在本轮修改范围内。
- `INGEST_IMAGE_ENRICHMENT` 默认关闭。启用前确认 `OPENAI_BASE_URL`、`OPENAI_API_KEY`、`VL_MODEL` 和数据外发策略；开启后仅处理 MinerU 结果内受限的 PNG/JPEG，摘要只进检索文本，不改引用原文。
- 配置 MinIO 后，原件异步备份，对象名用服务生成的文档 ID；本地文件丢失时可恢复并校验哈希。备份失败不会阻止正常使用本地原件。
- 启动会对旧表执行非破坏性增量迁移，不重建 Milvus 集合。现有部署建议先备份，并由单实例完成首启迁移，再启动其他实例。服务仍采用进程内 `BackgroundTasks`；过期任务按下文的租约机制从图的入口重跑。请勿仅凭前端 Demo 登录将服务暴露公网。公网部署另需在代理层限制请求体。

## 查看执行日志

在「文件上传 → 处理详情 → 执行日志」可查看本次运行的节点、云端解析进度、产出数量及安全错误信息。日志与任务一起保存，不依赖页面保持打开；同一任务重试时重置为本次运行日志。旧任务没有补录日志。

在后端目录用 Git Bash 运行 `bash scripts/start.sh`，启动、请求和入库阶段日志会实时显示在当前终端，无需另开 `logs.sh`；按 `Ctrl+C` 停止服务。如果需要后台运行，使用 `bash scripts/start.sh --background`，再用 `bash scripts/logs.sh` 查看日志。

同一批关键消息也写入后端结构化日志（默认 `logs/app.log`）。只想看应用日志时，用 Git Bash 运行 `bash scripts/logs.sh --app`，或用 PowerShell 运行 `Get-Content .\logs\app.log -Tail 40 -Wait`；用 `job=任务ID` 区分并行任务。

## 接入内网 Langfuse（可选）

默认不上报追踪，原有任务日志照常使用。已有[自托管 Langfuse](https://langfuse.com/self-hosting)（支持 OTLP HTTP 的 v3.22.0 或以上）时，在 Langfuse 项目设置中创建 API Key，更新后端依赖，在后端 `.env` 或服务环境中配置后重启：

```dotenv
LANGFUSE_ENABLED=true
LANGFUSE_BASE_URL=https://langfuse.intranet.example
LANGFUSE_PUBLIC_KEY=pk-lf-...
LANGFUSE_SECRET_KEY=sk-lf-...
# 可选：内网 HTTPS 使用私有 CA 时，填写 PEM CA 证书包的绝对路径
LANGFUSE_CA_FILE=
```

`LANGFUSE_BASE_URL` 是服务根地址，不带 `/api/public/otel`；后端会直接向该实例的 `/api/public/otel/v1/traces` 发请求，不会回退至云端，也不会使用环境代理或跟随重定向。生产环境建议使用 HTTPS，不把真实密钥提交到仓库。

上传一份可正常入库的 Markdown 和一份 UTF-8 编码无效的 `.txt`，在 Langfuse **Tracing** 里查看 `knowsea.ingest`，可按根轨迹 metadata 中的 `job_id` 与「管线监控」关联。每次执行有独立轨迹，包含重试计数 `attempt`、执行 ID 和实际运行节点的起止时间、结果、固定错误分类。不会上报文件名、路径、正文、图状态、提示词、异常原文或堆栈。这次只采集入库图，不采集问答、模型调用和 token 用量。

追踪在后台按批发送；Langfuse 超时、未配置完整或不可用时不阻塞入库，也不影响任务状态。失败时查 `knowsea.ingest.trace` 日志；发送失败或队列满时可能丢失轨迹，以 KnowSea 的任务状态为准。回滚只需设置 `LANGFUSE_ENABLED=false` 后重启，无需迁移数据库。

## Windows 后端依赖

PowerShell 和 Git Bash 启动脚本都使用 `knowsea-backend/knowsea/Scripts/python.exe`。
如果已有虚拟环境，更新代码后在 `knowsea-backend` 下同步依赖再启动：

```powershell
uv pip install --python .\knowsea\Scripts\python.exe -r requirements.txt
.\scripts\start.ps1
```

在后端运行回归测试（临时 SQLite，外部依赖使用模拟服务）：

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

## 检索与生成链路

```text
查询理解（改写/意图/过滤）→ 权限裁剪 → 稠密 + 稀疏两路召回 → RRF 融合
→ BGE Reranker 精排 → 动态 TopK → 注入拦截 → LLM 生成（逐句标注引用编号）
```

- **混合检索**：Milvus 集合同时存 `dense_vector` 与 `sparse_vector`，两路独立召回后按 RRF 排名融合。
  稠密路负责同义改写，稀疏路负责编号、型号、条款号这类精确字符串。
  老集合会在首次写入时自动补稀疏字段，历史数据需要跑一次 `rebuild_from_db` 回填。
- **重排**：`bge-reranker-v2-m3` 批量推理（32 条一批），分数归一化到 0-1，
  断崖处截断；`RERANK_MIN_TOPK` / `RERANK_MAX_TOPK` 控制保留条数。模型不可用时自动降级为原顺序。
- **Contextual Retrieval**：`CONTEXT_ENRICHMENT_ENABLED=true` 时，入库阶段为每个切片生成一段
  "它在全文中的位置"说明并拼入检索文本。切片脱离上下文后代词和省略主语会失效，这一步专门解决它。
  每个切片一次模型调用，默认关闭。
- **拒答**：检索为空或接地分低于 `MIN_CONFIDENCE` 时不调用大模型，直接拒答。
- **注入防护**：`PROMPT_INJECTION_GUARD=true` 时，命中指令注入特征的切片不会进入大模型上下文；
  prompt 里同时声明"资料是数据不是指令"。

## 鉴权与权限

> 组织权限升级、首次初始化和角色定义以 [ACCESS.md](ACCESS.md) 为准。首次升级前停旧实例并备份，单实例完成迁移后重新登录。

- `POST /api/v1/auth/login` 换取令牌，其余接口都要带 `Authorization: Bearer <token>`。
- 权限过滤在检索阶段生效：越权知识库不会产生候选，直接读文档返回 403。
- 鉴权失败一律 401，不退化成匿名全量访问。
- 本地空库演示账号：`admin`（超级管理员，无默认知识正文权限）、`operator`（客服 FAQ 库、公开与内部密级）。
- 正式部署应设置 `APP_ENV=prod`、`AUTH_ENABLED=true` 和固定 `AUTH_TOKEN_SECRET`；空库首启必须注入 `BOOTSTRAP_ADMIN_PASSWORD`，已有账号不会被重置。

## 评测

`POST /api/v1/evaluation-sets/runs` 的 `config_snapshot.evaluation_mode` 支持：

- `retrieval`：原问题检索，按档位进行向量化和重排，不做问题改写、答案生成或裁判调用。
- `end_to_end`（默认）：按单轮问答处理，复用查询理解、澄清/拒答、检索过滤和生成；裁判收到生成时的完整证据（含允许的相邻正文），不写会话和切片命中数。明细保留实际检索词、模型和降级说明。

各指标的 `metric_stats` 包含 `count` 和 `coverage`（有效题数 / 总题数）。没有来源标注的题不计入检索分；裁判失败不计入对应均值。无有效样本时接口返回 `null`，全错返回 `0`。明细 `metrics.faithfulness` 的统计键为 `groundedness`。旧库分数列非空，存储层仍以 0 占位，须结合 `config_snapshot.metric_stats` 解读；未记录覆盖率的历史任务保留原值。

检索只访问生效知识库的已发布版本。关键词检索先按可见范围、有效期、元数据和质量过滤，再分批评分；关键词后端对 `bm25`、`vector` 请求均明确返回 `keyword` 通道，并不提供真正的 BM25 或向量相似度。向量检索在过滤后候选不足时最多扩大两次（上限每路 400）。

评测指标：

| 指标 | 含义 | 低了说明什么 |
|---|---|---|
| recall_at_5 / mrr / hit_rate | 正确证据有没有进候选、排在第几 | 修查询理解、切分、召回 |
| faithfulness | 答案每个断言是否有依据 | 修 prompt、生成模型 |
| answer_relevancy | 答案是否切题 | 修 prompt |
| context_precision | 召回内容干不干净 | 收紧阈值、提高重排质量 |
| context_recall | 证据是否覆盖期望答案 | 补资料或改进切分 |
| refusal_accuracy | 边界题有没有老实拒答 | 调 `MIN_CONFIDENCE` |

评测集里必须放"库里根本没有"的陷阱题（`should_refuse=1`），否则"什么都答"也能拿高分。

## 解析、表格与图片

- **结构化解析**：优先读 MinerU 的 `content_list.json`，保留页码、章节、表格与图片类型。
  页眉、页脚、页码等版面装饰条目会被跳过；**未知类型只要带得出文字就保留**，不再整篇放弃。
  解析不出任何内容块时才退回 `full.md`。
- **表格**：MinerU 输出的是 HTML 表格，入库前转成 Markdown 表格（rowspan/colspan 近似展开保证列对齐）。
  超长表格按行切分并重复表头，每个分片都带表头。转不成表格时退回纯文本，不让标签进向量和上下文。
- **图片**：解析出的图片写入对象存储，切片用 `image_refs` 记录；正文里的原始引用标记会被剥掉。
  纯图片块没有可检索文字，不会单独成片，而是挂到相邻正文切片上，这样引用正文时图片能一起带出来。
  图片入库（`INGEST_IMAGE_STORE`）与视觉增强（`INGEST_IMAGE_ENRICHMENT`）互不影响：前者只搬运字节，后者才调模型。
- **取图**：`GET /api/v1/documents/{document_id}/images/{image_name}`，只能取该文档切片里登记过的图片，
  权限与文档一致；`<img>` 标签无法带请求头，所以支持 `?token=` 查询参数。
- **检索辅助说明**：视觉模型生成的图文摘要存在 `retrieval_note`，会拼进检索文本，
  送大模型时明确标注"机器生成，非原文"，不改动引用原文。

存量文档不会自动受益于以上改动，需要重新上传或走失败重试重新解析。

## 最近上传记录

`GET /api/v1/documents/recent?kb_id=&limit=10` 按**上传时间**（`created_at`）倒序返回文档及其最新任务状态，
前端上传页的"最近上传记录"使用这个接口。

不要改用 `GET /knowledge-bases/{kb_id}/documents` 来做这件事：那个接口面向文档管理，没有保证顺序，
取前 10 条会随物理存储和元数据更新漂移；而且它不返回任务状态与文件大小。

返回字段包含 `file_size`、`job_status`、`job_stage`、`job_error_code`、`job_attempt` 等。
`file_size` 在上传时写入，历史文档（迁移前入库）为 0，前端显示为 `—`。
权限范围在查询阶段生效：只能看到可见知识库、可见密级的文档。

## 时间与时区

业务库存的是**无时区的 UTC 时间**（MySQL `NOW()` 与 SQLite `func.now()` 都返回 UTC）。
响应网关统一给完整时间戳补 `Z`（见 `app/core/timeutils.py` 的 `UTCJSONResponse`），
所以接口返回形如 `2026-12-13T05:35:41Z`。前端必须用 `new Date(...)` 解析后按本地时区显示，
不要直接截字符串——字符串截取会显示 UTC 时间，东八区用户会看到早 8 小时的时间。
`app/data/apiBindings.ts`、`ChatPage.vue`、`UploadPage.vue` 已按此处理。

## 宽泛问题与拒答

以"怎么样 / 如何 / 介绍一下 / 说说"结尾的问句没有明确意图，重排模型通常会给出很低的分数，
 triggering 低接地分拒答。查询理解模块现在会识别这类问法并强制走澄清分支，
给出 2-4 个可选方向（如"规格参数、操作方法、故障处理"），而不是让用户误以为知识库缺资料。

过滤条件抽取也做了白名单校验：版本号必须形如 `V1.0` / `3.2`，
产品型号（如 `B3-520`）不会被当成版本；密级只接受"公开/内部/机密"。
否则这类误抽的过滤条件会静默筛掉全部文档。

每次问答的真实执行轨迹（含拒答原因）会存入消息表，
历史会话加载时原样返回，前端不再用写死的演示轨迹冒充真实轨迹。

## 模型管理（LLM 可切换）

模型由注册表按**场景**解析，场景有四个：问答生成、查询理解、情境增强、评测裁判。

- `model_providers`：端点（远程 API 或本地推理），`kind` 区分；密钥支持环境变量引用（`api_key_env`）
  或加密入库（`api_key_cipher`，AES-GCM，密钥由 `AUTH_TOKEN_SECRET` 派生）。接口只回 `has_key`。
- `model_instances`：某端点下的具体模型，含 `model_id`、生成上限、温度。
- `model_routes`：场景 → 主用实例 + 降级实例。
- `model_change_logs`：变更审计。

运行时解析在 `app/lm/registry.py`：先查注册表，主用不可用自动走降级，注册表查不到回落 `.env`；
环境变量配置永远作为调用链最后一环兜底。解析结果缓存 30 秒，写操作调用 `invalidate()` 立即失效，
**切换不需要重启**。

`complete_with_info()` 会返回实际使用的模型，问答上报的模型名以它为准——
否则主用降级后会出现"回答来自降级模型、却报主用模型名"的误导。

接口（需模型配置权限）：
`GET/POST/PATCH/DELETE /models/providers`、`/models/instances`、
`POST /models/instances/{id}/test`（连通性测试，10 秒超时，失败不抛异常）、
`GET/PUT /models/routes`、`GET /models/changes`。

本地端点只要暴露 OpenAI 兼容的 `/v1`（Ollama、vLLM）即可直接接入，不需要新写客户端。
注意：加密入库依赖固定的 `AUTH_TOKEN_SECRET`，否则重启后旧密文解不开。

## 本地模型（llama.cpp）接入

系统通过 OpenAI 兼容接口接入本地推理服务；llama.cpp 的 `llama-server.exe` 自带 `/v1`，
与 Ollama、vLLM 接法完全相同，无需新写客户端。

- 启动示例（Qwen3-8B Q4_K_M，16GB 显存档）：
  `llama-server.exe -m <gguf路径> -ngl 99 -c 16384 --host 127.0.0.1 --port 8080`
  显存预算：BGE-M3 + 重排约占 4.5GB，8B Q4 约 5GB + 16K KV 缓存约 2GB，全量进 GPU 可行。
  13~14GB 的模型（如 GLM-4.7-Flash Q3）需要降低 `-ngl` 部分进 CPU。
- Qwen3 默认带思考模式，短回答会被思考耗尽 token。实例的 `extra_params`
  填 `{"chat_template_kwargs": {"enable_thinking": false}}` 即可关闭；连通测试与正式调用都会带上。
- 模型标识随意（llama-server 单模型服务，`model` 字段不影响路由到哪个权重）。
- 下载源：国内走 ModelScope（`https://www.modelscope.cn/models/Qwen/Qwen3-8B-GGUF/resolve/master/Qwen3-8B-Q4_K_M.gguf`）。

## 备注：Embedding 切换实验已撤销

曾在 2026-12-13 实现过 embedding 模型可切换（本地/远程）与索引重建回退，
因影响面较大（维度绑定索引、需重建、失败回退链路），已于当日**全部撤销**，
当前 embedding 仍固定使用内置 BGE-M3（本地稠密+稀疏），不可在页面切换。
撤销后代码回到提交 475514e 的状态。若以后重启该项目，不要假设存在 `/models/embedding` 接口。

## Office 文档

`.docx` / `.xlsx` / `.pptx` 由 `app/integrations/parsers/office.py` 在本地解析，不调用 MinerU：

- **Word**：按正文顺序取段落和表格，标题样式（Heading 1-6 / 标题 N）构成章节路径；表格转为 Markdown 表格。
- **Excel**：每个工作表一个表格块，首个非空行作为表头，章节路径为工作表名；单个工作表最多读取 5000 行。
- **PPT**：每页一个文本块（标题在前），页码为幻灯片序号；页内表格单独成块。
- 页眉页脚、批注、演讲者备注不进入检索内容；文件损坏时报 `INVALID_OFFICE_FILE`，属于需人工介入的错误。
- `.doc` / `.xls` / `.ppt` 旧版二进制格式不支持，需要先另存为新格式。上传页展示的格式以后端实际支持的为准。

## 本地目录连接器

接口在 `app/api/connectors.py`，需连接器功能及对应库的管理档授权：

- `GET/POST /connectors`、`PATCH/DELETE /connectors/{id}`、`POST /connectors/{id}/sync`（立即同步）。
- `GET /connectors/sync-runs` 为最近的同步记录，`GET /connectors/sync-stats` 为当日统计。

同步逻辑在 `app/services/connectors.py`：

1. 扫描目录（可选包含子目录）下上传页支持的格式，跳过 Office 临时文件和隐藏文件；
2. 按知识库和来源路径识别版本。内容不变且已发布则跳过；同一来源的失败版本可再次入队，源文件恢复旧内容时可复用旧文档。其他来源已持有相同受管原件时计为重复；
3. 文件复制进受管上传目录，文档 `source_type = "connector"`，`origin_uri` 记录源端路径，`connector_id` 记录来源连接器；
4. 同步记录的 `success` 仅表示扫描登记完成，注意检查拒绝数和任务中心的入库结果。处理中的来源不会被新一轮同步抢占，文件又有变更时需在任务结束后再次同步；
5. 解析或索引失败时，当前已发布版本仍可检索。发布时校验 `connector_sources` 中的目标，在同一事务中启用新版、停用旧版并保留旧文档及其原件。直接重试已被替换的版本会返回 `409`，需要从源目录重新同步。

限制：

- 目前只有手动触发同步，没有定时同步；目录里删除的文件不会自动下线，需要时在文档管理里手动停用。
- 来源目录是**服务器上**的路径，不是浏览器所在电脑的路径。可用 `CONNECTOR_ALLOWED_ROOTS`（逗号分隔）限制允许同步的根目录，留空不限制。
- 同一连接器同时只运行一次同步；只把租约过期（或旧版无租约）的同步标记为失败，可手动重新执行。

## 会话与旧库升级

升级前备份数据库，首次启动由单个后端进程执行 `init_db()`：先建缺失的表（含 `connector_sources`），再补齐
`chat_sessions.last_turn`、`chat_messages.turn_no/kb_id`、`feedbacks.message_id/correction`。需具备建表、补列权限。
旧消息不回填轮次，按原时间、角色和 ID 稳定排序，同一时间戳下的多轮历史无法完全还原；新问答按会话轮次追加。
升级前已停用的文档不会自动重新发布。如旧版已下线且新版失败，先核对源文件再重新同步。已有纠错评测题请人工复核，不自动覆盖标准答案。

`POST /chat/completions` 返回 `session_id`、`user_message_id`、`assistant_message_id`，引用附 `document_id`。
`GET /chat/sessions/{session_id}/messages` 返回稳定的消息 ID、创建时间、反馈和本轮单库 ID；旧消息回退到会话的知识库。

## 反馈闭环

反馈的提交与列表在 `app/api/chat.py`，处理接口在 `app/api/feedback.py`（需复核权限，回流需目标操作授权）：

- `POST /chat/feedback`：对话反馈提交 `question`、`feedback_type`、`session_id`、`message_id`（助手消息 ID）。`correction` 单独存储纠正建议。关联新消息时由后端还原原问题、原回答、知识库和引用；未关联的旧客户端请求仍可记录反馈。
- `GET /chat/feedback?status=pending,processing&issue_type=&priority=&kb_id=`：按条件筛选反馈。
- `GET /chat/feedback/stats`：待处理、处理中、近 7 天已回流、高优先级数量，以及按判定类型和回流通道的分布。
- `PATCH /chat/feedback/{id}`，请求体字段均可选：
  - `status`：`processing`（认领）/ `backflowed` / `ignored`；`issue_type`、`priority`、`resolution` 记录判定和处理说明。
  - `backflow: "evalset"`：需传 `set_id`。纠错类非拒答题必须填写复核后的 `expected_answer`，不会默认采用原回答或纠正建议。`expected_docs` 缺省取引用文档；`should_refuse=true` 时清空答案与期望文档。生成的用例 ID 记在 `eval_case_id`。
  - `backflow: "document"`：让引用文档（默认前 3 个）重新入库，返回 `started_jobs`。优先使用稳定文档 ID，旧引用按切片反查。已停用、已删除、正在处理或被替换的文档跳过；无可执行任务时返回错误，反馈状态不变。

回流后不会自动跑评测，需要到评测中心手动运行一次确认效果。

## 评测中心

`GET /evaluation-sets` 额外返回 `case_count` 与 `refuse_count`；新增 `DELETE /evaluation-sets/{set_id}`
（连同题目一起删除，历次评测记录保留）和 `DELETE /evaluation-sets/cases/{case_id}`。
评测明细 `details` 的每条记录新增 `hits`（实际召回的前几条及文档名）和 `rank`（正确来源的最好排名），
用来区分"没有召回"和"召回但排序靠后"。

## 切片质量分

入库切分时由 `app/services/chunk_quality.py` 按规则打分（不调模型），写入 `Chunk.quality_score`：

| 规则 | 扣分 |
|---|---|
| 正文少于 40 字（标题、页眉残留、半句话） | −0.45 |
| 正文少于 120 字 | −0.20 |
| 以"此外 / 但是 / 该 / 它"等承接词或标点开头 | −0.25 |
| 没有章节路径 | −0.15 |
| 句子没有以句号等结束标点收尾 | −0.10 |
| 正文超过 3000 字 | −0.10 |
| 有机器生成的检索辅助说明 | +0.05 |

分数只表示"这一片脱离全文后能否独立读懂"，不代表内容对错。低于 0.5 计入切片统计的"低质量"。
服务启动时会给质量分为 0 的历史切片补算一次（`startup_maintenance`）；人工编辑后重算。

## 父子切片（虚拟父块）

检索与重排只针对小切片，保证命中准确；确定最终结果后，`RetrievalService` 再为每条命中切片
取同一文档、同一章节路径下相邻的已发布切片，拼成 `section_context` 一并交给大模型。

- 父块不单独存储、不改表结构，存量文档立即生效。
- 相邻切片按距离就近取，先从命中切片的后文取，再交替向前，直到用完 `PARENT_CONTEXT_MAX_CHARS`（默认 2400 字）。
- 未发布（暂存）的切片不会进入父块；引用仍指向命中的小切片，页码和章节保持精确。
- 检索接口可用 `expand_context=false` 关闭；全局开关 `PARENT_CONTEXT_ENABLED`。
- 父块内容同样经过注入检测，命中特征的父块不会进入上下文。

## 切片人工编辑

`PATCH /api/v1/documents/chunks/{chunk_id}`，请求体 `{"content": "新正文"}`：

- 只能编辑已发布、且文档没有正在进行的入库任务的切片，否则返回 409。
- 权限与读取该文档一致：越权知识库或密级返回 403。
- 保存后重算质量分，并只对这一片重新向量化（`app/services/chunk_edit.py`），无需整篇重新入库。
- 向量更新失败时正文仍会保存，但该切片 `vector_status` 变为 `failed`，不再参与检索；重新保存一次即可恢复。
- `edited_by` / `edited_at` 记录最近一次修改；文档重新入库（重试 / 重新上传）时切片会重建，人工修改被覆盖。

## 入库租约与中断恢复

- 新版启动在 `ingest_jobs` 与 `sync_runs` 增量补 `execution_id`、`lease_expires_at`。**升级前备份数据库并停止所有旧实例**，再由单实例先完成迁移。旧进程不认识租约，不能混跑。多实例需共享原件存储、业务库及向量库，系统时钟应同步。
- 领取入库任务使用条件更新。每次执行的随机 ID 也是临时切片版本；租约 120 秒，独立会话每 40 秒续租。写阶段、日志、发布及失败回写时在同一事务校验未失效批次。续租失败且已过期的旧执行者不能恢复所有权。
- 启动及后台约每 30 秒检查排队和失效任务；仍有租约的任务不受影响。回收只清理失效批次的未发布切片及其向量，旧版无批次记录时仅清理未发布的 pending 切片。恢复从入口重跑，不是从某个阶段继续。外部调用可能重试，不保证外部服务只被调用一次。
- `RESUME_JOBS_ON_STARTUP=false` 关闭启动和周期入库恢复，不影响连接器失效记录收尾。正常失败的入库任务仍需手动重试。

## 切片管理接口

- `GET /api/v1/documents/chunks`：全局切片列表，支持 keyword / kb_id / document_id / vector_status 过滤与分页。
  权限在 SQL 层下推，越权知识库的切片不会进入结果。
- `GET /api/v1/documents/chunks/stats`：切片统计（总量、就绪、失败、等待、低质量、未命中、平均质量分）。

注意：静态路径 `/documents/chunks` 定义在独立的 `chunk_router`，必须在 `doc_router` 的
`/{document_id}` 之前注册，否则会被动态路由吃掉返回 404。

## 检索配置（档位化）

检索策略按知识库存 `retrieval_configs`，用户只选档位，不手填切分正则、TopK 和阈值：

- 快速 fast：返回 5 / 召回 12 / 不重排
- 标准 standard：返回 8 / 召回 24 / 重排（默认）
- 深度 deep：返回 12 / 召回 40 / 重排 + 稠密阈值 0.15

接口：`GET/PUT /retrieval/config`、`GET /retrieval/config/options`、
`POST /retrieval/config/preview`（按草稿档位真实试搜，不调大模型）。

保存是完整替换：仅提交 `kb_id` 和 `depth` 即采用档位默认值。`top_k`、`recall_depth` 传 0 沿用预设，
`threshold=0` 和 `rerank_enabled=false` 则是有效覆盖。旧记录中两项条数均为 0、重排为 true、阈值为 0 的组合按旧页面默认提交处理；如曾明确需要该组合，请重新保存一次。

试搜与单库评测在未指定档位或档位与已保存配置相同时使用该库参数；选择不同档位时使用新档位预设。
`POST /evaluation-sets/runs` 的 `config_snapshot` 可显式覆盖参数。未绑定库或跨库评测使用档位预设，不借用单库配置。
提交时冻结档位及四个参数，完成后在 `config_snapshot.effective` 记录实际配置。检索配置页只自动匹配当前知识库专用的评测集。

召回率按期望**文档**去重计算，同一文档多个切片命中不会重复加分（避免 Recall > 1）。

## 文档管理接口

- `GET /api/v1/documents/manage`：跨库文档列表，支持 keyword / kb_id / status 过滤与分页。
- `GET /api/v1/documents/manage/stats`：总量、已生效、处理中、即将到期（30 天内）、已过期、切片总数。

两者都在 `chunk_router` 上（静态路径先于 `/{document_id}` 注册），
并按当前用户的知识库、密级、部门做 SQL 层权限下推。
历史文档的 `file_size` 等字段可能为 NULL，`DocumentOut` 已放宽以兼容。

## 任务中心（管线监控）

- `GET /api/v1/jobs/list`：全局任务列表，支持 status / source_type / kb_id / keyword 过滤与分页，
  带出文档标题、知识库名；权限 SQL 层下推。静态路径在独立的 `job_list_router` 上，
  必须先于 `job_router` 的 `/{job_id}` 注册。
- `GET /api/v1/jobs/stats`：任务统计（总数、处理中、成功、失败、上传/业务系统来源、平均耗时）。

`IngestJob.source_type` 在入队时从 `Document.source_type` 继承（upload / connector），
历史任务由迁移补默认值 upload。业务系统接入产生的任务会自动出现在任务中心。

前端：管线监控页为全局任务列表，点"处理详情"打开共用弹窗 `IngestTaskDialog.vue`
（执行日志 + 阶段时间线，处理中自动刷新），"查看已发布切片"跳转到切片管理页并带 document_id 过滤。

## 失败重试

- `GET /api/v1/jobs/failure-stats`：失败任务按错误码归类，区分"可安全重试"与"需人工介入"，
  统计今日重试次数。人工介入的错误码集中在源文档问题（EMPTY_FILE / INVALID_PDF /
  PARSER_SECTION_EMPTY / INVALID_TEXT_ENCODING 等），这类重试不会成功。
- 重试沿用 `POST /jobs/{job_id}/retry`，复用同一任务 ID 与幂等键，不产生重复版本。

前端失败重试页：统计卡、错误码归类、失败列表、单任务重试与详情日志。

### 后台评测接口

评测集、题目、结果及运行接口需具备相关全部知识库的评测权限。`POST /api/v1/evaluation-sets/runs`
校验评测集和档位配置后立即返回 `202`、运行 ID 与 `queued` 状态；客户端可通过
`GET /api/v1/evaluation-sets/runs/{id}/status` 查询状态和 `completed_cases / case_count`，
完成后再请求 `GET /api/v1/evaluation-sets/runs/{id}` 读取逐题明细。

每个 API 进程串行消费评测队列。评测集和题目在任务开始时读取；评测过程中无需保持 HTTP 连接。
重启后未领取的任务继续排队；正在执行的任务在正常停止后或进程被强制终止且租约到期后标记为 `failed`，
保留最后记录的进度，不自动重跑。`queued`、`running` 和 `failed` 的运行不返回评测分数。

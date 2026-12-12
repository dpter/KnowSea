# KnowSea 文档入库

上传接口为每个受管原件创建 `Document` 和 `IngestJob`。入库图在 `app/import_process/main_graph.py`：

```text
校验原件 → PDF / 本地文本解析 → （可选）图片增强 → 结构化切片
         → 向量化（关键词模式跳过）→ 建索引 → 发布
```

- `PARSER_BACKEND=mineru` 时可处理 PDF。`.md` / `.txt` 始终按 UTF-8 本地解析。MinerU 优先读取结构化块以保留页码，只有 Markdown 时不填页码。官方 `https://mineru.net/api/v4` 默认允许从 `cdn-mineru.openxlab.org.cn` 下载结果 ZIP（不向该域名上传原件）。如显式配置 `MINERU_BLOB_HOSTS`，则以配置的存储主机列表为准。
- `VECTOR_STORE=keyword` 不依赖模型，可用于本地冒烟；`VECTOR_STORE=milvus` 需要可用的 BGE-M3 和 Milvus。只有索引确认写入数等于切片数，任务才会成功。稀疏召回不在本轮修改范围内。
- `INGEST_IMAGE_ENRICHMENT` 默认关闭。启用前确认 `OPENAI_BASE_URL`、`OPENAI_API_KEY`、`VL_MODEL` 和数据外发策略；开启后仅处理 MinerU 结果内受限的 PNG/JPEG，摘要只进检索文本，不改引用原文。
- 配置 MinIO 后，原件异步备份，对象名用服务生成的文档 ID；本地文件丢失时可恢复并校验哈希。备份失败不会阻止正常使用本地原件。
- 启动会对旧表执行非破坏性增量迁移，不重建 Milvus 集合。现有部署建议先备份，并由单实例完成首启迁移，再启动其他实例。服务仍采用进程内 `BackgroundTasks`；中途重启不会自动续跑进行中的任务，失败重试从图的入口重跑。还没有接入后端身份鉴权，请勿仅凭前端 Demo 登录将服务暴露公网。公网部署另需在代理层限制请求体。

## 查看执行日志

在「文件上传 → 处理详情 → 执行日志」可查看本次运行的节点、云端解析进度、产出数量及安全错误信息。日志与任务一起保存，不依赖页面保持打开；同一任务重试时重置为本次运行日志。旧任务没有补录日志。

在后端目录用 Git Bash 运行 `bash scripts/start.sh`，启动、请求和入库阶段日志会实时显示在当前终端，无需另开 `logs.sh`；按 `Ctrl+C` 停止服务。如果需要后台运行，使用 `bash scripts/start.sh --background`，再用 `bash scripts/logs.sh` 查看日志。

同一批关键消息也写入后端结构化日志（默认 `logs/app.log`）。只想看应用日志时，用 Git Bash 运行 `bash scripts/logs.sh --app`，或用 PowerShell 运行 `Get-Content .\logs\app.log -Tail 40 -Wait`；用 `job=任务ID` 区分并行任务。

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

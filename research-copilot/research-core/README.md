# research-core

## Integration validation

`rc_answer(tier="verified")` returns `verification: {kind, status, passed}`. Semantic errors or missing judgments produce `unverifiable`; the answer_verified stage gate refuses incomplete semantic verification. The grounded tier remains deterministic and is explicitly distinguished from semantic verification.

Failed verified drafts return a safe `markdown` containing only accepted sentences and background, with excluded sentence indexes. The complete original remains in `source_text` and `draft_markdown`; `delivery.status` is independent of the revision limit. A saved `answer_id` is required for the answer gate; a caller-supplied summary cannot substitute for it. Starting another run no longer silently pauses a run that has work in progress: callers must explicitly set `replace_active=true` or finish the current run first. A running run that has nothing in progress — it waits at a pending checkpoint, or every stage already finished without finalize — is superseded automatically (the new `rc_run_start` result carries the old id in `replaced`), because answering that checkpoint by switching mode is the documented product path.

`rc_research_check` registers forecasts before outcomes, resolves explicit binary outcomes with existing result object references, reports descriptive Brier scores, and records/searches failed attempts by exact conditions. Missing outcomes remain pending; object existence does not certify the truth of a supplied outcome, and a failure record is not negative-result certification. Storage: `.rc/research-checks.json`.

ResearchCopilot 的 Python 底座（设计文档 v0.2 §3–§4）。由 dsh 以 MCP stdio 启动：

| 服务器 | 入口 | 内容 |
|---|---|---|
| `rc-corpus` | `python -m research_core.mcp.corpus_server` | 工作区、研究对象图谱、解析、检索、核验、冲突、多跳推理、阶段图运行时、流水线 |
| `rc-exp` | `python -m research_core.mcp.exp_server` | 实验执行器、登记、指标、谱系、统计与报告 |

## 模块

| 模块 | 设计章节 | 说明 |
|---|---|---|
| `schemas.py` | §4.1.2 | 研究对象模型（Source / Passage / Table / Figure / Formula / Entity / Evidence / Claim / ReasoningChain / Conflict / …） |
| `workspace.py` | §4.1.1 | 课题工作区布局、原子写、追加式 JSONL 存储与修订号、ID 分配、索引重建与压缩 |
| `index.py` | §4.1.3 | SQLite 索引：对象表、关系边、FTS5（预分词，中英文均可 BM25） |
| `textutil.py` | — | 规范化、分词、数字抽取、JSON 修复 |
| `trace.py` / `resilience.py` | §4.8 / §4.7 | 运行轨迹（Run → Stage → Step）；错误分类、重试、熔断、重复失败拦截、降级 |
| `budget.py` / `llm.py` | §4.6 | 深度档预算与用量台账；OpenAI 兼容客户端与角色路由（`RC_MODEL_<ROLE>`） |
| `parse/` | §4.3 | PDF 导入与多模态解析：段落、表格对象（单元格级）、图与图注、公式、OCR 回退、解析质量报告 |
| `entities.py` / `evidence.py` / `retrieval.py` | §4.1、§4.2 | 实体规范化与别名；单元格/原文证据；BM25 + 可选向量 + 图扩展的混合检索 |
| `verify/` | §4.4 | 证据合约与七步核验、可比性键、引用渲染、写作守卫 |
| `conflicts.py` / `reasoning.py` | §4.4.3 / §4.2 | 数值与论断冲突及成因；证据链多跳推理（分解、逐跳核验、断链补救） |
| `answer.py` / `views.py` / `triage.py` | §5.1 | 回答合约（quick / grounded / verified，修订一次）；证据视图（高亮页面截图）；对话分诊与交接建议 |
| `survey/` | §5.2 | Deep Research 流水线：retrieve（覆盖驱动检索、召回探针、饱和停止）、screen（两级筛选）、extract（卡片与单元格证据）、synthesize（家族、矩阵、冲突、缺口）、outline、write（句级写作与守卫）、review（最终核验、需求符合度、参考文献）；`assemble_survey` 按可交付级别成稿 |
| `graphs/` / `gates.py` / `runtime.py` | §4.5 | 阶段图（YAML）、门槛、检查点、提议—批准、随时可交付级别、状态卡、交接 |
| `pipelines/` / `papers_bridge.py` | §4.5 | 后台流水线（状态文件 + 取消标记，由 rc-orchestrator 桥接为 dsh 任务）；papers 库导入 |
| `exp/` | §5.3 | 实验：执行器（容器优先、运行时断网、资源上限、密钥不入子进程；A/B 级可受限本机运行）、契约与运行谱系（`registry.py`）、带来源的指标登记（`metrics.py`，`RC_METRIC` 行 / `$RC_RUN_DIR/metrics.json`）、自检与试跑（`selftest.py`，确认测试与期望判定）、四条件审查（`review.py`）、统计与三分判定（`stats.py`）、分析与可溯源报告（`report.py`）；流水线 exp_env / exp_selftest / exp_run / exp_review / exp_analyze / exp_report 与 `assemble_experiment` |
| `idea/` | §5.4 | Idea 流水线：语境（缺口不足时补建：已有语料抽取+综合，否则 quick 档子集）、六视角发散与初筛（去重、评分口径）、IdeaPlan 蓝图与结构检查（问题映射到字段、定点改写）、新颖性对照（最近邻逐维度对照、原文核对，已有人做且有原文支撑才淘汰）、评审（跨部分检查 + critic，意见须映射到字段）、锦标赛（评分口径 + 换位成对比较）、论证链成文（论断核验、结果式措辞软化）、实验交接草稿；`lifecycle.py` 想法生命周期与实验判定回写；`assemble_ideas` |
| `research_map.py` | §5.5.2 | 研究地图：跨模式对象与关系、按规则给出下一步建议（写入 `.rc/map.json`） |
| `survey/incremental.py` | §5.5.2 | 增量重跑：新纳入或手动加入的论文抽取证据，复用卡片重做综合，报告新增内容与需重写的章节 |
| `mcp/corpus_server.py` | — | `mcp__rc__rc_*` 工具（含 rc_idea_* 与 rc_map） |
| `mcp/exp_server.py` | — | `mcp__rcx__rc_exp_*` 与 `rc_metric_list` 工具（契约、沙箱调试运行、运行与日志、指标、运行差异、判错的期望） |

## 存储

文件是唯一真相；`.rc/rc.db` 可删除后用 `Workspace.rebuild_index()` 重建。JSONL 存储只追加，同一 id 取修订号最大的一行；删除写墓碑行；`Workspace.compact()` 只保留最新版本。

| 类型 | 文件 |
|---|---|
| source / card | `corpus/papers/<pid>/meta.json` / `card.json` |
| passage / table / figure / formula | `corpus/papers/<pid>/{passages,tables,figures,formulas}.jsonl`（解析时整体重写） |
| evidence / claim / entity | `evidence/*.jsonl` |
| requirement | `brief/requirements.jsonl` |
| chain | `reasoning/chains.jsonl` |
| conflict / gap | `analysis/conflicts.jsonl` / `analysis/gaps.jsonl` |
| idea / hypothesis | `ideas/*.jsonl` |
| experiment / run / metric | `experiments/{specs,runs,metrics}.jsonl` |
| handoff | `handoffs/handoffs.jsonl` |
| 回答记录 / 证据视图 | `.rc/answers/ANS-*.json`、`.rc/views/EV-*.{json,png}`（界面读取） |
| 运行 / 流水线 | `.rc/runs/<R-id>/{state,card}.json`、`card.md`、`ledger.jsonl`；`.rc/pipelines/<PL-id>.json` |

## 测试

```bash
cd research-copilot/research-core
../.venv/bin/python -m pytest
```

Python ≥ 3.10。

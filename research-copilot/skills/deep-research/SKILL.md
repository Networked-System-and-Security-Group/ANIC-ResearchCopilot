---
name: deep-research
description: 深度调研 / 文献综述工作流（Deep Research · Survey）：以阶段图运行完成 课题界定 → 检索规划 → 覆盖驱动检索 → 两级筛选 → 解析与证据抽取 → 综合 → 大纲 → 句级写作 → 审查，产出可逐句追溯的综述 report/survey.md 与需求对照表。用户要求调研某个方向、写综述、梳理研究脉络或对比代表性方法时使用；检索细节见 literature-search skill。
---

# 深度调研（Deep Research）

所有产物写在会话工作目录（下称 `<ws>`），每个 `mcp__rc__*` 调用都传 `workspace="<ws>"`。阶段的转移由程序决定：完成本阶段后调用 `rc_stage_submit`，门槛不过时按返回的 fixes 修正；需要再来一轮、回退或跳过时用 `rc_stage_propose`。状态卡（每次请求都在上下文里）给出当前阶段、目标、门槛与下一步。

```
<ws>/
├── brief/brief.md, requirements.jsonl, query_plan.json     R0–R1（你写）
├── corpus/candidates.jsonl, retrieval_report.json           R2 retrieve
├── corpus/screening.jsonl, pending_manual.json, screening_report.json  R3 screen
├── corpus/papers/<P-id>/…, corpus/extract_report.json        R4 extract（解析对象、卡片、证据）
├── analysis/taxonomy.json, matrix.json, conflicts_view.json  R5 synthesize（另有 gaps）
├── analysis/relations.jsonl, lineage.json, core_papers.json R5 论文关系、技术脉络、核心论文
├── report/outline.json                                      R6（outline 流水线起草，你修改）
├── report/survey.json, survey.md, guards.json                R7 write
├── report/conformity.json, references.bib, evidence_map.json R8 review
└── report/deliverable.md                                    rc_run_finalize
```

## 研究者参与（决策卡）

助手的定位是协助和加速科研，不代替研究者。方向、核心判断（范围、核心论文、选哪个想法、是否首创、算力投入）与结论由研究者做出并负责。

- 遇到这类决定时开决策卡，不替研究者选：`rc_checkpoint`，或在提交阶段时 `rc_stage_submit(proposal={...})`。决策卡包括你的建议、理由（附证据 ID）、至少一个备选及其影响、需要研究者判断的点。缺项时用 `rc_checkpoint_detail` 补全。然后停下等待。
- 研究者决定后用 `rc_checkpoint_resolve` 记录：`decision` 为 approve（采纳建议）/ choose（`choice="alternative:<n>"`）/ edit / reject，`reason` 写研究者的理由原话。
- 研究者否决你的建议、而你有相反证据时，引用证据说明一次，写入 `disagreement`，然后遵从研究者；不反复劝说，没有新证据时也不为附和而改口。
- 遵循状态卡列出的研究者此前的决定；标记为需复议的，先请研究者确认再使用。`rc_memory` 可查看全部决定。
- 不使用超出证据的表述，如“首创”“证明”“无人做过”。

## 0. 启动

- 状态卡里有待接收的交接（来自 Chat）时，以它为课题输入。
- `rc_run_start(mode="research", inputs={topic, scope, years, focus}, depth="quick|standard|deep")`。深度按用户要求（约纳入 10 / 25 / 50 篇），默认 standard。
- 从对话切过来时按这个顺序走，不要先试错：`rc_handoff(to_mode="research", brief=…, refs=["Q-…"])` → `rc_run_start(mode="research", inputs={topic, scope, focus, qcard})`。停在决策卡上、或阶段已全部完成但未收尾的对话运行会被这次启动自动接管（返回的 `replaced` 是旧 run_id，旧运行记为 paused），**不要**为它带 `replace_active=true`；只有对话还有进行中的阶段（用户中途改主意）才需要 `replace_active=true` 显式暂停它。

## 1. R0 课题界定（agent + 检查点）

来自 Chat 的交接如果带研究问题卡（Q-…）：先 `rc_qcard_get` 读取，再 `rc_qcard_to_requirements` 把问题卡转为需求（每条带问题卡原文），在此基础上补充研究者的其他要求。

写 `brief/brief.md`：研究问题（1–3 个）、范围（年份、领域）、纳入条件、排除条件、分面（任务 / 方法 / 数据 / 指标 / 设置）。把用户的每条要求拆成原子需求，用 `rc_add_requirements` 写入，每条带 `kind`（hard 硬性 / soft 软性 / focus 重点 / exclude 排除）和用户原话 `user_quote`。能明确时再标 `applies_to`：论文能否纳入的条件写 `paper`（R3 筛选只用这些）；关于综述本身的要求（语言、结构、格式、纳入篇数、需要确认的环节、使用的工具或流水线、写作侧重，例如“用中文写”“大纲先给我确认”“约 25 篇核心论文”）写 `report`，它们不参与筛选，由大纲、写作与终审的需求对照表检查。未标注的由 R3 在筛选前判定并记在需求上（`applies_to_by`）。已写入的需求要改范围时传 id：`rc_add_requirements(items=[{"id": "RQ-…", "applies_to": "report"}])`。提交时带上决策卡 `proposal`（建议、理由、证据、备选、待判断点），在检查点用 ask-user 工具请用户确认，再 `rc_checkpoint_resolve`；用户修改的内容 `remember=true` 会沉淀为课题规则。

## 2. R1 检索规划（agent）

写 `brief/query_plan.json`：

```json
{"facets": [{"name": "方法", "queries": ["efficient exact attention", "IO-aware attention"]},
            {"name": "硬件", "queries": ["GPU memory hierarchy attention"]}],
 "sources": ["openalex", "arxiv", "semantic_scholar"], "year_from": 2020, "year_to": 2025,
 "seeds": ["arxiv:2205.14135"],
 "probes": ["FlashAttention: Fast and Memory-Efficient Exact Attention with IO-Awareness", "doi:…", "…"]}
```

每个分面至少一组查询（同义词、缩写、方法名都放进去）；召回探针至少 3 篇——必然相关的论文，最好请用户给几篇。选源规则见 literature-search skill。

## 3. 流水线阶段（R2–R5、R7、R8）

`rc_pipeline_start(kind=…, stage=…)` 启动后在后台运行，本轮保持进行中：启动后用一句话说明在跑什么并结束回复，流水线结束时结果会作为消息回到本轮，接着处理即可（不要轮询，也不要用 job_output 等待）；读结果摘要后 `rc_stage_submit(stage=…)`。

| 阶段 | kind | 要点 |
|---|---|---|
| R2 检索 | `retrieve` | 饱和停止或预算到即结束；未命中的探针会补检并写明原因，门槛要求每个未命中探针都有分析；检索报告附漏检估计（关键词与引用滚雪球两条途径的重叠，捕获—再捕获），连同前提一起转述，不说成“已全覆盖”；每轮查询受限并发（默认 3，`args.concurrency`），各来源按自身限速，结果与串行相同 |
| R3 筛选 | `screen` | 只用 `applies_to=paper` 的需求判定；先按 query_plan 的年份窗口剔除（种子、探针、无年份者保留）；判“符合”必须有原文依据；不确定者精读全文；仍不确定的列入 `pending_manual.json`，向用户说明；统计见 `corpus/screening_report.json`；被初筛淘汰的候选会抽样复核（配置向量模型时先按语义补回），判定符合的同样列入待人工判断，抽检结果写入检索协议 |
| R4 抽取 | `extract` | 卡片字段区分“论文未报告/节选未覆盖”，后者不能写成局限；仅摘要的论文只支持“提示”级措辞；同一 PDF 不重复解析，同一解析结果与预算下已抽取的论文沿用此前的卡片与证据（`args.force=true` 才重抽） |
| R5 综合 | `synthesize` | 方法家族；论文关系与技术脉络（参考文献匹配出引用 → 取引用句 → 判定改进 / 对比 / 沿用 / 反驳 / 组合 / 相关并写条件，原句由程序核对，核对不上记为相关）；核心论文（开创分支、普遍基线、连接分支、最新代表，按筛选符合度过滤）；矩阵（只放已核验数字，每列一个可比性键）、冲突与成因、缺口（含关系图谱缺口：未见组合、未见直接对比）；`args={"claims": true}` 加做论断冲突。提交后出决策卡请研究者确认核心论文（不带 proposal 提交时由程序生成）；研究者要增删时用 `rc_core_papers(action="add"/"remove", pid, reason)` |
| R7 写作 | `write` | 句级写作 + 程序核验；不支持的句子会被修复或删除并记录；`args={"sections": ["s2"]}` 只重写指定节 |
| R8 审查 | `review` | 最终核验、删除仍不支持的句子、逐需求符合度、参考文献与证据映射 |

门槛不过时按 fixes 处理（补充查询、补探针分析、放宽或收紧条件后重跑），不要手工改流水线产物来过门槛。`rc_stage_submit` 返回 `blocked` 表示本阶段没有可用产出（如零纳入），不会进入下一阶段：按 fixes 修正后重跑；R3 零纳入时先看 `corpus/screening_report.json` 的 `suspect`（没有论文满足的硬性需求）。

## 4. R6 大纲（agent + 检查点）

`rc_pipeline_start(kind="outline")` 得到草稿，再修改 `report/outline.json`：每节有标题、回应的需求 ID、2–5 条关键论断，每条论断引用证据 ID（`EV-…`）；每条非排除类需求至少被一节回应。程序会追加“技术脉络”（有类型的论文关系，每句只引用关系的证据）、“冲突与分歧”“研究缺口与展望”三节。提交后请用户确认大纲。

## 5. 收尾

R8 通过后 `rc_run_finalize`，它按达到的最高级别生成 `report/deliverable.md`（L5 审查后的综述 … L1 筛选清单）。预算或时间用尽时也直接 finalize。最后回复：报告路径、主要发现（一段）、需求对照表的满足情况、被删除或缺失的内容、检索中失败的数据源。

## 规则

- 只引用工具返回的书目信息与证据；不写参考文献编号，引用由程序渲染。
- 数字只来自已核验的证据；不同数据集、指标或设置的数字不做“优于”类比较。
- 证据主体是基线或他人工作时，不写成本文方法的结果。
- 失败与缺口如实写进报告（限流的数据源、付费墙、仅摘要的论文、待人工判断的论文）。
- 不修改 ResearchCopilot 自身的代码、提示词与配置（research-core、papers 服务、skills、预设），也不为此申请沙箱提权；也不在 shell 里另起进程运行 research-core（shell 拿不到模型凭据，结果也不进入运行记录）。流水线行为不对时停下，向用户说明现象与影响；只通过工具参数和工作区输入（简报、需求、检索计划）改变它的行为。

## 成果包（F4）

课题成果包（问题卡、综述、技术脉络、核心论文、想法与查新对照、实验报告与复现对比、检索协议、运行报告、可信统计，附生成时间与版本）在工作区变化后自动更新，研究者在课题总览页“导出成果包”下载 `report/export/rc-results.zip`。研究者要求保存或分享成果时调用 `rc_export`，告知 zip 路径与程序核对结果（`trace`：未能追溯的数字与对象编号）；不要手工改写成果包。包内每个数字都在同一行标注来源（对象编号或 `data/` 下文件与 JSON 指针），研究者可在自己的环境中用 `python -m research_core.export check <zip>` 复核（助手不在 shell 中运行它）。

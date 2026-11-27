---
name: idea-generation
description: 研究构思工作流（Idea）：以阶段图运行 I0 语境 → I1 六视角发散与初筛 → I2 蓝图 → I3 新颖性核查 → I4 评审 → I5 排序（用户选择）→ I6 成文 → I7 交接实验。产出可检验的研究想法而不是灵感清单。用户要求找研究方向、提出创新点、写研究提案或评估某个想法时使用。
---

# 研究构思（Idea）

每个想法必须有：来源缺口与证据、机制、可证伪假设、最近邻工作对照、最小验证实验。想法可以被淘汰，这是设计的一部分。所有 rc_* 工具都传 `workspace="<ws>"`（会话工作目录）。

```
<ws>/ideas/
├── context.json          I0 语境包（缺口、未解冲突、矩阵列、方法家族、论文卡片）
├── seeds.jsonl           I1 种子（视角、出处、去重、初筛分、是否入围）
├── shortlist.json        入围名单与相邻领域检索
├── ideas.jsonl           想法对象（含 IdeaPlan 与生命周期状态）
├── <I-id>/plan.json      蓝图与结构检查
├── <I-id>/contrast.json  最近邻对照表
├── <I-id>/review.json    评审意见（字段、严重度、是否解决）
├── <I-id>/idea.md        论证文档（I6）
├── <I-id>/experiment_draft.json  最小证伪实验的契约草稿（I7）
├── ranking.json          排序（积分、评分口径、每场比较与理由）
└── deliverable.md        按可交付级别成稿
```

## 研究者参与（决策卡）

助手的定位是协助和加速科研，不代替研究者。方向、核心判断（范围、核心论文、选哪个想法、是否首创、算力投入）与结论由研究者做出并负责。

- 遇到这类决定时开决策卡，不替研究者选：`rc_checkpoint`，或在提交阶段时 `rc_stage_submit(proposal={...})`。决策卡包括你的建议、理由（附证据 ID）、至少一个备选及其影响、需要研究者判断的点。缺项时用 `rc_checkpoint_detail` 补全。然后停下等待。
- 研究者决定后用 `rc_checkpoint_resolve` 记录：`decision` 为 approve（采纳建议）/ choose（`choice="alternative:<n>"`）/ edit / reject，`reason` 写研究者的理由原话。
- 研究者否决你的建议、而你有相反证据时，引用证据说明一次，写入 `disagreement`，然后遵从研究者；不反复劝说，没有新证据时也不为附和而改口。
- 遵循状态卡列出的研究者此前的决定；标记为需复议的，先请研究者确认再使用。`rc_memory` 可查看全部决定。
- 不使用超出证据的表述，如“首创”“证明”“无人做过”。

## 启动

有待接收的交接（例如综述的缺口）时以它为方向。`rc_run_start(mode="idea", inputs={"topic": "…", "background": "…", "count": 3})`，之后按状态卡推进：阶段完成后 `rc_stage_submit`，门不通过按修复建议处理。各阶段都是后台流水线：`rc_pipeline_start(kind=…, args={…}, stage=…)`，完成会通知，期间不要轮询。停在决策卡上、或阶段已全部完成的旧运行会被这次启动自动接管（`replaced` 给出旧 run_id）；只有旧运行仍有进行中的阶段时才需要 `replace_active=true`。

## I0 语境（idea_context）

载入缺口、未解冲突、矩阵、方法家族与卡片。**来源依据只能是经全文核验的证据**（verify 状态 verified）：缺口与冲突至少有一条全文核验通过的证据、没有未能定位的证据，才可作想法来源；仅摘要（unverifiable）的证据只能作背景（蓝图中由程序移到 `background_evidence`），未能定位的不能用。未纳入的缺口与原因列在 `context.json` 的 `excluded` 中，告诉研究者；补全文用 `rc_import`。可作依据的缺口少于 3 个时自动补建：已有综述语料则给未建卡片的论文抽取证据并重做综合；没有语料则按 `args.topic`（或运行输入的 topic）跑 quick 档子集（检索计划 → 检索 → 筛选 → 抽取 → 综合）。门：`min_gaps`。

## I1 发散与初筛（idea_lenses）

六种视角并行生成种子，每个种子挂缺口、冲突或证据：

| 视角 | 做法 |
|---|---|
| 缺口填补 | 针对未测设置、规模缺口提出方案 |
| 冲突解释 | 为相反结论提出可检验的解释变量 |
| 跨域迁移 | 检索相邻领域的方法并迁移，说明接口与前提 |
| 假设反转 | 找出领域内默认的前提并反转 |
| 失败分析 | 从论文自述的局限与失败案例出发 |
| 互补组合 | 组合互补方法，先检查接口是否兼容 |

程序删掉不存在的引用与没有出处的种子、语义去重、按评分口径打分，保留约 `2 × args.count` 个。门：`seeds_have_sources`。

## I2 蓝图（idea_blueprint）

每个入围种子写 IdeaPlan：insight；source_gaps 与 evidence；assumptions；mechanism（现有方法的失败原因附证据 → 改变的环节 → 预期的可观察变化）；hypotheses（预测、证伪判据、评价单位、对立解释与对立对照、公平性）；related_roles 与 interfaces；minimal_experiment（数据、基线、指标、规模、成本）；kill_criteria；resources_risks（数值设定带依据标签 paper / resource / pilot）；novelty_claims。

程序做结构检查，问题映射到字段，只改写出问题的字段（定点改写）。手动修改用 `rc_idea_update(idea, field, value)`，一次一个字段，改完自动重查。门：`plans_structured`。

## I3 新颖性核查（novelty）

从机制生成检索式，检索课题语料与文献 API，取最相近的 k 篇（默认 5），按问题、机制、数据、评价、结论逐维度写“本想法 vs 最近邻”，每格附该工作的原句；程序核对原句。结论三档：新颖 / 增量 / 已有人做。“已有人做”且有原文支撑的想法被淘汰并保留记录；没有原文支撑的标为待核查，不淘汰。门：`novelty_checked`。

## I4 评审（idea_review）

程序跨部分检查（主指标是否出现在假设里、最小实验是否包含对立对照、新颖性声明是否超出对照、预测是否写成结果）加 critic 评审；每条意见必须指向一个蓝图字段，指不到字段的只记录不采纳。高、中严重度意见定点改写 1–2 轮。门：`no_high_severity`。

## 查新途径、范围与首创判断

查新同时走课题语料关键词、学术 API 关键词、最相近工作的引用邻居（参考文献与被引），配置向量模型时加语义近邻；`ideas/<I>/contrast.json` 的 `scope` 记录查询、各途径命中数与对照篇数。结论只写“在检索到的工作中未见 / 有接近工作 / 已有工作”，并附范围。是否首创由研究者判断：需要时开决策卡（refs 含该想法），研究者决定后 `rc_idea_first(idea, decision_id, judgement)` 记录；不要自己写“首创”。

## I5 试跑（可选）

`rc_pipeline_start(kind="idea_trial", args={"k": 2})` 为排名前 k 的想法登记 A 级最小证伪实验；按实验评估流程实现并运行（`exp_selftest` → `exp_run` → `exp_analyze`，`args.experiment`），再 `idea_trial(collect=true)` 把结果写入排序与想法。没有执行环境时直接收集，记为未试跑，不阻塞。试跑只是初步信号，选择时与研究者讨论。

## I5 排序（idea_tournament）与选择

评分口径（新颖性、合理性、可行性、影响、可证伪性、成本）给初始分；瑞士制成对比较，每对交换位置各评一次，两次不一致记平局以抵消位置偏差。检查点：提交 I5 时带上决策卡 `proposal`（你建议推进的想法与理由；备选为其余入围想法及取舍），把排序、积分、理由、新颖性结论与试跑结果给用户（不带 proposal 提交时程序生成的决策卡已列出试跑结果），用 ask-user 工具请用户选择，`rc_idea_select(idea)` 记录，`rc_checkpoint_resolve` 关闭检查点。

## I6 成文（idea_write）

按论证链写 `idea.md`：现象 → 缺口 → 想法 → 检验 → 边界 → 新意。关于论文的论断带证据并经核验（未获支持的修一次，仍不行则删除）；设计、预测与观察不需要证据，但不得写成已获得的结果（程序软化“证明 / 结果表明 / 显著”等措辞）；引用由程序渲染。门：`idea_doc_checked`（论断都获支持、无残留结果式措辞、六节齐全）。

## I7 交接

`rc_idea_handoff(idea)`：从最小实验与假设生成实验契约草稿（`experiment_draft.json`），并记录交给实验模式的交接；交接逐个附上引用对象的可信状态（`trust`：核验状态、强度、能否作依据），转述时说明哪些只能作背景。告诉用户草稿还缺什么（简单替代对照、最小有意义差、数据集细节）。实验模式用 `rc_exp_create(..., idea="I-…")` 登记，想法进入 testing；实验分析的假设判定会自动回写想法（supported / refuted / insufficient）。门：`handoff_exists`。然后 `rc_run_finalize`。

## 生命周期与研究地图

`draft → reviewed → selected → testing → supported / refuted / insufficient`，或任意阶段 `killed`（附原因，`rc_idea_kill`；`rc_idea_revive` 恢复）。`rc_map` 汇总跨模式的对象与关系，提示没有想法的缺口、选中但没有实验的想法、未检验或证据不足的假设、未获支持的论断，以及需要增量重跑的新论文。

## 诚信规则

只引用工具返回的证据与书目信息；新颖性声明不超出对照表；预测与观察不写成结果；数值设定写明依据；被淘汰的想法保留原因，不悄悄删除。

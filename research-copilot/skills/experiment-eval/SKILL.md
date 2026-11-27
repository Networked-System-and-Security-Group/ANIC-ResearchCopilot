---
name: experiment-eval
description: 实验评估工作流（Experimental evaluation）：以阶段图运行 X0 契约 → X1 方案 → X2 环境 → X3 实现 → X4 自检与试跑 → X5 正式运行 → X6 审查 → X7 分析 → X8 报告。模型写代码，程序管契约、执行、数字与结论。用户要求复现论文、跑对比实验、评估方法效果、做消融或验证假设时使用。
---

# 实验评估（Experimental evaluation）

模型负责写代码与方案；程序负责实验契约、沙箱执行、指标登记、统计判定与报告检查。所有 rc_* 工具都传 `workspace="<ws>"`（会话工作目录）。

```
<ws>/experiments/<X-id>/
├── spec.json          实验契约（rc_exp_create 登记，程序镜像）
├── protocol.md        方案（X1）
├── plan.json          运行计划（X1，程序读取）
├── Dockerfile         可选：镜像构建（构建时联网，运行时断网）
├── src/               代码（X3）；rcmetric.py 由程序放入
├── data/              只读挂载的数据
├── runs/<RUN-id>/     每次运行：stdout.log、stderr.log、config.json、metrics.json
├── env.json  selftest.json  expectations.json  review.json  analysis.json  report_check.json
├── ledger.jsonl       台账（失败、未采纳的审查意见、判错的期望）
└── REPORT.md          报告（X8，程序渲染）
```

## 研究者参与（决策卡）

助手的定位是协助和加速科研，不代替研究者。方向、核心判断（范围、核心论文、选哪个想法、是否首创、算力投入）与结论由研究者做出并负责。

- 遇到这类决定时开决策卡，不替研究者选：`rc_checkpoint`，或在提交阶段时 `rc_stage_submit(proposal={...})`。决策卡包括你的建议、理由（附证据 ID）、至少一个备选及其影响、需要研究者判断的点。缺项时用 `rc_checkpoint_detail` 补全。然后停下等待。
- 研究者决定后用 `rc_checkpoint_resolve` 记录：`decision` 为 approve（采纳建议）/ choose（`choice="alternative:<n>"`）/ edit / reject，`reason` 写研究者的理由原话。
- 研究者否决你的建议、而你有相反证据时，引用证据说明一次，写入 `disagreement`，然后遵从研究者；不反复劝说，没有新证据时也不为附和而改口。
- 遵循状态卡列出的研究者此前的决定；标记为需复议的，先请研究者确认再使用。`rc_memory` 可查看全部决定。
- 不使用超出证据的表述，如“首创”“证明”“无人做过”。

## 启动

有待接收的交接（来自想法或综述）时以它为问题。`rc_run_start(mode="experiment", inputs={"question": "…"})`，之后按上下文中的运行状态卡推进：完成当前阶段后 `rc_stage_submit(stage=…, outputs={"experiment": "X-…"})`，门不通过就按修复建议处理；回退或多一轮用 `rc_stage_propose`。停在决策卡上、或阶段已全部完成的旧运行会被这次启动自动接管（`replaced` 给出旧 run_id）；只有旧运行仍有进行中的阶段时才需要 `replace_active=true`。

## X0 契约（agent，检查点）

`rc_exp_create(spec, hypotheses)`：

- `question`；`hypotheses`：每条含 `statement`、`prediction`、`falsify`（证伪判据，必填）、`rivals`（竞争解释）。
- `datasets`：名称、版本、许可、划分、测试集隔离方式。
- `baselines`：至少一个，且至少一个 `"simple": true` 的简单替代（如线性模型、多数类、随机搜索）。
- `metrics`：`name`、`direction`（max|min）、`mde`（最小有意义差）与 `mde_basis`（paper|resource|pilot）、`primary`。
- `fairness`（数据、信息、预算、调参机会相同）、`eval_unit`、`seeds`、`compute_tier`（A 笔记本 CPU / B 单机多核 / C 单卡 GPU / D 多卡）、`success_criteria`、`stop_rules`（如 `review_rounds`、`max_wall_s`）。
- `tuning`：被测方法与每个基线各一条 `{method, trials, space, config_source}`，试验次数相同；不对等时门槛 `tuning_fair` 失败，只能开决策卡请研究者说明理由，同意后 `rc_exp_tuning_exception(experiment, decision_id)`。
- `evaluation`：评测代码放在 `eval/`（不能在 `src/` 内）；研究者确认契约时程序记录哈希并置为只读，之后自检与每次运行前后都校验，被改即阻止运行。不要修改 `eval/`；确需修改时先开决策卡，研究者同意后 `rc_exp_lock_eval` 重新锁定。
- `reproduction`（复现时）：`{level: cell|table|paper, targets: [{evidence: 表格单元格证据 EV-…, metric, split, config, tolerance 或 relative}]}`，从一格开始，能力允许再到整表、整篇；论文没写清的细节逐条 `rc_exp_assumption(detail, value, basis)`。X7 后程序给出复现对比与差距原因（随机性、版本、设置、未知），见 `rc_exp_reproduction`。
- `ablations`：方法声称起作用的组件逐一移除或替换 `{component, claim, full: {配置}, ablated: {配置}, metric, split}`，两种配置都要在 plan.json 的矩阵里；按与假设相同的统计判定。

提交 X0 时带上决策卡 `proposal`（建议、理由、证据、备选、待判断点）请研究者确认契约，用 ask-user 工具提问，`rc_checkpoint_resolve` 记录回答与理由。

## X1 方案（agent）

写 `protocol.md`（实现方案、文件布局、自检清单、环境方案、可行性与算力估计）与 `plan.json`：

```json
{
  "command": "python src/main.py --method {method} --seed {seed}",
  "matrix": {"method": ["baseline", "simple", "ours"]},
  "seeds": [0, 1, 2],
  "timeout_s": 600, "budget_s": 3600, "retries": 1, "deterministic": true,
  "pilot": {"config": {"method": "ours"}, "seeds": [0], "command": "python src/main.py --method ours --seed 0 --small"},
  "confirm": [{"name": "acc-tiny", "cmd": "python src/check.py tiny", "expect": "0.5", "why": "2 个样本对 1 个，手算 1/2"}],
  "tests": [{"hypothesis": "H-0001", "metric": "acc", "split": "test",
             "treatment": {"method": "ours"}, "control": {"method": "baseline"}, "direction": "greater", "mde": 0.02}]
}
```

`{name}` 占位由矩阵配置与种子填充。C 级及以上算力须在检查点获批。

## X2 环境（pipeline）

`rc_pipeline_start(kind="exp_env", args={"experiment": "X-…"}, stage="X2-env")`：检测 podman/docker；有 `Dockerfile` 时构建镜像；写 `env.json`。没有容器运行时只允许 A/B 级实验以受限本机进程运行（不隔离网络）。

## X3 实现（agent）

在 `src/` 内小步实现：

- 指标只通过 `from rcmetric import rc_metric; rc_metric("acc", 0.91, split="test")` 报告（或在 `$RC_RUN_DIR/metrics.json` 写入）；程序登记每个数字的来源（日志行或 JSON 指针）。
- 固定随机种子；不在测试集上调参；对照组与处理组用同样的数据、预算与调参机会。
- 调试用 `rc_exp_exec(experiment, command)`：沙箱内运行（断网、资源上限），返回退出码、输出尾部与解析到的指标；`rc_exp_logs` 查看完整日志。调试运行不进入分析。
- 不留占位符（TODO、NotImplementedError、FIXME）。

## X4 自检与试跑（pipeline）

`kind="exp_selftest"`：占位符检查、试跑（退出码、超时、主指标齐全）、同种子复跑一致性、确认测试、按试跑耗时 × 计划运行数估算总耗时并对照预算。

确认测试不一致时程序做一次期望判定：判为代码错就修代码；判为期望算错，或你复核后确认手算有误，用 `rc_exp_expectation(experiment, test, reason)` 记录一次，之后不再核对、不再争论。自检未过就回到 X3（`rc_stage_propose`），超预算就缩小矩阵或回到 X1。

## X5 正式运行（pipeline）

`kind="exp_run"`：配置 × 种子矩阵；已完成且代码快照未变的单元跳过；失败按 `retries` 有界重试并记入台账；可取消。`rc_exp_runs` 查看运行与指标，`rc_exp_diff(run_a, run_b)` 对比两次运行的代码、配置、环境、种子与指标差。

## X6 审查（pipeline）

`kind="exp_review"`：审查者对照契约审查代码与结果。一条意见只有同时满足四个条件才被采纳：(1) 逐字引用契约或材料原文；(2) 指向实际跑过的运行、确认测试或存在的 `src/<文件>:<行>`；(3) 应得值与实际值不同；(4) 给出修改要点。采纳的意见修改代码后重跑 X4、X5；未采纳的只留在台账，不为它改代码。轮次用尽时以 `pass_with_limits` 结束并在报告局限中写明。

## X7 分析（pipeline）

`kind="exp_analyze"`：只用当前代码快照的运行；各配置多种子均值与 95% 置信区间；同种子配对（否则 Welch）比较；按 `mde` 三分判定：

- supported：差值置信区间不含 0 且达到 mde；
- refuted：置信区间上界低于 mde；
- insufficient：其余情况（含单种子、缺一侧结果、没有为该假设给出检验）。

判定写回假设对象。

**结果回流（程序完成）：** 分析后每个假设的判定成为实验论断（CL-…，挂指标 ID；每组 ≥3 个种子为“表明”，否则“提示”）；程序按可比性键（数据集、指标、划分、方法；配置写 `method=`，数据集写 `dataset=` 或契约只列一个）找到文献中的数值，记录实验对它们的影响：

| 检查 | 文献 | 本实验 | 影响 |
|---|---|---|---|
| 数值复测 | 某方法的数值 | 同一方法的均值在容差内 / 超出 | 加强 / 削弱（一次复测不推翻） |
| 比较结论 | 同一篇论文中 A 优于 B | 支持 A 更好 / 支持 B 更好 / 未见差异且文献差值不在置信区间内 | 加强 / 推翻 / 削弱 |
| 复现目标 | 目标单元格 | 容差内复现 / 非随机性造成的差距 | 加强 / 削弱 |

文献数值记录的设置与本实验配置矛盾时不比较。变化记在证据与引用它的论断上（`feedback`），综述中引用它的句子、依赖它的缺口与想法一并列出；依赖被削弱或推翻对象的研究者决定、以及假设被反驳的想法的决定，标记为需复议。分析完成后调用 `rc_feedback` 把回流通知研究者（对话中显示回流卡片），并说明哪些决定需复议；不要自行改写综述或撤销决定。

## X8 报告（pipeline）

`kind="exp_report"`：写作者正文中的数字只能是指标引用，由程序渲染：

- 单个指标：`{{M-0042}}`
- 聚合：`{{mean(M:acc, exp=X-0001, split=test, method=ours, _kind=main)}}`（还支持 std、max、min、median、count；过滤键 exp、split、run、seed、code 与任意配置键）

结果表与假设判定表由程序插入；程序检查未溯源数字与过强措辞（显著、证明、证实…）。措辞服从判定：insufficient 只能写“证据不足，不能断言”。`report_traceable` 门通过才算完成。

## 收尾

`rc_run_finalize`：交付已达到的最高级别（E1 契约 / E2 自检过的代码 / E3 结果 / E4 分析 / E5 报告）到 `experiments/<X-id>/deliverable.md`。回复给出 REPORT.md 路径、每个假设的判定、复现差距及原因、消融结论、失败或未完成的部分。结果不支持假设（没有优势）是正常结论，如实写出。

## 诚信规则

只报告登记过的指标；失败或部分完成的运行如实标注；不要把预期写成实测；论文中的数字注明出处并与自己的结果分开；不为通过门而手改程序生成的文件。下载大文件、单次运行超过 30 分钟、删除或覆盖数据、需要付费资源前先请用户确认。

## 成果包（F4）

课题成果包（问题卡、综述、技术脉络、核心论文、想法与查新对照、实验报告与复现对比、检索协议、运行报告、可信统计，附生成时间与版本）在工作区变化后自动更新，研究者在课题总览页“导出成果包”下载 `report/export/rc-results.zip`。研究者要求保存或分享成果时调用 `rc_export`，告知 zip 路径与程序核对结果（`trace`：未能追溯的数字与对象编号）；不要手工改写成果包。包内每个数字都在同一行标注来源（对象编号或 `data/` 下文件与 JSON 指针），研究者可在自己的环境中用 `python -m research_core.export check <zip>` 复核（助手不在 shell 中运行它）。

# rc-eval

ResearchCopilot 的评测框架（设计文档 v0.2 §7）。每个效果数字都对应一次可导出、可复跑的运行：运行 ID、配置、模型、语料哈希、代码版本、逐例记录与成本（token、调用次数、耗时）都落在 `results/<run-id>/`。

> ⚑ D:5/CHINA FLAG: 运行于 DeepSeek Harness（DeepSeek AI，MIT）之上的研究内核。⚠ COMPLIANCE REVIEW: 评测时论文文本与问题会作为模型输入发往所配置的模型网关；E5 会把检索词发往学术 API。Subject to Legal/Export Compliance approval.

## 评测集与指标

| 集 | 挑战 | 用例格式（`rc_eval/datasets.py`） | 指标 | 配置 |
|---|---|---|---|---|
| E1 多跳问答 | CH1 | 语料（PDF）+ 问题 + 标准答案（文本/数字/集合）+ 每跳答案与证据位置；`answerable=false` 表示语料无法回答 | 准确率（含自助法置信区间）、不可答题的正确拒答率、未标注断链数、断链跳比例 | B0、B1、S、S-rog、S-chain |
| E2 解析质量 | CH2 | 论文 + 表格单元格（行头/列头/文本）+ 公式 + 图注 | 单元格准确率、单元格级定位率、公式保真率、图注召回 | S、S-mm |
| E3 引用核验 | CH3 | 语料 + 句子 + 引用位置（原文短句或表格单元格）+ 人工标签 | 三分类准确率、“不支持”检出 P/R/F1、误报率、证据缺失数 | B1、S、S-verify、S-mm |
| E4 冲突 | CH4 | 两侧结果位置 + 标签（冲突/一致/不可比）+ 成因 | 冲突检出 P/R、成因准确率、不可比识别率 | S、S-conflict |
| E5 检索 | CH5、CH6 | 课题、需求、检索计划、标准参考文献（已有综述的参考文献）、召回探针 | 召回率（全部候选/初筛通过）、探针命中率、候选与查询数 | S、S-probe |
| E6 故障注入 | CH7 | 任务（answer / reason / parse）+ 注入的故障（429、500、超时、坏 JSON、损坏 PDF） | 自动恢复率、任务中断率 | S、S-heal |
| E7 用量与轨迹 | CH8、CH9 | 研究工作区（无需用例） | 单次调用上下文分布、每课题 token、缓存命中率、按角色调用、产物可追溯率 | — |
| E8 四维可信 | 方案 §3.3、§6 可信 | 语料 + 句子 + 引用位置 + 错误维度 `errors`（attribution / condition / strength / scope，空表示无错） | 总检出率、漏检率、无错句误报率；按维度的检出率与漏检率 | S、S-verify（模型按四维自查） |
| E9 脉络对照人工综述 | 方案 §3.5.2、§6 Deep Research | 课题 + Deep Research 工作区 + 人工综述的分支（成员论文标题）、核心论文、论文间关系（引用方、被引方、类型） | 分支覆盖率（分支的论文被纳入且被归为同一家族）、核心论文命中率与精确率、关系召回、关系类型准确率、关系原句定位率；附漏检估计 | S（不调用模型） |
| E10 问题卡完整度 | 方案 §3.5.1、§6 Chat | 对话前（研究者的初始描述按卡片字段填写）+ 对话后的卡片或工作区 | 五项（对象、问题、范围、评价标准、最相近工作及区别）完整度的前后对比、填满比例、确认比例 | S（不调用模型） |
| E11 想法与实验 | 方案 §3.5.3–3.5.4、§6 | 研究工作区（`loop` 命令） | 试跑结果分布、复现单元成功率与差距原因分布、实验报告与成果包中数字可溯源比例、重跑一致性（在工作区副本上重跑，原工作区不变） | — |

配置说明见 `rc_eval/configs.py`：B0 不检索直接回答；B1 段落 top-k RAG（模型自带引用、无程序核验）；S 完整系统；S-rog 只检索段落；S-chain 单次检索直接作答；S-mm 纯文本解析；S-verify 模型自查代替程序核验；S-conflict 不做冲突处理；S-probe 固定查询、单轮、无探针；S-heal 不分类的简单重试、无 JSON 修复。各配置使用同一模型、同一语料、同一预算上限，并同时报告质量与成本。

## 运行

```bash
cd research-copilot/rc-eval
PY=../.venv/bin/python
$PY -m rc_eval validate --set E1 --data datasets/E1/cases.jsonl
$PY -m rc_eval run --set E1 --data datasets/E1/cases.jsonl --configs S,B1,S-chain     # 需要 RC_LLM_* 网关
$PY -m rc_eval run --set E2 --data datasets/E2/cases.jsonl                            # 不调用模型
$PY -m rc_eval usage /path/to/topic-workspace …                                       # E7
$PY -m rc_eval run --set E8 --data datasets/E8/cases.jsonl                            # 需要网关（语义判断）
$PY -m rc_eval run --set E9 --data datasets/E9/cases.jsonl                            # 不调用模型
$PY -m rc_eval loop /path/to/topic-workspace --rerun X-0002                     # E11（重跑在副本上进行）
$PY -m rc_eval blind make --items items.jsonl --out review/                      # 专家盲评：材料、评分表、密钥
$PY -m rc_eval blind score --key review/key.json --ratings review/ratings-*.csv
$PY -m rc_eval timing make /path/to/topic-workspace --n 20 --out timing/         # 研究者核验时间：计时任务表
$PY -m rc_eval timing score timing/tasks.csv
$PY -m rc_eval first --out /tmp/rc-first                                         # 合成数据上的框架检验
```

人工流程（`rc_eval/human.py`）：程序只准备材料并统计人填写的结果，不代填任何判断。专家盲评把两个来源（本系统与对照）的问题卡或想法以 A/B 随机顺序呈现，评分表按 1–5 分评清晰度、可研究性、新颖性并选出更好的一个，密钥由组织者保管；统计各来源均分与置信区间、胜率、多位评审的一致率。核验计时从综述与已核验回答中抽取带证据的句子，交替分配到“使用证据视图”与“只用 PDF”两种条件，研究者记录起止时间与结论；统计两种条件下每句用时的中位数与 P90、加速比、与程序结论的一致率。

第一份结果：`first-results/2026-11-16-synthetic/`（合成样例 + 脚本化模型，只检验框架能运行并产出结果，不代表系统效果）。

`run` 的结果写到 `results/<run-id>/`：`meta.json`、`cases.jsonl`、`summary.json`、`report.md`，以及运行中构建的研究工作区 `work/`。E1 的文本答案先做程序匹配，不匹配时由 critic 角色判定（`--no-judge` 只用程序匹配）。

## 数据集

`datasets/samples/` 是合成样例（`make_corpus.py` 生成三篇带表格的小论文），只用于检验框架本身，不是评测数据。真实评测集放在 `datasets/E1/` … `datasets/E6/`，格式与样例相同；PDF 路径相对于 JSONL 文件。标注规范：

- 证据位置写原文短句（逐字）或“表格题注片段 + 行头片段 + 列头片段”；
- 标准参考文献取已有综述的参考文献列表；跨学科课题至少 5 个（含非计算机方向）；
- 单个用例不用于推断整体效果；对外报告时引用运行 ID。

## 测试

```bash
../.venv/bin/python -m pytest -q
```

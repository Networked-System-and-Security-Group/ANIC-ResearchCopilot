# 研究视图预览与浏览器检查（实现计划 F5）

在 dsh 外壳之外渲染 ResearchCopilot 的研究视图（课题总览页、四个模式页、全部右侧栏标签、回合尾卡片），用于浏览器检查与截图。仅开发使用，不进入构建。

> ⚑ D:5/CHINA FLAG: 宿主框架 dsh（DeepSeek Harness，DeepSeek AI，MIT）的界面组件与主题变量在预览中复用。

## 1 云端 / 本机预览（合成课题）

```bash
# 1. 合成课题与一个回合的工具结果（不调用模型）
research-copilot/.venv/bin/python packages/research/ui-research/preview/make_fixture.py /tmp/rc-preview
# 2. 预览服务（/api/file 只读 RC_PREVIEW_DIR 下的文件）
RC_PREVIEW_DIR=/tmp/rc-preview node node_modules/.pnpm/vite@*/node_modules/vite/bin/vite.js \
  --config packages/research/ui-research/preview/vite.config.ts
# 3. 逐个视图截图，检查控制台错误、未翻译文案、undefined 与未填占位符
python3 packages/research/ui-research/preview/shoot.py /tmp/rc-shots
```

视图地址：`http://localhost:5199/?view=overview | turn | mode-<chat|research|idea|experiment> | tab-<kind>[-<id>] | gallery`。

预览使用真实的 Tag、Button、图标组件与主题变量，但不含 dsh 外壳（左侧栏、右侧栏容器、对话流）；外壳中的集成在服务机器上复测（第 2 节）。合成课题由程序函数构建，论文、数字与文字均为虚构；它没有对比矩阵、冲突与大纲（需要 R4/R6 的模型步骤），这三个标签在真实课题中检查。

## 2 服务机器：真实课题端到端检查清单

前置：`bash research-copilot/start-web.sh --no-open`（已配置模型网关与文献 API），浏览器打开 Web 界面。以一个真实课题依次完成，每步截图存档并记录问题：

| # | 步骤 | 检查点 |
|---|---|---|
| 1 | Chat：描述模糊方向，与导师对话 | 回合尾出现研究问题卡并逐轮更新；追问引用的文献可点开；研究者坚持时记录分歧；问题卡填满后建议转入 Deep Research |
| 2 | 确认问题卡并交接 | 交接卡列出引用对象与可信状态；Deep Research 模式页预填，上游输入卡片显示可信状态 |
| 3 | Deep Research 运行 | 流水线运行卡显示阶段进度，用量默认折叠；R5 核心论文决策卡（建议、理由、备选、需研究者判断的点） |
| 4 | 综述与脉络 | 综述标签逐句核验与四维标记、范围说明；技术脉络图谱（时间 × 家族，边按类型，点边看原句）；核心论文角色与依据；检索协议（各阶段计数、排除原因、漏检估计） |
| 5 | Idea | 想法看板：来源缺口、查新范围与结论、试跑结果；查新对照标签逐项对照与原文；首创判断经决策卡由研究者给出 |
| 6 | 实验 | 契约决策卡；评测锁定标记与调参预算对照；复现对比（目标数值、实际数值、差距原因）；消融表；报告可溯源 |
| 7 | 回流 | 对话中的回流通知（加强 / 削弱 / 推翻）；总览闭环条回流计数；研究地图五列对象流；课题记忆“需复议” |
| 8 | 总览与导出 | 课题总览页各区块；成果区包含查新对照、复现对比、问题卡；“导出成果包”下载 zip，`python -m research_core.export check <zip>` 通过 |
| 9 | 效率基线 | `rc_efficiency(action="set_baseline")` 后总览用量区显示与基线的对比 |

问题记录格式：视图 · 步骤 · 现象（截图文件名）· 影响 · 是否修复（提交号）。修复后复测并更新截图。

文件：README.md · v1.0 · 2026 年 11 月（November 2026）

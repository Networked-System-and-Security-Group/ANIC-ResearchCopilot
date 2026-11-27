# ANIC-ResearchCopilot

ResearchCopilot 是面向科研工作流的本地研究助手，覆盖 **对话（Chat）/ 深度调研（Deep Research）/ 实验评估（Experiments）/ 研究构思（Ideas）** 四个模式。本仓库为 ANIC 比赛提交的公开源码。

## 核心能力

- **四模式协作**：从问题澄清、文献调研到实验执行与想法生成，产物落在同一个研究工作区。
- **结构化证据层**：证据单元（论文 / 页码 / 字符偏移 / 核验状态）、论文—任务子图（Problem / Gap / Hypothesis / Experiment / Finding / Claim）、实验记录与来源。
- **分层核验**：答案逐句回源，分为有据 / 推断 / 模型知识；未通过或证据不足的句子不进入交付。
- **跨论文可比性检查**：先判断同一条件是否有 ≥2 项独立实验，再决定能否给出跨论文数值结论；不可比时显式保留为缺失。
- **本地优先**：模型网关、文献检索与研究数据均在本地或自建服务中，仓库不包含任何 API Key。

## 快速开始

要求：Node.js `^22.19.0 || >=24`、pnpm `11.7`、Python 3.10+。

```bash
pnpm install
pnpm run build

bash research-copilot/setup.sh          # 可选：创建 venv、安装 papers MCP、软链 skills
cp research-copilot/.env.example research-copilot/.env
# 编辑 research-copilot/.env，填入模型网关地址 / Key / 模型 ID

bash research-copilot/start-web.sh --no-open
```

启动后终端会打印带 token 的本地地址，在浏览器打开即可。

## 四个模式

| 入口 | preset | 主要工具 | 产物 |
|---|---|---|---|
| 对话 Chat | `rc-chat` | 读文件、检索、papers MCP、web fetch（无 shell） | 对话内回答 |
| 深度调研 Deep Research | `rc-deep-research` | + bash、后台任务、子 agent、todo | `corpus/…`、`report/survey.md` |
| 实验评估 Experiments | `rc-experiment` | 完整编码工具 + plan mode、goal、定时任务 | `experiments/<name>/…` |
| 研究构思 Ideas | `rc-idea` | 读文件、检索、papers MCP、子 agent（审稿） | `ideas/<topic>.md` |

## 目录结构

```
apps/cli                 dsh CLI 与 Web 服务入口
apps/web                 Web 前端
packages/                Harness 与科研扩展
  research/bundle        Research profile 组合、四个模式 preset
  research/orchestrator  后台流水线、运行状态、事件编排
  research/ui-research   Web UI 插件（品牌、侧栏四入口、落地页）
research-copilot/        Python 研究内核、MCP、评测框架与启动脚本
  research-core/         证据、核验、冲突、阶段图运行时、实验执行
  mcp-servers/papers/    文献检索 MCP（stdio）
  rc-eval/               评测集格式、运行与报告
native/                 原生依赖
vendor/                 vendored 依赖
scripts/                构建与仓库脚本
```

## 证据与核验

- 证据单元：论文 ID、页码、字符偏移、原文引用与核验状态。
- 论文—任务子图：六类节点与五类边（identifies / motivates / tested-by / produces / supports）。
- 分层核验：M1 证据单元 → M2 逐句答案核验；`passed=false` 的句子保留原因，不静默删除。
- 实验记录：参数、结果、代码与来源在同一条记录中；统计判定区分 `insufficient` 与负结果。
- 跨论文矩阵：只展示真实存在且可比的条件；`n≥2` 不足时不给数值结论。

## 配置与安全

- 仓库不包含 `.env`、API Key、访问 token、会话日志或演示 mock 数据。
- 仅提交 `research-copilot/.env.example` 作为配置模板；实际配置写入被 git-ignore 的 `research-copilot/.env`。
- 文献检索 Key（Semantic Scholar / OpenAlex / Exa 等）同样由部署者本地配置。

## 关于本仓库

本仓库由内部 monorepo 导出，移除了与比赛无关的内部协作笔记、测试快照、docs、官网、CI 配置、合成评测结果、演示预览页、评测样本，以及全部测试、fixtures 与 benchmarks；保留可构建的 Web 应用、研究扩展与启动脚本。

## 许可与致谢

本项目基于 **DeepSeek Harness**（MIT）二次开发，保留其 `LICENSE` 与 `THIRD_PARTY_NOTICES.md`。

> 合规提示：模型数据流向取决于部署时配置的网关；基于该软件二次开发与分发需遵守相应许可与合规要求。

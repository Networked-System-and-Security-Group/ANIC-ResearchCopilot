# research-copilot：ResearchCopilot 自有扩展

ResearchCopilot = DeepSeek Harness（dsh）骨架 + 本目录的科研扩展 + `packages/research/` 下的三个 Node 包。

> ⚑ D:5/CHINA FLAG: 骨架 DeepSeek Harness 由 DeepSeek AI 开发（MIT）。⚠ COMPLIANCE REVIEW: 基于该软件/代码二次开发与分发；模型数据流向取决于所配置的网关。Subject to Legal/Export Compliance approval.

```
research-copilot/                     # 非 Node 部分（skills、Python MCP、脚本）
├── start-web.sh                      # Web UI 启动：建 research profile + 读 .env + 启动
├── .env.example                      # 模型网关等本地配置模板（复制为 .env，已 git-ignore）
├── setup.sh                          # 一次性安装：venv、papers MCP 与 research-core 依赖、skill 软链、离线测试
├── cordis.yml                        # 旧的 headless overlay（papers + rc + rc-exp MCP；Web 用 research profile，不要再叠加它）
├── rc-eval/                          # 评测框架：E1–E7 评测集格式、对比与消融配置、运行与报告（results/<run-id>）
├── research-core/                    # 研究内核（Python）：课题工作区、多模态解析、证据合约与核验、
│                                     #   推理链、冲突、阶段图运行时、后台流水线；rc MCP 服务器（mcp__rc__rc_*）
│                                     #   实验执行与登记、统计判定、可溯源报告；rc-exp MCP 服务器（mcp__rcx__rc_exp_*）
├── skills/
│   ├── literature-search/            # 文献检索（选源 + S1–S3）
│   ├── deep-research/                # 深度调研 → report/survey.md
│   ├── experiment-eval/              # 实验评估 → experiments/<name>/REPORT.md
│   └── idea-generation/              # 研究构思 → ideas/<topic>.md
└── mcp-servers/papers/               # 文献检索 MCP 服务器（Python，stdio，10 个工具）

packages/research/                    # Node 包（随仓库 pnpm run build 一起构建）
├── bundle/                           # @research-copilot/dsh-research：profile 组合包
│   ├── cordis.patch.yml              #   关闭 DeepSeek 服务与上报、OpenAI 兼容模型路由、papers/rc MCP、编排插件、UI
│   └── presets.patch.yml             #   四个模式的 agent preset（rc-chat / rc-deep-research / rc-experiment / rc-idea）
├── orchestrator/                     # @research-copilot/dsh-rc-orchestrator：后台流水线→dsh 任务、运行状态卡、
│                                     #   rcRun 投影、停步提醒、重复失败拦截
└── ui-research/                      # @research-copilot/dsh-client-ui-research：Web UI 插件
                                      #   品牌位、favicon、侧栏四入口与落地页
```

## Web UI（四个模式）

```bash
pnpm install && pnpm run build                   # 仓库根目录，首次或代码更新后
bash research-copilot/setup.sh                   # 可选：安装 papers MCP（文献检索工具）
cp research-copilot/.env.example research-copilot/.env   # 填 RC_LLM_BASE_URL / RC_LLM_API_KEY / RC_LLM_MODELS
bash research-copilot/start-web.sh               # 本机：自动打开浏览器
bash research-copilot/start-web.sh --no-open     # 服务器 / SSH：只打印带 token 的地址
```

侧栏四个入口各有落地页（启动表单 + 本模式最近会话），点「开始」会在所选工作目录里新建会话、切到对应 preset 并发出首条消息：

| 入口 | preset | 工具 | 产物 |
|---|---|---|---|
| 对话 Chat | `rc-chat` | 读文件、检索、papers MCP、web fetch（无 shell） | 对话内回答 |
| 深度调研 Deep Research | `rc-deep-research` | + bash、后台任务、子 agent、todo | `corpus/…`、`report/survey.md` |
| 实验评估 Experiments | `rc-experiment` | 完整编码工具集 + plan mode、goal、定时任务 | `experiments/<name>/…` |
| 研究构思 Ideas | `rc-idea` | 读文件、检索、papers MCP、子 agent（审稿） | `ideas/<topic>.md` |

模型：`.env` 里的 `RC_LLM_*` 生成一条 OpenAI Chat Completions 路由（Research Gateway）并设为默认模型；也可在「设置 → 模型 → 添加模型提供商 → 自定义模型 API」手动添加，界面保存的配置优先于 `.env`。

去 DeepSeek（research profile 生效时）：不加载 DeepSeek 账号 / 官方 API / DeepSeek 搜索、会话日志上传、OTel 遥测与反馈上报、桌面埋点、插件清单请求头；模型目录不提供 DeepSeek 路由；系统提示词不再自称 DeepSeek Harness。验证方法见下文「核对外发请求」。

### 核对外发请求

把 dsh 进程的出站代理指向一个只记录目的地的本地代理（`HTTPS_PROXY=http://127.0.0.1:<port>`，`NO_PROXY=127.0.0.1,localhost`），走一遍四个模式；记录里只应出现你配置的模型网关和（使用文献工具时）papers MCP 的数据源域名。

## 安装（目标机）

```bash
apt-get install -y python3-venv          # Ubuntu 22.04 自带 Python 3.10，需要 venv 模块
bash /workspace/ReserchCopilot/research-copilot/setup.sh
/workspace/ReserchCopilot/research-copilot/.venv/bin/python \
  /workspace/ReserchCopilot/research-copilot/mcp-servers/papers/smoke_live.py   # 联网冒烟
```

`setup.sh` 会把 `skills/*` 软链到 `~/.dsh/skills/`（headless 与 Web 都会扫描这里），并跑离线测试。

## 接入 dsh

```bash
cd /root/topics/xxx        # agent 工作区（全文会写到这里面）
DSH_TELEMETRY_DISABLED=1 node /workspace/ReserchCopilot/apps/cli/lib/bin.js --profile headless \
  --patch /root/.dsh/research-copilot/gateway.overlay.yml \
  --patch /workspace/ReserchCopilot/research-copilot/cordis.yml \
  "调研：LLM 推理服务中的 KV cache 管理，近三年，列出代表作并下载可获取的全文"
```

Web 同理：`dsh --profile web --patch <模型 overlay> --patch .../cordis.yml --no-open`（`--patch` 要写在 `--no-open` 前）。

目录不在 `/workspace/ReserchCopilot/research-copilot` 时，在 `~/.dsh/.env` 里设 `RC_EXT_DIR=<实际路径>`。

## 可选配置（写进 `~/.dsh/.env`）

| 变量 | 作用 |
|---|---|
| `S2_API_KEY` | Semantic Scholar key；没有时共享限流池常返回 429 |
| `OPENALEX_API_KEY` | OpenAlex key（可选） |
| `RC_CONTACT_EMAIL` | 联系邮箱，进 OpenAlex 礼貌池与 User-Agent；不设则不发送 |
| `RC_PAPERS_CACHE_DIR` / `RC_PAPERS_CACHE_TTL_S` | 响应缓存目录（默认 `~/.cache/research-copilot/papers`）/ 有效期（默认 7 天，0 关闭） |
| `RC_PAPERS_MAX_PDF_MB` | 单个 PDF 上限（默认 60） |

名字含 KEY 的变量 dsh 不会自动传给子进程，`cordis.yml` 已显式转交上面三个。

## 工具

| 工具 | 说明 | 数据源 |
|---|---|---|
| `list_sources` | 各源特点、限制、当前配置 | — |
| `search_papers` | 多源并行检索 + 合并去重；年份、venue、arXiv 分类、开放获取、排序过滤 | 4 源可选 |
| `get_paper` / `get_papers` | 任意 id / URL / 标题 → 跨源合并的完整元数据（摘要、TLDR、venue、全部 id） | 4 源 |
| `get_references` | 参考文献（向后滚雪球） | openalex / semantic_scholar（带引用句） |
| `get_citations` | 被引（向前滚雪球） | openalex（可排序）/ semantic_scholar（带引用句、意图） |
| `get_related` | 相似论文 | semantic_scholar / openalex |
| `search_authors` / `get_author_papers` | 作者消歧与论文列表 | openalex / semantic_scholar / dblp |
| `fetch_fulltext` | 下载开放获取 PDF → `fulltext.md` + `meta.json` + `paper.pdf` | arXiv、S2、OpenAlex 的 OA 链接 |

由 agent 按任务选源：最新预印本用 arXiv，CS 会议/作者清单用 DBLP，跨学科与被引排序用 OpenAlex，引用上下文与推荐用 Semantic Scholar（详见 skill）。

## 安全边界

- `fetch_fulltext` 只能写入 agent 工作区（MCP 服务器 cwd）之内，越界路径直接拒绝。注意 dsh 不对 MCP 子进程做沙箱，这是服务器自己的限制。
- 请求日志关闭（URL 里可能带 `api_key`）；工具输出只报告 key“已设置/未设置”。
- 仅访问 api.openalex.org、export.arxiv.org、arxiv.org、api.semanticscholar.org、dblp.org（及镜像 dblp.uni-trier.de），以及论文元数据里给出的开放获取 PDF 地址。

## 部署与版本

服务机器上只保留一份代码来源：运行服务的那个仓库副本。其他地方（如开发机）的改动以补丁或分支同步过来，不直接复制文件。

1. 同步代码：在服务机器的仓库中 `git pull`，或 `LEFTHOOK=0 git am <补丁目录>/*.patch`。
2. 构建：仓库根目录 `pnpm install && pnpm run build`；Python 依赖 `bash research-copilot/setup.sh`。
3. 重启：确认没有流水线在运行（研究侧栏或 `rc_pipeline_status`），再重启 `bash research-copilot/start-web.sh`。重启时仍在运行的流水线会被标记为“已中断”，可重新启动该阶段。
4. 确认版本：`start-web.sh` 记录当前提交号（`RC_BUILD_COMMIT`，有未提交改动时 `RC_BUILD_DIRTY=1`）；`rc_workspace_status` 返回的 `build` 字段与课题总览页顶部显示正在运行的版本。

## 开发

```bash
cd mcp-servers/papers
../../.venv/bin/python -m pytest -q          # 离线测试：样例响应 + 真实 MCP stdio 往返
python tests/fixtures/_generate.py           # 重新生成样例响应
```

离线测试用的是按各 API 文档结构合成的样例，不能替代 `smoke_live.py` 的真实联网验证。

## 提交

只改本目录时，跳过仓库自带的 git 钩子（它们会为 `*/package.json` 重写上游文件，且在缺 xlsx 依赖时失败）：

```bash
git add research-copilot && git diff --cached --stat     # 确认只有本目录
LEFTHOOK=0 git commit -m "research-copilot: papers MCP" && LEFTHOOK=0 git push
```

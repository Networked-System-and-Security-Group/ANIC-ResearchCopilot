---
name: literature-search
description: 文献检索与筛选（S1 检索 → S2 筛选 → S3 精读准备）：用 papers MCP 工具按任务选择 OpenAlex / arXiv / Semantic Scholar / DBLP，多源检索、去重、引用滚雪球、下载开放获取全文，结果写入课题目录。做文献调研、找相关工作、查某会议/作者论文、补全引用时使用。
---

# 文献检索（papers MCP）

工具名前缀 `mcp__papers__`。所有结果的 `id`（`doi:` / `arxiv:` / `openalex:` / `s2:` / `dblp:`）可直接传给其他工具。

## 1. 先选数据源（不要默认全开）

| 需求 | 首选 | 补充 |
|---|---|---|
| 最新进展、预印本、ML/系统新想法 | `arxiv`（可加 `arxiv_categories`，如 cs.DC、cs.OS、cs.LG） | `openalex` 补老文献 |
| 某会议某年的全部论文、作者完整论文列表（CS） | `dblp`（`venues`、`year_from/to`） | 再用 `get_papers` 补摘要 |
| 跨学科综述、按被引排序、只要开放获取 | `openalex`（`sort="citations"`、`open_access_only`） | `semantic_scholar` |
| 谁引用了它、怎么引用的（引用句、意图、是否有影响力）、TLDR、相似论文 | `semantic_scholar` | `openalex` |

- arXiv 限速 1 次/3 秒，只在需要预印本时用，查询要具体。
- Semantic Scholar 没配 `S2_API_KEY` 时常返回 429：结果里 `per_source.semantic_scholar.error` 会写明，换 `openalex` 继续，不要反复重试。
- DBLP 没有摘要和被引数。
- 不确定时调一次 `list_sources`。

## 2. 检索流程

1. **界定**：从课题 brief 提取 3–6 组关键词（同义词、缩写、方法名、任务名）。
2. **多轮检索**：每组关键词调 `search_papers`，选 2–3 个合适的源；用 `year_from/year_to` 限定时间窗；需要更多结果时用返回的 `next_offset` 翻页。
3. **滚雪球**：对 3–5 篇核心论文调 `get_references`（向后）和 `get_citations`（向前，`sort="citations"` 或 `"date"`），必要时 `get_related`。
4. **补全**：对候选清单调 `get_papers`（每次 ≤50 个 id）拿摘要、TLDR、venue、被引数。
5. **去重入库**：工具已按 DOI / arXiv id / 标题合并同一论文；写入 `<课题>/corpus/candidates.jsonl`，每行一个记录，至少含 `id, title, year, venue, venue_type, authors, abstract, citation_count, sources, found_by`（`found_by` 记录查询词或“refs of X / cites of X”）。深度调研运行中这个文件由 R2 检索流水线维护：不要手工写入，要补充的论文放进 `brief/query_plan.json` 的 `seeds`；运行外手工写入的记录会在 R2 读入时补齐 `key` 等字段并标记 `imported`。
6. **筛选**：按纳入/排除标准逐条判断，写 `<课题>/corpus/screening.csv`（`id,decision,reason`）。
7. **全文**：对纳入的论文调 `fetch_fulltext(id, out_dir="<课题>/corpus/papers")`，得到 `<id>/fulltext.md`、`meta.json`、`paper.pdf`；用文件工具阅读 `fulltext.md`（返回值里有章节标题列表，先跳读相关章节）。`status=abstract_only` 的论文在卡片中标注“仅摘要”。

8. **研究工作区入库（`mcp__rc__*` 工具可用时）**：用 `rc_import(workspace="<课题>", ids=[…])` 把纳入的论文导入课题工作区，自动下载开放全文并解析为段落、表格（单元格级）、图注与公式；本地 PDF 用 `pdf_paths`。之后用 `rc_search_corpus` 检索、`rc_read_passage` / `rc_get_table` 阅读、`rc_cite` 为要引用的原文或单元格生成证据 ID，回答与报告以 `[[EV-…]]` 标注。此时第 7 步的手动下载可以省略。

## 3. 规则

- 只引用工具返回的书目信息；DOI、年份、venue、作者、被引数不得凭记忆补写。
- 结论要能追溯到论文 `id`；数字要回到 `fulltext.md` 的原文核对，并记录页码（`<!-- page N -->` 标记）。
- 某个源失败时在报告中说明（例如“S2 限流，引用上下文缺失”），不要静默跳过。
- 预印本与正式发表版本合并后以 `venue_type` 为准；引用时优先正式版本。

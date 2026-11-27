# packages/research — ResearchCopilot packages

> ⚑ D:5/CHINA FLAG: built on DeepSeek Harness (DeepSeek AI, MIT). ⚠ COMPLIANCE REVIEW: derivative software. Subject to Legal/Export Compliance approval.

| Package | Role |
|---|---|
| [`bundle/`](bundle) `@research-copilot/dsh-research` | Profile bundle layered after `dsh-base` and `dsh-web-app`: disables DeepSeek services and every DeepSeek log/feedback/usage upload, adds an env-driven OpenAI-compatible model route (`RC_LLM_*`), the papers and research-core MCP servers, the rc-orchestrator row, the four research presets, and the Web UI row. |
| [`orchestrator/`](orchestrator) `@research-copilot/dsh-rc-orchestrator` | Host adapter over research-core (`mcp__rc__*`): background pipelines as dsh jobs, the run state card in each request, `rcRun` projection for the UI, stop reminder, repeat-failure guard. |
| [`ui-research/`](ui-research) `@research-copilot/dsh-client-ui-research` | Web client plugin: ResearchCopilot brand slots and favicon; sidebar entries Chat / Deep Research / Experiments / Ideas, each with a landing page (start form + the mode's recent sessions); research views — a turn-tail card under answers checked with `rc_answer` and reasoning chains, and one right-sidebar tab type for `dsh-resource://rc/…` (evidence card with the highlighted page crop, sentence-level provenance, run trace, survey provenance, outline and requirement coverage, comparison matrix, conflicts, experiment board, idea board, research map with next-step suggestions) read from the research workspace; handoff cards that open the target mode pre-filled. |

All three build with the repository (`pnpm run build`); `apps/cli` depends on the bundle so a profile can list it. Run with `bash research-copilot/start-web.sh` (see `research-copilot/README.md`).

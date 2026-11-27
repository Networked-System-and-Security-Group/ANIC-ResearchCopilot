/**
 * Read-side helpers over a research workspace's `.rc/` directory, plus the
 * pure functions the plugin composes: tool-result parsing, the state-card
 * context text, run summaries, and the repeated-failure guard. research-core
 * (Python) owns every file read here; this module only reads them, except for
 * the pipeline cancel marker it writes on a job kill.
 * @module @research-copilot/dsh-rc-orchestrator/rc-files
 */

import { existsSync, readFileSync, statSync, writeFileSync } from 'node:fs'
import { isAbsolute, join } from 'node:path'
import type { RcPipelineSummary, RcRunSummary } from './types.ts'

/** `.rc/active_run.json` as research-core writes it. */
export interface ActiveRunFile {
  run_id?: string
  mode?: string
  graph?: string
  card?: string
  last_run?: string
}

/** The parts of `.rc/runs/<id>/card.json` this plugin reads. */
export interface RunCard {
  run_id: string
  mode: string
  graph: string
  status: string
  progress: string
  level?: string | null
  /** `reply` while a dialog stage waits for the researcher's answer, `decision` at a pending checkpoint, else empty. */
  waiting?: string
  active?: {
    id: string
    title?: string
    /** `agent` | `dialog` | `pipeline` | `fanout` … */
    type?: string
    status?: string
    round?: number
    max_rounds?: number
    pipeline?: string | null
    /** Dialog stages: whether the stage's gates already pass, so the agent may submit it. */
    ready?: boolean
    /** Dialog stages: question-card updates recorded during the stage. */
    updates?: number
  }[]
  pending_checkpoints?: { id: string; question?: string }[]
}

/** `.rc/pipelines/<PL-id>.json` as research-core writes it. */
export interface PipelineStatusFile {
  id: string
  kind?: string
  status: 'running' | 'done' | 'failed' | 'cancelled' | string
  progress?: string
  summary?: string
  result_file?: string
  error?: { error_class?: string; message?: string } | null
  run_id?: string
  stage?: string
}

/** Trust state of one handed-over object (research-core `trust.of`). */
export interface HandoffTrust {
  id: string
  type?: string
  status?: string
  strength?: string
  /** May serve as a basis downstream (e.g. the source of an idea). */
  basis?: boolean
  note?: string
}

/** `.rc/pending_handoff.json`. */
export interface HandoffFile {
  id: string
  to_mode: string
  brief?: string
  refs?: string[]
  /** Trust state of each referenced object at handoff time (D1). */
  trust?: HandoffTrust[]
}

/** Agent-facing lines for the trust state of a handoff's objects; objects that may not serve as a basis are marked. */
export function trustLines(trust: readonly HandoffTrust[] | undefined, limit = 8): string[] {
  const items = (trust ?? []).filter(t => typeof t.id === 'string')
  if (items.length === 0) return []
  const out = items.slice(0, limit).map(t => `  ${t.id} ${t.status ?? ''}${t.strength !== undefined && t.strength !== '' ? ` · ${t.strength}` : ''}：${t.note ?? ''}${t.basis === true ? '' : '（不可作依据）'}`)
  const weak = items.filter(t => t.basis !== true).length
  return ['可信状态（下游只能按其强度使用；不可作依据的对象只能作背景）：', ...out, ...weak > 0 ? [`  其中 ${weak} 个对象不可作依据`] : []]
}

/** Read and parse one JSON file; undefined when missing or unreadable. */
export function readJson<T>(path: string): T | undefined {
  try {
    return JSON.parse(readFileSync(path, 'utf8')) as T
  } catch {
    return undefined
  }
}

/** Absolute path of a file under the workspace's `.rc/` directory. */
export function rcPath(workspace: string, ...parts: string[]): string {
  return join(workspace, '.rc', ...parts)
}

/** Whether `dir` holds a research workspace (research-core created `.rc/`). */
export function isRcWorkspace(dir: string): boolean {
  try {
    return statSync(join(dir, '.rc')).isDirectory()
  } catch {
    return false
  }
}

/** The active run id of a workspace, or '' when none is running. */
export function activeRunId(workspace: string): string {
  return readJson<ActiveRunFile>(rcPath(workspace, 'active_run.json'))?.run_id ?? ''
}

/** The machine-readable card of a run, or undefined. */
export function readCard(workspace: string, runId: string): RunCard | undefined {
  if (runId === '') return undefined
  return readJson<RunCard>(rcPath(workspace, 'runs', runId, 'card.json'))
}

/** The rendered (model-facing) card text of a run, or ''. */
export function readCardText(workspace: string, runId: string): string {
  if (runId === '') return ''
  try {
    return readFileSync(rcPath(workspace, 'runs', runId, 'card.md'), 'utf8')
  } catch {
    return ''
  }
}

/** The pending cross-mode handoff of a workspace, or undefined. */
export function readHandoff(workspace: string): HandoffFile | undefined {
  const h = readJson<HandoffFile>(rcPath(workspace, 'pending_handoff.json'))
  return h !== undefined && typeof h.id === 'string' && h.id !== '' ? h : undefined
}

/**
 * Ask research-core to stop a pipeline: it polls `<PL-id>.cancel` next to the
 * status file between steps.
 * @param statusFile - absolute `.rc/pipelines/<PL-id>.json` path.
 */
export function writeCancelMarker(statusFile: string): void {
  const marker = statusFile.replace(/\.json$/, '') + '.cancel'
  writeFileSync(marker, new Date().toISOString())
}

/** Whether a status file still exists (the workspace was not deleted). */
export function statusFileExists(statusFile: string): boolean {
  return existsSync(statusFile)
}

// ── tool results ────────────────────────────────────────────────────────────

/**
 * Raw MCP tool name of a public `mcp__<server>__<raw>` name, or undefined for
 * non-MCP tools.
 */
export function rawToolName(name: string): string | undefined {
  if (!name.startsWith('mcp__')) return undefined
  const at = name.lastIndexOf('__')
  return at > 4 ? name.slice(at + 2) : undefined
}

/** Whether a public tool name is a research-core tool (`rc_*` on any MCP server). */
export function isRcTool(name: string): boolean {
  const raw = rawToolName(name)
  return raw !== undefined && raw.startsWith('rc_')
}

/**
 * The first JSON object in a tool result's text blocks: MCP servers return the
 * structured value as JSON text, and research-core errors carry a JSON object
 * after an optional prefix.
 */
export function parseToolJson(content: readonly { type: string; text?: string }[]): Record<string, unknown> | undefined {
  for (const block of content) {
    if (block.type !== 'text' || typeof block.text !== 'string') continue
    const text = block.text.trim()
    const start = text.indexOf('{')
    const end = text.lastIndexOf('}')
    if (start < 0 || end <= start) continue
    try {
      const value: unknown = JSON.parse(text.slice(start, end + 1))
      if (value !== null && typeof value === 'object' && !Array.isArray(value)) return value as Record<string, unknown>
    } catch {
      // not JSON; try the next block
    }
  }
  return undefined
}

/** A background pipeline a tool result announced, when it is still running. */
export interface PipelineRef {
  id: string
  statusFile: string
}

/**
 * Detect a running pipeline in a research-core tool result:
 * `rc_pipeline_start` returns the status record (`id`, `status_file`);
 * `rc_reason` past its wait returns `pipeline_id` and `status_file`.
 */
export function pipelineRefOf(value: Record<string, unknown> | undefined): PipelineRef | undefined {
  if (value === undefined || value['status'] !== 'running') return undefined
  const statusFile = value['status_file']
  const id = typeof value['pipeline_id'] === 'string' ? value['pipeline_id'] : value['id']
  if (typeof statusFile !== 'string' || !isAbsolute(statusFile) || typeof id !== 'string' || !id.startsWith('PL-')) return undefined
  return { id, statusFile }
}

/** The research workspace a tool call addressed (its absolute `workspace` argument). */
export function workspaceArg(args: unknown): string | undefined {
  if (args === null || typeof args !== 'object') return undefined
  const ws = (args as Record<string, unknown>)['workspace']
  return typeof ws === 'string' && isAbsolute(ws) ? ws : undefined
}

// ── summaries and context text ──────────────────────────────────────────────

/** Compact run summary for the `rc/run` event. */
export function summarizeCard(card: RunCard, workspace: string, at: string): RcRunSummary {
  const a = card.active?.[0]
  return {
    runId: card.run_id,
    mode: card.mode,
    graph: card.graph,
    status: card.status,
    progress: card.progress,
    level: card.level ?? '',
    stage: a?.id ?? '',
    stageTitle: a?.title ?? '',
    stageStatus: a?.status ?? '',
    round: a?.round ?? 0,
    maxRounds: a?.max_rounds ?? 0,
    pendingCheckpoints: (card.pending_checkpoints ?? []).map(c => ({ id: c.id, question: c.question ?? '' })),
    workspace,
    at,
  }
}

/** Compact pipeline summary for the `rc/pipeline` event. */
export function summarizePipeline(st: PipelineStatusFile, jobId: string, at: string): RcPipelineSummary {
  return {
    id: st.id,
    kind: st.kind ?? '',
    status: st.status,
    progress: st.progress ?? '',
    jobId,
    summary: st.status === 'failed' ? (st.error?.message ?? 'failed') : (st.summary ?? ''),
    at,
  }
}

/** Mode a preset id runs (`rc-deep-research` → `research`), or ''. */
export function modeOfPreset(preset: string | null | undefined): string {
  switch (preset) {
    case 'rc-chat': return 'chat'
    case 'rc-deep-research': return 'research'
    case 'rc-experiment': return 'experiment'
    case 'rc-idea': return 'idea'
    default: return ''
  }
}

/** Clamp text to `max` characters, marking the cut. */
export function clamp(text: string, max: number): string {
  return text.length <= max ? text : text.slice(0, Math.max(0, max - 1)) + '…'
}

/** Inputs of the state-card context. */
export interface StateCardInput {
  workspace: string
  /** Mode of the session's preset ('' when not a research preset). */
  mode: string
  /** Running pipelines this session started, with their dsh job ids. */
  running: { id: string; kind: string; progress: string; jobId: string }[]
  maxChars: number
}

/**
 * The runtime-context text for one model request: the active run's card,
 * running background pipelines, and a pending handoff addressed to this mode.
 * Empty when the workspace has none of these.
 */
export function renderStateCard(input: StateCardInput): string {
  const { workspace } = input
  if (!isRcWorkspace(workspace)) return ''
  const parts: string[] = []
  const runId = activeRunId(workspace)
  const card = readCardText(workspace, runId).trim()
  if (card !== '') parts.push(card)
  if (input.running.length > 0) {
    parts.push([
      '后台流水线（完成时会自动通知；不要轮询 rc_pipeline_status）：',
      ...input.running.map(p => `- ${p.id} ${p.kind} → 任务 ${p.jobId}${p.progress !== '' ? `：${p.progress}` : ''}`),
    ].join('\n'))
  }
  const handoff = readHandoff(workspace)
  if (handoff !== undefined && (input.mode === '' || handoff.to_mode === input.mode || (handoff.to_mode === 'deep-research' && input.mode === 'research'))) {
    parts.push([
      `待接收的跨模式交接 ${handoff.id}（→ ${handoff.to_mode}）：${handoff.brief ?? ''}`,
      (handoff.refs ?? []).length > 0 ? `引用对象：${(handoff.refs ?? []).slice(0, 12).join('、')}` : '',
      ...trustLines(handoff.trust),
      '如用户同意接手，请以此为输入调用 rc_run_start。',
    ].filter(l => l !== '').join('\n'))
  }
  if (parts.length === 0) return ''
  return clamp(promptSafe(`ResearchCopilot 研究工作区：${workspace}\n\n${parts.join('\n\n')}`), input.maxChars)
}

/**
 * Break `{{` so text from files and users (a question, a metric reference, a
 * config dict) never reads as a prompt variable: the system prompt interpolates
 * complete `{{…}}` groups strictly and rejects unknown names.
 */
export function promptSafe(text: string): string {
  return text.replaceAll('{{', '{\u200b{')
}

// ── repeated-failure guard ──────────────────────────────────────────────────

/** Stable JSON (sorted keys) used as a call identity. */
export function stableJson(value: unknown): string {
  if (value === null || typeof value !== 'object') return JSON.stringify(value) ?? 'undefined'
  if (Array.isArray(value)) return `[${value.map(stableJson).join(',')}]`
  const obj = value as Record<string, unknown>
  return `{${Object.keys(obj).sort().map(k => `${JSON.stringify(k)}:${stableJson(obj[k])}`).join(',')}}`
}

/** Error class of a failed research-core result (`input`, `transient`, …), or 'unknown'. */
export function errorClassOf(content: readonly { type: string; text?: string }[]): { errorClass: string; message: string } {
  const value = parseToolJson(content)
  const cls = value?.['error_class']
  const msg = value?.['message']
  const text = content.filter(b => b.type === 'text').map(b => b.text ?? '').join(' ')
  return {
    errorClass: typeof cls === 'string' ? cls : 'unknown',
    message: clamp(typeof msg === 'string' ? msg : text, 300),
  }
}

/**
 * Counts consecutive failures of identical calls (same tool, same arguments)
 * and refuses the next identical attempt once a class-specific limit is hit,
 * so the model changes its input or approach instead of retrying blindly.
 * A success of the same call clears its count.
 */
export class RepeatGuard {
  private readonly failures = new Map<string, { count: number; errorClass: string; message: string }>()

  constructor(private readonly limit: number, private readonly maxEntries = 512) {}

  /** Identity of one call. */
  static key(scope: string, tool: string, args: unknown): string {
    return `${scope}\u0000${tool}\u0000${stableJson(args)}`
  }

  /** Allowed attempts for an error class before the guard refuses. */
  limitFor(errorClass: string): number {
    if (errorClass === 'fatal') return 1
    if (errorClass === 'transient') return this.limit + 1
    return this.limit
  }

  /** Refusal reason for the next attempt of `key`, or undefined to allow it. */
  check(key: string): string | undefined {
    const f = this.failures.get(key)
    if (f === undefined || f.count < this.limitFor(f.errorClass)) return undefined
    return `同一调用（相同工具与参数）已连续失败 ${f.count} 次（错误类：${f.errorClass}）：${f.message}\n不要原样重试：根据错误修改参数、换用其他工具或方法；若无法继续，请向用户说明阻塞原因。`
  }

  /** Record one failure of `key`. */
  failed(key: string, errorClass: string, message: string): void {
    const f = this.failures.get(key)
    this.failures.delete(key)
    this.failures.set(key, { count: (f?.count ?? 0) + 1, errorClass, message })
    while (this.failures.size > this.maxEntries) {
      const first = this.failures.keys().next().value
      if (first === undefined) break
      this.failures.delete(first)
    }
  }

  /** Record one success of `key`. */
  succeeded(key: string): void {
    this.failures.delete(key)
  }

  /** Forget every count of one scope (a disposed session). */
  clearScope(scope: string): void {
    const prefix = `${scope}\u0000`
    for (const k of [...this.failures.keys()]) if (k.startsWith(prefix)) this.failures.delete(k)
  }
}

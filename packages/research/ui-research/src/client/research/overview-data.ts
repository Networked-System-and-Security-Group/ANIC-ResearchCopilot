/**
 * Data of the decision card, the topic overview (`.rc/overview.json`) and topic memory
 * (`.rc/memory/decisions.jsonl`, `.rc/memory/summary.json`), as research-core writes them.
 */

/** One alternative on a decision card. */
export interface DecisionAlternative {
  readonly option: string
  readonly impact?: string
}

/** A checkpoint as a decision card (from rc_checkpoint, rc_checkpoint_detail, rc_stage_submit, rc_checkpoint_resolve). */
export interface DecisionView {
  readonly id: string
  readonly runId?: string
  readonly mode?: string
  readonly stage?: string
  readonly question: string
  readonly suggestion: string
  readonly reason: string
  readonly evidence: readonly string[]
  readonly alternatives: readonly DecisionAlternative[]
  readonly judge: readonly string[]
  readonly nature: readonly string[]
  readonly complete: boolean
  /** pending, or the decision that closed it: approve / edit / reject. */
  readonly status: string
  readonly chosen?: string
  readonly choice?: string
  readonly decisionId?: string
}

function rec(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function strs(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((x): x is string => typeof x === 'string' && x !== '') : []
}

function str(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

/**
 * The decision card a research tool result reports, if any.
 * @param value - parsed tool result.
 * @returns the card, or undefined.
 */
export function decisionOf(value: Record<string, unknown>): DecisionView | undefined {
  const cp = rec(value['checkpoint']) ? value['checkpoint'] : value
  const id = cp['id']
  if (typeof id !== 'string' || !id.startsWith('CP-') || typeof cp['question'] !== 'string') return undefined
  const alternatives: DecisionAlternative[] = Array.isArray(cp['alternatives'])
    ? cp['alternatives'].flatMap(a => (rec(a) && typeof a['option'] === 'string'
      ? [{ option: a['option'], ...typeof a['impact'] === 'string' && a['impact'] !== '' ? { impact: a['impact'] } : {} }]
      : typeof a === 'string' ? [{ option: a }] : []))
    : []
  const runId = str(cp['run_id']) || str(value['run_id'])
  const decision = rec(value['decision']) ? value['decision'] : undefined
  const decisionId = str(cp['decision_id']) || (decision !== undefined ? str(decision['id']) : '')
  return {
    id,
    ...runId !== '' ? { runId } : {},
    ...str(cp['mode']) !== '' ? { mode: str(cp['mode']) } : {},
    ...str(cp['stage']) !== '' ? { stage: str(cp['stage']) } : {},
    question: str(cp['question']),
    suggestion: str(cp['suggestion']),
    reason: str(cp['reason']),
    evidence: strs(cp['evidence']),
    alternatives,
    judge: strs(cp['judge']),
    nature: strs(cp['nature']),
    complete: cp['complete'] === true,
    status: str(cp['status']) || 'pending',
    ...str(cp['chosen']) !== '' ? { chosen: str(cp['chosen']) } : {},
    ...str(cp['choice']) !== '' ? { choice: str(cp['choice']) } : {},
    ...decisionId !== '' ? { decisionId } : {},
  }
}

/** Prompt the decision card's buttons send: the researcher's choice in words the agent records. */
export function decisionPrompt(d: Pick<DecisionView, 'id' | 'alternatives'>, pick: 'suggestion' | number, t: (key: 'rc.decision.prompt.suggestion' | 'rc.decision.prompt.alternative', params?: Record<string, string | number>) => string): string {
  if (pick === 'suggestion') return t('rc.decision.prompt.suggestion', { id: d.id })
  const alt = d.alternatives[pick - 1]
  return t('rc.decision.prompt.alternative', { id: d.id, n: pick, option: alt?.option ?? '' })
}

/** A node of the research loop. */
export interface LoopNode {
  readonly id: 'question' | 'research' | 'idea' | 'experiment' | 'feedback'
  readonly mode: string
  /** rc resource kind that shows the node's output ('' when none yet). */
  readonly resource: string
  /** Object id for resources addressed by id (the latest experiment). */
  readonly target?: string
  readonly status: 'not_started' | 'in_progress' | 'running' | 'done'
  readonly metrics: Readonly<Record<string, number>>
}

/** A decision in topic memory (latest revision). */
export interface MemoryDecision {
  readonly id: string
  readonly rev?: number
  readonly question: string
  readonly suggestion?: string
  readonly alternatives?: readonly DecisionAlternative[]
  readonly chosen?: string
  readonly chosen_kind?: string
  readonly reason?: string
  readonly disagreement?: string
  readonly status: string
  readonly review_reason?: string
  readonly revoke_reason?: string
  readonly run?: string
  readonly stage?: string
  readonly checkpoint?: string
  readonly mode?: string
  readonly at?: string
  readonly refs?: readonly string[]
}

/** `.rc/memory/summary.json`. */
export interface MemorySummary {
  readonly counts: Readonly<Record<string, number>>
  readonly recent?: readonly MemoryDecision[]
  readonly needs_review?: readonly MemoryDecision[]
  readonly killed_ideas?: readonly { readonly id: string; readonly title?: string; readonly reason?: string }[]
  readonly failed_runs?: readonly { readonly id: string; readonly experiment?: string; readonly cmd?: string; readonly exit_code?: number | null }[]
  readonly preferences?: readonly { readonly text: string; readonly source?: string; readonly at?: string }[]
}

/** A pending decision listed in the overview. */
export interface PendingDecision {
  readonly id: string
  readonly run_id: string
  readonly mode: string
  readonly stage: string
  readonly question: string
  readonly suggestion?: string
  readonly complete: boolean
  readonly nature?: readonly string[]
}

/** An output listed in the overview. */
export interface OutputRef {
  readonly key: string
  readonly path: string
  /** rc resource kind ('' when the output is a plain file). */
  readonly kind: string
  readonly mode: string
  readonly id?: string
}

/** Token and time totals of the topic. */
export interface UsageSummary {
  readonly calls?: number
  readonly failed?: number
  readonly input_tokens?: number
  readonly cached_tokens?: number
  readonly output_tokens?: number
  readonly reasoning_tokens?: number
  readonly ms?: number
  readonly cache_hit_rate?: number | null
  readonly cost?: number | null
  /** B6: parsed PDFs and extracted cards done or reused. */
  readonly reuse?: { readonly parse?: { readonly done?: number; readonly reused?: number; readonly reparsed?: number }; readonly extract?: { readonly done?: number; readonly reused?: number } }
  /** B6: current values against the efficiency baseline (null without one). */
  readonly baseline?: UsageBaseline | null
}

/** One measure against the baseline. */
export interface BaselinePair {
  readonly baseline?: number | null
  readonly current?: number | null
}

/** Efficiency comparison with the baseline (`rc_efficiency`, B6). */
export interface UsageBaseline {
  readonly baseline_at?: string
  readonly note?: string
  readonly cache_hit_rate?: BaselinePair
  readonly shared_prefix_ratio?: BaselinePair
  readonly r2_elapsed_s?: BaselinePair
  readonly r2_concurrency?: BaselinePair
  readonly parse_reused?: BaselinePair
  readonly extract_reused?: BaselinePair
}

/** Trust summary (filled from S2: verdict counts and the scope statement). */
export interface TrustSummary {
  readonly sentences?: number
  readonly by_status?: Readonly<Record<string, number>>
  readonly downgraded?: number
  readonly removed?: number
  readonly scope?: string
}

/** `.rc/overview.json`. */
export interface OverviewFile {
  readonly at: string
  readonly workspace: string
  readonly topic: string
  readonly build?: { readonly version?: string; readonly commit?: string; readonly dirty?: boolean }
  readonly loop: readonly LoopNode[]
  readonly runs?: readonly { readonly run_id: string; readonly mode: string; readonly graph: string; readonly status: string; readonly level?: string | null }[]
  readonly active_runs?: readonly string[]
  readonly pending_decisions: readonly PendingDecision[]
  readonly memory?: { readonly counts: Readonly<Record<string, number>>; readonly recent?: readonly MemoryDecision[]; readonly needs_review?: readonly MemoryDecision[] }
  readonly outputs: readonly OutputRef[]
  readonly usage?: UsageSummary | null
  readonly counts?: Readonly<Record<string, number>>
  readonly trust?: TrustSummary | null
  readonly qcard?: Record<string, unknown> | null
  /** S4: lineage and core-paper counts and the search's missed-paper estimate. */
  readonly lineage?: {
    readonly lineage?: { readonly papers: number; readonly branches: number; readonly relations: number; readonly typed: number } | null
    readonly core?: { readonly status?: string; readonly papers: number; readonly confirmed?: boolean } | null
    readonly missing_estimate?: { readonly text?: string } | null
  } | null
  /** S8: the latest results bundle (`report/export/rc-results.zip`). */
  readonly export?: ExportStatus | null
}

const LOOP_IDS: ReadonlySet<string> = new Set(['question', 'research', 'idea', 'experiment', 'feedback'])
const LOOP_STATUSES: ReadonlySet<string> = new Set(['not_started', 'in_progress', 'running', 'done'])

function numberRecord(value: unknown): Readonly<Record<string, number>> {
  if (!rec(value)) return {}
  const out: Record<string, number> = {}
  for (const [key, item] of Object.entries(value)) if (typeof item === 'number') out[key] = item
  return out
}

/**
 * Fill the fields the overview views read, so a partially written or older `overview.json`
 * downgrades to empty sections instead of crashing the page on `undefined.map`/`.length`.
 * @param value - parsed `overview.json`.
 * @returns an overview with `loop`, `pending_decisions`, `outputs`, and `memory.counts` always present.
 */
export function normalizeOverview(value: unknown): OverviewFile {
  const v = rec(value) ? value : {}
  const loop: LoopNode[] = Array.isArray(v['loop'])
    ? v['loop'].flatMap(item => {
      if (!rec(item)) return []
      const id = str(item['id'])
      const status = str(item['status'])
      return [{
        id: (LOOP_IDS.has(id) ? id : 'question') as LoopNode['id'],
        mode: str(item['mode']),
        resource: str(item['resource']),
        ...str(item['target']) !== '' ? { target: str(item['target']) } : {},
        status: (LOOP_STATUSES.has(status) ? status : 'not_started') as LoopNode['status'],
        metrics: numberRecord(item['metrics']),
      }]
    })
    : []
  const pending: PendingDecision[] = Array.isArray(v['pending_decisions'])
    ? v['pending_decisions'].flatMap(item => {
      if (!rec(item) || typeof item['id'] !== 'string' || item['id'] === '') return []
      return [{
        id: item['id'],
        run_id: str(item['run_id']),
        mode: str(item['mode']),
        stage: str(item['stage']),
        question: str(item['question']),
        ...str(item['suggestion']) !== '' ? { suggestion: str(item['suggestion']) } : {},
        complete: item['complete'] === true,
        ...Array.isArray(item['nature']) ? { nature: strs(item['nature']) } : {},
      }]
    })
    : []
  const outputs: OutputRef[] = Array.isArray(v['outputs'])
    ? v['outputs'].flatMap(item => {
      if (!rec(item)) return []
      return [{
        key: str(item['key']),
        path: str(item['path']),
        kind: str(item['kind']),
        mode: str(item['mode']),
        ...str(item['id']) !== '' ? { id: str(item['id']) } : {},
      }]
    })
    : []
  const memoryValue = v['memory']
  const memory: OverviewFile['memory'] = rec(memoryValue) ? {
    counts: numberRecord(memoryValue['counts']),
    ...Array.isArray(memoryValue['recent']) ? { recent: memoryValue['recent'] as MemoryDecision[] } : {},
    ...Array.isArray(memoryValue['needs_review']) ? { needs_review: memoryValue['needs_review'] as MemoryDecision[] } : {},
  } : undefined
  const rest: Partial<OverviewFile> = {}
  for (const [key, item] of Object.entries(v)) {
    if (key === 'at' || key === 'workspace' || key === 'topic' || key === 'loop'
      || key === 'pending_decisions' || key === 'outputs' || key === 'memory') continue
    ;(rest as Record<string, unknown>)[key] = item
  }
  return {
    ...rest,
    at: str(v['at']),
    workspace: str(v['workspace']),
    topic: str(v['topic']),
    loop,
    pending_decisions: pending,
    outputs,
    ...memory !== undefined ? { memory } : {},
  }
}

/** Latest results bundle as the overview reports it (research-core `export.status`). */
export interface ExportStatus {
  readonly at?: string
  /** Workspace-relative path of the zip. */
  readonly file?: string
  readonly bytes?: number
  readonly files?: number
  readonly sections?: readonly string[]
  readonly trace?: { readonly ok?: boolean; readonly numbers?: number; readonly ids?: number }
  readonly untraced?: number
  readonly unresolved?: number
  /** True when the workspace changed after the bundle was generated. */
  readonly stale?: boolean | null
  readonly commit?: string
}

/** Human-readable size of a file. */
export function fileSize(bytes: number | undefined): string {
  if (bytes === undefined) return '—'
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`
  return `${bytes} B`
}

/** Topic memory as the memory tab reads it. */
export interface MemoryFile {
  readonly decisions: readonly MemoryDecision[]
  readonly summary?: MemorySummary
}

/** Tag tone of a loop node status. */
export function loopTone(status: string): 'success' | 'info' | 'warning' | 'neutral' {
  if (status === 'done') return 'success'
  if (status === 'running') return 'info'
  if (status === 'in_progress') return 'warning'
  return 'neutral'
}

/** Tag tone of a memory decision status. */
export function memoryTone(status: string): 'success' | 'warning' | 'neutral' {
  if (status === 'active') return 'success'
  if (status === 'needs_review') return 'warning'
  return 'neutral'
}

/** Compact number: 12345 → 12.3k. */
export function compact(n: number | null | undefined): string {
  if (n === null || n === undefined) return '—'
  if (Math.abs(n) >= 1e6) return `${(n / 1e6).toFixed(1)}M`
  if (Math.abs(n) >= 1e3) return `${(n / 1e3).toFixed(1)}k`
  return String(Math.round(n))
}

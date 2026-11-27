/**
 * Research data the Web UI shows, as research-core writes it, and the pure
 * readers over Session events. Everything here is model-free: answer records,
 * evidence views, and run files come from the research workspace
 * (`.rc/answers`, `.rc/views`, `.rc/runs`); reasoning chains and answer
 * summaries come from logged `mcp__<server>__rc_*` tool results.
 */

import { decisionOf, type DecisionView } from './overview-data.ts'
import type { ScopeView, TrustDims } from './TrustPanel.tsx'
import { qcardOf, type QcardView } from './QcardPanel.tsx'

/** Verification verdict of one sentence or evidence. */
export type Verdict = 'verified' | 'partial' | 'unsupported' | 'model_knowledge' | 'unverifiable' | 'n/a' | (string & {})

/** One sentence of a checked answer. */
export interface AnswerSentence {
  readonly index: number
  readonly text: string
  readonly status: Verdict
  readonly label?: string
  readonly evidence: readonly string[]
  readonly refs: readonly number[]
  readonly problems: readonly string[]
  readonly fix?: string
  /** Four trust dimensions (attribution, condition, strength, over-claims). */
  readonly dims?: TrustDims | null
}

/** One numbered reference of a checked answer. */
export interface AnswerReference {
  readonly n: number
  readonly pid: string
  readonly line: string
  readonly evidence: readonly string[]
}

/** Window of a table around a cited cell. */
export interface TableWindow {
  readonly header: readonly (readonly string[])[]
  readonly rows: readonly { readonly row: number; readonly cells: readonly string[] }[]
  readonly row: number
  readonly col: number
}

/** Display record of one evidence (`.rc/views/<EV>.json`). */
export interface EvidenceView {
  readonly id: string
  readonly pid: string
  readonly kind: string
  readonly page: number
  readonly quote: string
  readonly subject?: string
  readonly status?: Verdict
  readonly title?: string
  readonly authors?: readonly string[]
  readonly year?: number | null
  readonly venue?: string
  readonly doi?: string
  readonly arxiv?: string
  readonly pdf?: string
  readonly table?: string
  readonly row_header?: string
  readonly col_header?: readonly string[]
  readonly caption?: string
  readonly table_window?: TableWindow
  readonly image?: string
  readonly image_highlighted?: boolean
  readonly file?: string
  readonly missing?: boolean
}

/** One side of a conflict. */
export interface ConflictSide {
  readonly id: string
  readonly quote: string
  readonly pid: string
  readonly title: string
  readonly page: number
  readonly subject?: string
}

/** A conflict touching cited evidence. */
export interface ConflictView {
  readonly id: string
  readonly kind: string
  readonly key: Readonly<Record<string, string>>
  readonly values: readonly unknown[]
  readonly cause: string
  readonly cause_label: string
  readonly sides: readonly ConflictSide[]
  readonly status: string
}

/** Answer record (`.rc/answers/<ANS>.json`). */
export interface AnswerRecord {
  readonly verification?: { readonly kind: string; readonly status: string; readonly passed: boolean }
  readonly delivery?: { readonly status: string; readonly excluded_indices: readonly number[] }
  readonly id: string
  readonly at: string
  readonly question: string
  readonly tier: 'quick' | 'grounded' | 'verified' | (string & {})
  readonly revision: number
  readonly run_id: string
  readonly summary: {
    readonly sentences: number
    readonly factual: number
    readonly by_status: Readonly<Record<string, number>>
    readonly supported_ratio: number | null
  }
  readonly needs_revision: boolean
  /** Scope statement: what the answer rests on and what was not seen. */
  readonly scope?: ScopeView
  readonly sentences: readonly AnswerSentence[]
  readonly references: readonly AnswerReference[]
  readonly evidence: Readonly<Record<string, EvidenceView>>
  readonly conflicts: readonly ConflictView[]
  readonly unknown_ids: readonly string[]
}

/** One hop of a reasoning chain. */
export interface ChainHop {
  readonly id: string
  readonly subq: string
  readonly status: string
  readonly answer?: string
  readonly evidence?: readonly string[]
  readonly repair?: readonly string[]
  readonly op?: string
  readonly comparable?: boolean | null
}

/** A reasoning chain (`rc_reason`). */
export interface ChainView {
  readonly id?: string
  readonly question: string
  readonly hops: readonly ChainHop[]
  readonly conclusion?: {
    readonly text?: string
    readonly strength?: string
    readonly broken_hops?: readonly string[]
    readonly verification?: AnswerRecord['summary']
  }
}

/** One section of the survey record (`report/survey.json`). */
export interface SurveySection {
  readonly id: string
  readonly heading: string
  readonly kind?: string
  readonly requirements?: readonly string[]
  readonly sentences: readonly { readonly text: string; readonly evidence: readonly string[]; readonly kind?: string }[]
  readonly results?: readonly { readonly index: number; readonly status: Verdict; readonly problems: readonly string[]; readonly checks?: { readonly dims?: TrustDims } }[]
}

/** Survey record written by the write and review pipelines. */
export interface SurveyRecord {
  readonly title: string
  readonly stage: string
  readonly tier?: string
  readonly sections: readonly SurveySection[]
  readonly verification: AnswerRecord['summary'] & { readonly removed?: number; readonly downgraded?: number }
  readonly scope?: ScopeView
  readonly references?: readonly { readonly n: number; readonly pid: string; readonly line: string }[]
  readonly evidence?: Readonly<Record<string, EvidenceView>>
  readonly removed?: readonly { readonly section: string; readonly text: string; readonly problems: readonly string[] }[]
  readonly coverage_notes?: readonly { readonly family: string; readonly pid: string; readonly note: string }[]
  readonly conformity?: Readonly<Record<string, number>>
}

/** Outline (`report/outline.json`). */
export interface OutlineFile {
  readonly title: string
  readonly draft?: boolean
  readonly sections: readonly {
    readonly id: string
    readonly heading: string
    readonly kind?: string
    readonly requirements: readonly string[]
    readonly claims: readonly { readonly text: string; readonly evidence: readonly string[] }[]
  }[]
}

/** One requirement (`brief/requirements.jsonl`, latest revision). */
export interface RequirementRow {
  readonly id: string
  readonly kind: string
  readonly text: string
  readonly user_quote?: string
}

/** Requirement conformity (`report/conformity.json`). */
export interface ConformityFile {
  readonly items: readonly {
    readonly rq: string
    readonly kind: string
    readonly text: string
    readonly status: 'satisfied' | 'partial' | 'unsatisfied' | (string & {})
    readonly locations: readonly string[]
    readonly quotes?: readonly string[]
    readonly note?: string
  }[]
  readonly counts: Readonly<Record<string, number>>
}

/** Comparison matrix (`analysis/matrix.json`). */
export interface MatrixFile {
  readonly columns: readonly { readonly id: string; readonly dataset: string; readonly metric: string; readonly split?: string; readonly methods?: number; readonly comparable?: boolean }[]
  readonly rows: readonly {
    readonly method: string
    readonly pid: string
    readonly family?: string
    readonly subject?: string
    readonly cells: readonly { readonly col: string; readonly value: number; readonly raw?: string; readonly evidence: readonly string[]; readonly setting?: string }[]
  }[]
}

/** Latest revision per id of a JSONL object store, without tombstoned ids. */
export function latestRows<T extends { readonly id: string }>(rows: readonly (T & { readonly rev?: number; readonly _deleted?: boolean })[]): T[] {
  const by = new Map<string, T & { readonly rev?: number; readonly _deleted?: boolean }>()
  for (const r of rows) {
    if (typeof r.id !== 'string') continue
    const prev = by.get(r.id)
    if (prev === undefined || (r.rev ?? 0) >= (prev.rev ?? 0) || r._deleted === true) by.set(r.id, r)
  }
  return [...by.values()].filter(r => r._deleted !== true).sort((a, b) => a.id.localeCompare(b.id))
}

// ── experiments (experiments/<X-id>/…, experiments/{runs,metrics}.jsonl) ─────

/** `experiments/<X>/spec.json`: the contract mirrored with its hypotheses. */
export interface ExperimentSpecFile {
  readonly id: string
  readonly question: string
  readonly compute_tier?: string
  readonly seeds?: readonly number[]
  readonly baselines?: readonly { readonly name?: string; readonly simple?: boolean }[]
  readonly metrics?: readonly { readonly name?: string; readonly direction?: string; readonly mde?: number; readonly primary?: boolean }[]
  readonly hypothesis_objects?: readonly { readonly id: string; readonly statement: string; readonly falsify?: string; readonly status?: string }[]
  /** C9: locked evaluation code. */
  readonly evaluation?: { readonly path?: string; readonly sha?: string; readonly locked_at?: string; readonly locked_stage?: string; readonly decision?: string }
  /** C9: tuning budget per compared method. */
  readonly tuning?: readonly { readonly method: string; readonly trials?: number | null; readonly space?: string; readonly config_source?: string }[]
  readonly tuning_exception?: { readonly decision?: string; readonly reason?: string }
  /** C8: reproduction target. */
  readonly reproduction?: { readonly level?: string; readonly targets?: readonly { readonly evidence: string }[] }
  /** C10: ablations. */
  readonly ablations?: readonly { readonly component?: string; readonly claim?: string }[]
}

/** `env.json`. */
export interface ExperimentEnvFile {
  readonly ok: boolean
  readonly error?: string
  readonly runtime?: string
  readonly image?: string
  readonly isolation?: string
  readonly warning?: string
}

/** `selftest.json`. */
export interface SelftestFile {
  readonly passed: boolean
  readonly problems: readonly string[]
  readonly confirm?: readonly { readonly name: string; readonly ok?: boolean; readonly skipped?: string; readonly expected?: string; readonly actual?: string }[]
  readonly pilot?: { readonly ms?: number; readonly est_total_s?: number; readonly budget_s?: number; readonly within_budget?: boolean }
}

/** One review finding with the conditions it failed (empty = adopted). */
export interface ReviewFinding {
  readonly issue: string
  readonly location?: string
  readonly expected?: string
  readonly actual?: string
  readonly fix?: string
  readonly severity?: string
  readonly fails?: readonly string[]
}

/** `review.json`. */
export interface ReviewFile {
  readonly verdict: string
  readonly rounds: number
  readonly max_rounds?: number
  readonly adopted: readonly ReviewFinding[]
  readonly not_adopted: readonly ReviewFinding[]
  readonly summary?: string
}

/** One configuration × metric of `analysis.json`. */
export interface AnalysisArm {
  readonly label: string
  readonly metric: string
  readonly split: string
  readonly n: number
  readonly mean?: number | null
  readonly ci95?: readonly [number, number] | null
}

/** `analysis.json`. */
export interface AnalysisFile {
  readonly arms: readonly AnalysisArm[]
  readonly hypotheses: readonly {
    readonly id: string; readonly statement: string; readonly verdict: string; readonly reason: string
    readonly comparison?: { readonly diff?: number | null; readonly ci95?: readonly [number, number] | null; readonly paired?: boolean; readonly n?: number } | null
  }[]
  readonly code_sha?: string
  readonly older_runs_ignored?: number
  readonly ablations?: readonly AblationRow[]
  readonly tuning?: { readonly ok: boolean; readonly message: string; readonly table: readonly { readonly method: string; readonly trials: number; readonly space?: string; readonly config_source?: string }[]
    readonly exception?: { readonly decision?: string; readonly reason?: string } | null }
  readonly evaluation?: { readonly path?: string; readonly sha?: string; readonly intact?: boolean }
  readonly reproduction?: { readonly level: string; readonly targets: number; readonly reproduced: number; readonly gaps: number; readonly not_run: number }
}

/** One ablation of `analysis.json` (C10). */
export interface AblationRow {
  readonly id: string
  readonly component: string
  readonly claim?: string
  readonly metric: string
  readonly split?: string
  readonly full: Readonly<Record<string, unknown>>
  readonly ablated: Readonly<Record<string, unknown>>
  readonly verdict: string
  readonly reading?: string
  readonly reason?: string
  readonly comparison?: { readonly diff?: number | null; readonly ci95?: readonly [number, number] | null } | null
}

/** `report_check.json`. */
export interface ReportCheckFile {
  readonly traceable: boolean
  readonly untraced?: readonly string[]
  readonly strength_violations?: readonly string[]
  readonly metric_refs?: number
}

/** One run of `experiments/runs.jsonl` (latest revision). */
export interface RunRow {
  readonly id: string
  readonly experiment: string
  readonly code_sha?: string
  readonly config: Readonly<Record<string, unknown>>
  readonly seed?: number | null
  readonly status: string
  readonly exit_code?: number | null
}

/** One metric of `experiments/metrics.jsonl`. */
export interface MetricRow {
  readonly id: string
  readonly run: string
  readonly experiment: string
  readonly name: string
  readonly value: number
  readonly split?: string
}

/** Tag tone of a hypothesis verdict. */
export function hypothesisTone(verdict: string): 'success' | 'danger' | 'warning' | 'neutral' {
  if (verdict === 'supported') return 'success'
  if (verdict === 'refuted') return 'danger'
  if (verdict === 'insufficient') return 'warning'
  return 'neutral'
}

/** Compact number for tables (4 significant digits). */
export function fmtNum(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return Number(value.toPrecision(4)).toString()
}

/** "method=ours, lr=0.1" of a run configuration (without internal keys). */
export function configLabel(config: Readonly<Record<string, unknown>>): string {
  const parts = Object.entries(config).filter(([k]) => !k.startsWith('_')).sort(([a], [b]) => a.localeCompare(b)).map(([k, v]) => `${k}=${String(v)}`)
  return parts.length > 0 ? parts.join(', ') : 'default'
}

// ── ideas (ideas/…) and the research map (.rc/map.json) ─────────────────────

/** One idea of `ideas/ideas.jsonl` (latest revision), the parts the board shows. */
export interface IdeaRow {
  readonly id: string
  readonly title: string
  readonly status: string
  readonly kill_reason?: string
  readonly source_gaps?: readonly string[]
  readonly plan: {
    readonly insight?: string
    readonly hypotheses?: readonly { readonly statement?: string; readonly prediction?: string; readonly falsify?: string }[]
    readonly minimal_experiment?: { readonly data?: string; readonly baselines?: readonly string[]; readonly metrics?: readonly string[]; readonly cost?: string }
    readonly kill_criteria?: readonly string[]
    readonly novelty?: { readonly verdict?: string; readonly claims?: readonly { readonly claim: string; readonly status: string }[] }
    readonly check?: { readonly ok?: boolean; readonly problems?: readonly { readonly field: string; readonly problem: string; readonly severity: string }[] }
    readonly rank?: { readonly position?: number; readonly points?: number; readonly rubric?: number }
    readonly lenses?: readonly string[]
    /** C7: trial run result. */
    readonly trial?: { readonly experiment?: string; readonly result?: string; readonly reason?: string; readonly status?: string }
    /** C6b: the researcher's first-of-its-kind judgement. */
    readonly first_judgement?: { readonly judgement: string; readonly label?: string; readonly decision?: string; readonly reason?: string }
    readonly experiments?: readonly string[]
    readonly tests?: readonly { readonly experiment: string; readonly hypothesis: string; readonly verdict: string }[]
  }
}

/** `ideas/ranking.json`. */
export interface RankingFile {
  readonly order: readonly string[]
  readonly table: readonly { readonly id: string; readonly title: string; readonly points: number; readonly wins: number; readonly ties: number
    readonly losses: number; readonly rubric?: { readonly mean: number } }[]
  readonly matches?: readonly { readonly round: number; readonly a: string; readonly b: string; readonly result: string; readonly consistent: boolean }[]
  readonly position_disagreements?: number
}

/** The parts of `ideas/<I>/contrast.json` the board shows. */
export interface ContrastFile {
  readonly verdict: string
  readonly neighbours: readonly { readonly ref: string; readonly title: string; readonly year?: number | null; readonly origin?: string
    readonly routes?: readonly string[]; readonly pid?: string; readonly external_id?: string
    readonly rows: readonly { readonly dim: string; readonly ours?: string; readonly theirs?: string; readonly quote?: string; readonly quote_ok?: boolean }[] }[]
  readonly quotes?: { readonly total: number; readonly verified: number }
  readonly claims?: readonly { readonly claim: string; readonly status: string; readonly neighbours?: readonly string[] }[]
  readonly reason?: string
  /** C6b: search scope of this novelty check. */
  readonly scope?: { readonly text?: string; readonly queries?: readonly string[]; readonly routes?: Readonly<Record<string, number>>; readonly at?: string
    readonly papers_seen?: number; readonly compared?: number }
}

/** The parts of `ideas/<I>/review.json` the board shows. */
export interface IdeaReviewFile {
  readonly rounds: number
  readonly issues: readonly { readonly field: string; readonly issue: string; readonly severity: string; readonly resolved: boolean; readonly mapped?: boolean }[]
}

/** `.rc/map.json`. */
export interface MapFile {
  readonly at: string
  readonly counts: Readonly<Record<string, number | boolean | Readonly<Record<string, number>>>>
  readonly nodes: {
    readonly gaps: readonly { readonly id: string; readonly label: string; readonly kind?: string; readonly origin?: string; readonly relations?: readonly string[] }[]
    readonly conflicts: readonly { readonly id: string; readonly label: string }[]
    readonly ideas: readonly { readonly id: string; readonly label: string; readonly status: string; readonly novelty?: string | null }[]
    readonly experiments: readonly { readonly id: string; readonly label: string; readonly hypotheses: readonly { readonly id: string; readonly status: string }[] }[]
    /** Question cards (start of the loop; D2). */
    readonly qcards?: readonly { readonly id: string; readonly label: string; readonly status: string }[]
    /** Feedback changes (end of the loop; D2). */
    readonly feedback?: readonly { readonly id: string; readonly label: string; readonly effect: string; readonly experiment?: string; readonly targets?: readonly string[];
      readonly unseen?: boolean }[]
  }
  readonly edges: readonly { readonly from: string; readonly to: string; readonly kind: string }[]
  readonly suggestions: readonly { readonly signal: string; readonly mode: string; readonly refs: readonly string[]; readonly text: string }[]
}

/** Tag tone of an idea's lifecycle status. */
export function ideaTone(status: string): 'success' | 'danger' | 'warning' | 'info' | 'neutral' | 'quiet' {
  switch (status) {
    case 'supported': return 'success'
    case 'refuted': return 'danger'
    case 'killed': return 'quiet'
    case 'insufficient': return 'warning'
    case 'selected': case 'testing': return 'info'
    default: return 'neutral'
  }
}

/** Tag tone of a novelty verdict. */
export function noveltyTone(verdict: string): 'success' | 'warning' | 'danger' | 'neutral' {
  if (verdict === 'novel') return 'success'
  if (verdict === 'incremental') return 'warning'
  if (verdict === 'done') return 'danger'
  return 'neutral'
}

/** One checked answer as the Turn knows it (the record itself is read from `file`). */
export interface TurnAnswer {
  readonly answerId: string
  readonly file: string
  readonly tier: string
  readonly needsRevision: boolean
  readonly supportedRatio: number | null
}

/** Trust state of one handed-over object (research-core `trust.of`, D1). */
export interface HandoffTrustView {
  readonly id: string
  readonly type?: string
  /** verified / partial / unverified / unverifiable / unsupported / pending / confirmed / draft / … */
  readonly status?: string
  /** Wording strength of a claim (establish / show / suggest / conjecture). */
  readonly strength?: string
  /** May serve as a basis downstream (only full-text-verified evidence may be an idea's source). */
  readonly basis?: boolean
  readonly note?: string
}

/** A cross-mode handoff recorded with `rc_handoff`. */
export interface HandoffView {
  readonly id: string
  readonly to_mode: string
  readonly brief: string
  readonly refs: readonly string[]
  /** Trust state of each referenced object at handoff time. */
  readonly trust?: readonly HandoffTrustView[]
}

/** Trust entries of a handoff value (malformed entries dropped). */
export function trustOf(value: unknown): HandoffTrustView[] {
  if (!Array.isArray(value)) return []
  const out: HandoffTrustView[] = []
  for (const t of value) {
    if (!record(t) || typeof t['id'] !== 'string') continue
    out.push({
      id: t['id'],
      ...typeof t['type'] === 'string' ? { type: t['type'] } : {},
      ...typeof t['status'] === 'string' ? { status: t['status'] } : {},
      ...typeof t['strength'] === 'string' && t['strength'] !== '' ? { strength: t['strength'] } : {},
      basis: t['basis'] === true,
      ...typeof t['note'] === 'string' ? { note: t['note'] } : {},
    })
  }
  return out
}

/** Tag tone of a handed-over object's trust state. */
export function trustTone(t: HandoffTrustView): 'success' | 'warning' | 'danger' | 'neutral' {
  if (t.status === 'unsupported' || t.status === 'missing') return 'danger'
  if (t.basis === true) return 'success'
  return t.status === 'pending' ? 'neutral' : 'warning'
}

/** One change an experiment made to the literature (`.rc/feedback.json`, D2). */
export interface FeedbackChange {
  readonly id: string
  readonly experiment: string
  /** value (one number re-measured) / order (one paper's comparison) / reproduction (a target cell). */
  readonly kind: string
  /** strengthens / weakens / overturns. */
  readonly effect: string
  /** Literature evidence the change is about. */
  readonly targets: readonly string[]
  /** The experiment's claim (CL-…, origin experiment) holding the metric ids. */
  readonly claim?: string
  /** Literature claims citing the targets. */
  readonly claims?: readonly string[]
  /** Decisions flagged for review because of this change. */
  readonly decisions?: readonly string[]
  readonly reason?: string
  /** Survey sentences citing the targets. */
  readonly survey?: readonly { readonly section: number; readonly heading?: string; readonly sentence: number; readonly text?: string }[]
}

/** Feedback to show the researcher: the changes and the decisions flagged for review. */
export interface FeedbackNote {
  readonly changes: readonly FeedbackChange[]
  readonly decisions: readonly string[]
}

function strings(v: unknown): string[] {
  return Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : []
}

/**
 * The feedback an `rc_feedback` value, an `exp_analyze` pipeline result, or an `rc_pipeline_result` value carries.
 * @param value - parsed result.
 * @returns the note, or undefined when it has no change.
 */
export function feedbackOf(value: Record<string, unknown>): FeedbackNote | undefined {
  const nested = record(value['result']) ? value['result']['feedback'] : undefined
  const src = Array.isArray(value['changes']) ? value : record(value['feedback']) ? value['feedback'] : record(nested) ? nested : undefined
  if (src === undefined || !Array.isArray(src['changes'])) return undefined
  const changes: FeedbackChange[] = []
  for (const c of src['changes']) {
    if (!record(c) || typeof c['id'] !== 'string' || typeof c['effect'] !== 'string') continue
    const survey = Array.isArray(c['survey'])
      ? c['survey'].filter(record).filter(x => typeof x['section'] === 'number' && typeof x['sentence'] === 'number').map(x => ({
        section: x['section'] as number, sentence: x['sentence'] as number,
        ...typeof x['heading'] === 'string' ? { heading: x['heading'] } : {}, ...typeof x['text'] === 'string' ? { text: x['text'] } : {},
      }))
      : []
    changes.push({
      id: c['id'], effect: c['effect'], experiment: typeof c['experiment'] === 'string' ? c['experiment'] : '',
      kind: typeof c['kind'] === 'string' ? c['kind'] : '', targets: strings(c['targets']),
      ...typeof c['claim'] === 'string' ? { claim: c['claim'] } : {},
      claims: strings(c['claims']), decisions: strings(c['decisions']), survey,
      ...typeof c['reason'] === 'string' ? { reason: c['reason'] } : {},
    })
  }
  if (changes.length === 0) return undefined
  const decisions = [...new Set([...strings(src['decisions']), ...changes.flatMap(c => c.decisions ?? [])])]
  return { changes, decisions }
}

/** Tag tone of a feedback effect. */
export function effectTone(effect: string): 'success' | 'warning' | 'danger' | 'neutral' {
  if (effect === 'strengthens') return 'success'
  if (effect === 'weakens') return 'warning'
  if (effect === 'overturns') return 'danger'
  return 'neutral'
}

/** Research facts accumulated for one Turn. */
export interface ResearchTurnData {
  readonly answers: readonly TurnAnswer[]
  readonly chains: readonly ChainView[]
  readonly handoffs?: readonly HandoffView[]
  /** Research workspace addressed by the Turn's rc calls. */
  readonly workspace?: string
  /** Latest run id the Turn's rc results mention. */
  readonly runId?: string
  /** The Turn started, advanced, or closed a stage-graph run. */
  readonly runTouched?: boolean
  /** Latest experiment (X-id) the Turn's rc calls or results named. */
  readonly experiment?: string
  /** Workspace views the Turn's rc calls touched (`ideas` for rc_idea_* tools and idea pipelines, `map` for rc_map). */
  readonly views?: readonly ('ideas' | 'map')[]
  /** Background pipelines the Turn started (`rc_pipeline_start`, `rc_reason` past its wait). */
  readonly pipelines?: readonly PipelineRef[]
  /** Decision cards (checkpoints) the Turn opened, filled in or resolved; latest state per card. */
  readonly decisions?: readonly DecisionView[]
  /** Research question card the Turn created or revised (latest state). */
  readonly qcard?: QcardView
  /** Experiment results that flowed back to the literature, shown to the researcher this Turn (D2). */
  readonly feedback?: FeedbackNote
}

/** A background pipeline a Turn started. */
export interface PipelineRef {
  readonly id: string
  readonly kind: string
  /** Run stage the pipeline belongs to, when it was started for one. */
  readonly stage?: string
}

/** Pipeline status file (`.rc/pipelines/<PL>.json`), the parts the views read. */
export interface PipelineStatusFile {
  readonly id: string
  readonly kind?: string
  /** `running`, `done`, `failed`, or `cancelled`. */
  readonly status: string
  readonly progress?: string
  readonly summary?: string
  readonly stage?: string
  readonly run_id?: string
  readonly error?: { readonly error_class?: string; readonly message?: string }
  readonly started_at?: string
  readonly ended_at?: string
}

/**
 * The background pipeline a research tool result announces (`status: running` plus a `PL-` id).
 * @param value - parsed result.
 * @param kind - pipeline kind from the call arguments, used when the result omits it.
 * @returns the pipeline, or undefined.
 */
export function pipelineOf(value: Record<string, unknown>, kind?: string): PipelineRef | undefined {
  if (value['status'] !== 'running') return undefined
  const id = typeof value['pipeline_id'] === 'string' ? value['pipeline_id'] : value['id']
  if (typeof id !== 'string' || !/^PL-\d+$/.test(id)) return undefined
  const k = typeof value['kind'] === 'string' ? value['kind'] : kind ?? ''
  const stage = typeof value['stage'] === 'string' && value['stage'] !== '' ? value['stage'] : undefined
  return { id, kind: k, ...stage !== undefined ? { stage } : {} }
}

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/**
 * Raw research-core tool name of a public MCP tool name.
 * @param name - public tool name, e.g. `mcp__rc__rc_answer`.
 * @returns `rc_answer`, or undefined for non-research tools.
 */
export function rcToolName(name: unknown): string | undefined {
  if (typeof name !== 'string' || !name.startsWith('mcp__')) return undefined
  const at = name.lastIndexOf('__')
  const raw = at > 4 ? name.slice(at + 2) : ''
  return raw.startsWith('rc_') ? raw : undefined
}

/**
 * The first JSON object in a tool result's text blocks.
 * @param content - logged result content.
 * @returns the parsed object, or undefined.
 */
export function resultJson(content: unknown): Record<string, unknown> | undefined {
  if (!Array.isArray(content)) return undefined
  for (const block of content) {
    if (!record(block) || block['type'] !== 'text' || typeof block['text'] !== 'string') continue
    const text = block['text'].trim()
    const start = text.indexOf('{')
    const end = text.lastIndexOf('}')
    if (start < 0 || end <= start) continue
    try {
      const value: unknown = JSON.parse(text.slice(start, end + 1))
      if (record(value)) return value
    } catch {
      // not JSON
    }
  }
  return undefined
}

/**
 * Parse the model-produced JSON arguments of a logged call.
 * @param raw - `tool/call` arguments (a JSON string) or an already parsed value.
 * @returns the arguments object, or an empty object.
 */
export function callArguments(raw: unknown): Record<string, unknown> {
  if (record(raw)) return raw
  if (typeof raw !== 'string') return {}
  try {
    const value: unknown = JSON.parse(raw)
    return record(value) ? value : {}
  } catch {
    return {}
  }
}

/** A chain carried by an rc_reason or rc_pipeline_result value. */
export function chainOf(value: Record<string, unknown>): ChainView | undefined {
  const direct = value['chain']
  const nested = record(value['result']) ? value['result']['chain'] : undefined
  const chain = record(direct) ? direct : record(nested) ? nested : undefined
  if (chain === undefined || !Array.isArray(chain['hops']) || typeof chain['question'] !== 'string') return undefined
  return chain as unknown as ChainView
}

/** Workspace of an answer record file (`<ws>/.rc/answers/ANS-….json`).
 * @param file - absolute answer record path.
 * @returns the workspace path, or undefined when the file is not one.
 */
export function workspaceOfAnswerFile(file: string): string | undefined {
  const match = /^(.*)[\\/]\.rc[\\/]answers[\\/][^\\/]+\.json$/.exec(file)
  return match?.[1]
}

/** The answer an rc_answer value reports. */
export function answerOf(value: Record<string, unknown>): TurnAnswer | undefined {
  const answerId = value['answer_id']
  const file = value['file']
  if (typeof answerId !== 'string' || typeof file !== 'string') return undefined
  const summary = record(value['summary']) ? value['summary'] : {}
  const ratio = summary['supported_ratio']
  return {
    answerId,
    file,
    tier: typeof value['tier'] === 'string' ? value['tier'] : 'grounded',
    needsRevision: value['needs_revision'] === true,
    supportedRatio: typeof ratio === 'number' ? ratio : null,
  }
}

/** The handoff an rc_handoff value reports. */
export function handoffOf(value: Record<string, unknown>): HandoffView | undefined {
  const id = value['id']
  const toMode = value['to_mode']
  if (typeof id !== 'string' || !id.startsWith('HO-') || typeof toMode !== 'string') return undefined
  const refs = Array.isArray(value['refs']) ? value['refs'].filter((r): r is string => typeof r === 'string') : []
  const trust = trustOf(value['trust'])
  return { id, to_mode: toMode, brief: typeof value['brief'] === 'string' ? value['brief'] : '', refs, ...trust.length > 0 ? { trust } : {} }
}

/** Mutable-free fold state over one Turn: call names by id plus the published data. */
export interface ResearchTurnState extends ResearchTurnData {
  readonly turn: number
  readonly calls: ReadonlyMap<string, { readonly raw: string; readonly workspace?: string; readonly experiment?: string; readonly kind?: string }>
}

/**
 * Fold one research tool call into the Turn state.
 * @param state - state before the call.
 * @param callId - logged call id.
 * @param name - public tool name.
 * @param args - logged arguments.
 * @returns the next state (same reference for non-research calls).
 */
export function foldCall(state: ResearchTurnState, callId: string, name: unknown, args: unknown): ResearchTurnState {
  const raw = rcToolName(name)
  if (raw === undefined) return state
  const parsed = callArguments(args)
  const workspace = typeof parsed['workspace'] === 'string'
    && (parsed['workspace'].startsWith('/') || /^[A-Za-z]:[\\/]/.test(parsed['workspace']))
    ? parsed['workspace'] : undefined
  const experiment = experimentIdOf(parsed) ?? experimentIdOf(parsed['args']) ?? experimentIdOf(parsed['outputs'])
  const calls = new Map(state.calls)
  const kind = typeof parsed['kind'] === 'string' ? parsed['kind'] : undefined
  calls.set(callId, { raw, ...workspace !== undefined ? { workspace } : {}, ...experiment !== undefined ? { experiment } : {}, ...kind !== undefined ? { kind } : {} })
  return { ...state, calls, ...workspace !== undefined ? { workspace } : {} }
}

/** An experiment id (`X-…`) named by `value.experiment`. */
export function experimentIdOf(value: unknown): string | undefined {
  const x = record(value) ? value['experiment'] : undefined
  return typeof x === 'string' && /^X-[0-9A-Za-z-]+$/.test(x) ? x : undefined
}

/**
 * Fold one successful research tool result into the Turn state.
 * @param state - state before the result.
 * @param callId - logged call id of the result.
 * @param content - logged result content.
 * @returns the next state (same reference when nothing changed).
 */
export function foldResult(state: ResearchTurnState, callId: string, content: unknown): ResearchTurnState {
  const call = state.calls.get(callId)
  if (call === undefined) return state
  const value = resultJson(content)
  if (value === undefined) return state
  let next: ResearchTurnState = state
  if (call.raw === 'rc_answer') {
    const answer = answerOf(value)
    if (answer !== undefined) next = { ...next, answers: [...next.answers, answer] }
  }
  if (call.raw === 'rc_reason' || call.raw === 'rc_pipeline_result') {
    const chain = chainOf(value)
    if (chain !== undefined) next = { ...next, chains: [...next.chains.filter(c => c.id === undefined || c.id !== chain.id), chain] }
  }
  if (call.raw === 'rc_handoff') {
    const handoff = handoffOf(value)
    if (handoff !== undefined) next = { ...next, handoffs: [...next.handoffs ?? [], handoff] }
  }
  if (call.raw === 'rc_feedback' || call.raw === 'rc_pipeline_result') {
    const fb = feedbackOf(value)
    if (fb !== undefined) next = { ...next, feedback: fb }
  }
  if (call.raw === 'rc_qcard_update') {
    const card = qcardOf(value)
    if (card !== undefined) next = { ...next, qcard: card }
  }
  if (DECISION_TOOLS.has(call.raw) && (call.raw !== 'rc_stage_submit' || value['status'] === 'checkpoint')) {
    const d = decisionOf(value)
    if (d !== undefined) {
      const key = (x: DecisionView) => `${x.runId ?? ''}/${x.id}`
      next = { ...next, decisions: [...(next.decisions ?? []).filter(x => key(x) !== key(d)), d] }
    }
  }
  const card = record(value['card']) ? value['card'] : undefined
  const runId = typeof value['run_id'] === 'string' ? value['run_id'] : card !== undefined ? card['run_id'] : undefined
  if (typeof runId === 'string' && runId.startsWith('R-')) next = { ...next, runId }
  if (RUN_TOOLS.has(call.raw) && next.runId !== undefined && next.runTouched !== true) next = { ...next, runTouched: true }
  if (call.raw === 'rc_pipeline_start' || call.raw === 'rc_reason') {
    const pipeline = pipelineOf(value, call.kind ?? (call.raw === 'rc_reason' ? 'reason' : undefined))
    if (pipeline !== undefined) {
      next = { ...next, pipelines: [...(next.pipelines ?? []).filter(p => p.id !== pipeline.id), pipeline] }
      // A stage pipeline is the run's next step: show the run card so the turn does not look finished.
      if (pipeline.stage !== undefined && next.runId !== undefined && next.runTouched !== true) next = { ...next, runTouched: true }
    }
  }
  const experiment = experimentIdOf(value) ?? experimentIdOf(card) ?? (record(value['spec']) && typeof value['spec']['id'] === 'string'
    ? experimentIdOf({ experiment: value['spec']['id'] }) : undefined) ?? call.experiment
  if (experiment !== undefined && experiment !== next.experiment) next = { ...next, experiment }
  const view = viewOfCall(call.raw, call.kind)
  if (view !== undefined && !(next.views ?? []).includes(view)) next = { ...next, views: [...next.views ?? [], view] }
  return next
}

/** The workspace view a successful research call refreshes: the idea board or the research map. */
export function viewOfCall(raw: string, kind?: string): 'ideas' | 'map' | undefined {
  if (raw === 'rc_map') return 'map'
  if (raw.startsWith('rc_idea_')) return 'ideas'
  if (raw === 'rc_pipeline_start' && kind !== undefined && (kind.startsWith('idea_') || kind === 'novelty')) return 'ideas'
  return undefined
}

/** Research tools that start, advance, or close a stage-graph run. */
export const RUN_TOOLS: ReadonlySet<string> = new Set([
  'rc_run_start', 'rc_stage_submit', 'rc_stage_propose', 'rc_checkpoint', 'rc_checkpoint_detail', 'rc_checkpoint_resolve', 'rc_run_finalize',
  'rc_stage_card',
])

/** Research tools whose result may carry a decision card. */
export const DECISION_TOOLS: ReadonlySet<string> = new Set(['rc_checkpoint', 'rc_checkpoint_detail', 'rc_checkpoint_resolve', 'rc_stage_submit'])

/** Counts of sentence verdicts, in display order. */
export const VERDICT_ORDER: readonly Verdict[] = ['verified', 'partial', 'unsupported', 'unverifiable', 'model_knowledge']

/** Tag tone of a verdict. */
export function verdictTone(status: Verdict): 'success' | 'warning' | 'danger' | 'info' | 'neutral' | 'quiet' {
  switch (status) {
    case 'verified': return 'success'
    case 'partial': return 'warning'
    case 'unsupported': return 'danger'
    case 'model_knowledge': return 'info'
    case 'n/a': return 'quiet'
    default: return 'neutral'
  }
}

/** Tag tone of a background pipeline status. */
export function pipelineTone(status: string): 'info' | 'success' | 'danger' | 'neutral' {
  if (status === 'running') return 'info'
  if (status === 'done') return 'success'
  if (status === 'failed') return 'danger'
  return 'neutral'
}

/**
 * How a run reads to the researcher: a run that waits for the researcher's reply (a dialog stage between
 * turns) or decision (a pending checkpoint) says so instead of "running".
 * @param card - the run card's status and waiting fields.
 * @returns the copy key (undefined: show the status as written) and the tag tone.
 */
export function runStatusOf(card: { readonly status: string; readonly waiting?: string }): { key: string | undefined; tone: 'info' | 'warning' | 'success' | 'neutral' } {
  if (card.status === 'running' && card.waiting === 'reply') return { key: 'rc.run.status.reply', tone: 'warning' }
  if (card.status === 'running' && card.waiting === 'decision') return { key: 'rc.run.status.awaiting_checkpoint', tone: 'warning' }
  switch (card.status) {
    case 'running': return { key: 'rc.run.status.running', tone: 'info' }
    case 'active': return { key: 'rc.run.status.active', tone: 'info' }
    case 'awaiting_checkpoint': return { key: 'rc.run.status.awaiting_checkpoint', tone: 'warning' }
    case 'paused': return { key: 'rc.run.status.paused', tone: 'neutral' }
    case 'finalized': return { key: 'rc.run.status.finalized', tone: 'success' }
    default: return { key: undefined, tone: 'neutral' }
  }
}

const STAGE_STATUSES: ReadonlySet<string> = new Set(['pending', 'active', 'awaiting_checkpoint', 'passed', 'passed_with_issues', 'skipped', 'failed'])
const STEP_LABELS: ReadonlySet<string> = new Set(['ok', 'error', 'recovered', 'stage', 'tool', 'llm', 'hop', 'recovery'])
const STAGE_EVENTS: ReadonlySet<string> = new Set(['start', 'paused', 'passed', 'passed_with_issues', 'gate_failed', 'gate_blocked', 'checkpoint', 'finalize'])

/** Copy key of a stage status (an active dialog stage reads "in conversation"), or undefined. */
export function stageStatusKey(status: string, type?: string): string | undefined {
  if (status === 'active' && type === 'dialog') return 'rc.stage.status.dialog'
  return STAGE_STATUSES.has(status) ? `rc.stage.status.${status}` : undefined
}

/** Copy key of a trace step's status or kind, or undefined. */
export function stepLabelKey(label: string): string | undefined {
  return STEP_LABELS.has(label) ? `rc.step.${label}` : undefined
}

/** Copy key of a stage event name in the trace (`start`, `passed` …), or undefined. */
export function stageEventKey(kind: string, name: string): string | undefined {
  if (kind !== 'stage') return undefined
  // Ledger rows write checkpoint resolutions as `checkpoint:approve`, `checkpoint:reject`, …
  const event = name.startsWith('checkpoint:') ? 'checkpoint' : name
  return STAGE_EVENTS.has(event) ? `rc.step.event.${event}` : undefined
}

/**
 * Local wall-clock time of a timestamp; research-core writes UTC (`…Z`), the conversation shows local time.
 * @param at - ISO timestamp.
 * @returns HH:MM:SS in the viewer's time zone (the raw time part when unparsable).
 */
export function clockTime(at: string): string {
  const d = new Date(at)
  if (Number.isNaN(d.getTime())) return at.slice(11, 19)
  const p = (n: number): string => String(n).padStart(2, '0')
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}

/** Tag tone of a reasoning hop status. */
export function hopTone(status: string): 'success' | 'warning' | 'danger' | 'neutral' {
  if (status === 'verified') return 'success'
  if (status === 'partial') return 'warning'
  if (status === 'broken') return 'danger'
  return 'neutral'
}

/** Short author line: "A, B et al. 2024 · Venue". */
export function sourceLine(v: Pick<EvidenceView, 'authors' | 'year' | 'venue'>): string {
  const authors = v.authors ?? []
  const who = authors.length === 0 ? '' : authors.slice(0, 2).join(', ') + (authors.length > 2 ? ' et al.' : '')
  return [who, v.year ?? '', v.venue ?? ''].filter(x => x !== '' && x !== null).join(' · ')
}

/** Parse JSON Lines text, skipping blank and malformed lines. */
export function parseJsonl<T>(text: string): T[] {
  const out: T[] = []
  for (const line of text.split('\n')) {
    const t = line.trim()
    if (t === '') continue
    try {
      out.push(JSON.parse(t) as T)
    } catch {
      // a half-written last line
    }
  }
  return out
}

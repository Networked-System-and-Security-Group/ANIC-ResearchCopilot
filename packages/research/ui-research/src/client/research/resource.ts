/**
 * `dsh-resource://rc/<kind>/<workspace>/<id>` — research objects shown in the
 * right sidebar, read straight from the research workspace through the
 * authenticated `/api/file` route (research-core writes them; the client only
 * reads). Kinds:
 *
 * - `evidence/<ws>/<EV-id>` — `.rc/views/<EV>.json` (+ its highlighted crop)
 * - `answer/<ws>/<ANS-id>` — `.rc/answers/<ANS>.json`, the sentence-level provenance view
 * - `trace/<ws>/<R-id>` — `.rc/runs/<R>/card.json`, `trace.jsonl`, `ledger.jsonl`;
 *   re-read while the run is running
 * - `survey/<ws>/current` — `report/survey.json` (sentence-level provenance of the survey)
 * - `outline/<ws>/current` — `report/outline.json`, `brief/requirements.jsonl`, `report/conformity.json`
 * - `matrix/<ws>/current` — `analysis/matrix.json`
 * - `conflicts/<ws>/current` — `analysis/conflicts_view.json`
 * - `ideas/<ws>/current` — `ideas/ideas.jsonl`, `ideas/ranking.json`, and `contrast.json` / `review.json` of up to
 *   {@link MAX_IDEA_FILES} live ideas
 * - `map/<ws>/current` — `.rc/map.json` (research map and next-step suggestions)
 * - `experiment/<ws>/<X-id>` — `experiments/<X>/{spec,env,selftest,review,analysis,report_check}.json` and the
 *   experiment's rows of `experiments/{runs,metrics}.jsonl`; re-read while a run is queued or running
 * - `pipeline/<ws>/<PL-id>` — `.rc/pipelines/<PL>.json` (status and progress line of a background pipeline);
 *   re-read while it is running
 */
import { normalizeOverview } from './overview-data.ts'
import type { MemoryDecision, MemoryFile, MemorySummary, OverviewFile } from './overview-data.ts'
import type { ProtocolFile } from './TrustPanel.tsx'
import type { QcardView } from './QcardPanel.tsx'
import type { ResourceProvider } from '@deepseek-ai/dsh-client-resources/client'
import { RemoteError, type RemoteResult } from '@deepseek-ai/dsh-typert-protocol'
import type { CoreFile, LineageFile } from './LineagePanel.tsx'
import type { ReproductionFile } from './ExperimentContract.tsx'
import { fileMediaUrl } from '@deepseek-ai/dsh-util-workspace-path'
import {
  latestRows, parseJsonl,
  type AnalysisFile, type AnswerRecord, type ConflictView, type ConformityFile, type ContrastFile, type EvidenceView, type ExperimentEnvFile,
  type ExperimentSpecFile, type IdeaReviewFile, type IdeaRow, type MapFile, type MatrixFile, type MetricRow, type OutlineFile, type RankingFile,
  type PipelineStatusFile, type ReportCheckFile, type RequirementRow, type ReviewFile, type RunRow, type SelftestFile,
  type SurveyRecord,
} from './data.ts'

/** Protocol of research resources. */
export const RC_PROTOCOL = 'rc'

/** Kinds of research resources. */
export type RcResourceKind =
  | 'evidence' | 'answer' | 'trace' | 'survey' | 'outline' | 'matrix' | 'conflicts' | 'experiment' | 'ideas' | 'map' | 'pipeline'
  | 'overview' | 'memory' | 'protocol' | 'qcard' | 'lineage' | 'core' | 'reproduction' | 'novelty'

/** Workspace artifacts addressed as `<kind>/<ws>/current`. */
const ARTIFACT_KINDS: ReadonlySet<string> = new Set(['survey', 'outline', 'matrix', 'conflicts', 'ideas', 'map', 'overview', 'memory', 'protocol',
  'lineage', 'core'])

/** Most ideas whose contrast and review files the board reads. */
export const MAX_IDEA_FILES = 12

/** A decoded research resource address. */
export interface RcAddress {
  readonly kind: RcResourceKind
  readonly workspace: string
  readonly id: string
}

/** Machine-readable run card (`.rc/runs/<R>/card.json`), the parts the trace view reads. */
export interface RunCardFile {
  readonly run_id: string
  readonly mode: string
  readonly graph: string
  readonly status: string
  readonly progress: string
  readonly level?: string | null
  readonly policy?: string
  readonly stages: readonly { readonly id: string; readonly title: string; readonly type: string; readonly status: string; readonly rounds: number }[]
  /** `reply` while a dialog stage waits for the researcher's answer, `decision` at a pending checkpoint, else empty. */
  readonly waiting?: string
  readonly active?: readonly {
    readonly id: string; readonly title: string; readonly goal?: string; readonly next_action?: string
    /** `agent` | `dialog` | `pipeline` | `fanout` … */
    readonly type?: string
    readonly last_gates?: readonly { readonly message?: string; readonly blocking?: boolean }[]
    /** Dialog stages: whether the stage's gates already pass. */
    readonly ready?: boolean
    /** Dialog stages: question-card updates recorded during the stage. */
    readonly updates?: number
  }[]
  readonly pending_checkpoints?: readonly { readonly id: string; readonly question?: string }[]
  readonly budget?: Readonly<Record<string, number | string | null>>
  /** Experiment (X-id) the run is about, once a stage named it. */
  readonly experiment?: string
}

/** One trace record (`trace.jsonl`): a step or an event. */
export interface TraceRecord {
  readonly step: string
  readonly stage?: string
  readonly kind: string
  readonly name: string
  readonly status?: string
  readonly error_class?: string
  readonly error?: string
  readonly recovery?: readonly string[]
  readonly tokens?: number
  readonly ms?: number
  readonly at: string
  readonly summary?: string
  readonly inputs?: readonly string[]
  readonly outputs?: readonly string[]
}

/** One ledger row (`ledger.jsonl`). */
export interface LedgerRow {
  readonly at: string
  readonly stage: string
  readonly event: string
  readonly summary?: string
}

/** Value of one research resource. */
export type RcResource =
  | { readonly kind: 'evidence'; readonly workspace: string; readonly id: string; readonly view: EvidenceView }
  | { readonly kind: 'answer'; readonly workspace: string; readonly id: string; readonly record: AnswerRecord }
  | {
    readonly kind: 'trace'; readonly workspace: string; readonly id: string
    readonly card: RunCardFile | undefined; readonly steps: readonly TraceRecord[]; readonly ledger: readonly LedgerRow[]
  }
  | { readonly kind: 'survey'; readonly workspace: string; readonly id: string; readonly survey: SurveyRecord }
  | {
    readonly kind: 'outline'; readonly workspace: string; readonly id: string
    readonly outline: OutlineFile | undefined; readonly requirements: readonly RequirementRow[]; readonly conformity: ConformityFile | undefined
  }
  | { readonly kind: 'matrix'; readonly workspace: string; readonly id: string; readonly matrix: MatrixFile }
  | { readonly kind: 'conflicts'; readonly workspace: string; readonly id: string; readonly conflicts: readonly ConflictView[] }
  | {
    readonly kind: 'experiment'; readonly workspace: string; readonly id: string
    readonly spec: ExperimentSpecFile | undefined; readonly env: ExperimentEnvFile | undefined; readonly selftest: SelftestFile | undefined
    readonly review: ReviewFile | undefined; readonly analysis: AnalysisFile | undefined; readonly report: ReportCheckFile | undefined
    readonly runs: readonly RunRow[]; readonly metrics: readonly MetricRow[]
  }
  | {
    readonly kind: 'ideas'; readonly workspace: string; readonly id: string
    readonly ideas: readonly IdeaRow[]; readonly ranking: RankingFile | undefined
    readonly contrasts: Readonly<Record<string, ContrastFile>>; readonly reviews: Readonly<Record<string, IdeaReviewFile>>
  }
  | { readonly kind: 'map'; readonly workspace: string; readonly id: string; readonly map: MapFile | undefined }
  | { readonly kind: 'pipeline'; readonly workspace: string; readonly id: string; readonly status: PipelineStatusFile }
  | { readonly kind: 'overview'; readonly workspace: string; readonly id: string; readonly overview: OverviewFile | undefined }
  | { readonly kind: 'memory'; readonly workspace: string; readonly id: string; readonly memory: MemoryFile }
  | { readonly kind: 'protocol'; readonly workspace: string; readonly id: string; readonly protocol: ProtocolFile | undefined }
  | { readonly kind: 'qcard'; readonly workspace: string; readonly id: string; readonly card: QcardView | undefined }
  | { readonly kind: 'lineage'; readonly workspace: string; readonly id: string; readonly lineage: LineageFile | undefined }
  | { readonly kind: 'core'; readonly workspace: string; readonly id: string; readonly core: CoreFile | undefined }
  | { readonly kind: 'reproduction'; readonly workspace: string; readonly id: string; readonly reproduction: ReproductionFile | undefined }
  | { readonly kind: 'novelty'; readonly workspace: string; readonly id: string; readonly contrast: ContrastFile | undefined; readonly idea: IdeaRow | undefined }

declare module '@deepseek-ai/dsh-client-ui-slots' {
  interface ResourceProtocolMap {
    /** Research objects read from the research workspace. */
    rc: RcResource
  }
}

declare module '@deepseek-ai/dsh-typert-protocol' {
  interface RemoteErrorDetailsMap {
    /** The address is not a research resource address. */
    'rc/invalid-address': Record<string, never>
    /** A research workspace file could not be read. */
    'rc/read-failed': { readonly path: string; readonly status: number }
  }
}

const ID = /^(?:(?:EV|ANS|R|X|PL|Q|I)-[0-9A-Za-z-]+|current)$/

/**
 * Encode a research resource address.
 * @param target - kind, absolute workspace, object id.
 * @returns the `dsh-resource://rc/…` address.
 */
export function rcAddress(target: RcAddress): string {
  return `dsh-resource://${RC_PROTOCOL}/${target.kind}/${encodeURIComponent(target.workspace)}/${encodeURIComponent(target.id)}`
}

/**
 * Decode a research resource address.
 * @param address - candidate address.
 * @returns the decoded target, or undefined when it is not one.
 */
export function parseRcAddress(address: string): RcAddress | undefined {
  const kinds = 'evidence|answer|trace|survey|outline|matrix|conflicts|experiment|ideas|map|pipeline|overview|memory|protocol|qcard|lineage|core|reproduction|novelty'
  const m = new RegExp(`^dsh-resource://rc/(${kinds})/([^/?#]+)/([^/?#]+)$`).exec(address)
  if (m === null) return undefined
  try {
    const workspace = decodeURIComponent(m[2] as string)
    const id = decodeURIComponent(m[3] as string)
    if (!workspace.startsWith('/') && !/^[A-Za-z]:[\\/]/.test(workspace)) return undefined
    if (!ID.test(id) || (id === 'current') !== ARTIFACT_KINDS.has(m[1] as string)) return undefined
    if ((m[1] === 'pipeline') !== id.startsWith('PL-')) return undefined
    if ((m[1] === 'qcard') !== id.startsWith('Q-')) return undefined
    if (m[1] === 'reproduction' && !id.startsWith('X-')) return undefined
    if ((m[1] === 'novelty') !== id.startsWith('I-')) return undefined
    return { kind: m[1] as RcResourceKind, workspace, id }
  } catch {
    return undefined
  }
}

/** Join a workspace and a relative `.rc` path with the workspace's separator. */
export function rcFile(workspace: string, ...parts: string[]): string {
  const sep = workspace.includes('\\') && !workspace.includes('/') ? '\\' : '/'
  return [workspace.replace(/[\\/]+$/, ''), '.rc', ...parts].join(sep)
}

/** Reads one workspace file as text; rejects with an Error whose `status` is the HTTP status. */
export type FileReader = (path: string, signal: AbortSignal) => Promise<string>

/** Read through the authenticated `/api/file` route of the current document. */
export const apiFileReader: FileReader = async (path, signal) => {
  const url = fileMediaUrl(document.baseURI, path)
  if (url === undefined) throw Object.assign(new Error(`unsupported path ${path}`), { status: 400 })
  const res = await fetch(url, { credentials: 'same-origin', signal, cache: 'no-store' })
  if (!res.ok) throw Object.assign(new Error(`${res.status} ${path}`), { status: res.status })
  return res.text()
}

/** URL of a workspace image (an evidence crop) for an `<img>`. */
export function imageUrl(path: string): string | undefined {
  return typeof document === 'undefined' ? undefined : fileMediaUrl(document.baseURI, path)
}

function failure(path: string, error: unknown): RemoteResult<never> {
  const status = typeof (error as { status?: unknown })?.status === 'number' ? (error as { status: number }).status : 0
  return { ok: false, error: new RemoteError('rc/read-failed', error instanceof Error ? error.message : String(error), { path, status }) }
}

async function readOptional(read: FileReader, path: string, signal: AbortSignal): Promise<string> {
  try {
    return await read(path, signal)
  } catch (error) {
    if ((error as { status?: unknown })?.status === 404) return ''
    throw error
  }
}

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) { resolve(); return }
    const t = setTimeout(resolve, ms)
    signal.addEventListener('abort', () => { clearTimeout(t); resolve() }, { once: true })
  })
}

/** Workspace-relative path joined with the workspace separator (`report/survey.json`). */
export function wsFile(workspace: string, rel: string): string {
  const sep = workspace.includes('\\') && !workspace.includes('/') ? '\\' : '/'
  return [workspace.replace(/[\\/]+$/, ''), ...rel.split('/')].join(sep)
}

async function* readArtifact(read: FileReader, kind: 'survey' | 'outline' | 'matrix' | 'conflicts', workspace: string, id: string,
  signal: AbortSignal): AsyncIterable<RemoteResult<RcResource>> {
  const main = { survey: 'report/survey.json', outline: 'report/outline.json', matrix: 'analysis/matrix.json', conflicts: 'analysis/conflicts_view.json' }[kind]
  const path = wsFile(workspace, main)
  try {
    if (kind === 'outline') {
      const [outline, reqs, conf] = await Promise.all([
        readOptional(read, path, signal), readOptional(read, wsFile(workspace, 'brief/requirements.jsonl'), signal),
        readOptional(read, wsFile(workspace, 'report/conformity.json'), signal),
      ])
      if (signal.aborted) return
      yield {
        ok: true,
        value: {
          kind, workspace, id,
          outline: outline === '' ? undefined : JSON.parse(outline) as OutlineFile,
          requirements: latestRows(parseJsonl<RequirementRow & { rev?: number; _deleted?: boolean }>(reqs)),
          conformity: conf === '' ? undefined : JSON.parse(conf) as ConformityFile,
        },
      }
      return
    }
    const value: unknown = JSON.parse(await read(path, signal))
    if (signal.aborted) return
    if (kind === 'survey') yield { ok: true, value: { kind, workspace, id, survey: value as SurveyRecord } }
    else if (kind === 'matrix') yield { ok: true, value: { kind, workspace, id, matrix: value as MatrixFile } }
    else yield { ok: true, value: { kind, workspace, id, conflicts: ((value as { conflicts?: ConflictView[] }).conflicts ?? []) } }
  } catch (error) {
    if (!signal.aborted) yield failure(path, error)
  }
}

async function* readIdeas(read: FileReader, workspace: string, id: string, signal: AbortSignal): AsyncIterable<RemoteResult<RcResource>> {
  const path = wsFile(workspace, 'ideas/ideas.jsonl')
  try {
    const [rows, ranking] = await Promise.all([readOptional(read, path, signal), readOptional(read, wsFile(workspace, 'ideas/ranking.json'), signal)])
    if (signal.aborted) return
    const ideas = latestRows(parseJsonl<IdeaRow & { rev?: number; _deleted?: boolean }>(rows))
    const live = ideas.filter(i => i.status !== 'killed').slice(0, MAX_IDEA_FILES)
    const files = await Promise.all(live.flatMap(i => [
      readOptional(read, wsFile(workspace, `ideas/${i.id}/contrast.json`), signal),
      readOptional(read, wsFile(workspace, `ideas/${i.id}/review.json`), signal),
    ]))
    if (signal.aborted) return
    const contrasts: Record<string, ContrastFile> = {}
    const reviews: Record<string, IdeaReviewFile> = {}
    live.forEach((i, k) => {
      const c = files[2 * k] as string
      const r = files[2 * k + 1] as string
      if (c !== '') contrasts[i.id] = JSON.parse(c) as ContrastFile
      if (r !== '') reviews[i.id] = JSON.parse(r) as IdeaReviewFile
    })
    yield { ok: true, value: { kind: 'ideas', workspace, id, ideas, ranking: ranking === '' ? undefined : JSON.parse(ranking) as RankingFile, contrasts, reviews } }
  } catch (error) {
    if (!signal.aborted) yield failure(path, error)
  }
}

async function* readPipeline(read: FileReader, workspace: string, id: string, signal: AbortSignal,
  pollMs: number): AsyncIterable<RemoteResult<RcResource>> {
  const path = rcFile(workspace, 'pipelines', `${id}.json`)
  let last = ''
  while (!signal.aborted) {
    try {
      const text = await read(path, signal)
      if (signal.aborted) return
      const status = JSON.parse(text) as PipelineStatusFile
      if (text !== last) {
        last = text
        yield { ok: true, value: { kind: 'pipeline', workspace, id, status } }
      }
      if (status.status !== 'running') return
    } catch (error) {
      if (!signal.aborted) yield failure(path, error)
      return
    }
    await sleep(pollMs, signal)
  }
}

const EXP_FILES = ['spec', 'env', 'selftest', 'review', 'analysis', 'report_check'] as const

async function* readExperiment(read: FileReader, workspace: string, id: string, signal: AbortSignal, pollMs: number): AsyncIterable<RemoteResult<RcResource>> {
  let last = ''
  const specPath = wsFile(workspace, `experiments/${id}/spec.json`)
  while (!signal.aborted) {
    try {
      const texts = await Promise.all([
        ...EXP_FILES.map(name => readOptional(read, wsFile(workspace, `experiments/${id}/${name}.json`), signal)),
        readOptional(read, wsFile(workspace, 'experiments/runs.jsonl'), signal),
        readOptional(read, wsFile(workspace, 'experiments/metrics.jsonl'), signal),
      ])
      if (signal.aborted) return
      const key = texts.map(t => `${t.length}:${t.slice(-64)}`).join('|')
      const json = <T,>(i: number): T | undefined => (texts[i] === '' ? undefined : JSON.parse(texts[i] as string) as T)
      const runs = latestRows(parseJsonl<RunRow & { rev?: number; _deleted?: boolean }>(texts[6] as string)).filter(r => r.experiment === id)
      if (key !== last) {
        last = key
        const spec = json<ExperimentSpecFile>(0)
        if (spec === undefined) throw Object.assign(new Error(`404 ${specPath}`), { status: 404 })
        yield {
          ok: true,
          value: {
            kind: 'experiment', workspace, id, spec,
            env: json<ExperimentEnvFile>(1), selftest: json<SelftestFile>(2), review: json<ReviewFile>(3),
            analysis: json<AnalysisFile>(4), report: json<ReportCheckFile>(5), runs,
            metrics: latestRows(parseJsonl<MetricRow & { rev?: number; _deleted?: boolean }>(texts[7] as string)).filter(m => m.experiment === id),
          },
        }
      }
      if (!runs.some(r => r.status === 'running' || r.status === 'queued')) return
    } catch (error) {
      if (!signal.aborted) yield failure(specPath, error)
      return
    }
    await sleep(pollMs, signal)
  }
}

/**
 * Topic overview (`.rc/overview.json`), re-read while open: research-core rewrites it after every call.
 */
async function* readOverview(read: FileReader, workspace: string, id: string, signal: AbortSignal, pollMs: number): AsyncIterable<RemoteResult<RcResource>> {
  const path = rcFile(workspace, 'overview.json')
  let last: string | undefined
  while (!signal.aborted) {
    try {
      const text = await readOptional(read, path, signal)
      if (signal.aborted) return
      if (text !== last) {
        last = text
        yield { ok: true, value: { kind: 'overview', workspace, id, overview: text === '' ? undefined : normalizeOverview(JSON.parse(text)) } }
      }
    } catch (error) {
      if (!signal.aborted) yield failure(path, error)
      return
    }
    await sleep(pollMs, signal)
  }
}

/** Topic memory: latest revision of every decision plus the derived summary. */
async function* readMemory(read: FileReader, workspace: string, id: string, signal: AbortSignal): AsyncIterable<RemoteResult<RcResource>> {
  const path = rcFile(workspace, 'memory', 'decisions.jsonl')
  try {
    const [rows, summary] = await Promise.all([readOptional(read, path, signal), readOptional(read, rcFile(workspace, 'memory', 'summary.json'), signal)])
    if (signal.aborted) return
    const decisions = latestRows(parseJsonl<MemoryDecision & { rev?: number; _deleted?: boolean }>(rows))
    yield { ok: true, value: { kind: 'memory', workspace, id, memory: { decisions, ...summary !== '' ? { summary: JSON.parse(summary) as MemorySummary } : {} } } }
  } catch (error) {
    if (!signal.aborted) yield failure(path, error)
  }
}

/**
 * The `rc` resource provider.
 * @param read - workspace file reader (the `/api/file` route by default).
 * @param pollMs - re-read interval of a running trace.
 * @returns the provider.
 */
export function rcResourceProvider(read: FileReader = apiFileReader, pollMs = 4000): ResourceProvider<'rc'> {
  return {
    protocol: 'rc',
    async *open(address, { signal }): AsyncIterable<RemoteResult<RcResource>> {
      const target = parseRcAddress(address)
      if (target === undefined) {
        yield { ok: false, error: new RemoteError('rc/invalid-address', 'Not a research resource address.', {}) }
        return
      }
      const { kind, workspace, id } = target
      if (kind === 'evidence' || kind === 'answer') {
        const path = kind === 'evidence' ? rcFile(workspace, 'views', `${id}.json`) : rcFile(workspace, 'answers', `${id}.json`)
        try {
          const value: unknown = JSON.parse(await read(path, signal))
          if (signal.aborted) return
          yield kind === 'evidence'
            ? { ok: true, value: { kind, workspace, id, view: value as EvidenceView } }
            : { ok: true, value: { kind, workspace, id, record: value as AnswerRecord } }
        } catch (error) {
          if (!signal.aborted) yield failure(path, error)
        }
        return
      }
      if (kind === 'survey' || kind === 'matrix' || kind === 'conflicts' || kind === 'outline') {
        yield* readArtifact(read, kind, workspace, id, signal)
        return
      }
      if (kind === 'experiment') {
        yield* readExperiment(read, workspace, id, signal, pollMs)
        return
      }
      if (kind === 'ideas') {
        yield* readIdeas(read, workspace, id, signal)
        return
      }
      if (kind === 'pipeline') {
        yield* readPipeline(read, workspace, id, signal, pollMs)
        return
      }
      if (kind === 'overview') {
        yield* readOverview(read, workspace, id, signal, pollMs)
        return
      }
      if (kind === 'memory') {
        yield* readMemory(read, workspace, id, signal)
        return
      }
      if (kind === 'qcard') {
        const path = wsFile(workspace, 'brief/qcards.jsonl')
        let last = ''
        while (!signal.aborted) {
          try {
            const text = await readOptional(read, path, signal)
            if (signal.aborted) return
            if (text !== last) {
              last = text
              const card = latestRows(parseJsonl<QcardView & { rev?: number; _deleted?: boolean }>(text)).find(c => c.id === id)
              yield { ok: true, value: { kind, workspace, id, card } }
            }
          } catch (error) {
            if (!signal.aborted) yield failure(path, error)
            return
          }
          await sleep(pollMs, signal)
        }
        return
      }
      if (kind === 'protocol') {
        const path = wsFile(workspace, 'report/protocol.json')
        try {
          const text = await readOptional(read, path, signal)
          if (signal.aborted) return
          yield { ok: true, value: { kind, workspace, id, protocol: text === '' ? undefined : JSON.parse(text) as ProtocolFile } }
        } catch (error) {
          if (!signal.aborted) yield failure(path, error)
        }
        return
      }
      if (kind === 'novelty') {
        const path = wsFile(workspace, `ideas/${id}/contrast.json`)
        try {
          const [text, rows] = await Promise.all([readOptional(read, path, signal), readOptional(read, wsFile(workspace, 'ideas/ideas.jsonl'), signal)])
          if (signal.aborted) return
          const idea = latestRows(parseJsonl<IdeaRow & { rev?: number; _deleted?: boolean }>(rows)).find(i => i.id === id)
          yield { ok: true, value: { kind, workspace, id, contrast: text === '' ? undefined : JSON.parse(text) as ContrastFile, idea } }
        } catch (error) {
          if (!signal.aborted) yield failure(path, error)
        }
        return
      }
      if (kind === 'reproduction') {
        const path = wsFile(workspace, `experiments/${id}/reproduction.json`)
        try {
          const text = await readOptional(read, path, signal)
          if (signal.aborted) return
          yield { ok: true, value: { kind, workspace, id, reproduction: text === '' ? undefined : JSON.parse(text) as ReproductionFile } }
        } catch (error) {
          if (!signal.aborted) yield failure(path, error)
        }
        return
      }
      if (kind === 'lineage' || kind === 'core') {
        const path = wsFile(workspace, kind === 'lineage' ? 'analysis/lineage.json' : 'analysis/core_papers.json')
        try {
          const text = await readOptional(read, path, signal)
          if (signal.aborted) return
          const parsed: unknown = text === '' ? undefined : JSON.parse(text)
          yield kind === 'lineage'
            ? { ok: true, value: { kind, workspace, id, lineage: parsed as LineageFile | undefined } }
            : { ok: true, value: { kind, workspace, id, core: parsed as CoreFile | undefined } }
        } catch (error) {
          if (!signal.aborted) yield failure(path, error)
        }
        return
      }
      if (kind === 'map') {
        const path = rcFile(workspace, 'map.json')
        try {
          const text = await readOptional(read, path, signal)
          if (signal.aborted) return
          yield { ok: true, value: { kind, workspace, id, map: text === '' ? undefined : JSON.parse(text) as MapFile } }
        } catch (error) {
          if (!signal.aborted) yield failure(path, error)
        }
        return
      }
      let last = ''
      while (!signal.aborted) {
        const cardPath = rcFile(workspace, 'runs', id, 'card.json')
        try {
          const [card, trace, ledger] = await Promise.all([
            readOptional(read, cardPath, signal),
            readOptional(read, rcFile(workspace, 'runs', id, 'trace.jsonl'), signal),
            readOptional(read, rcFile(workspace, 'runs', id, 'ledger.jsonl'), signal),
          ])
          if (signal.aborted) return
          const key = `${card.length}:${trace.length}:${ledger.length}:${card}`
          const parsed = card === '' ? undefined : JSON.parse(card) as RunCardFile
          if (key !== last) {
            last = key
            yield { ok: true, value: { kind, workspace, id, card: parsed, steps: parseJsonl<TraceRecord>(trace), ledger: parseJsonl<LedgerRow>(ledger) } }
          }
          if (parsed !== undefined && parsed.status !== 'running') return
        } catch (error) {
          if (signal.aborted) return
          yield failure(cardPath, error)
        }
        await sleep(pollMs, signal)
      }
    },
  }
}

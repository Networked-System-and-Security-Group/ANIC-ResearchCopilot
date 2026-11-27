/**
 * Views that show the design outside the chat (overall plan §3.8): the topic overview (research loop,
 * question card, pending decisions, memory, trust, outputs, usage), the topic memory tab, the decision
 * card under a Turn, and the compact loop strip of the mode pages. All data comes from workspace files
 * research-core writes (`.rc/overview.json`, `.rc/memory/*`) or from logged checkpoint results.
 */
import { Button, Tag } from '@deepseek-ai/dsh-client-ui-primitives'
import type { ResearchKey } from '../locales.ts'
import {
  compact, decisionPrompt, fileSize, loopTone, memoryTone,
  type BaselinePair, type DecisionView, type ExportStatus, type LoopNode, type MemoryDecision, type MemoryFile, type OutputRef, type OverviewFile,
  type UsageBaseline,
} from './overview-data.ts'
import { imageUrl, rcAddress, wsFile, type RcResourceKind } from './resource.ts'
import css from './Research.module.css'
import { QcardFields, type QcardView } from './QcardPanel.tsx'

type T = (key: ResearchKey, params?: Record<string, string | number>) => string

/** Address that opens an overview output or loop node in the sidebar, or undefined for plain files. */
export function outputAddress(workspace: string, kind: string, id?: string): string | undefined {
  if (kind === '') return undefined
  if (kind === 'experiment' || kind === 'novelty' || kind === 'reproduction' || kind === 'qcard') {
    return id === undefined || id === '' ? undefined : rcAddress({ kind, workspace, id })
  }
  return rcAddress({ kind: kind as RcResourceKind, workspace, id: 'current' })
}

/** One-line metric text of a loop node. */
export function nodeMetrics(node: LoopNode, t: T): string {
  const m = node.metrics
  const n = (k: string) => m[k] ?? 0
  switch (node.id) {
    case 'question': return n('qcards') > 0 ? t('ov.m.question.card') : t('ov.m.question', { requirements: n('requirements') })
    case 'research': return n('relations') > 0 || n('branches') > 0
      ? t('ov.m.research.lineage', { included: n('included'), branches: n('branches'), core: n('core') })
      : t('ov.m.research', { included: n('included'), families: n('families') })
    case 'idea': return t('ov.m.idea', { ideas: n('ideas'), selected: n('selected') })
    case 'experiment': return t('ov.m.experiment', { experiments: n('experiments'), runs: n('runs') })
    default: return n('changes') > 0
      ? t('ov.m.feedback.split', { changes: n('changes'), strengthens: n('strengthens'), weakens: n('weakens'), overturns: n('overturns') })
      : t('ov.m.feedback', { changes: 0 })
  }
}

/** The research loop: five nodes, each with status and its main numbers; a node opens its output or its mode. */
export function LoopStrip({ nodes, workspace, current, openResource, openMode, t }: {
  nodes: readonly LoopNode[]
  workspace: string
  /** Mode whose page shows the strip (highlighted). */
  current?: string
  openResource: (address: string) => void
  openMode?: (mode: string) => void
  t: T
}) {
  return (
    <ol className={css.loop} data-research-loop>
      {nodes.map((node, i) => {
        const address = outputAddress(workspace, node.resource, node.target)
        const go = address !== undefined ? () => { openResource(address) } : node.mode !== '' && openMode !== undefined ? () => { openMode(node.mode) } : undefined
        return (
          <li key={node.id} className={css.loopItem}>
            {i > 0 && <span className={css.loopArrow} aria-hidden>{node.id === 'feedback' ? '↺' : '→'}</span>}
            <button type="button" className={css.loopNode} data-node={node.id} data-current={current !== undefined && node.mode === current ? '' : undefined}
              disabled={go === undefined} onClick={go}>
              <span className={css.title}>{t(`ov.node.${node.id}`)}</span>
              <Tag tone={loopTone(node.status)}>{t(`ov.status.${node.status}`)}</Tag>
              <span className={css.muted}>{nodeMetrics(node, t)}</span>
            </button>
          </li>
        )
      })}
    </ol>
  )
}

function OutputChips({ outputs, workspace, openResource, t }: { outputs: readonly OutputRef[]; workspace: string; openResource: (address: string) => void; t: T }) {
  if (outputs.length === 0) return <span className={css.muted}>{t('ov.outputs.none')}</span>
  return (
    <div className={css.chips}>
      {outputs.map((o) => {
        const address = outputAddress(workspace, o.kind, o.id)
        const label = t(`ov.out.${o.key}` as ResearchKey, { id: o.id ?? '' })
        return address === undefined
          ? <span key={`${o.key}/${o.id ?? o.path}`} className={css.chip} title={o.path}>{label}</span>
          : <button key={`${o.key}/${o.id ?? o.path}`} type="button" className={css.chip} data-output={o.key} onClick={() => { openResource(address) }}>{label}</button>
      })}
    </div>
  )
}

/**
 * Results bundle row of the overview (F4): when and what was exported, the program's traceability check, and a
 * download link to `report/export/rc-results.zip` (served by the authenticated file route).
 * @param props - export status, workspace root and copy.
 * @returns the row.
 */
export function ExportRow({ exp, workspace, t }: { exp: ExportStatus | null | undefined; workspace: string; t: T }) {
  if (exp === null || exp === undefined || exp.file === undefined) return <span className={css.muted} data-export="none">{t('ov.export.none')}</span>
  const href = imageUrl(wsFile(workspace, exp.file))
  const day = (exp.at ?? '').slice(0, 10).replaceAll('-', '')
  const ok = exp.trace?.ok === true
  return (
    <div className={css.block} data-export={exp.at ?? ''}>
      <div className={css.head}>
        {href !== undefined
          ? <a className={css.chip} href={href} download={`rc-results-${day}.zip`} data-export-download>{t('ov.export')}</a>
          : <span className={css.chip}>{t('ov.export')}</span>}
        <span className={css.muted}>{t('ov.export.line', { at: (exp.at ?? '').replace('T', ' ').slice(0, 16), size: fileSize(exp.bytes), files: exp.files ?? 0 })}</span>
        <Tag tone={ok ? 'success' : 'warning'}>{ok ? '✓' : '!'}</Tag>
      </div>
      <span className={css.muted} data-export-trace={ok ? 'ok' : 'bad'}>{ok
        ? t('ov.export.trace.ok', { numbers: exp.trace?.numbers ?? 0, ids: exp.trace?.ids ?? 0 })
        : t('ov.export.trace.bad', { untraced: exp.untraced ?? 0, unresolved: exp.unresolved ?? 0 })}</span>
      {(exp.sections ?? []).length > 0 && <span className={css.muted}>{t('ov.export.sections', { sections: (exp.sections ?? []).join('、') })}</span>}
      {exp.stale === true && <span className={css.question} data-export-stale>{t('ov.export.stale')}</span>}
    </div>
  )
}

function fmtMs(ms: number | undefined): string {
  if (ms === undefined) return '—'
  const s = Math.round(ms / 1000)
  return s >= 3600 ? `${(s / 3600).toFixed(1)}h` : s >= 60 ? `${Math.round(s / 60)}min` : `${s}s`
}

/**
 * Topic overview body, shared by the overview page and the overview sidebar tab.
 * @param props - overview file, navigation, and copy.
 * @returns the overview.
 */
export function OverviewView({ overview, openResource, openMode, t }: {
  overview: OverviewFile
  openResource: (address: string) => void
  openMode?: (mode: string) => void
  t: T
}) {
  const ws = overview.workspace
  const mem = overview.memory
  const usage = overview.usage
  const trust = overview.trust
  const qcard = overview.qcard
  const pending = overview.pending_decisions ?? []
  const outputs = overview.outputs ?? []
  return (
    <div className={css.overview} data-research-overview>
      <header className={css.panelHead}>
        <span className={css.panelTitle}>{overview.topic === '' ? t('ov.title') : overview.topic}</span>
        <span className={css.spacer} />
        {overview.build?.commit !== undefined && (
          <span className={css.muted} data-build>{t('ov.version', { commit: overview.build.commit })}{overview.build.dirty === true ? t('ov.version.dirty') : ''}</span>
        )}
      </header>
      <span className={css.muted}>{t('ov.subtitle')}</span>
      <section className={css.block}>
        <div className={css.blockTitle}>{t('ov.loop')}</div>
        <LoopStrip nodes={overview.loop ?? []} workspace={ws} openResource={openResource} {...openMode !== undefined ? { openMode } : {}} t={t} />
      </section>
      <div className={css.columns}>
        <section className={css.block} data-block="qcard">
          <div className={css.blockTitle}>{t('ov.qcard')}</div>
          {qcard === null || qcard === undefined
            ? <span className={css.muted}>{t('ov.qcard.empty')}</span>
            : (
              <>
                <QcardFields c={qcard as unknown as QcardView} t={t} compact />
                {typeof qcard['id'] === 'string' && (
                  <div>
                    <Button size="sm" variant="ghost" onClick={() => { openResource(rcAddress({ kind: 'qcard', workspace: ws, id: qcard['id'] as string })) }}>{t('qc.open.card')}</Button>
                  </div>
                )}
              </>
            )}
        </section>
        <section className={css.block} data-block="decisions">
          <div className={css.blockTitle}>{t('ov.decisions')}{pending.length > 0 ? ` · ${pending.length}` : ''}</div>
          {pending.length === 0
            ? <span className={css.muted}>{t('ov.decisions.none')}</span>
            : (
              <ul className={css.list}>
                {pending.map(d => (
                  <li key={`${d.run_id}/${d.id}`} data-pending={d.id}>
                    <span className={css.title}>{d.question}</span>
                    {(d.nature ?? []).map(n => <Tag key={n} tone="outline">{t(`nature.${n}` as ResearchKey)}</Tag>)}
                    {d.suggestion !== undefined && d.suggestion !== '' && <div className={css.muted}>{t('rc.decision.suggestion')}：{d.suggestion}</div>}
                    {!d.complete && <div className={css.muted}>{t('ov.decisions.incomplete')}</div>}
                  </li>
                ))}
              </ul>
            )}
          <div className={css.blockTitle}>{t('ov.memory')}</div>
          {mem === undefined || (mem.counts?.['decisions'] ?? 0) === 0
            ? <span className={css.muted}>{t('ov.memory.none')}</span>
            : (
              <>
                <span className={css.muted}>{t('ov.memory.counts', { decisions: mem.counts?.['decisions'] ?? 0, needs_review: mem.counts?.['needs_review'] ?? 0 })}</span>
                <ul className={css.list}>
                  {(mem.recent ?? []).slice(0, 3).map(d => <li key={d.id}>{d.question} → {d.chosen ?? ''}</li>)}
                </ul>
              </>
            )}
          <div>
            <Button size="sm" variant="ghost" onClick={() => { openResource(rcAddress({ kind: 'memory', workspace: ws, id: 'current' })) }}>{t('ov.memory.open')}</Button>
          </div>
        </section>
      </div>
      <section className={css.block} data-block="trust">
        <div className={css.blockTitle}>{t('ov.trust')}</div>
        {trust === null || trust === undefined
          ? <span className={css.muted}>{t('ov.trust.empty')}</span>
          : (
            <>
              <span>{t('ov.trust.counts', { verified: trust.by_status?.['verified'] ?? 0, downgraded: trust.downgraded ?? 0, removed: trust.removed ?? 0 })}</span>
              {trust.scope !== undefined && trust.scope !== '' && <span className={css.muted}>{trust.scope}</span>}
            </>
          )}
        {overview.lineage?.missing_estimate?.text !== undefined && (
          <button type="button" className={css.linkButton} data-missing-estimate
            onClick={() => { openResource(rcAddress({ kind: 'protocol', workspace: ws, id: 'current' })) }}>
            <span className={css.muted}>{overview.lineage.missing_estimate.text}</span>
          </button>
        )}
      </section>
      <section className={css.block} data-block="outputs">
        <div className={css.blockTitle}>{t('ov.outputs')}</div>
        <OutputChips outputs={outputs} workspace={ws} openResource={openResource} t={t} />
        <ExportRow exp={overview.export} workspace={ws} t={t} />
      </section>
      {usage !== undefined && usage !== null && (
        <details className={css.disclosure} data-block="usage">
          <summary>{t('ov.usage')}</summary>
          <span className={css.muted}>{t('ov.usage.line', {
            calls: usage.calls ?? 0, input: compact(usage.input_tokens), cached: compact(usage.cached_tokens),
            rate: usage.cache_hit_rate === null || usage.cache_hit_rate === undefined ? '—' : `${Math.round(usage.cache_hit_rate * 100)}%`,
            output: compact(usage.output_tokens), time: fmtMs(usage.ms),
          })}</span>
          {usage.reuse !== undefined && (
            <span className={css.muted} data-usage-reuse>{t('ov.usage.reuse', {
              parsed: usage.reuse.parse?.done ?? 0, parseReused: usage.reuse.parse?.reused ?? 0,
              extracted: usage.reuse.extract?.done ?? 0, extractReused: usage.reuse.extract?.reused ?? 0,
            })}</span>
          )}
          <BaselineRows baseline={usage.baseline} t={t} />
        </details>
      )}
    </div>
  )
}

const pct = (v: number | null | undefined) => (v === null || v === undefined ? '—' : `${Math.round(v * 100)}%`)
const secs = (v: number | null | undefined) => (v === null || v === undefined ? '—' : `${v.toFixed(1)} s`)
const num = (v: number | null | undefined) => (v === null || v === undefined ? '—' : String(v))

/** Efficiency against the baseline (B6): cache hit rate, shared prompt prefix, R2 time, reuse; a hint when no baseline is set. */
export function BaselineRows({ baseline, t }: { baseline: UsageBaseline | null | undefined; t: T }) {
  if (baseline === undefined) return null
  if (baseline === null) return <span className={css.muted} data-usage-baseline="none">{t('ov.usage.baseline.none')}</span>
  const rows: [ResearchKey, BaselinePair | undefined, (v: number | null | undefined) => string][] = [
    ['ov.usage.baseline.hit', baseline.cache_hit_rate, pct],
    ['ov.usage.baseline.prefix', baseline.shared_prefix_ratio, pct],
    ['ov.usage.baseline.r2', baseline.r2_elapsed_s, secs],
    ['ov.usage.baseline.parse', baseline.parse_reused, num],
    ['ov.usage.baseline.extract', baseline.extract_reused, num],
  ]
  return (
    <div data-usage-baseline={baseline.baseline_at ?? ''}>
      <span className={css.muted}>{t('ov.usage.baseline.title', { at: (baseline.baseline_at ?? '').slice(0, 10), note: baseline.note ?? '' })}</span>
      <ul className={css.list}>
        {rows.map(([key, p, fmt]) => (
          <li key={key} className={css.muted}>{t(key, { base: fmt(p?.baseline), now: fmt(p?.current) })}</li>
        ))}
      </ul>
    </div>
  )
}

function DecisionRow({ d, t }: { d: MemoryDecision; t: T }) {
  return (
    <li data-decision={d.id}>
      <div className={css.head}>
        <span className={css.title}>{d.question}</span>
        <Tag tone={memoryTone(d.status)}>{t(`mem.status.${d.status}` as ResearchKey)}</Tag>
        <span className={css.muted}>{d.id}{d.checkpoint !== undefined && d.checkpoint !== '' ? ` · ${d.run ?? ''} ${d.checkpoint}` : ''}</span>
      </div>
      {d.chosen !== undefined && d.chosen !== '' && (
        <div>{t('mem.chosen', { chosen: d.chosen })}{d.chosen_kind !== undefined ? `（${t(`mem.kind.${d.chosen_kind}` as ResearchKey)}）` : ''}</div>
      )}
      {d.reason !== undefined && d.reason !== '' && <div className={css.muted}>{t('mem.reason', { reason: d.reason })}</div>}
      {d.disagreement !== undefined && d.disagreement !== '' && <div className={css.muted}>{t('mem.disagreement', { text: d.disagreement })}</div>}
      {d.status === 'needs_review' && d.review_reason !== undefined && <div className={css.question}>{t('mem.review_reason', { reason: d.review_reason })}</div>}
    </li>
  )
}

/**
 * Topic memory tab: decisions needing review first, then all decisions, killed ideas, failed runs, preferences.
 * @param props - memory file and copy.
 * @returns the panel.
 */
export function MemoryPanel({ memory, t }: { memory: MemoryFile; t: T }) {
  const all = [...memory.decisions].reverse()
  const review = all.filter(d => d.status === 'needs_review')
  const s = memory.summary
  return (
    <div className={css.panel} data-research-memory>
      <header className={css.panelHead}><span className={css.panelTitle}>{t('mem.title')}</span></header>
      {review.length > 0 && (
        <section className={css.block}>
          <div className={css.blockTitle}>{t('mem.review')}</div>
          <ul className={css.list}>{review.map(d => <DecisionRow key={d.id} d={d} t={t} />)}</ul>
        </section>
      )}
      <section className={css.block}>
        <div className={css.blockTitle}>{t('mem.all')}</div>
        {all.length === 0 ? <span className={css.muted}>{t('mem.empty')}</span> : <ul className={css.list}>{all.map(d => <DecisionRow key={d.id} d={d} t={t} />)}</ul>}
      </section>
      {(s?.killed_ideas ?? []).length > 0 && (
        <section className={css.block}>
          <div className={css.blockTitle}>{t('mem.killed')}</div>
          <ul className={css.list}>{(s?.killed_ideas ?? []).map(i => <li key={i.id}>{i.id} {i.title ?? ''}{i.reason !== undefined && i.reason !== '' ? ` — ${i.reason}` : ''}</li>)}</ul>
        </section>
      )}
      {(s?.failed_runs ?? []).length > 0 && (
        <section className={css.block}>
          <div className={css.blockTitle}>{t('mem.failed')}</div>
          <ul className={css.list}>{(s?.failed_runs ?? []).map(r => <li key={r.id}>{r.id} {r.experiment ?? ''} {r.cmd ?? ''}</li>)}</ul>
        </section>
      )}
      {(s?.preferences ?? []).length > 0 && (
        <section className={css.block}>
          <div className={css.blockTitle}>{t('mem.prefs')}</div>
          <ul className={css.list}>{(s?.preferences ?? []).map((p, i) => <li key={i}>{p.text}</li>)}</ul>
        </section>
      )}
    </div>
  )
}

/**
 * Decision card under a Turn: the question, the assistant's suggestion with its reason and evidence,
 * the alternatives with their impact, and what the researcher has to judge. While the card is pending
 * (and still pending in the live run card), buttons send the researcher's choice as a chat message; the
 * agent records it. Free-form discussion stays in the chat.
 */
export function DecisionCard({ decision, pendingLive, workspace, openResource, openEvidence, send, t }: {
  decision: DecisionView
  /** Whether the live run card still lists this checkpoint as pending (undefined while unknown). */
  pendingLive: boolean | undefined
  workspace: string | undefined
  openResource: (address: string) => void
  openEvidence: (id: string) => void
  /** Send the researcher's choice to the session; absent when sending is not possible. */
  send?: (text: string) => void
  t: T
}) {
  const d = decision
  const pending = d.status === 'pending' && pendingLive !== false
  const statusKey = (d.status === 'pending' && pendingLive === false ? 'rc.decision.handled' : `rc.decision.status.${d.status}`) as ResearchKey
  return (
    <div className={css.card} data-research-decision={d.id} data-pending={pending ? '' : undefined}>
      <header className={css.head}>
        <span className={css.title}>{t('rc.decision.title', { id: d.id })}</span>
        {d.nature.map(n => <Tag key={n} tone="outline">{t(`nature.${n}` as ResearchKey)}</Tag>)}
        <span className={css.spacer} />
        <Tag tone={pending ? 'warning' : 'success'}>{t(statusKey)}</Tag>
      </header>
      <div className={css.title}>{d.question}</div>
      {d.suggestion !== '' && (
        <div className={css.block}>
          <div className={css.blockTitle}>{t('rc.decision.suggestion')}</div>
          <div>{d.suggestion}</div>
          {d.reason !== '' && <div className={css.muted}>{t('rc.decision.reason')}：{d.reason}</div>}
          {d.evidence.length > 0 && (
            <div className={css.chips}>
              {d.evidence.map(id => <button key={id} type="button" className={css.chip} data-evidence={id} onClick={() => { openEvidence(id) }}>{id}</button>)}
            </div>
          )}
        </div>
      )}
      {d.alternatives.length > 0 && (
        <div className={css.block}>
          <div className={css.blockTitle}>{t('rc.decision.alternatives')}</div>
          <ul className={css.list}>
            {d.alternatives.map((a, i) => (
              <li key={i}>{t('rc.decision.alt', { n: i + 1, option: a.option })}{a.impact !== undefined ? <span className={css.muted}>　{t('rc.decision.impact', { impact: a.impact })}</span> : null}</li>
            ))}
          </ul>
        </div>
      )}
      {d.judge.length > 0 && (
        <div className={css.block}>
          <div className={css.blockTitle}>{t('rc.decision.judge')}</div>
          <ul className={css.list}>{d.judge.map((j, i) => <li key={i}>{j}</li>)}</ul>
        </div>
      )}
      {pending && !d.complete && <span className={css.question}>{t('rc.decision.incomplete')}</span>}
      {pending && send !== undefined && (
        <div className={css.actions}>
          {d.suggestion !== '' && <Button size="sm" onClick={() => { send(decisionPrompt(d, 'suggestion', t)) }}>{t('rc.decision.adopt')}</Button>}
          {d.alternatives.map((_, i) => (
            <Button key={i} size="sm" variant="ghost" onClick={() => { send(decisionPrompt(d, i + 1, t)) }}>{t('rc.decision.choose', { n: i + 1 })}</Button>
          ))}
        </div>
      )}
      {pending && <span className={css.muted}>{t('rc.decision.discuss')}</span>}
      {!pending && d.chosen !== undefined && <span>{t('rc.decision.done', { chosen: d.chosen })}</span>}
      {!pending && workspace !== undefined && (
        <div>
          <Button size="sm" variant="ghost" onClick={() => { openResource(rcAddress({ kind: 'memory', workspace, id: 'current' })) }}>{t('rc.decision.memory')}</Button>
        </div>
      )}
    </div>
  )
}

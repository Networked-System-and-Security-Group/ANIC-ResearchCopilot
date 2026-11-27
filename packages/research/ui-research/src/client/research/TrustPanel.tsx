/**
 * Trust and traceability views (overall plan §3.3, §3.8): the four-dimension line under an answer or a
 * survey (attribution, condition, strength, over-claims, plus the scope statement), per-sentence dimension
 * tags, and the search protocol tab (flow counts, exclusion reasons, channels, probes, snapshot).
 */
import { Tag } from '@deepseek-ai/dsh-client-ui-primitives'
import type { ResearchKey } from '../locales.ts'
import css from './Research.module.css'

type T = (key: ResearchKey, params?: Record<string, string | number>) => string

/** Four trust dimensions of one sentence, as research-core writes them (`checks.dims`). */
export interface TrustDims {
  readonly attribution?: 'ok' | 'mismatch' | 'unknown' | 'n/a' | (string & {})
  readonly condition?: 'ok' | 'incomparable' | 'n/a' | (string & {})
  readonly strength?: 'ok' | 'over' | (string & {})
  readonly overclaims?: readonly string[]
}

/** Scope statement of an answer or a survey. */
export interface ScopeView {
  readonly text?: string
  readonly papers?: number
  readonly abstract_only?: number
}

/** Counts of the problems found across sentences. */
export function countDims(dims: readonly (TrustDims | null | undefined)[]): { attribution: number; condition: number; strength: number; overclaims: number; checked: number } {
  const out = { attribution: 0, condition: 0, strength: 0, overclaims: 0, checked: 0 }
  for (const d of dims) {
    if (d === null || d === undefined) continue
    out.checked += 1
    if (d.attribution === 'mismatch') out.attribution += 1
    if (d.condition === 'incomparable') out.condition += 1
    if (d.strength === 'over') out.strength += 1
    out.overclaims += (d.overclaims ?? []).length
  }
  return out
}

/** One line: what the four checks found, then the scope. */
export function TrustLine({ dims, scope, t }: { dims: readonly (TrustDims | null | undefined)[]; scope: ScopeView | undefined; t: T }) {
  const c = countDims(dims)
  const parts: string[] = []
  if (c.attribution > 0) parts.push(t('rc.dims.attribution', { n: c.attribution }))
  if (c.condition > 0) parts.push(t('rc.dims.condition', { n: c.condition }))
  if (c.strength > 0) parts.push(t('rc.dims.strength', { n: c.strength }))
  if (c.overclaims > 0) parts.push(t('rc.dims.overclaims', { n: c.overclaims }))
  if (c.checked === 0 && (scope?.text ?? '') === '') return null
  return (
    <div className={css.summary} data-trust-line>
      {c.checked > 0 && <span>{t('rc.dims.title')}：{parts.length === 0 ? t('rc.dims.ok') : parts.join(' · ')}</span>}
      {scope?.text !== undefined && scope.text !== '' && <span className={css.muted}>{t('rc.dims.scope', { text: scope.text })}</span>}
    </div>
  )
}

/** Tags of the dimensions a sentence did not pass. */
export function DimTags({ dims, t }: { dims: TrustDims | null | undefined; t: T }) {
  if (dims === null || dims === undefined) return null
  const tags: { key: string; tone: 'danger' | 'warning'; label: string }[] = []
  if (dims.attribution === 'mismatch') tags.push({ key: 'a', tone: 'danger', label: t('rc.dim.attribution.mismatch') })
  if (dims.condition === 'incomparable') tags.push({ key: 'c', tone: 'danger', label: t('rc.dim.condition.incomparable') })
  if (dims.strength === 'over') tags.push({ key: 's', tone: 'warning', label: t('rc.dim.strength.over') })
  if ((dims.overclaims ?? []).length > 0) tags.push({ key: 'o', tone: 'warning', label: t('rc.dim.overclaim', { words: (dims.overclaims ?? []).join('、') }) })
  if (tags.length === 0) return <Tag tone="success">{t('rc.dims.ok')}</Tag>
  return <>{tags.map(x => <Tag key={x.key} tone={x.tone}>{x.label}</Tag>)}</>
}

/** `report/protocol.json`. */
export interface ProtocolFile {
  readonly at?: string
  readonly sources: readonly string[]
  readonly year_window?: readonly (number | null)[]
  readonly searched_at?: string | null
  readonly rounds: readonly { readonly round: number; readonly queries: readonly string[]; readonly new?: number; readonly new_relevant?: number }[]
  readonly stop_reason?: string | null
  readonly flow: Readonly<Record<string, number>>
  readonly channels: Readonly<Record<string, number>>
  readonly exclusion_reasons: readonly { readonly reason: string; readonly n: number }[]
  readonly probes: readonly { readonly probe: unknown; readonly found: boolean }[]
  readonly missing_estimate?: MissingEstimate | null
  readonly missing_estimate_prefilter?: MissingEstimate | null
  readonly prefilter_audit?: {
    readonly text?: string; readonly failed?: number; readonly sampled?: number; readonly would_include?: number; readonly estimated_missed?: number
    readonly semantic_rescued?: number; readonly items?: readonly { readonly key: string; readonly title: string }[]
  } | null
  readonly snapshot?: { readonly calls: number; readonly replayable: boolean }
}

/** Capture–recapture estimate of missed papers (research-core `survey/coverage.py`). */
export interface MissingEstimate {
  readonly text?: string
  readonly estimable?: boolean
  readonly found?: number
  readonly missed?: number | null
  readonly missed_low?: number | null
  readonly missed_high?: number | null
  readonly reliable?: boolean
  readonly assumptions?: readonly string[]
}

const FLOW = ['identified', 'prefilter_passed', 'screened', 'included', 'reserve', 'excluded'] as const

/**
 * Search protocol tab.
 * @param props - protocol file and copy.
 * @returns the panel.
 */
export function ProtocolPanel({ protocol, t }: { protocol: ProtocolFile; t: T }) {
  const y = protocol.year_window ?? []
  return (
    <div className={css.panel} data-research-protocol>
      <header className={css.panelHead}><span className={css.panelTitle}>{t('proto.title')}</span></header>
      <span>{t('proto.sources', { sources: protocol.sources.join('、') || '—' })}</span>
      <span className={css.muted}>{t('proto.when', { at: protocol.searched_at ?? '—', from: y[0] ?? '…', to: y[1] ?? '…' })}</span>
      {protocol.stop_reason !== undefined && protocol.stop_reason !== null && <span className={css.muted}>{t('proto.stop', { reason: protocol.stop_reason })}</span>}
      <section className={css.block}>
        <div className={css.blockTitle}>{t('proto.flow')}</div>
        <ol className={css.loop}>
          {FLOW.map((k, i) => (
            <li key={k} className={css.loopItem}>
              {i > 0 && <span className={css.loopArrow} aria-hidden>→</span>}
              <span className={css.loopNode} data-flow={k}><span className={css.muted}>{t(`proto.${k}` as ResearchKey)}</span><span className={css.title}>{protocol.flow[k] ?? 0}</span></span>
            </li>
          ))}
        </ol>
      </section>
      {protocol.exclusion_reasons.length > 0 && (
        <section className={css.block}>
          <div className={css.blockTitle}>{t('proto.reasons')}</div>
          <ul className={css.list}>{protocol.exclusion_reasons.map((r, i) => <li key={i}>{r.reason}（{r.n}）</li>)}</ul>
        </section>
      )}
      <section className={css.block}>
        <div className={css.blockTitle}>{t('proto.channels')}</div>
        <div className={css.chips}>
          {Object.entries(protocol.channels).map(([k, n]) => <Tag key={k} tone="outline">{`${t(`proto.ch.${k}` as ResearchKey)} ${n}`}</Tag>)}
        </div>
      </section>
      {protocol.missing_estimate !== undefined && protocol.missing_estimate !== null && (
        <section className={css.block} data-missing-estimate>
          <div className={css.blockTitle}>{t('proto.estimate')}</div>
          {protocol.missing_estimate.estimable === true && protocol.missing_estimate.missed !== undefined && protocol.missing_estimate.missed !== null && (
            <span className={css.title}>{t('proto.estimate.range', { missed: Math.round(protocol.missing_estimate.missed),
              low: Math.round(protocol.missing_estimate.missed_low ?? 0), high: Math.round(protocol.missing_estimate.missed_high ?? 0) })}
            {protocol.missing_estimate.reliable === false && <> <Tag tone="warning">{t('proto.estimate.unstable')}</Tag></>}</span>
          )}
          <span>{protocol.missing_estimate.text ?? ''}</span>
          {protocol.missing_estimate_prefilter?.text !== undefined && <span className={css.muted}>{protocol.missing_estimate_prefilter.text}</span>}
          {(protocol.missing_estimate.assumptions ?? []).length > 0 && (
            <details><summary className={css.muted}>{t('proto.estimate.assumptions')}</summary>
              <ul className={css.list}>{(protocol.missing_estimate.assumptions ?? []).map((a, i) => <li key={i} className={css.muted}>{a}</li>)}</ul>
            </details>
          )}
        </section>
      )}
      {protocol.prefilter_audit !== undefined && protocol.prefilter_audit !== null && protocol.prefilter_audit.text !== undefined && (
        <section className={css.block} data-prefilter-audit>
          <div className={css.blockTitle}>{t('proto.audit')}</div>
          <span>{protocol.prefilter_audit.text}</span>
          {(protocol.prefilter_audit.items ?? []).length > 0 && (
            <ul className={css.list}>{(protocol.prefilter_audit.items ?? []).map(i => <li key={i.key} className={css.muted}>{t('proto.audit.item', { title: i.title })}</li>)}</ul>
          )}
        </section>
      )}
      <section className={css.block}>
        <div className={css.blockTitle}>{t('proto.rounds')}</div>
        <ul className={css.list}>
          {protocol.rounds.map(r => <li key={r.round}>{t('proto.round', { round: r.round, new: r.new ?? 0, rel: r.new_relevant ?? 0 })}：{r.queries.join('；')}</li>)}
        </ul>
      </section>
      {protocol.probes.length > 0 && (
        <section className={css.block}>
          <div className={css.blockTitle}>{t('proto.probes')}</div>
          <ul className={css.list}>
            {protocol.probes.map((p, i) => <li key={i}>{String(p.probe)}：<Tag tone={p.found ? 'success' : 'danger'}>{t(p.found ? 'proto.probe.found' : 'proto.probe.missed')}</Tag></li>)}
          </ul>
        </section>
      )}
      {protocol.snapshot !== undefined && protocol.snapshot.replayable && <span className={css.muted}>{t('proto.snapshot', { calls: protocol.snapshot.calls })}</span>}
    </div>
  )
}

/**
 * Technical lineage and core papers (overall plan §3.5.2; implementation plan C2, C3): the right-sidebar
 * `lineage` tab — papers on a time axis in method-family lanes, relation edges by type, the citing
 * sentence and its evidence on click — and the `core` tab — core papers with their roles, basis,
 * relevance and the researcher's confirmation. Both only display files research-core wrote.
 */
import { useState } from 'react'
import { Tag } from '@deepseek-ai/dsh-client-ui-primitives'
import type { ResearchKey } from '../locales.ts'
import css from './Research.module.css'

type T = (key: ResearchKey, params?: Record<string, string | number>) => string

/** One relation edge of `analysis/lineage.json`. */
export interface LineageEdge {
  readonly id: string
  readonly src: string
  readonly dst: string
  readonly kind: string
  readonly condition?: string
  readonly quote?: string
  readonly evidence: readonly string[]
  readonly status?: string
  readonly note?: string
}

/** `analysis/lineage.json`. */
export interface LineageFile {
  readonly at?: string
  readonly families: readonly { readonly name: string; readonly papers: readonly string[]; readonly first?: string; readonly latest?: string }[]
  readonly nodes: readonly { readonly pid: string; readonly title: string; readonly short?: string; readonly year?: number | null; readonly family: string }[]
  readonly edges: readonly LineageEdge[]
  readonly cites: readonly { readonly src: string; readonly dst: string; readonly how?: string }[]
  readonly stats: { readonly papers: number; readonly relations: number; readonly typed: number; readonly cites: number; readonly branches: number; readonly by_kind: Readonly<Record<string, number>> }
}

/** One core paper of `analysis/core_papers.json`. */
export interface CorePaper {
  readonly pid: string
  readonly title: string
  readonly year?: number | null
  readonly family?: string
  readonly roles: readonly { readonly role: string; readonly label?: string; readonly basis: { readonly text: string; readonly relations?: readonly string[]; readonly evidence?: readonly string[] } }[]
  readonly relevance?: { readonly score: number; readonly requirements?: readonly string[] }
  readonly state?: string
  readonly by?: string
  readonly reason?: string
}

/** `analysis/core_papers.json`. */
export interface CoreFile {
  readonly status: string
  readonly papers: readonly CorePaper[]
  readonly filtered?: readonly CorePaper[]
  readonly decisions?: readonly string[]
  readonly min_relevance?: number
}

export const REL_KINDS = ['improves', 'compares', 'extends', 'refutes', 'combines', 'related'] as const

const STROKE: Readonly<Record<string, string>> = {
  improves: 'var(--dsw-alias-brand-primary)', compares: 'var(--dsw-alias-state-warn-primary)', extends: 'var(--dsw-alias-state-success-primary)',
  refutes: 'var(--dsw-alias-state-error-primary)', combines: 'var(--dsw-alias-label-secondary)', related: 'var(--dsw-alias-border-l3)',
}

const LANE_H = 54
const YEAR_W = 96
const LEFT = 116
const MAX_NODES = 80

interface Placed { readonly pid: string; readonly label: string; readonly title: string; readonly x: number; readonly y: number }

/**
 * Place papers: x by year, one lane per method family; papers sharing a lane and a year are stacked.
 * @param lin - the lineage file.
 * @returns placed nodes, edges between drawn nodes, the lanes and the drawing size.
 */
export function lineageLayout(lin: LineageFile): {
  nodes: Placed[]; edges: (LineageEdge & { from: Placed; to: Placed })[]; plain: { from: Placed; to: Placed }[]
  lanes: { name: string; y: number }[]; years: number[]; width: number; height: number; hidden: number
} {
  const shown = lin.nodes.slice(0, MAX_NODES)
  const years = [...new Set(shown.map(n => n.year ?? 0))].sort((a, b) => a - b)
  const laneNames = [...lin.families.map(f => f.name), ...new Set(shown.map(n => n.family).filter(f => !lin.families.some(x => x.name === f)))]
  const lanes = laneNames.map((name, i) => ({ name, y: 24 + i * LANE_H + LANE_H / 2 }))
  const slot = new Map<string, number>()
  const nodes = shown.map(n => {
    const lane = Math.max(0, laneNames.indexOf(n.family))
    const key = `${lane}:${n.year ?? 0}`
    const k = slot.get(key) ?? 0
    slot.set(key, k + 1)
    return { pid: n.pid, label: n.short !== undefined && n.short !== '' ? n.short : n.pid, title: n.title,
      x: LEFT + years.indexOf(n.year ?? 0) * YEAR_W + (k % 3) * 14, y: (lanes[lane]?.y ?? 24) + (k % 2 === 0 ? -8 : 8) * Math.min(1, k) }
  })
  const by = new Map(nodes.map(n => [n.pid, n]))
  const edges = lin.edges.flatMap(e => {
    const from = by.get(e.src)
    const to = by.get(e.dst)
    return from !== undefined && to !== undefined ? [{ ...e, from, to }] : []
  })
  const plain = lin.cites.flatMap(c => {
    const from = by.get(c.src)
    const to = by.get(c.dst)
    return from !== undefined && to !== undefined ? [{ from, to }] : []
  })
  return { nodes, edges, plain, lanes, years, width: LEFT + Math.max(1, years.length) * YEAR_W + 40, height: 24 + Math.max(1, lanes.length) * LANE_H + 20,
    hidden: lin.nodes.length - shown.length }
}

function EdgeDetail({ e, title, openEvidence, t }: { e: LineageEdge; title: (pid: string) => string; openEvidence: (id: string) => void; t: T }) {
  return (
    <div className={css.card} data-lineage-edge={e.id}>
      <header className={css.head}>
        <span className={css.title}>{title(e.src)} → {title(e.dst)}</span>
        <Tag tone={e.kind === 'related' ? 'quiet' : 'info'}>{t(`lin.kind.${e.kind}` as ResearchKey)}</Tag>
      </header>
      {e.condition !== undefined && e.condition !== '' && <span className={css.muted}>{t('lin.condition', { text: e.condition })}</span>}
      {e.quote !== undefined && e.quote !== '' && <blockquote className={css.quote}>“{e.quote}”</blockquote>}
      {e.note !== undefined && e.note !== '' && <span className={css.muted}>{e.note}</span>}
      <div className={css.chips}>
        {e.evidence.map(id => <button key={id} type="button" className={css.chip} data-evidence={id} onClick={() => { openEvidence(id) }}>{id}</button>)}
      </div>
    </div>
  )
}

/**
 * Lineage tab.
 * @param props - lineage file, evidence navigation and copy.
 * @returns the panel.
 */
export function LineagePanel({ lineage, openEvidence, t }: { lineage: LineageFile | undefined; openEvidence: (id: string) => void; t: T }) {
  const [selected, setSelected] = useState<string | undefined>(undefined)
  if (lineage === undefined) return <section className={css.panel} data-lineage-panel><p className={css.muted}>{t('lin.none')}</p></section>
  const g = lineageLayout(lineage)
  const titleOf = new Map(lineage.nodes.map(n => [n.pid, n.short !== undefined && n.short !== '' ? n.short : n.title]))
  const title = (pid: string) => titleOf.get(pid) ?? pid
  const sel = lineage.edges.find(e => e.id === selected)
  const st = lineage.stats
  return (
    <section className={css.panel} data-lineage-panel>
      <header className={css.panelHead}>
        <span className={css.panelTitle}>{t('lin.title')}</span>
        <span className={css.muted}>{t('lin.stats', { papers: st.papers, branches: st.branches, relations: st.relations, typed: st.typed })}</span>
      </header>
      <div className={css.chips} data-lineage-legend>
        {REL_KINDS.filter(k => (st.by_kind[k] ?? 0) > 0).map(k => (
          <span key={k} className={css.chip} data-kind={k}><span className={css.dot} style={{ background: STROKE[k] }} />{t(`lin.kind.${k}` as ResearchKey)} {st.by_kind[k]}</span>
        ))}
        {g.plain.length > 0 && <span className={css.chip} data-kind="cites">{t('lin.kind.cites')} {g.plain.length}</span>}
      </div>
      <div style={{ overflowX: 'auto' }}>
        <svg width={g.width} height={g.height} viewBox={`0 0 ${g.width} ${g.height}`} role="img" aria-label={t('lin.title')} data-lineage-graph>
          {g.lanes.map(l => (
            <g key={l.name}>
              <line x1={LEFT - 10} x2={g.width - 10} y1={l.y} y2={l.y} stroke="var(--dsw-alias-border-l2)" strokeDasharray="2 4" />
              <text x={4} y={l.y + 4} fontSize="11" fill="var(--dsw-alias-label-secondary)">{l.name.length > 14 ? `${l.name.slice(0, 13)}…` : l.name}</text>
            </g>
          ))}
          {g.years.map((y, i) => <text key={y} x={LEFT + i * YEAR_W} y={14} fontSize="11" fill="var(--dsw-alias-label-tertiary)">{y === 0 ? '?' : y}</text>)}
          {g.plain.map((c, i) => <line key={`c${i}`} x1={c.from.x} y1={c.from.y} x2={c.to.x} y2={c.to.y} stroke="var(--dsw-alias-border-l2)" strokeDasharray="1 3" data-edge="cites" />)}
          {g.edges.map(e => (
            <line key={e.id} x1={e.from.x} y1={e.from.y} x2={e.to.x} y2={e.to.y} stroke={STROKE[e.kind] ?? STROKE.related} strokeWidth={e.id === selected ? 3 : 1.6}
              strokeDasharray={e.kind === 'related' ? '4 3' : undefined} data-edge={e.kind} data-id={e.id} style={{ cursor: 'pointer' }}
              onClick={() => { setSelected(e.id) }}><title>{`${title(e.src)} → ${title(e.dst)} · ${t(`lin.kind.${e.kind}` as ResearchKey)}`}</title></line>
          ))}
          {g.nodes.map(n => (
            <g key={n.pid} data-node={n.pid}>
              <circle cx={n.x} cy={n.y} r={5} fill="var(--dsw-alias-bg-layer-1)" stroke="var(--dsw-alias-label-primary)" />
              <text x={n.x + 7} y={n.y - 6} fontSize="10" fill="var(--dsw-alias-label-primary)">{n.label.length > 18 ? `${n.label.slice(0, 17)}…` : n.label}</text>
              <title>{`${n.pid} ${n.title}`}</title>
            </g>
          ))}
        </svg>
      </div>
      {g.hidden > 0 && <span className={css.muted}>{t('lin.hidden', { n: g.hidden })}</span>}
      {sel !== undefined && <EdgeDetail e={sel} title={title} openEvidence={openEvidence} t={t} />}
      <section className={css.block}>
        <div className={css.blockTitle}>{t('lin.edges')}</div>
        <ul className={css.list}>
          {lineage.edges.filter(e => e.kind !== 'related').map(e => (
            <li key={e.id}>
              <button type="button" className={css.linkButton} onClick={() => { setSelected(e.id) }}>
                {title(e.src)} <Tag tone="info">{t(`lin.kind.${e.kind}` as ResearchKey)}</Tag> {title(e.dst)}
              </button>
              {e.condition !== undefined && e.condition !== '' && <span className={css.muted}> · {e.condition}</span>}
            </li>
          ))}
        </ul>
        {lineage.edges.some(e => e.kind === 'related') && <span className={css.muted}>{t('lin.related', { n: lineage.edges.filter(e => e.kind === 'related').length })}</span>}
      </section>
    </section>
  )
}

/** Tag tone of the core list's confirmation status. */
export function coreTone(status: string): 'success' | 'warning' {
  return status === 'confirmed' ? 'success' : 'warning'
}

/**
 * Core-paper tab.
 * @param props - core file, evidence navigation and copy.
 * @returns the panel.
 */
export function CorePanel({ core, openEvidence, t }: { core: CoreFile | undefined; openEvidence: (id: string) => void; t: T }) {
  if (core === undefined) return <section className={css.panel} data-core-panel><p className={css.muted}>{t('core.none')}</p></section>
  const kept = core.papers.filter(p => p.state !== 'removed')
  const removed = core.papers.filter(p => p.state === 'removed')
  return (
    <section className={css.panel} data-core-panel>
      <header className={css.panelHead}>
        <span className={css.panelTitle}>{t('core.title')}</span>
        <span className={css.spacer} />
        <Tag tone={coreTone(core.status)}>{t(core.status === 'confirmed' ? 'core.confirmed' : 'core.proposed')}</Tag>
      </header>
      <span className={css.muted}>{t('core.rule')}</span>
      <ul className={css.list}>
        {kept.map(p => (
          <li key={p.pid} data-core-paper={p.pid} data-state={p.state}>
            <div>
              <span className={css.title}>{p.title}</span>
              <span className={css.muted}> · {p.pid}{p.year !== undefined && p.year !== null ? ` · ${p.year}` : ''}{p.family !== undefined && p.family !== '' ? ` · ${p.family}` : ''}</span>
              {p.by === 'researcher' && <> <Tag tone="info">{t('core.by.researcher')}</Tag></>}
            </div>
            {p.roles.map((r, i) => (
              <div key={i} data-role={r.role}>
                <Tag tone="outline">{r.label ?? t(`core.role.${r.role}` as ResearchKey)}</Tag> <span>{r.basis.text}</span>
                {(r.basis.evidence ?? []).map(id => <button key={id} type="button" className={css.chip} data-evidence={id} onClick={() => { openEvidence(id) }}>{id}</button>)}
              </div>
            ))}
            {p.relevance !== undefined && <span className={css.muted}>{t('core.relevance', { score: p.relevance.score.toFixed(2), reqs: (p.relevance.requirements ?? []).join('、') || '—' })}</span>}
          </li>
        ))}
      </ul>
      {removed.length > 0 && (
        <section className={css.block}>
          <div className={css.blockTitle}>{t('core.removed')}</div>
          <ul className={css.list}>{removed.map(p => <li key={p.pid} className={css.muted}>{p.title}{p.reason !== undefined && p.reason !== '' ? ` · ${p.reason}` : ''}</li>)}</ul>
        </section>
      )}
      {(core.filtered ?? []).length > 0 && (
        <section className={css.block}>
          <div className={css.blockTitle}>{t('core.filtered')}</div>
          <ul className={css.list}>{(core.filtered ?? []).map(p => <li key={p.pid} className={css.muted}>{p.title} · {p.reason ?? ''}</li>)}</ul>
        </section>
      )}
    </section>
  )
}

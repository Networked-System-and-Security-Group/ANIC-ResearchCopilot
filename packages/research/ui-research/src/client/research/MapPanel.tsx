/**
 * Research map for the research sidebar tab: next-step suggestions, object
 * counts, and the research loop as a layered graph — question card → gaps and
 * open conflicts → ideas → experiments → feedback (what each experiment
 * strengthened, weakened or overturned) — drawn from `.rc/map.json`.
 * Experiment nodes and refs open the experiment board; idea nodes and refs
 * open the idea board; the question card opens its tab.
 */
import { Tag } from '@deepseek-ai/dsh-client-ui-primitives'
import type { ResearchKey } from '../locales.ts'
import { effectTone, ideaTone, type MapFile } from './data.ts'
import css from './Research.module.css'

type T = (key: ResearchKey, params?: Record<string, string | number>) => string

/** Most nodes drawn per column. */
export const MAX_COLUMN = 16

const COL_X = [8, 228, 448, 668, 888]

/**
 * Clip a node label to the width of its box (11px text: about 11px per CJK character, 6.2px otherwise).
 * @param text - label.
 * @param budget - available width in px.
 * @returns the label, ending with "…" when clipped.
 */
export function clipLabel(text: string, budget: number): string {
  let used = 0
  let out = ''
  for (const ch of text) {
    const w = (ch.codePointAt(0) ?? 0) >= 0x2e80 ? 11 : 6.2
    if (used + w > budget - 8) return `${out}…`
    used += w
    out += ch
  }
  return out
}
const NODE_W = 196
const NODE_H = 30
const GAP_Y = 10

/** A positioned node of the layered graph. */
export interface MapNode {
  readonly id: string
  readonly label: string
  readonly column: Column
  readonly x: number
  readonly y: number
  readonly tone: string
  /** Where a gap comes from (matrix / conflicts / limitations / relations). */
  readonly origin?: string
}

/** Column of a node: question card, gaps / conflicts, ideas, experiments, feedback. */
export type Column = 0 | 1 | 2 | 3 | 4

/** Lay out the loop in five columns; edges keep only drawn nodes and run forward. */
export function layout(map: MapFile): { nodes: MapNode[]; edges: { from: MapNode; to: MapNode; kind: string }[]; height: number; hidden: number } {
  const cols: { id: string; label: string; tone: string }[][] = [
    (map.nodes.qcards ?? []).map(q => ({ id: q.id, label: q.label, tone: q.status === 'confirmed' ? 'success' : 'neutral' })),
    [...map.nodes.gaps.map(g => ({ id: g.id, label: g.label, tone: 'neutral', ...g.origin !== undefined ? { origin: g.origin } : {} })),
      ...map.nodes.conflicts.map(c => ({ id: c.id, label: c.label, tone: 'warning' }))],
    map.nodes.ideas.map(i => ({ id: i.id, label: i.label, tone: ideaTone(i.status) })),
    map.nodes.experiments.map(x => ({ id: x.id, label: x.label, tone: 'info' })),
    (map.nodes.feedback ?? []).map(f => ({ id: f.id, label: f.label, tone: effectTone(f.effect) })),
  ]
  const linked = new Set(map.edges.flatMap(e => [e.from, e.to]))
  let hidden = 0
  const nodes: MapNode[] = []
  cols.forEach((col, c) => {
    // linked nodes first, so the drawn edges survive the cap
    const sorted = [...col].sort((a, b) => Number(linked.has(b.id)) - Number(linked.has(a.id)))
    hidden += Math.max(0, sorted.length - MAX_COLUMN)
    sorted.slice(0, MAX_COLUMN).forEach((n, k) => {
      nodes.push({ ...n, column: c as Column, x: COL_X[c] as number, y: 8 + k * (NODE_H + GAP_Y) })
    })
  })
  const by = new Map(nodes.map(n => [n.id, n]))
  const edges = map.edges.flatMap(e => {
    const from = by.get(e.from)
    const to = by.get(e.to)
    return from !== undefined && to !== undefined && from.column < to.column ? [{ from, to, kind: e.kind }] : []
  })
  const rows = Math.max(1, ...[0, 1, 2, 3, 4].map(c => nodes.filter(n => n.column === c).length))
  return { nodes, edges, height: 16 + rows * (NODE_H + GAP_Y), hidden }
}

/** The research map. */
export function MapPanel({ map, openIdeas, openExperiment, openQcard, t }: {
  map: MapFile | undefined
  openIdeas: () => void
  openExperiment: (id: string) => void
  /** Open a research question card tab. */
  openQcard?: (id: string) => void
  t: T
}) {
  if (map === undefined) {
    return <section className={css.panel} data-map-panel><p className={css.muted}>{t('rc.map.none')}</p></section>
  }
  const open = (id: string) => {
    if (id.startsWith('X-')) openExperiment(id)
    else if (id.startsWith('I-')) openIdeas()
    else if (id.startsWith('FB-')) {
      const x = (map.nodes.feedback ?? []).find(f => f.id === id)?.experiment
      if (x !== undefined && x !== '') openExperiment(x)
    } else if (id.startsWith('Q-') && openQcard !== undefined) openQcard(id)
  }
  const g = layout(map)
  const counts = map.counts
  const num = (k: string) => (typeof counts[k] === 'number' ? counts[k] as number : 0)
  return (
    <section className={css.panel} data-map-panel>
      <header className={css.panelHead}>
        <div className={css.panelTitle}>{t('rc.map.title')}</div>
        <div className={css.chips}>
          {(['sources', 'included', 'gaps', 'open_conflicts', 'ideas', 'experiments', 'feedback', 'answers', 'chains'] as const).map(k => (
            <Tag key={k} tone="quiet">{t(`rc.map.count.${k}`, { count: num(k) })}</Tag>
          ))}
        </div>
      </header>
      <div className={css.block} data-map-suggestions>
        <div className={css.blockTitle}>{t('rc.map.next')}</div>
        {map.suggestions.length === 0 ? <p className={css.muted}>{t('rc.map.nothing')}</p> : (
          <ul className={css.list}>
            {map.suggestions.map(s => (
              <li key={s.signal} data-signal={s.signal} className={css.sentence}>
                <span className={css.evidenceRow}><Tag tone="info">{t(`mode.${modeKey(s.mode)}.title` as ResearchKey)}</Tag><span>{s.text}</span></span>
                {s.refs.length > 0 && (
                  <span className={css.chips}>
                    {s.refs.map(r => (r.startsWith('X-') || r.startsWith('I-')
                      ? <button key={r} type="button" className={css.chip} onClick={() => { open(r) }}>{r}</button>
                      : <Tag key={r} tone="neutral">{r}</Tag>))}
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
      <div className={css.block} data-map-graph>
        <div className={css.blockTitle}>{t('rc.map.graph')}</div>
        {g.nodes.length === 0 ? <p className={css.muted}>{t('rc.map.empty')}</p> : (
          <div className={css.scrollX}>
            <svg width={COL_X[4] as number + NODE_W + 8} height={g.height} role="img" aria-label={t('rc.map.graph')}>
              {[t('rc.map.col.qcard'), t('rc.map.col.gaps'), t('rc.map.col.ideas'), t('rc.map.col.experiments'), t('rc.map.col.feedback')].map((h, c) => (
                <text key={h} x={COL_X[c] as number} y={g.height - 2} fontSize="10" fill="currentColor" opacity="0.6">{h}</text>
              ))}
              {g.edges.map((e, k) => (
                <line key={k} x1={e.from.x + NODE_W} y1={e.from.y + NODE_H / 2} x2={e.to.x} y2={e.to.y + NODE_H / 2}
                  stroke="currentColor" strokeOpacity="0.35" data-edge={e.kind} />
              ))}
              {g.nodes.map(n => (
                <g key={n.id} data-node={n.id} data-tone={n.tone} data-origin={n.origin} transform={`translate(${n.x},${n.y})`}
                  style={{ cursor: n.column !== 1 ? 'pointer' : 'default' }} onClick={() => { open(n.id) }}>
                  <rect width={NODE_W} height={NODE_H} rx="6" fill="none" stroke="currentColor" strokeOpacity="0.4"
                    strokeDasharray={n.origin === 'relations' ? '4 2' : undefined} />
                  <text x="8" y="19" fontSize="11" fill="currentColor">{clipLabel(`${n.id} ${n.label}`, NODE_W - (n.origin === 'relations' ? 56 : 16))}</text>
                  {n.origin === 'relations' && <text x={NODE_W - 6} y="19" fontSize="9" textAnchor="end" fill="currentColor" opacity="0.6">{t('rc.map.origin.relations')}</text>}
                  <title>{`${n.id} ${n.label}${n.origin !== undefined ? ` · ${t(`rc.map.origin.${n.origin}` as ResearchKey)}` : ''}`}</title>
                </g>
              ))}
            </svg>
          </div>
        )}
        {g.hidden > 0 && <span className={css.muted}>{t('rc.map.hidden', { count: g.hidden })}</span>}
      </div>
    </section>
  )
}

function modeKey(mode: string): 'chat' | 'research' | 'experiment' | 'idea' {
  return mode === 'research' || mode === 'experiment' || mode === 'idea' ? mode : 'chat'
}

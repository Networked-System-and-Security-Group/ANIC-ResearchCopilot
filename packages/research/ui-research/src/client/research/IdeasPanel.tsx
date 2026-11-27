/**
 * Idea board for the research sidebar tab: the tournament ranking, then one
 * card per idea with its lifecycle status, insight, hypotheses, minimal
 * experiment, novelty verdict with the nearest works, open review issues,
 * and experiment verdicts. Killed ideas stay listed with their reason.
 */
import { Tag } from '@deepseek-ai/dsh-client-ui-primitives'
import type { ResearchKey } from '../locales.ts'
import { fmtNum, ideaTone, noveltyTone, type ContrastFile, type IdeaReviewFile, type IdeaRow } from './data.ts'
import type { RcResource } from './resource.ts'
import css from './Research.module.css'

type T = (key: ResearchKey, params?: Record<string, string | number>) => string

type IdeasValue = Extract<RcResource, { kind: 'ideas' }>

const STATUS_ORDER = ['selected', 'testing', 'supported', 'refuted', 'insufficient', 'reviewed', 'draft', 'killed']
const STATUSES: ReadonlySet<string> = new Set(STATUS_ORDER)
const NOVELTY = new Set(['novel', 'incremental', 'done', 'needs_check', 'unchecked'])
const LENSES = new Set(['gap_filling', 'conflict_explaining', 'cross_domain', 'assumption_inversion', 'failure_analysis', 'complement_combining'])
const VERDICTS = new Set(['supported', 'refuted', 'insufficient', 'untested'])

/** Localized label of a known value, the raw value otherwise. */
function label(t: T, prefix: string, value: string, known: ReadonlySet<string>): string {
  return known.has(value) ? t(`${prefix}${value}` as ResearchKey) : value
}

/** Ideas in board order: ranked first (by rank), then by lifecycle status, killed last. */
export function boardOrder(ideas: readonly IdeaRow[], order: readonly string[]): IdeaRow[] {
  const pos = new Map(order.map((id, k) => [id, k]))
  return [...ideas].sort((a, b) => {
    if (a.status === 'killed' || b.status === 'killed') return (a.status === 'killed' ? 1 : 0) - (b.status === 'killed' ? 1 : 0) || a.id.localeCompare(b.id)
    const pa = pos.get(a.id) ?? Number.MAX_SAFE_INTEGER
    const pb = pos.get(b.id) ?? Number.MAX_SAFE_INTEGER
    return pa - pb || STATUS_ORDER.indexOf(a.status) - STATUS_ORDER.indexOf(b.status) || a.id.localeCompare(b.id)
  })
}

/** The idea board. */
export function IdeasPanel({ value, openExperiment, openNovelty, t }: { value: IdeasValue; openExperiment: (id: string) => void; openNovelty?: (id: string) => void; t: T }) {
  const counts: Record<string, number> = {}
  for (const i of value.ideas) counts[i.status] = (counts[i.status] ?? 0) + 1
  const ranking = value.ranking
  return (
    <section className={css.panel} data-ideas-panel>
      <header className={css.panelHead}>
        <div className={css.panelTitle}>{t('rc.ideas.title', { count: value.ideas.length })}</div>
        <div className={css.chips}>
          {STATUS_ORDER.filter(s => (counts[s] ?? 0) > 0).map(s => (
            <Tag key={s} tone={ideaTone(s)}>{t('rc.ideas.statusCount', { status: label(t, 'rc.idea.status.', s, STATUSES), count: counts[s] ?? 0 })}</Tag>
          ))}
        </div>
      </header>
      {value.ideas.length === 0 && <p className={css.muted}>{t('rc.ideas.none')}</p>}
      {ranking !== undefined && ranking.table.length > 0 && (
        <div className={css.block} data-ideas-ranking>
          <div className={css.blockTitle}>{t('rc.ideas.ranking')}</div>
          <table className={css.table}>
            <thead><tr><th>#</th><th>{t('rc.ideas.idea')}</th><th>{t('rc.ideas.points')}</th><th>{t('rc.ideas.record')}</th><th>{t('rc.ideas.rubric')}</th></tr></thead>
            <tbody>
              {ranking.table.map((r, k) => (
                <tr key={r.id} data-rank={r.id}>
                  <td>{k + 1}</td>
                  <td><span className={css.refN}>{r.id}</span> {r.title}</td>
                  <td>{fmtNum(r.points)}</td>
                  <td>{t('rc.ideas.wtl', { w: r.wins, t: r.ties, l: r.losses })}</td>
                  <td>{fmtNum(r.rubric?.mean)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {(ranking.position_disagreements ?? 0) > 0 && (
            <span className={css.muted}>{t('rc.ideas.disagreements', { count: ranking.position_disagreements ?? 0, total: (ranking.matches ?? []).length })}</span>
          )}
        </div>
      )}
      {boardOrder(value.ideas, ranking?.order ?? []).map(i => (
        <IdeaCard key={i.id} idea={i} contrast={value.contrasts[i.id]} review={value.reviews[i.id]} openExperiment={openExperiment} openNovelty={openNovelty} t={t} />
      ))}
    </section>
  )
}

/** Dot tone of a trial result. */
export function trialTone(result: string): string {
  return result === 'supported' ? 'success' : result === 'refuted' ? 'danger' : result === 'insufficient' ? 'warning' : 'neutral'
}

function IdeaCard({ idea, contrast, review, openExperiment, openNovelty, t }: {
  idea: IdeaRow
  contrast: ContrastFile | undefined
  review: IdeaReviewFile | undefined
  openExperiment: (id: string) => void
  openNovelty?: ((id: string) => void) | undefined
  t: T
}) {
  const p = idea.plan
  const nov = p.novelty?.verdict ?? contrast?.verdict
  const open = (review?.issues ?? []).filter(x => !x.resolved && x.mapped !== false && x.severity !== 'low')
  const problems = (p.check?.problems ?? []).filter(x => x.severity === 'high')
  const me = p.minimal_experiment
  return (
    <div className={css.block} data-idea={idea.id} data-status={idea.status}>
      <div className={css.evidenceRow}>
        <span className={css.refN}>{idea.id}</span>
        <span className={css.blockTitle}>{idea.title}</span>
        <Tag tone={ideaTone(idea.status)}>{label(t, 'rc.idea.status.', idea.status, STATUSES)}</Tag>
        {nov !== undefined && <Tag tone={noveltyTone(nov)}>{t('rc.ideas.novelty', { verdict: label(t, 'rc.idea.novelty.', nov, NOVELTY) })}</Tag>}
        {p.first_judgement !== undefined && <Tag tone="info">{t(`idea.first.${p.first_judgement.judgement}` as ResearchKey)}</Tag>}
        {p.trial?.result !== undefined && (
          <button type="button" className={css.chip} data-idea-trial={p.trial.result} disabled={(p.trial.experiment ?? '') === ''}
            onClick={() => { if ((p.trial?.experiment ?? '') !== '') openExperiment(p.trial?.experiment ?? '') }}>
            <span className={css.dot} data-tone={trialTone(p.trial.result)} />{t(`idea.trial.${p.trial.result}` as ResearchKey)}
          </button>
        )}
        {contrast !== undefined && openNovelty !== undefined && (
          <button type="button" className={css.chip} data-open-novelty={idea.id} onClick={() => { openNovelty(idea.id) }}>{t('idea.novelty.open')}</button>
        )}
        {p.check?.ok === false && <Tag tone="danger">{t('rc.ideas.checkFailed', { count: problems.length })}</Tag>}
        {(p.lenses ?? []).map(l => <Tag key={l} tone="quiet">{label(t, 'rc.idea.lens.', l, LENSES)}</Tag>)}
      </div>
      {idea.status === 'killed' && idea.kill_reason !== undefined && idea.kill_reason !== '' && (
        <span className={css.muted}>{t('rc.ideas.killed', { reason: idea.kill_reason })}</span>
      )}
      {p.insight !== undefined && p.insight !== '' && <p className={css.prose}>{p.insight}</p>}
      {(idea.source_gaps ?? []).length > 0 && <div className={css.chips}>{(idea.source_gaps ?? []).map(g => <Tag key={g} tone="neutral">{g}</Tag>)}</div>}
      {(p.hypotheses ?? []).length > 0 && (
        <ul className={css.list}>
          {(p.hypotheses ?? []).map((h, k) => (
            <li key={k}>{`H${k + 1} ${h.statement ?? ''}`}{h.falsify !== undefined && h.falsify !== '' && <span className={css.muted}>{` — ${t('rc.exp.falsify', { text: h.falsify })}`}</span>}</li>
          ))}
        </ul>
      )}
      {me !== undefined && (me.data ?? '') !== '' && (
        <span className={css.muted}>{t('rc.ideas.minimal', { data: me.data ?? '', baselines: (me.baselines ?? []).join('、'), metrics: (me.metrics ?? []).join('、'), cost: me.cost ?? '' })}</span>
      )}
      {(p.novelty?.claims ?? []).length > 0 && (
        <div className={css.chips}>
          {(p.novelty?.claims ?? []).map(c => (
            <Tag key={c.claim} tone={noveltyTone(c.status)}>{`${c.claim} · ${label(t, 'rc.idea.novelty.', c.status, NOVELTY)}`}</Tag>
          ))}
        </div>
      )}
      {contrast !== undefined && contrast.neighbours.length > 0 && (
        <span className={css.muted}>
          {t('rc.ideas.neighbours', {
            list: contrast.neighbours.map(n => `${n.title}${n.year !== undefined && n.year !== null ? `（${n.year}）` : ''}`).join('；'),
            verified: contrast.quotes?.verified ?? 0, total: contrast.quotes?.total ?? 0,
          })}
        </span>
      )}
      {open.length > 0 && (
        <ul className={css.list} data-idea-issues>
          {open.map((x, k) => <li key={k}><Tag tone={x.severity === 'high' ? 'danger' : 'warning'}>{x.field}</Tag> {x.issue}</li>)}
        </ul>
      )}
      {((p.experiments ?? []).length > 0 || (p.tests ?? []).length > 0) && (
        <div className={css.chips}>
          {(p.experiments ?? []).map(x => (
            <button key={x} type="button" className={css.chip} onClick={() => { openExperiment(x) }}>{t('rc.link.experiment', { id: x })}</button>
          ))}
          {(p.tests ?? []).map(x => <Tag key={`${x.experiment}:${x.hypothesis}`} tone={ideaTone(x.verdict)}>{`${x.hypothesis} · ${label(t, 'rc.exp.verdict.', x.verdict, VERDICTS)}`}</Tag>)}
        </div>
      )}
    </div>
  )
}

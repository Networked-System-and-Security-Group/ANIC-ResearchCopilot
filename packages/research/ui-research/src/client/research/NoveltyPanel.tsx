/**
 * Novelty check of one idea (overall plan §3.5.3; implementation plan C6b): the right-sidebar `novelty`
 * tab — the search scope (routes, queries, papers seen), the nearest works with the routes that found
 * them, the per-dimension contrast with the original quotes, the novelty claims, and the researcher's
 * first-of-its-kind judgement. The program only says "not found among the retrieved works".
 */
import { Tag } from '@deepseek-ai/dsh-client-ui-primitives'
import type { ResearchKey } from '../locales.ts'
import { noveltyTone, type ContrastFile, type IdeaRow } from './data.ts'
import css from './Research.module.css'

type T = (key: ResearchKey, params?: Record<string, string | number>) => string

export const NOVELTY_ROUTES = ['corpus_keywords', 'api_keywords', 'citation_neighbours', 'semantic'] as const

/**
 * Novelty tab.
 * @param props - the idea id, its contrast file and plan, and copy.
 * @returns the panel.
 */
export function NoveltyPanel({ id, contrast, idea, t }: { id: string; contrast: ContrastFile | undefined; idea?: IdeaRow | undefined; t: T }) {
  if (contrast === undefined) return <section className={css.panel} data-novelty-panel={id}><p className={css.muted}>{t('nov.none')}</p></section>
  const first = idea?.plan.first_judgement
  return (
    <section className={css.panel} data-novelty-panel={id}>
      <header className={css.panelHead}>
        <span className={css.panelTitle}>{t('nov.title', { id })}</span>
        <Tag tone={noveltyTone(contrast.verdict)}>{t(`rc.idea.novelty.${contrast.verdict}` as ResearchKey)}</Tag>
        {first !== undefined && <Tag tone="info">{t(`idea.first.${first.judgement}` as ResearchKey)}</Tag>}
      </header>
      <span className={css.muted}>{t('nov.rule')}</span>
      {contrast.scope !== undefined && (
        <section className={css.block} data-novelty-scope>
          <div className={css.blockTitle}>{t('nov.scope')}</div>
          <div className={css.chips}>
            {NOVELTY_ROUTES.map(r => <Tag key={r} tone="outline">{`${t(`nov.route.${r}` as ResearchKey)} ${contrast.scope?.routes?.[r] ?? 0}`}</Tag>)}
          </div>
          {contrast.scope.text !== undefined && <span className={css.muted}>{contrast.scope.text}</span>}
          {(contrast.scope.queries ?? []).length > 0 && <span className={css.muted}>{t('nov.queries', { q: (contrast.scope.queries ?? []).join('；') })}</span>}
        </section>
      )}
      <section className={css.block}>
        <div className={css.blockTitle}>{t('nov.nearest')}</div>
        <ul className={css.list}>
          {contrast.neighbours.map(n => (
            <li key={n.ref} data-neighbour={n.ref}>
              <span className={css.title}>{n.ref} {n.title}</span>{n.year !== undefined && n.year !== null ? `（${n.year}）` : ''}
              {(n.routes ?? []).map(r => <Tag key={r} tone="quiet">{t(`nov.route.${r}` as ResearchKey)}</Tag>)}
              {n.rows.length > 0 && (
                <table className={css.table}>
                  <tbody>
                    {n.rows.map((r, k) => (
                      <tr key={k} data-dim={r.dim} data-quote-ok={r.quote_ok === true ? '' : undefined}>
                        <td>{t(`nov.dim.${r.dim}` as ResearchKey)}</td>
                        <td>{r.ours ?? ''}</td>
                        <td>{r.theirs ?? ''}{r.quote !== undefined && r.quote !== '' && <div className={css.muted}>“{r.quote}”{r.quote_ok === true ? '' : ` · ${t('nov.quote.unverified')}`}</div>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </li>
          ))}
        </ul>
      </section>
      {(contrast.claims ?? []).length > 0 && (
        <section className={css.block}>
          <div className={css.blockTitle}>{t('nov.claims')}</div>
          <ul className={css.list}>{(contrast.claims ?? []).map(c => <li key={c.claim}><Tag tone={noveltyTone(c.status)}>{t(`rc.idea.novelty.${c.status}` as ResearchKey)}</Tag> {c.claim}</li>)}</ul>
        </section>
      )}
      {first !== undefined
        ? <span className={css.muted} data-first-judgement>{t('nov.first.recorded', { decision: first.decision ?? '', reason: first.reason ?? '' })}</span>
        : <span className={css.muted}>{t('nov.first.pending')}</span>}
    </section>
  )
}

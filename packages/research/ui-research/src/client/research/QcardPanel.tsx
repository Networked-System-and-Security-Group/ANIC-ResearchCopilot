/**
 * Research question card (overall plan §3.5.1): the right-sidebar tab, the turn-tail line shown when a
 * Turn updated the card, and the short summary used by the overview and the Chat mode page.
 */
import { Button, Tag } from '@deepseek-ai/dsh-client-ui-primitives'
import type { ResearchKey } from '../locales.ts'
import { rcAddress } from './resource.ts'
import css from './Research.module.css'

type T = (key: ResearchKey, params?: Record<string, string | number>) => string

/** A research question card as research-core stores it (`brief/qcards.jsonl`). */
export interface QcardView {
  readonly id: string
  readonly object?: string
  readonly question?: string
  readonly scope?: string
  readonly criteria?: string
  readonly nearest?: readonly { readonly ref?: string; readonly title?: string; readonly difference?: string }[]
  readonly open_points?: readonly string[]
  readonly status?: string
  readonly history?: readonly { readonly at?: string; readonly changed?: readonly string[]; readonly note?: string }[]
  /** From the program's completeness check (rc_qcard_* results, overview block). */
  readonly complete?: boolean
  readonly missing?: readonly string[]
}

export const QCARD_FIELDS = ['object', 'question', 'scope', 'criteria'] as const

/** Missing parts computed like research-core when the record has no check result. */
export function qcardMissing(c: QcardView): string[] {
  if (c.missing !== undefined) return [...c.missing]
  const out: string[] = QCARD_FIELDS.filter(k => (c[k] ?? '') === '')
  if (!(c.nearest ?? []).some(n => (n.ref ?? '') !== '' && (n.difference ?? '') !== '')) out.push('nearest')
  return out
}

/** The card from an rc_qcard_get / rc_qcard_update result. */
export function qcardOf(value: Record<string, unknown>): QcardView | undefined {
  const card = value['card']
  if (typeof card !== 'object' || card === null) return undefined
  const c = card as Record<string, unknown>
  if (typeof c['id'] !== 'string' || !c['id'].startsWith('Q-')) return undefined
  const missing = Array.isArray(value['missing']) ? value['missing'].filter((x): x is string => typeof x === 'string') : undefined
  return { ...(c as unknown as QcardView), ...value['complete'] === true || value['complete'] === false ? { complete: value['complete'] } : {},
    ...missing !== undefined ? { missing } : {} }
}

function StatusTag({ c, t }: { c: QcardView; t: T }) {
  if (c.status === 'confirmed') return <Tag tone="success">{t('qc.status.confirmed')}</Tag>
  const missing = qcardMissing(c)
  return missing.length === 0 ? <Tag tone="info">{t('qc.status.complete')}</Tag> : <Tag tone="warning">{t('qc.status.draft')}</Tag>
}

/** Field rows and closest works; shared by the tab and the summaries. */
export function QcardFields({ c, t, compact = false }: { c: QcardView; t: T; compact?: boolean }) {
  const missing = qcardMissing(c)
  return (
    <div className={css.list}>
      {QCARD_FIELDS.map(k => (
        <div key={k} data-qcard-field={k}>
          <span className={css.muted}>{t(`ov.qcard.${k}` as ResearchKey)}：</span>
          {(c[k] ?? '') !== '' ? c[k] : <span className={css.question}>{t('qc.missing')}</span>}
        </div>
      ))}
      {!compact && (
        <div>
          <span className={css.muted}>{t('qc.nearest')}：</span>
          {(c.nearest ?? []).length === 0 ? <span className={css.question}>{t('qc.missing')}</span> : (
            <ul className={css.list}>
              {(c.nearest ?? []).map((n, i) => <li key={i}><span className={css.title}>{n.title ?? n.ref}</span>{n.ref !== undefined && n.ref !== '' ? ` · ${n.ref}` : ''}{n.difference !== undefined && n.difference !== '' ? <div className={css.muted}>{t('qc.difference', { text: n.difference })}</div> : null}</li>)}
            </ul>
          )}
        </div>
      )}
      {compact && missing.length > 0 && <span className={css.muted}>{t('qc.missing.list', { fields: missing.map(m => t(m === 'nearest' ? 'qc.nearest' : `ov.qcard.${m}` as ResearchKey)).join('、') })}</span>}
    </div>
  )
}

/**
 * Question card tab.
 * @param props - card and copy.
 * @returns the panel.
 */
export function QcardPanel({ card, t }: { card: QcardView; t: T }) {
  return (
    <div className={css.panel} data-research-qcard={card.id}>
      <header className={css.panelHead}>
        <span className={css.panelTitle}>{t('ov.qcard')} · {card.id}</span>
        <span className={css.spacer} />
        <StatusTag c={card} t={t} />
      </header>
      <QcardFields c={card} t={t} />
      {(card.open_points ?? []).length > 0 && (
        <section className={css.block}>
          <div className={css.blockTitle}>{t('qc.open')}</div>
          <ul className={css.list}>{(card.open_points ?? []).map((p, i) => <li key={i}>{p}</li>)}</ul>
        </section>
      )}
      {(card.history ?? []).length > 0 && (
        <section className={css.block}>
          <div className={css.blockTitle}>{t('qc.history')}</div>
          <ul className={css.list}>
            {[...(card.history ?? [])].reverse().map((h, i) => (
              <li key={i} className={css.muted}>{h.at ?? ''} · {(h.changed ?? []).map(k => t(k === 'nearest' ? 'qc.nearest' : k === 'open_points' ? 'qc.open' : k === 'status' ? 'qc.status' : `ov.qcard.${k}` as ResearchKey)).join('、')}{h.note !== undefined && h.note !== '' ? ` · ${h.note}` : ''}</li>
            ))}
          </ul>
        </section>
      )}
    </div>
  )
}

/** Turn-tail line: the card a Turn created or revised, with what is still missing. */
export function QcardLine({ card, workspace, openResource, t }: { card: QcardView; workspace: string; openResource: (address: string) => void; t: T }) {
  const missing = qcardMissing(card)
  return (
    <div className={css.card} data-qcard-line={card.id}>
      <header className={css.head}>
        <span className={css.title}>{t('qc.updated', { id: card.id })}</span>
        <StatusTag c={card} t={t} />
        <span className={css.spacer} />
        <Button size="sm" variant="ghost" onClick={() => { openResource(rcAddress({ kind: 'qcard', workspace, id: card.id })) }}>{t('qc.open.card')}</Button>
      </header>
      {card.question !== undefined && card.question !== '' && <span>{card.question}</span>}
      {missing.length > 0 && card.status !== 'confirmed' && (
        <span className={css.muted}>{t('qc.missing.list', { fields: missing.map(m => t(m === 'nearest' ? 'qc.nearest' : `ov.qcard.${m}` as ResearchKey)).join('、') })}</span>
      )}
    </div>
  )
}

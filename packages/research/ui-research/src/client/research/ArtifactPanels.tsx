/**
 * Deep Research artifact panels for the research sidebar tab: the survey's
 * sentence-level provenance, the outline with requirement coverage and
 * conformity, the comparison matrix with comparability labels, and the
 * conflict list. All are read-only views of workspace files.
 */
import { useState } from 'react'
import { Tag } from '@deepseek-ai/dsh-client-ui-primitives'
import type { ResearchKey } from '../locales.ts'
import { verdictTone, type ConflictView, type ConformityFile, type MatrixFile, type OutlineFile, type RequirementRow, type SurveyRecord } from './data.ts'
import { EvidenceChip } from './parts.tsx'
import css from './Research.module.css'
import { TrustLine } from './TrustPanel.tsx'

type T = (key: ResearchKey, params?: Record<string, string | number>) => string

const CONFORM_TONE: Record<string, 'success' | 'warning' | 'danger'> = { satisfied: 'success', partial: 'warning', unsatisfied: 'danger' }
const REQUIREMENT_KINDS: ReadonlySet<string> = new Set(['hard', 'focus', 'soft', 'exclude'])
const CONFLICT_STATUSES: ReadonlySet<string> = new Set(['open', 'resolved'])

/** Survey provenance: sections with verdict-colored sentences; a click shows the cited evidence. */
export function SurveyPanel({ survey, openEvidence, t }: { survey: SurveyRecord; openEvidence: (id: string) => void; t: T }) {
  const [open, setOpen] = useState<string | undefined>(undefined)
  const v = survey.verification
  const supported = (v.by_status['verified'] ?? 0) + (v.by_status['partial'] ?? 0)
  return (
    <section className={css.panel} data-survey-panel>
      <header className={css.panelHead}>
        <div className={css.panelTitle}>{survey.title || t('rc.survey.title')}</div>
        <div className={css.chips}>
          <Tag tone="info">{t('rc.survey.stage', { stage: survey.stage })}</Tag>
          <span className={css.muted}>{t('rc.tail.supported', { supported, factual: v.factual })}</span>
          {(v.removed ?? 0) > 0 && <Tag tone="warning">{t('rc.survey.removed', { count: v.removed ?? 0 })}</Tag>}
        </div>
        <span className={css.muted}>{t('rc.answer.legend')}</span>
        <TrustLine dims={survey.sections.flatMap(sec => (sec.results ?? []).map(r => r.checks?.dims))} scope={survey.scope} t={t} />
      </header>
      {survey.sections.map((sec, si) => (
        <div key={sec.id} className={css.block}>
          <div className={css.blockTitle}>{`${si + 1}. ${sec.heading}`}</div>
          <div className={css.prose}>
            {sec.sentences.map((s, k) => {
              const status = sec.results?.[k]?.status ?? 'n/a'
              const key = `${sec.id}:${k}`
              return (
                <span key={key}>
                  <button type="button" className={css.sentenceSpan} data-status={status} aria-expanded={open === key}
                    title={`S${si + 1}.${k + 1} · ${t(`rc.verdict.${status}` as ResearchKey)}`}
                    onClick={() => { setOpen(o => (o === key ? undefined : key)) }}>{s.text}</button>
                  {open === key && (
                    <span className={css.sentenceDetail} role="group">
                      <Tag tone={verdictTone(status)}>{`S${si + 1}.${k + 1} · ${t(`rc.verdict.${status}` as ResearchKey)}`}</Tag>
                      {s.evidence.length === 0
                        ? <span className={css.muted}>{t('rc.answer.noEvidence')}</span>
                        : s.evidence.map(id => {
                          const view = survey.evidence?.[id]
                          return (
                            <span key={id} className={css.evidenceRow}>
                              <EvidenceChip id={id} view={view} onOpen={openEvidence} t={t} />
                              {view !== undefined && view.quote !== '' && <span className={css.quote}>“{view.quote}”</span>}
                            </span>
                          )
                        })}
                    </span>
                  )}
                </span>
              )
            })}
          </div>
        </div>
      ))}
      {(survey.coverage_notes ?? []).length > 0 && (
        <div className={css.block}>
          <div className={css.blockTitle}>{t('rc.survey.coverage')}</div>
          <ul className={css.list}>{(survey.coverage_notes ?? []).map(n => <li key={n.pid}>{n.family}：{n.pid} — {n.note}</li>)}</ul>
        </div>
      )}
    </section>
  )
}

/** Outline sections with claims and evidence, plus requirement coverage and conformity. */
export function OutlinePanel({ outline, requirements, conformity, openEvidence, t }: {
  outline: OutlineFile | undefined
  requirements: readonly RequirementRow[]
  conformity: ConformityFile | undefined
  openEvidence: (id: string) => void
  t: T
}) {
  const conf = new Map((conformity?.items ?? []).map(i => [i.rq, i]))
  const sectionsOf = (rq: string) => (outline?.sections ?? []).filter(s => s.requirements.includes(rq)).map(s => s.id)
  return (
    <section className={css.panel} data-outline-panel>
      <header className={css.panelHead}>
        <div className={css.panelTitle}>{outline?.title || t('rc.outline.title')}</div>
        {outline?.draft === true && <Tag tone="warning">{t('rc.outline.draft')}</Tag>}
      </header>
      {outline === undefined ? <p className={css.muted}>{t('rc.outline.none')}</p> : outline.sections.map(sec => (
        <div key={sec.id} className={css.block} data-section={sec.id}>
          <div className={css.blockTitle}>{`${sec.id} · ${sec.heading}`}</div>
          {sec.requirements.length > 0 && <div className={css.chips}>{sec.requirements.map(r => <Tag key={r} tone="neutral">{r}</Tag>)}</div>}
          <ul className={css.list}>
            {sec.claims.map((c, i) => (
              <li key={i} className={css.sentence}>
                <span>{c.text}</span>
                <span className={css.chips}>{c.evidence.map(id => <EvidenceChip key={id} id={id} view={undefined} onOpen={openEvidence} t={t} />)}</span>
              </li>
            ))}
          </ul>
        </div>
      ))}
      <div className={css.block}>
        <div className={css.blockTitle}>{t('rc.outline.requirements')}</div>
        <table className={css.table}>
          <thead><tr><th>{t('rc.outline.rq')}</th><th>{t('rc.outline.sections')}</th><th>{t('rc.outline.status')}</th></tr></thead>
          <tbody>
            {requirements.map(r => {
              const c = conf.get(r.id)
              const secs = sectionsOf(r.id)
              return (
                <tr key={r.id} data-requirement={r.id}>
                  <td><span className={css.refN}>{r.id}</span> <Tag tone="quiet">{REQUIREMENT_KINDS.has(r.kind) ? t(`rc.outline.kind.${r.kind}` as ResearchKey) : r.kind}</Tag> {r.text}</td>
                  <td>{secs.length > 0 ? secs.join('、') : r.kind === 'exclude' ? '—' : <Tag tone="danger">{t('rc.outline.uncovered')}</Tag>}</td>
                  <td>{c === undefined ? '—' : (
                    <span className={css.evidenceRow}>
                      <Tag tone={CONFORM_TONE[c.status] ?? 'neutral'}>{t(`rc.conform.${c.status}` as ResearchKey)}</Tag>
                      {c.locations.length > 0 && <span className={css.muted}>{c.locations.join('、')}</span>}
                      {c.note !== undefined && c.note !== '' && <span className={css.muted}>{c.note}</span>}
                    </span>
                  )}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}

/** Comparison matrix: one column per comparability key; cells open their evidence. */
export function MatrixPanel({ matrix, openEvidence, t }: { matrix: MatrixFile; openEvidence: (id: string) => void; t: T }) {
  const cols = matrix.columns.slice(0, 12)
  return (
    <section className={css.panel} data-matrix-panel>
      <header className={css.panelHead}>
        <div className={css.panelTitle}>{t('rc.matrix.title')}</div>
        <span className={css.muted}>{t('rc.matrix.legend')}</span>
      </header>
      {cols.length === 0 ? <p className={css.muted}>{t('rc.matrix.empty')}</p> : (
        <div className={css.scrollX}>
          <table className={css.table}>
            <thead>
              <tr>
                <th>{t('rc.matrix.method')}</th>
                {cols.map(c => (
                  <th key={c.id} data-comparable={c.comparable === false ? 'no' : undefined}
                    title={c.comparable === false ? t('rc.matrix.settings') : undefined}>
                    {c.dataset}<br /><span className={css.muted}>{c.metric}{c.split ? ` · ${c.split}` : ''}{c.comparable === false ? ' ⚠' : ''}</span>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {matrix.rows.map(r => {
                const by = new Map(r.cells.map(c => [c.col, c]))
                return (
                  <tr key={`${r.method}:${r.pid}`} data-subject={r.subject}>
                    <td>{r.method}<br /><span className={css.muted}>{[r.family, r.pid].filter(Boolean).join(' · ')}</span></td>
                    {cols.map(c => {
                      const cell = by.get(c.id)
                      return (
                        <td key={c.id}>
                          {cell === undefined ? '—' : (
                            <button type="button" className={css.chip} title={cell.setting || undefined}
                              onClick={() => { const id = cell.evidence[0]; if (id !== undefined) openEvidence(id) }}>
                              {cell.raw ?? String(cell.value)}
                            </button>
                          )}
                        </td>
                      )
                    })}
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

/** Conflicts: both sides with quotes, the comparability key, and the cause. */
export function ConflictsPanel({ conflicts, openEvidence, t }: { conflicts: readonly ConflictView[]; openEvidence: (id: string) => void; t: T }) {
  return (
    <section className={css.panel} data-conflicts-panel>
      <header className={css.panelHead}><div className={css.panelTitle}>{t('rc.conflicts.title', { count: conflicts.length })}</div></header>
      {conflicts.length === 0 ? <p className={css.muted}>{t('rc.conflicts.none')}</p> : conflicts.map(c => (
        <div key={c.id} className={css.conflict} data-conflict={c.id}>
          <div className={css.chips}>
            <Tag tone="warning">{c.cause_label}</Tag>
            <Tag tone="quiet">{c.id}</Tag>
            <span className={css.muted}>{Object.entries(c.key).filter(([, v]) => v !== '').map(([k, v]) => `${k}=${v}`).join(' · ')}</span>
            <Tag tone={c.status === 'open' ? 'neutral' : 'success'}>{CONFLICT_STATUSES.has(c.status) ? t(`rc.conflict.status.${c.status}` as ResearchKey) : c.status}</Tag>
          </div>
          <div className={css.sides}>
            {c.sides.map(side => (
              <button key={side.id} type="button" className={css.side} onClick={() => { openEvidence(side.id) }}>
                <span className={css.quote}>“{side.quote}”</span>
                <span className={css.muted}>{side.title}{side.page > 0 ? ` · ${t('rc.tail.page', { page: side.page })}` : ''}</span>
              </button>
            ))}
          </div>
        </div>
      ))}
    </section>
  )
}

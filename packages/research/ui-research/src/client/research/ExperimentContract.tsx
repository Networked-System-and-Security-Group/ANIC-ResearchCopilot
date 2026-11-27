/**
 * Honest experiments (overall plan §3.5.4; implementation plan C8–C10): the locked-evaluation mark and
 * the tuning-budget table of the contract, the ablation table of the analysis, and the right-sidebar
 * `reproduction` tab — the paper's cells, our numbers, the gap and its cause, and the assumptions made
 * for what the paper leaves open. Read-only views of files research-core writes under `experiments/`.
 */
import { Tag } from '@deepseek-ai/dsh-client-ui-primitives'
import type { ResearchKey } from '../locales.ts'
import { configLabel, fmtNum, hypothesisTone, type AblationRow, type AnalysisFile, type ExperimentSpecFile } from './data.ts'
import css from './Research.module.css'

type T = (key: ResearchKey, params?: Record<string, string | number>) => string

/** `experiments/<xid>/reproduction.json`. */
export interface ReproductionFile {
  readonly level: string
  readonly targets: readonly {
    readonly evidence: string
    readonly paper: { readonly title?: string; readonly caption?: string; readonly row: number; readonly col: number; readonly value: number; readonly raw?: string
      readonly dataset?: string; readonly metric?: string; readonly method?: string }
    readonly metric: string
    readonly split?: string
    readonly ours?: { readonly mean: number; readonly ci95?: readonly [number, number] | null; readonly n: number; readonly label?: string }
    readonly diff?: number
    readonly tolerance?: number
    readonly status: string
    readonly cause?: string
    readonly detail?: string
    readonly assumptions?: readonly string[]
  }[]
  readonly assumptions?: readonly { readonly id: string; readonly detail: string; readonly value: string; readonly basis: string }[]
  readonly summary?: { readonly targets: number; readonly reproduced: number; readonly gaps: number; readonly not_run: number }
}

const STATUS_TONE: Readonly<Record<string, 'success' | 'warning' | 'neutral'>> = { reproduced: 'success', gap: 'warning', not_run: 'neutral' }

/** "Evaluation locked" mark with the hash, or the reason it is not locked yet. */
export function EvalLockTag({ spec, analysis, t }: { spec: ExperimentSpecFile | undefined; analysis?: AnalysisFile | undefined; t: T }) {
  const ev = spec?.evaluation
  if (ev?.sha === undefined || ev.sha === '') return <Tag tone="warning">{t('exp.eval.unlocked')}</Tag>
  const intact = analysis?.evaluation?.intact !== false
  return <Tag tone={intact ? 'success' : 'danger'}>{t(intact ? 'exp.eval.locked' : 'exp.eval.changed', { sha: ev.sha.slice(0, 8) })}</Tag>
}

/** Tuning budgets of the contract, with the researcher's decision when they are unequal. */
export function TuningTable({ spec, t }: { spec: ExperimentSpecFile | undefined; t: T }) {
  const rows = spec?.tuning ?? []
  if (rows.length === 0) return <span className={css.muted}>{t('exp.tuning.none')}</span>
  const unequal = new Set(rows.map(r => r.trials ?? 0)).size > 1
  return (
    <div data-exp-tuning>
      <table className={css.table}>
        <thead><tr><th>{t('exp.tuning.method')}</th><th>{t('exp.tuning.trials')}</th><th>{t('exp.tuning.space')}</th><th>{t('exp.tuning.source')}</th></tr></thead>
        <tbody>{rows.map(r => <tr key={r.method}><td>{r.method}</td><td>{r.trials ?? '—'}</td><td>{r.space ?? ''}</td><td>{r.config_source ?? ''}</td></tr>)}</tbody>
      </table>
      {unequal && (spec?.tuning_exception?.decision !== undefined
        ? <span className={css.muted}>{t('exp.tuning.exception', { decision: spec.tuning_exception.decision, reason: spec.tuning_exception.reason ?? '' })}</span>
        : <Tag tone="danger">{t('exp.tuning.unequal')}</Tag>)}
    </div>
  )
}

function ablationTone(v: string): 'success' | 'danger' | 'warning' | 'neutral' {
  return v === 'not_run' ? 'neutral' : hypothesisTone(v)
}

/** Ablation table (C10). */
export function AblationTable({ rows, t }: { rows: readonly AblationRow[]; t: T }) {
  if (rows.length === 0) return null
  return (
    <div className={css.block} data-exp-ablations>
      <div className={css.blockTitle}>{t('exp.ablation.title')}</div>
      <table className={css.table}>
        <thead><tr><th>{t('exp.ablation.component')}</th><th>{t('exp.ablation.arms')}</th><th>{t('exp.ablation.diff')}</th><th>{t('exp.ablation.verdict')}</th></tr></thead>
        <tbody>
          {rows.map(a => (
            <tr key={a.id} data-ablation={a.id} data-verdict={a.verdict}>
              <td>{a.component}</td>
              <td>{configLabel(a.full)} vs {configLabel(a.ablated)} · {a.metric}</td>
              <td>{a.comparison?.diff !== undefined && a.comparison.diff !== null ? fmtNum(a.comparison.diff) : '—'}</td>
              <td><Tag tone={ablationTone(a.verdict)}>{a.reading ?? t('exp.ablation.notRun')}</Tag></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/**
 * Reproduction tab.
 * @param props - reproduction file, the experiment id, evidence navigation and copy.
 * @returns the panel.
 */
export function ReproductionPanel({ id, rep, openEvidence, t }: { id: string; rep: ReproductionFile | undefined; openEvidence: (id: string) => void; t: T }) {
  if (rep === undefined) return <section className={css.panel} data-reproduction-panel={id}><p className={css.muted}>{t('exp.repro.none')}</p></section>
  return (
    <section className={css.panel} data-reproduction-panel={id}>
      <header className={css.panelHead}>
        <span className={css.panelTitle}>{t('exp.repro.title', { id })}</span>
        <Tag tone="info">{t(`exp.repro.level.${rep.level}` as ResearchKey)}</Tag>
        {rep.summary !== undefined && <span className={css.muted}>{t('exp.repro.summary', { reproduced: rep.summary.reproduced, targets: rep.summary.targets, gaps: rep.summary.gaps })}</span>}
      </header>
      <div className={css.scrollX}>
        <table className={css.table}>
          <thead><tr><th>{t('exp.repro.target')}</th><th>{t('exp.repro.paper')}</th><th>{t('exp.repro.ours')}</th><th>{t('exp.repro.diff')}</th><th>{t('exp.repro.status')}</th></tr></thead>
          <tbody>
            {rep.targets.map(r => (
              <tr key={r.evidence} data-target={r.evidence} data-status={r.status}>
                <td>{r.paper.title ?? ''}<div className={css.muted}>{r.paper.caption ?? ''} · {t('exp.repro.cell', { row: r.paper.row, col: r.paper.col })}</div></td>
                <td>{r.paper.raw ?? fmtNum(r.paper.value)} <button type="button" className={css.chip} data-evidence={r.evidence} onClick={() => { openEvidence(r.evidence) }}>{r.evidence}</button></td>
                <td>{r.ours !== undefined ? `${fmtNum(r.ours.mean)}（n=${r.ours.n}）` : '—'}</td>
                <td>{r.diff !== undefined ? `${fmtNum(r.diff)}${r.tolerance !== undefined ? ` / ±${fmtNum(r.tolerance)}` : ''}` : '—'}</td>
                <td>
                  <Tag tone={STATUS_TONE[r.status] ?? 'neutral'}>{t(`exp.repro.status.${r.status}` as ResearchKey)}</Tag>
                  {r.cause !== undefined && r.cause !== '' && <div className={css.muted}>{t(`exp.repro.cause.${r.cause}` as ResearchKey)}：{r.detail ?? ''}</div>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {(rep.assumptions ?? []).length > 0 && (
        <section className={css.block} data-repro-assumptions>
          <div className={css.blockTitle}>{t('exp.repro.assumptions')}</div>
          <ul className={css.list}>{(rep.assumptions ?? []).map(a => <li key={a.id}><span className={css.title}>{a.id}</span> {a.detail}：{a.value}<span className={css.muted}>（{a.basis}）</span></li>)}</ul>
        </section>
      )}
    </section>
  )
}

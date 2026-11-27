/**
 * Experiment board for the research sidebar tab: the contract, the stage
 * results (environment, self-test, runs, review, report check), hypothesis
 * verdicts, per-configuration results with confidence intervals, the run list
 * with its registered metrics, and the review findings. A read-only view of
 * the files research-core writes under `experiments/`.
 */
import { Tag } from '@deepseek-ai/dsh-client-ui-primitives'
import type { ResearchKey } from '../locales.ts'
import { configLabel, fmtNum, hypothesisTone, type ReviewFinding } from './data.ts'
import { runStatusLabel } from './parts.tsx'
import type { RcResource } from './resource.ts'
import css from './Research.module.css'
import { AblationTable, EvalLockTag, TuningTable } from './ExperimentContract.tsx'

type T = (key: ResearchKey, params?: Record<string, string | number>) => string

type ExperimentValue = Extract<RcResource, { kind: 'experiment' }>

/** Most runs listed in the board (latest first). */
export const MAX_RUNS = 60

const RUN_TONE: Record<string, 'success' | 'danger' | 'warning' | 'info' | 'neutral'> = {
  done: 'success', failed: 'danger', stopped: 'warning', running: 'info', queued: 'neutral',
}

const REVIEW_TONE: Record<string, 'success' | 'warning' | 'danger'> = { pass: 'success', pass_with_limits: 'warning', revise: 'danger' }

/** Main-run counts by status. */
export function runCounts(runs: ExperimentValue['runs']): Record<string, number> {
  const out: Record<string, number> = {}
  for (const r of runs) {
    if ((r.config['_kind'] ?? 'main') !== 'main') continue
    out[r.status] = (out[r.status] ?? 0) + 1
  }
  return out
}

/** The experiment board. */
export function ExperimentPanel({ value, openReproduction, t }: { value: ExperimentValue; openReproduction?: () => void; t: T }) {
  const { spec, env, selftest, review, analysis, report } = value
  const counts = runCounts(value.runs)
  const verdicts = new Map((analysis?.hypotheses ?? []).map(h => [h.id, h]))
  const hypotheses = spec?.hypothesis_objects ?? []
  const byRun = new Map<string, string[]>()
  for (const m of value.metrics) {
    const list = byRun.get(m.run) ?? []
    list.push(`${m.name}${m.split !== undefined && m.split !== '' ? `/${m.split}` : ''}=${fmtNum(m.value)}`)
    byRun.set(m.run, list)
  }
  const runs = [...value.runs].reverse().slice(0, MAX_RUNS)
  return (
    <section className={css.panel} data-experiment-panel={value.id}>
      <header className={css.panelHead}>
        <div className={css.panelTitle}>{`${value.id} · ${spec?.question ?? ''}`}</div>
        <div className={css.chips}>
          {spec?.compute_tier !== undefined && <Tag tone="quiet">{t('rc.exp.tier', { tier: spec.compute_tier })}</Tag>}
          {spec !== undefined && <EvalLockTag spec={spec} analysis={analysis} t={t} />}
          {(spec?.reproduction?.targets ?? []).length > 0 && (
            <button type="button" className={css.chip} data-exp-repro onClick={openReproduction}>
              {t('exp.repro.chip', { level: t(`exp.repro.level.${spec?.reproduction?.level ?? 'cell'}` as ResearchKey),
                done: analysis?.reproduction?.reproduced ?? 0, total: spec?.reproduction?.targets?.length ?? 0 })}
            </button>
          )}
          {env !== undefined && <Tag tone={env.ok ? 'success' : 'danger'}>{env.ok ? t('rc.exp.envOk', { runtime: env.runtime ?? '' }) : t('rc.exp.envBad')}</Tag>}
          {selftest !== undefined && <Tag tone={selftest.passed ? 'success' : 'danger'}>{selftest.passed ? t('rc.exp.selftestOk') : t('rc.exp.selftestBad')}</Tag>}
          {Object.keys(counts).length > 0 && (
            <Tag tone={(counts['failed'] ?? 0) > 0 ? 'warning' : 'info'}>
              {t('rc.exp.runs', { done: counts['done'] ?? 0, total: Object.values(counts).reduce((a, b) => a + b, 0), failed: counts['failed'] ?? 0 })}
            </Tag>
          )}
          {review !== undefined && <Tag tone={REVIEW_TONE[review.verdict] ?? 'neutral'}>{t('rc.exp.review', { verdict: t(`rc.exp.review.${review.verdict}` as ResearchKey) })}</Tag>}
          {report !== undefined && <Tag tone={report.traceable ? 'success' : 'danger'}>{report.traceable ? t('rc.exp.reportOk') : t('rc.exp.reportBad')}</Tag>}
        </div>
        {env?.warning !== undefined && <span className={css.muted}>{env.warning}</span>}
        {env !== undefined && !env.ok && env.error !== undefined && env.error !== '' && <span className={css.muted}>{env.error}</span>}
      </header>

      {spec !== undefined && (
        <div className={css.block} data-exp-contract>
          <div className={css.blockTitle}>{t('exp.tuning.title')}</div>
          <TuningTable spec={spec} t={t} />
        </div>
      )}

      <div className={css.block} data-exp-hypotheses>
        <div className={css.blockTitle}>{t('rc.exp.hypotheses')}</div>
        {hypotheses.length === 0 ? <p className={css.muted}>{t('rc.exp.noHypotheses')}</p> : (
          <table className={css.table}>
            <thead><tr><th>{t('rc.exp.hypothesis')}</th><th>{t('rc.exp.verdict')}</th><th>{t('rc.exp.basis')}</th></tr></thead>
            <tbody>
              {hypotheses.map(h => {
                const v = verdicts.get(h.id)
                const verdict = v?.verdict ?? 'untested'
                const cmp = v?.comparison
                return (
                  <tr key={h.id} data-hypothesis={h.id} data-verdict={verdict}>
                    <td><span className={css.refN}>{h.id}</span> {h.statement}{h.falsify !== undefined && h.falsify !== '' && <><br /><span className={css.muted}>{t('rc.exp.falsify', { text: h.falsify })}</span></>}</td>
                    <td><Tag tone={hypothesisTone(verdict)}>{t(`rc.exp.verdict.${verdict}` as ResearchKey)}</Tag></td>
                    <td>
                      {v?.reason ?? '—'}
                      {cmp !== undefined && cmp !== null && cmp.diff !== undefined && cmp.diff !== null && (
                        <><br /><span className={css.muted}>{t('rc.exp.diff', {
                          diff: fmtNum(cmp.diff),
                          ci: cmp.ci95 !== undefined && cmp.ci95 !== null ? `[${fmtNum(cmp.ci95[0])}, ${fmtNum(cmp.ci95[1])}]` : '—',
                          test: cmp.paired === true ? t('rc.exp.paired') : t('rc.exp.welch'),
                        })}</span></>
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        )}
      </div>

      {(analysis?.arms ?? []).length > 0 && (
        <div className={css.block} data-exp-arms>
          <div className={css.blockTitle}>{t('rc.exp.results')}</div>
          <div className={css.scrollX}>
            <table className={css.table}>
              <thead><tr><th>{t('rc.exp.config')}</th><th>{t('rc.exp.metric')}</th><th>{t('rc.exp.seeds')}</th><th>{t('rc.exp.mean')}</th><th>{t('rc.exp.ci')}</th></tr></thead>
              <tbody>
                {(analysis?.arms ?? []).map(a => (
                  <tr key={`${a.label}:${a.metric}:${a.split}`}>
                    <td>{a.label}</td>
                    <td>{a.metric}{a.split !== '' ? `/${a.split}` : ''}</td>
                    <td>{a.n}</td>
                    <td>{fmtNum(a.mean)}</td>
                    <td>{a.ci95 !== undefined && a.ci95 !== null ? `[${fmtNum(a.ci95[0])}, ${fmtNum(a.ci95[1])}]` : t('rc.exp.singleSeed')}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {(analysis?.older_runs_ignored ?? 0) > 0 && <span className={css.muted}>{t('rc.exp.olderIgnored', { count: analysis?.older_runs_ignored ?? 0 })}</span>}
        </div>
      )}

      <AblationTable rows={analysis?.ablations ?? []} t={t} />

      {selftest !== undefined && (selftest.problems.length > 0 || (selftest.confirm ?? []).length > 0) && (
        <div className={css.block} data-exp-selftest>
          <div className={css.blockTitle}>{t('rc.exp.selftest')}</div>
          {selftest.problems.length > 0 && <ul className={css.list}>{selftest.problems.map((p, i) => <li key={i}>{p}</li>)}</ul>}
          {(selftest.confirm ?? []).length > 0 && (
            <div className={css.chips}>
              {(selftest.confirm ?? []).map(c => (
                <Tag key={c.name} tone={c.skipped !== undefined ? 'quiet' : c.ok === true ? 'success' : 'danger'}>
                  {c.skipped !== undefined ? t('rc.exp.confirmSkipped', { name: c.name }) : c.name}
                </Tag>
              ))}
            </div>
          )}
          {selftest.pilot?.est_total_s !== undefined && (
            <span className={css.muted}>{t('rc.exp.pilot', { est: fmtNum(selftest.pilot.est_total_s), budget: fmtNum(selftest.pilot.budget_s) })}</span>
          )}
        </div>
      )}

      {review !== undefined && (review.adopted.length > 0 || review.not_adopted.length > 0) && (
        <div className={css.block} data-exp-review>
          <div className={css.blockTitle}>{t('rc.exp.findings', { round: review.rounds, adopted: review.adopted.length, rejected: review.not_adopted.length })}</div>
          <ul className={css.list}>
            {review.adopted.map((f, i) => <Finding key={`a${i}`} finding={f} adopted t={t} />)}
            {review.not_adopted.map((f, i) => <Finding key={`n${i}`} finding={f} adopted={false} t={t} />)}
          </ul>
        </div>
      )}

      <div className={css.block} data-exp-runs>
        <div className={css.blockTitle}>{t('rc.exp.runList', { count: value.runs.length })}</div>
        {runs.length === 0 ? <p className={css.muted}>{t('rc.exp.noRuns')}</p> : (
          <div className={css.scrollX}>
            <table className={css.table}>
              <thead><tr><th>{t('rc.exp.run')}</th><th>{t('rc.exp.config')}</th><th>{t('rc.exp.seed')}</th><th>{t('rc.exp.status')}</th><th>{t('rc.exp.metrics')}</th></tr></thead>
              <tbody>
                {runs.map(r => (
                  <tr key={r.id} data-run={r.id} data-kind={String(r.config['_kind'] ?? 'main')}>
                    <td><span className={css.refN}>{r.id}</span>{(r.config['_kind'] ?? 'main') !== 'main' && <> <Tag tone="quiet">{String(r.config['_kind'])}</Tag></>}</td>
                    <td>{configLabel(r.config)}</td>
                    <td>{r.seed ?? '—'}</td>
                    <td><Tag tone={RUN_TONE[r.status] ?? 'neutral'}>{runStatusLabel(r.status, t)}</Tag></td>
                    <td className={css.muted}>{(byRun.get(r.id) ?? []).join(' · ') || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  )
}

function Finding({ finding, adopted, t }: { finding: ReviewFinding; adopted: boolean; t: T }) {
  return (
    <li className={css.sentence} data-finding={adopted ? 'adopted' : 'rejected'}>
      <span className={css.evidenceRow}>
        <Tag tone={adopted ? 'warning' : 'quiet'}>{adopted ? t('rc.exp.adopted') : t('rc.exp.rejected')}</Tag>
        {finding.severity !== undefined && <Tag tone="quiet">{finding.severity}</Tag>}
        <span>{finding.issue}</span>
      </span>
      {adopted
        ? <span className={css.muted}>{[finding.location, finding.fix].filter(x => x !== undefined && x !== '').join(' · ')}</span>
        : <span className={css.muted}>{t('rc.exp.failed', { conditions: (finding.fails ?? []).join('；') })}</span>}
    </li>
  )
}

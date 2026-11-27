/** Small shared pieces of the research views: evidence chips, survey artifact links, and the experiment board link. */
import type { ResearchKey } from '../locales.ts'
import { trustTone, verdictTone, type EvidenceView, type HandoffTrustView } from './data.ts'
import { rcAddress } from './resource.ts'
import css from './Research.module.css'

type T = (key: ResearchKey, params?: Record<string, string | number>) => string

/** One evidence chip: id, location, and verdict; opens the evidence panel. */
export function EvidenceChip({ id, view, onOpen, t }: { id: string; view: EvidenceView | undefined; onOpen: (id: string) => void; t: T }) {
  const where = view === undefined ? '' : view.kind === 'table_cell' && view.table_window !== undefined
    ? t('rc.tail.cell', { row: view.table_window.row, col: view.table_window.col })
    : view.page > 0 ? t('rc.tail.page', { page: view.page }) : ''
  const title = view === undefined ? id : `${view.title ?? ''}${view.quote !== '' ? `\n“${view.quote}”` : ''}`
  return (
    <button type="button" className={css.chip} data-evidence={id} data-status={view?.status} title={title} onClick={() => { onOpen(id) }}>
      <span className={css.dot} data-tone={verdictTone(view?.status ?? '')} />
      {id}{where !== '' ? ` · ${where}` : ''}
    </button>
  )
}

/** Links to the survey artifacts of a workspace. */
export function ArtifactLinks({ workspace, openResource, t }: { workspace: string; openResource: (address: string) => void; t: T }) {
  const kinds = ['survey', 'outline', 'matrix', 'conflicts', 'protocol'] as const
  return (
    <div className={css.chips} data-artifact-links>
      {kinds.map(kind => (
        <button key={kind} type="button" className={css.chip} onClick={() => { openResource(rcAddress({ kind, workspace, id: 'current' })) }}>
          {t(`rc.link.${kind}` as ResearchKey)}
        </button>
      ))}
    </div>
  )
}

/** Opens the experiment board of one experiment. */
export function ExperimentLink({ workspace, id, openResource, t }: { workspace: string; id: string; openResource: (address: string) => void; t: T }) {
  return (
    <div className={css.chips} data-experiment-link={id}>
      <button type="button" className={css.chip} onClick={() => { openResource(rcAddress({ kind: 'experiment', workspace, id })) }}>
        {t('rc.link.experiment', { id })}
      </button>
    </div>
  )
}

/** Opens the idea board and the research map of a workspace. */
export function WorkspaceLinks({ workspace, views, openResource, t }: {
  workspace: string
  views: readonly ('ideas' | 'map')[]
  openResource: (address: string) => void
  t: T
}) {
  return (
    <div className={css.chips} data-workspace-links>
      {views.map(kind => (
        <button key={kind} type="button" className={css.chip} onClick={() => { openResource(rcAddress({ kind, workspace, id: 'current' })) }}>
          {t(`rc.link.${kind}`)}
        </button>
      ))}
    </div>
  )
}

/** Trust statuses with a label (others are shown as they are). */
const TRUST_STATUSES: ReadonlySet<string> = new Set(['verified', 'partial', 'unverified', 'unverifiable', 'unsupported', 'pending', 'missing',
  'confirmed', 'draft', 'fulltext', 'abstract_only'])
const STRENGTHS: ReadonlySet<string> = new Set(['establish', 'show', 'suggest', 'conjecture'])

const PROBLEM_CODES: ReadonlySet<string> = new Set(['no_evidence', 'incomparable'])
const RUN_STATUSES: ReadonlySet<string> = new Set(['running', 'done', 'failed', 'cancelled'])

/**
 * Readable run status (`done` → 已完成); unknown statuses stay as written.
 * @param status - run or pipeline status.
 * @param t - research copy.
 * @returns the label.
 */
export function runStatusLabel(status: string, t: T): string {
  return RUN_STATUSES.has(status) ? t(`rc.pipeline.status.${status}` as ResearchKey) : status
}

/**
 * Readable text of one answer-record problem code (`no_evidence`, `unverified_numbers:80.1`);
 * codes the UI does not know stay as written instead of looking like translated copy.
 * @param problem - problem code from the answer record.
 * @param t - research copy.
 * @returns the label.
 */
export function problemLabel(problem: string, t: T): string {
  const colon = problem.indexOf(':')
  const code = colon === -1 ? problem : problem.slice(0, colon)
  const detail = colon === -1 ? '' : problem.slice(colon + 1)
  if (code === 'unverified_numbers' && detail !== '') return t('rc.answer.problem.unverified_numbers', { values: detail })
  return PROBLEM_CODES.has(code) ? t(`rc.answer.problem.${code}` as ResearchKey) : problem
}

/**
 * Join problem codes with the locale's list separator.
 * @param problems - problem codes.
 * @param t - research copy.
 * @returns the labels as one line.
 */
export function problemsLabel(problems: readonly string[], t: T): string {
  return problems.map(problem => problemLabel(problem, t)).join(t('rc.answer.problem.separator'))
}

/**
 * Readable name of a verification kind; unknown kinds stay as written.
 * @param kind - `deterministic`, `semantic`, or a newer kind.
 * @param t - research copy.
 * @returns the label.
 */
export function verificationKindLabel(kind: string, t: T): string {
  return kind === 'deterministic' || kind === 'semantic' ? t(`rc.ev.verify.kind.${kind}` as ResearchKey) : kind
}

/**
 * Trust state of handed-over objects (D1): one chip per object with its status and strength; objects
 * that may not serve as a basis downstream are marked. Opens evidence in the sidebar when it can.
 */
export function TrustRefs({ trust, onOpen, t }: { trust: readonly HandoffTrustView[]; onOpen?: (id: string) => void; t: T }) {
  if (trust.length === 0) return null
  const weak = trust.filter(x => x.basis !== true).length
  return (
    <div className={css.chips} data-research-trust>
      {trust.slice(0, 16).map(x => {
        const status = x.status === undefined || x.status === '' ? '' : TRUST_STATUSES.has(x.status) ? t(`rc.trust.status.${x.status}` as ResearchKey) : x.status
        const strength = x.strength !== undefined && STRENGTHS.has(x.strength) ? t(`rc.trust.strength.${x.strength}` as ResearchKey) : x.strength
        const label = `${x.id}${status !== '' ? ` · ${status}` : ''}${strength !== undefined ? ` · ${strength}` : ''}`
        const open = onOpen !== undefined && x.id.startsWith('EV-') ? onOpen : undefined
        return (
          <button key={x.id} type="button" className={css.chip} data-trust={x.id} data-basis={x.basis === true ? 'yes' : 'no'} title={x.note ?? ''}
            disabled={open === undefined} onClick={() => { open?.(x.id) }}>
            <span className={css.dot} data-tone={trustTone(x)} />
            {label}{x.basis === true ? '' : ` · ${t('rc.trust.notBasis')}`}
          </button>
        )
      })}
      <span className={css.muted}>{t('rc.trust.summary', { basis: trust.length - weak, total: trust.length })}</span>
    </div>
  )
}

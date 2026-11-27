/**
 * Right-sidebar research tab: one body for the three `dsh-resource://rc/…`
 * kinds — an evidence card (page crop with the highlight, quote, table
 * window), the sentence-level provenance view of an answer (each sentence
 * colored by its verdict, its evidence on click), and a run trace (stages,
 * checkpoints, steps with failures and recoveries, the stage ledger).
 */
import { useState } from 'react'
import { Tag } from '@deepseek-ai/dsh-client-ui-primitives'
import type { InjectFace, PropsLocale, PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots'
import type {} from '@deepseek-ai/dsh-client-ui-sidebar-right/client'
import type {} from '@deepseek-ai/dsh-client-resources/client'
import type { ResearchKey } from '../locales.ts'
import {
  clockTime, pipelineTone, runStatusOf, sourceLine, stageEventKey, stageStatusKey, stepLabelKey, verdictTone, type AnswerRecord, type EvidenceView,
} from './data.ts'
import { imageUrl, parseRcAddress, rcAddress, type RcResource } from './resource.ts'
import { ArtifactLinks, EvidenceChip, ExperimentLink, problemsLabel, WorkspaceLinks } from './parts.tsx'
import { VerificationBadge } from './EvidencePanels.tsx'
import { verificationStateOfValue } from './evidence-data.ts'
import { ConflictsPanel, MatrixPanel, OutlinePanel, SurveyPanel } from './ArtifactPanels.tsx'
import { ExperimentPanel } from './ExperimentPanel.tsx'
import { IdeasPanel } from './IdeasPanel.tsx'
import { MapPanel } from './MapPanel.tsx'
import { MemoryPanel, OverviewView } from './OverviewPanel.tsx'
import { DimTags, ProtocolPanel } from './TrustPanel.tsx'
import css from './Research.module.css'
import { QcardPanel } from './QcardPanel.tsx'
import { CorePanel, LineagePanel } from './LineagePanel.tsx'
import { ReproductionPanel } from './ExperimentContract.tsx'
import { NoveltyPanel } from './NoveltyPanel.tsx'

type T = (key: ResearchKey, params?: Record<string, string | number>) => string

/** Navigation injected into the tab body. */
export interface ResearchTabInjected {
  /** Open a research resource in the right sidebar. */
  openResource: (address: string) => void
}

type TabProps = PropsRuntime<'sidebar.right.pane.tab'> & InjectFace<ResearchTabInjected> & PropsLocale<'research'>

/**
 * Tab chip title of a research address.
 * @param address - the tab's address.
 * @param t - research copy.
 * @returns localized title.
 */
export function researchTabTitle(address: string, t: T): string {
  const target = parseRcAddress(address)
  if (target === undefined) return 'ResearchCopilot'
  return t(`rc.tab.${target.kind}` as ResearchKey, { id: target.id })
}

/**
 * Body of a research tab.
 * @param props - tab identity, resource reader, navigation, and copy.
 * @returns the panel for the tab's resource kind.
 */
export function ResearchTab({ useTabInfo, useResource, openResource, t }: TabProps) {
  const tab = useTabInfo()
  const address = tab.tab.navigation.address
  const resource = useResource<'rc'>(address)
  return <ResearchPanel address={address} value={resource.value} status={resource.status}
    failure={resource.failure?.message} openResource={openResource} t={t as T} />
}

/**
 * Tab chip title component.
 * @param props - tab identity and copy.
 * @returns the title text.
 */
export function ResearchTabTitle({ useTabInfo, t }: PropsRuntime<'sidebar.right.pane.tab.title'> & PropsLocale<'research'>) {
  const tab = useTabInfo()
  return <>{researchTabTitle(tab.tab.navigation.address, t as T)}</>
}

/** Panel body, separated from the slot runtime for rendering tests. */
export function ResearchPanel({ address, value, status, failure, openResource, t }: {
  address: string
  value: RcResource | undefined
  status: string
  failure: string | undefined
  openResource: (address: string) => void
  t: T
}) {
  const target = parseRcAddress(address)
  if (target === undefined) return <div className={css.message} role="status">{t('rc.tab.invalid')}</div>
  if (value === undefined) {
    return (
      <div className={css.message} role="status">
        {status === 'failed' ? t('rc.tab.failed', { message: failure ?? '' }) : t('rc.tab.loading')}
      </div>
    )
  }
  const openEvidence = (id: string) => { openResource(rcAddress({ kind: 'evidence', workspace: target.workspace, id })) }
  const openExperiment = (id: string) => { openResource(rcAddress({ kind: 'experiment', workspace: target.workspace, id })) }
  switch (value.kind) {
    case 'evidence': return <EvidencePanel view={value.view} t={t} />
    case 'answer': return <AnswerPanel record={value.record} openEvidence={openEvidence} t={t} />
    case 'trace': return <TracePanel value={value} openResource={openResource} t={t} />
    case 'survey': return <SurveyPanel survey={value.survey} openEvidence={openEvidence} t={t} />
    case 'outline': return <OutlinePanel outline={value.outline} requirements={value.requirements} conformity={value.conformity} openEvidence={openEvidence} t={t} />
    case 'matrix': return <MatrixPanel matrix={value.matrix} openEvidence={openEvidence} t={t} />
    case 'conflicts': return <ConflictsPanel conflicts={value.conflicts} openEvidence={openEvidence} t={t} />
    case 'experiment': return <ExperimentPanel value={value} t={t}
      openReproduction={() => { openResource(rcAddress({ kind: 'reproduction', workspace: target.workspace, id: value.id })) }} />
    case 'reproduction': return <ReproductionPanel id={value.id} rep={value.reproduction} openEvidence={openEvidence} t={t} />
    case 'ideas': return <IdeasPanel value={value} openExperiment={openExperiment} t={t}
      openNovelty={(id: string) => { openResource(rcAddress({ kind: 'novelty', workspace: target.workspace, id })) }} />
    case 'novelty': return <NoveltyPanel id={value.id} contrast={value.contrast} idea={value.idea} t={t} />
    case 'map': return <MapPanel map={value.map} openExperiment={openExperiment}
      openQcard={(id: string) => { openResource(rcAddress({ kind: 'qcard', workspace: target.workspace, id })) }}
      openIdeas={() => { openResource(rcAddress({ kind: 'ideas', workspace: target.workspace, id: 'current' })) }} t={t} />
    case 'pipeline': return <PipelinePanel value={value} t={t} />
    case 'overview': return value.overview === undefined
      ? <div className={css.message} role="status">{t('ov.empty')}</div>
      : <OverviewView overview={value.overview} openResource={openResource} t={t} />
    case 'memory': return <MemoryPanel memory={value.memory} t={t} />
    case 'qcard': return value.card === undefined
      ? <div className={css.message} role="status">{t('rc.tab.loading')}</div>
      : <QcardPanel card={value.card} t={t} />
    case 'protocol': return value.protocol === undefined
      ? <div className={css.message} role="status">{t('proto.empty')}</div>
      : <ProtocolPanel protocol={value.protocol} t={t} />
    case 'lineage': return <LineagePanel lineage={value.lineage} openEvidence={openEvidence} t={t} />
    case 'core': return <CorePanel core={value.core} openEvidence={openEvidence} t={t} />
  }
}

/** Status of one background pipeline (`.rc/pipelines/<PL>.json`). */
export function PipelinePanel({ value, t }: { value: Extract<RcResource, { kind: 'pipeline' }>; t: T }) {
  const st = value.status
  const known = ['running', 'done', 'failed', 'cancelled'].includes(st.status)
  return (
    <section className={css.panel} data-pipeline-panel={value.id}>
      <header className={css.panelHead}>
        <div className={css.panelTitle}>{t('rc.pipeline.title', { id: value.id })}</div>
        <div className={css.muted}>
          <Tag tone={pipelineTone(st.status)}>{known ? t(`rc.pipeline.status.${st.status}` as ResearchKey) : st.status}</Tag>
          {' '}{[st.kind, st.stage].filter(x => x !== undefined && x !== '').join(' · ')}
        </div>
      </header>
      {st.status === 'running' && <p className={css.muted}>{st.progress !== undefined && st.progress !== '' ? st.progress : t('rc.pipeline.starting')}</p>}
      {st.summary !== undefined && st.summary !== '' && <p>{st.summary}</p>}
      {st.status === 'failed' && <p className={css.question}>{`${st.error?.error_class ?? 'error'}: ${st.error?.message ?? ''}`}</p>}
    </section>
  )
}

/** Evidence card: source, page crop with highlight, quote, and table window. */
export function EvidencePanel({ view, t }: { view: EvidenceView; t: T }) {
  const src = view.image === undefined ? undefined : imageUrl(view.image)
  const tw = view.table_window
  return (
    <section className={css.panel} data-evidence-panel={view.id}>
      <header className={css.panelHead}>
        <div className={css.panelTitle}>{view.title ?? view.pid}</div>
        <div className={css.muted}>{[sourceLine(view), view.page > 0 ? t('rc.tail.page', { page: view.page }) : ''].filter(Boolean).join(' · ')}</div>
        <div className={css.chips}>
          <Tag tone={verdictTone(view.status ?? '')}>{t('rc.ev.status', { status: view.status ?? '' })}</Tag>
          {view.subject !== undefined && view.subject !== 'unknown' && <Tag tone="neutral">{t('rc.ev.subject', { subject: view.subject })}</Tag>}
        </div>
      </header>
      {src !== undefined
        ? <img className={css.crop} src={src} alt={view.quote} data-highlighted={view.image_highlighted === true || undefined} />
        : <p className={css.muted}>{t('rc.ev.noImage')}</p>}
      {view.quote !== '' && (
        <div className={css.block}>
          <div className={css.blockTitle}>{t('rc.ev.quote')}</div>
          <blockquote className={css.blockquote}>{view.quote}</blockquote>
        </div>
      )}
      {tw !== undefined && (
        <div className={css.block}>
          <div className={css.blockTitle}>{t('rc.ev.table')}</div>
          {view.caption !== undefined && <div className={css.muted}>{view.caption}</div>}
          <table className={css.table}>
            <thead>{tw.header.map((row, r) => <tr key={r}>{row.map((c, j) => <th key={j}>{c}</th>)}</tr>)}</thead>
            <tbody>
              {tw.rows.map(row => (
                <tr key={row.row} data-current={row.row === tw.row || undefined}>
                  {row.cells.map((c, j) => <td key={j} data-cell={row.row === tw.row && j === tw.col ? 'cited' : undefined}>{c}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {view.pdf !== undefined && view.pdf !== '' && <div className={css.muted}>{t('rc.ev.pdf', { path: view.pdf })}</div>}
    </section>
  )
}

/** Sentence-level provenance: each sentence colored by verdict; a click shows its evidence. */
export function AnswerPanel({ record, openEvidence, t }: { record: AnswerRecord; openEvidence: (id: string) => void; t: T }) {
  const [open, setOpen] = useState<number | undefined>(undefined)
  return (
    <section className={css.panel} data-answer-panel={record.id}>
      {record.question !== '' && (
        <header className={css.panelHead}>
          <div className={css.blockTitle}>{t('rc.answer.question')}</div>
          <div className={css.panelTitle}>{record.question}</div>
        </header>
      )}
      <div className={css.chips}>
        <Tag tone="info">{t(`rc.tier.${record.tier}` as ResearchKey)}</Tag>
        {record.verification !== undefined && (
          <VerificationBadge state={verificationStateOfValue(record.verification, true)} kind={record.verification.kind} t={t} />
        )}
        <span className={css.muted}>{t('rc.answer.legend')}</span>
      </div>
      <div className={css.prose}>
        {record.sentences.map(s => (
          <span key={s.index}>
            <button type="button" className={css.sentenceSpan} data-status={s.status} aria-expanded={open === s.index}
              title={t(`rc.verdict.${s.status}` as ResearchKey)} onClick={() => { setOpen(v => (v === s.index ? undefined : s.index)) }}>
              {s.text}{s.refs.length > 0 ? s.refs.map(n => `[${n}]`).join('') : ''}
            </button>
            {open === s.index && (
              <span className={css.sentenceDetail} role="group">
                <Tag tone={verdictTone(s.status)}>{t(`rc.verdict.${s.status}` as ResearchKey)}</Tag>
                <DimTags dims={s.dims} t={t} />
                {s.evidence.length === 0
                  ? <span className={css.muted}>{t('rc.answer.noEvidence')}</span>
                  : s.evidence.map(id => {
                    const view = record.evidence[id]
                    return (
                      <span key={id} className={css.evidenceRow}>
                        <EvidenceChip id={id} view={view} onOpen={openEvidence} t={t} />
                        {view !== undefined && view.quote !== '' && <span className={css.quote}>“{view.quote}”</span>}
                      </span>
                    )
                  })}
                {s.problems.length > 0 && <span className={css.muted}>{t('rc.answer.problems', { problems: problemsLabel(s.problems, t) })}</span>}
              </span>
            )}
          </span>
        ))}
      </div>
    </section>
  )
}

/** Run trace: header, stages, pending checkpoints, steps (latest first), and the ledger. */
export function TracePanel({ value, openResource, t }: { value: Extract<RcResource, { kind: 'trace' }>; openResource: (address: string) => void; t: T }) {
  const card = value.card
  const steps = [...value.steps].reverse().slice(0, 200)
  const runStatus = card === undefined ? undefined : runStatusOf(card)
  const label = (key: string | undefined, raw: string): string => (key === undefined ? raw : t(key as ResearchKey))
  return (
    <section className={css.panel} data-trace-panel={value.id}>
      <header className={css.panelHead}>
        <div className={css.panelTitle}>{card === undefined ? value.id : `${card.run_id} · ${card.graph}`}</div>
        {card !== undefined && <div className={css.muted}>{t('rc.trace.status', { status: label(runStatus?.key, card.status), progress: card.progress })}</div>}
        {card?.level !== undefined && card.level !== null && card.level !== '' && <div className={css.muted}>{t('rc.trace.level', { level: card.level })}</div>}
        {card?.graph === 'deep-research' && <ArtifactLinks workspace={value.workspace} openResource={openResource} t={t} />}
        {card?.experiment !== undefined && <ExperimentLink workspace={value.workspace} id={card.experiment} openResource={openResource} t={t} />}
        {card !== undefined && <WorkspaceLinks workspace={value.workspace} views={card.graph === 'idea' ? ['ideas', 'map'] : ['map']} openResource={openResource} t={t} />}
      </header>
      {card !== undefined && (
        <div className={css.block}>
          <div className={css.blockTitle}>{t('rc.trace.stages')}</div>
          <ol className={css.stages}>
            {card.stages.map(s => (
              <li key={s.id} className={css.stage} data-status={s.status}>
                <Tag tone={stageTone(s.status)}>{label(stageStatusKey(s.status, s.type), s.status)}</Tag>
                <span>{s.id} {s.title}</span>
                {s.rounds > 0 && <span className={css.muted}>{t('rc.trace.rounds', { rounds: s.rounds })}</span>}
              </li>
            ))}
          </ol>
        </div>
      )}
      {(card?.pending_checkpoints ?? []).length > 0 && (
        <div className={css.block}>
          <div className={css.blockTitle}>{t('rc.trace.checkpoints')}</div>
          <ul className={css.list}>{(card?.pending_checkpoints ?? []).map(c => <li key={c.id}>{c.id}：{c.question ?? ''}</li>)}</ul>
        </div>
      )}
      <div className={css.block}>
        <div className={css.blockTitle}>{t('rc.trace.steps')}</div>
        {steps.length === 0
          ? <p className={css.muted}>{t('rc.trace.empty')}</p>
          : (
            <ol className={css.steps}>
              {steps.map(s => (
                <li key={`${s.step}:${s.at}`} className={css.step} data-status={s.status ?? 'event'}>
                  <span className={css.stepHead}>
                    <Tag tone={stepTone(s.status)}>{label(stepLabelKey(s.status ?? s.kind), s.status ?? s.kind)}</Tag>
                    <span>{s.stage !== undefined && s.stage !== '' ? `${s.stage} · ` : ''}{label(stageEventKey(s.kind, s.name), s.name)}</span>
                    <span className={css.muted}>
                      {[s.ms !== undefined ? `${s.ms} ms` : '', s.tokens !== undefined && s.tokens > 0 ? t('rc.trace.tokens', { tokens: s.tokens }) : '', clockTime(s.at)]
                        .filter(Boolean).join(' · ')}
                    </span>
                  </span>
                  {s.error !== undefined && s.error !== '' && <span className={css.error}>{s.error_class !== undefined && s.error_class !== '' ? `[${s.error_class}] ` : ''}{s.error}</span>}
                  {(s.recovery ?? []).length > 0 && <span className={css.muted}>{t('rc.trace.recovered', { actions: (s.recovery ?? []).join(' → ') })}</span>}
                  {s.summary !== undefined && s.summary !== '' && <span className={css.muted}>{s.summary}</span>}
                </li>
              ))}
            </ol>
          )}
      </div>
      {value.ledger.length > 0 && (
        <div className={css.block}>
          <div className={css.blockTitle}>{t('rc.trace.ledger')}</div>
          <ul className={css.list}>
            {value.ledger.slice(-40).map((r, i) => (
              <li key={i}><span className={css.muted}>{clockTime(r.at)}</span> {r.stage} {label(stageEventKey('stage', r.event), r.event)} {r.summary ?? ''}</li>
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}

function stageTone(status: string): 'success' | 'warning' | 'danger' | 'info' | 'neutral' {
  if (status === 'passed') return 'success'
  if (status === 'passed_with_issues' || status === 'awaiting_checkpoint') return 'warning'
  if (status === 'failed') return 'danger'
  if (status === 'active') return 'info'
  return 'neutral'
}

function stepTone(status: string | undefined): 'success' | 'warning' | 'danger' | 'neutral' {
  if (status === 'ok') return 'success'
  if (status === 'recovered') return 'warning'
  if (status === 'error') return 'danger'
  return 'neutral'
}

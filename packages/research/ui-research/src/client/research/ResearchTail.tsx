/**
 * Turn-tail research card under a closing answer: the evidence check of the
 * Turn's last `rc_answer` (verdict counts, numbered references with their
 * evidence, unsupported sentences, conflicts) and the Turn's reasoning
 * chains. Evidence, sentence provenance, and the run trace open in the right
 * sidebar.
 */
import { useState } from 'react'
import { Button, Tag } from '@deepseek-ai/dsh-client-ui-primitives'
import type { InjectFace, PropsLocale, PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots'
import type {} from '@deepseek-ai/dsh-client-resources/client'
import type {} from '@deepseek-ai/dsh-client-ui-chat/client'
import type { ResearchKey } from '../locales.ts'
import {
  effectTone, hopTone, pipelineTone, runStatusOf, VERDICT_ORDER, verdictTone, workspaceOfAnswerFile,
  type AnswerRecord, type ChainView, type FeedbackNote, type HandoffView, type PipelineRef, type ResearchTurnData, type TurnAnswer,
} from './data.ts'
import { handoffMode } from './handoff.ts'
import { ArtifactLinks, EvidenceChip, ExperimentLink, problemsLabel, TrustRefs, verificationKindLabel, WorkspaceLinks } from './parts.tsx'
import { rcAddress } from './resource.ts'
import { researchForClosing } from './turn-data.ts'
import css from './Research.module.css'
import { DecisionCard } from './OverviewPanel.tsx'
import { TrustLine } from './TrustPanel.tsx'
import type { DecisionView } from './overview-data.ts'
import { QcardLine } from './QcardPanel.tsx'
import { EvidenceUsage } from './EvidenceUsage.tsx'

type T = (key: ResearchKey, params?: Record<string, string | number>) => string

/** Session-bound navigation injected by the plugin. */
export interface ResearchTailInjected {
  /** Open a research resource (`dsh-resource://rc/…`) in the right sidebar. */
  openResource: (address: string) => void
  /** Open the handoff's target mode page, pre-filled, in the source session's workspace. */
  openHandoff: (handoff: HandoffView, sessionId: string) => void
  /** Send a message to the session as the researcher (the decision card's buttons). */
  sendPrompt?: (sessionId: string, text: string) => void
}

/** Props of the turn-tail research card. */
export type ResearchTailProps = PropsRuntime<'conversation.chat.turnTail'> & InjectFace<ResearchTailInjected> & PropsLocale<'research'>

/** Workspace of an answer record file (`<ws>/.rc/answers/ANS-….json`). */
export { workspaceOfAnswerFile as workspaceOfFile }

/**
 * Render the closing Turn's research card.
 * @param props - closing Turn, resource reader, navigation, and copy.
 * @returns the card, or null for a Turn without research results.
 */
export function ResearchTail(props: ResearchTailProps) {
  const data = researchForClosing(props)
  const { sessionId, openHandoff, sendPrompt } = props
  return <><EvidenceUsage {...props} />{data !== null && <ResearchCard data={data} useResource={props.useResource} openResource={props.openResource}
    openHandoff={h => { openHandoff(h, sessionId) }} t={props.t as T}
    {...sendPrompt !== undefined ? { send: (text: string) => { sendPrompt(sessionId, text) } } : {}} />}</>
}

/** Inner card: separated for rendering without the slot runtime. */
export function ResearchCard({ data, useResource, openResource, openHandoff, send, t }: {
  data: ResearchTurnData
  useResource: ResearchTailProps['useResource']
  openResource: (address: string) => void
  openHandoff: (handoff: HandoffView) => void
  send?: (text: string) => void
  t: T
}) {
  const answer = data.answers.at(-1)
  return (
    <section className={css.tail} data-research-tail>
      {answer !== undefined && <AnswerCheck answer={answer} useResource={useResource} openResource={openResource} t={t}
        runId={data.runTouched === true ? undefined : data.runId} />}
      {data.chains.map((chain, i) => <ChainCard key={chain.id ?? i} chain={chain} t={t} />)}
      {(data.handoffs ?? []).map(h => <HandoffCard key={h.id} handoff={h} onOpen={openHandoff} t={t} />)}
      {data.qcard !== undefined && data.workspace !== undefined && <QcardLine card={data.qcard} workspace={data.workspace} openResource={openResource} t={t} />}
      {data.feedback !== undefined && <FeedbackCard note={data.feedback} workspace={data.workspace} openResource={openResource} t={t} />}
      {(data.decisions ?? []).map(d => (
        <LiveDecision key={`${d.runId ?? ''}/${d.id}`} decision={d} workspace={data.workspace} useResource={useResource} openResource={openResource}
          {...send !== undefined ? { send } : {}} t={t} />
      ))}
      {data.runTouched === true && data.runId !== undefined && data.workspace !== undefined && (
        <RunCard runId={data.runId} workspace={data.workspace} useResource={useResource} openResource={openResource} t={t}
          {...data.experiment !== undefined ? { experiment: data.experiment } : {}} />
      )}
      {!(data.runTouched === true && data.runId !== undefined) && data.experiment !== undefined && data.workspace !== undefined && (
        <ExperimentLink workspace={data.workspace} id={data.experiment} openResource={openResource} t={t} />
      )}
      {!(data.runTouched === true && data.runId !== undefined) && (data.views ?? []).length > 0 && data.workspace !== undefined && (
        <WorkspaceLinks workspace={data.workspace} views={data.views ?? []} openResource={openResource} t={t} />
      )}
      {data.workspace !== undefined && (data.pipelines ?? []).map(p => (
        <PipelineLine key={p.id} pipeline={p} workspace={data.workspace as string} useResource={useResource} t={t} />
      ))}
    </section>
  )
}

/**
 * The run this Turn advanced: status (waiting for the researcher's reply or decision before "running"),
 * progress, active stage, pending checkpoints; links to its trace and artifacts.
 */
export function RunCard({ runId, workspace, useResource, openResource, t, experiment }: {
  runId: string
  workspace: string
  /** Experiment the Turn named, used until the run card records one. */
  experiment?: string
  useResource: ResearchTailProps['useResource']
  openResource: (address: string) => void
  t: T
}) {
  const address = rcAddress({ kind: 'trace', workspace, id: runId })
  const value = useResource<'rc'>(address).value
  const card = value?.kind === 'trace' ? value.card : undefined
  const active = card?.active?.[0]
  const pending = card?.pending_checkpoints ?? []
  const status = card === undefined ? undefined : runStatusOf(card)
  const dialog = active?.type === 'dialog'
  const stageLine = active === undefined ? '' : [
    `${active.id} ${active.title}`,
    dialog && (active.updates ?? 0) > 0 ? t('rc.run.dialog', { updates: active.updates ?? 0 }) : '',
    dialog && active.ready === true ? t('rc.run.dialog.ready') : '',
  ].filter(x => x !== '').join(' · ')
  return (
    <div className={css.card} data-research-run={runId} data-waiting={card?.waiting ?? ''}>
      <header className={css.head}>
        <span className={css.title}>{t('rc.run.title', { id: runId })}</span>
        {card !== undefined && status !== undefined && <Tag tone={status.tone}>{status.key !== undefined ? t(status.key as ResearchKey) : card.status}</Tag>}
        {card !== undefined && <span className={css.muted}>{t('rc.run.progress', { graph: card.graph, progress: card.progress })}</span>}
        <span className={css.spacer} />
        <Button size="sm" variant="ghost" onClick={() => { openResource(address) }}>{t('rc.tail.trace')}</Button>
      </header>
      {active !== undefined && <span className={css.muted}>{t('rc.run.active', { stage: stageLine })}</span>}
      {(active?.last_gates ?? []).filter(g => g.blocking === true).map((g, i) => (
        <span key={i} className={css.question} data-gate-blocked>{t('rc.run.blocked', { message: g.message ?? '' })}</span>
      ))}
      {pending.map(c => <span key={c.id} className={css.question}>{t('rc.run.checkpoint', { id: c.id, question: c.question ?? '' })}</span>)}
      {card?.budget !== undefined && (
        <details className={css.disclosure} data-run-usage>
          <summary>{t('rc.run.budget')}</summary>
          <span className={css.muted}>{t('rc.run.budget.line', {
            tokens: String(card.budget['tokens'] ?? '—'), calls: String(card.budget['calls'] ?? '—'),
            minutes: typeof card.budget['wall_s'] === 'number' ? Math.round(card.budget['wall_s'] / 60) : '—',
          })}</span>
        </details>
      )}
      {card?.graph === 'deep-research' && <ArtifactLinks workspace={workspace} openResource={openResource} t={t} />}
      {(card?.experiment ?? experiment) !== undefined && (
        <ExperimentLink workspace={workspace} id={(card?.experiment ?? experiment) as string} openResource={openResource} t={t} />
      )}
      {card !== undefined && <WorkspaceLinks workspace={workspace} views={card.graph === 'idea' ? ['ideas', 'map'] : ['map']} openResource={openResource} t={t} />}
    </div>
  )
}

/**
 * A background pipeline the Turn started: live status and progress line, read from its status file
 * until it settles. While it runs the card says the session continues by itself, so a Turn that ends
 * on "started PL-…" does not read as a finished conversation.
 */
export function PipelineLine({ pipeline, workspace, useResource, t }: {
  pipeline: PipelineRef
  workspace: string
  useResource: ResearchTailProps['useResource']
  t: T
}) {
  const resource = useResource<'rc'>(rcAddress({ kind: 'pipeline', workspace, id: pipeline.id }))
  const st = resource.value?.kind === 'pipeline' ? resource.value.status : undefined
  const status = st?.status
  const label = status === undefined ? undefined
    : ['running', 'done', 'failed', 'cancelled'].includes(status) ? t(`rc.pipeline.status.${status}` as ResearchKey) : status
  const kind = st?.kind ?? pipeline.kind
  const stage = st?.stage !== undefined && st.stage !== '' ? st.stage : pipeline.stage
  return (
    <div className={css.card} data-research-pipeline={pipeline.id} data-status={status}>
      <header className={css.head}>
        <span className={css.title}>{t('rc.pipeline.title', { id: pipeline.id })}</span>
        {label !== undefined && status !== undefined && <Tag tone={pipelineTone(status)}>{label}</Tag>}
        <span className={css.muted}>{[kind, stage].filter(x => x !== undefined && x !== '').join(' · ')}</span>
      </header>
      {st === undefined && <span className={css.muted} role="status">{resource.status === 'failed' ? t('rc.pipeline.unreadable') : t('rc.pipeline.loading')}</span>}
      {status === 'running' && <span className={css.muted}>{st?.progress !== undefined && st.progress !== '' ? st.progress : t('rc.pipeline.starting')}</span>}
      {status === 'running' && <span className={css.muted}>{t('rc.pipeline.waiting')}</span>}
      {status === 'done' && st?.summary !== undefined && st.summary !== '' && <span className={css.muted}>{st.summary}</span>}
      {status === 'failed' && <span className={css.question}>{`${st?.error?.error_class ?? 'error'}: ${st?.error?.message ?? ''}`}</span>}
    </div>
  )
}

/** A recorded handoff with the button that opens its target mode, pre-filled. */
export function HandoffCard({ handoff, onOpen, t }: { handoff: HandoffView; onOpen: (h: HandoffView) => void; t: T }) {
  const mode = handoffMode(handoff.to_mode)
  const modeName = mode === undefined ? handoff.to_mode : t(`mode.${mode}.title` as ResearchKey)
  return (
    <div className={css.card} data-research-handoff={handoff.id}>
      <header className={css.head}>
        <span className={css.title}>{t('rc.handoff.title', { mode: modeName })}</span>
        <Tag tone="quiet">{handoff.id}</Tag>
        <span className={css.spacer} />
        {mode !== undefined && <Button size="sm" variant="primary" onClick={() => { onOpen(handoff) }}>{t('rc.handoff.open', { mode: modeName })}</Button>}
      </header>
      {handoff.brief !== '' && <p className={css.question}>{handoff.brief}</p>}
      {handoff.refs.length > 0 && (handoff.trust ?? []).length === 0 && <span className={css.muted}>{t('rc.handoff.refs', { refs: handoff.refs.slice(0, 12).join('、') })}</span>}
      {(handoff.trust ?? []).length > 0 && <TrustRefs trust={handoff.trust ?? []} t={t} />}
    </div>
  )
}

function AnswerCheck({ answer, useResource, openResource, runId, t }: {
  answer: TurnAnswer
  useResource: ResearchTailProps['useResource']
  openResource: (address: string) => void
  runId: string | undefined
  t: T
}) {
  const workspace = workspaceOfAnswerFile(answer.file)
  const address = workspace === undefined ? '' : rcAddress({ kind: 'answer', workspace, id: answer.answerId })
  const resource = useResource<'rc'>(address)
  const value = resource.value
  const record = value?.kind === 'answer' ? value.record : undefined
  const openEvidence = (id: string) => {
    if (workspace !== undefined) openResource(rcAddress({ kind: 'evidence', workspace, id }))
  }
  if (record !== undefined && nothingChecked(record)) return null
  return (
    <div className={css.card} data-research-answer={answer.answerId}>
      <header className={css.head}>
        <span className={css.title}>{t('rc.tail.title')}</span>
        <Tag tone="info">{t(`rc.tier.${answer.tier}` as ResearchKey)}</Tag>
        {answer.needsRevision && <Tag tone="warning">{t('rc.tail.revision')}</Tag>}
        <span className={css.spacer} />
        {workspace !== undefined && <Button size="sm" variant="ghost" onClick={() => { openResource(address) }}>{t('rc.tail.provenance')}</Button>}
        {workspace !== undefined && runId !== undefined && (
          <Button size="sm" variant="ghost" onClick={() => { openResource(rcAddress({ kind: 'trace', workspace, id: runId })) }}>{t('rc.tail.trace')}</Button>
        )}
      </header>
      {record === undefined
        ? <p className={css.muted} role="status">{resource.status === 'failed' ? t('rc.tail.failed') : t('rc.tail.loading')}</p>
        : <AnswerBody record={record} openEvidence={openEvidence} t={t} />}
    </div>
  )
}

/** A checked reply that states nothing to check (only questions or transitions, no references or conflicts). */
export function nothingChecked(record: AnswerRecord): boolean {
  return record.summary.factual === 0 && record.references.length === 0 && record.conflicts.length === 0
    && record.unknown_ids.length === 0
}

/** Verdict counts, references, unsupported sentences, and conflicts of one answer record. */
export function AnswerBody({ record, openEvidence, t }: { record: AnswerRecord; openEvidence: (id: string) => void; t: T }) {
  const [showUnsupported, setShowUnsupported] = useState(false)
  const { summary } = record
  const unsupported = record.sentences.filter(s => s.status === 'unsupported')
  const supported = (summary.by_status['verified'] ?? 0) + (summary.by_status['partial'] ?? 0)
  return (
    <>
      <div className={css.summary}>
        <Tag tone={record.verification?.passed === true ? 'success' : 'warning'}>
          {t(record.verification?.passed === true ? 'rc.usage.pass' : record.verification?.passed === false ? 'rc.usage.fail' : 'rc.usage.unknown')}
          {record.verification !== undefined ? ` · ${verificationKindLabel(record.verification.kind, t)}` : ''}
        </Tag>
        <span>{summary.factual > 0 ? t('rc.tail.supported', { supported, factual: summary.factual }) : t('rc.tail.noFactual')}</span>
        {VERDICT_ORDER.filter(v => (summary.by_status[v] ?? 0) > 0).map(v => (
          <Tag key={v} tone={verdictTone(v)}>{`${t(`rc.verdict.${v}` as ResearchKey)} ${summary.by_status[v]}`}</Tag>
        ))}
      </div>
      <TrustLine dims={record.sentences.map(x => x.dims)} scope={record.scope} t={t} />
      {record.references.length > 0 && (
        <ol className={css.refs} aria-label={t('rc.tail.references')}>
          {record.references.map(ref => (
            <li key={ref.n} className={css.ref} data-ref={ref.n}>
              <span className={css.refN}>[{ref.n}]</span>
              <span className={css.refBody}>
                <span className={css.refLine}>{ref.line.replace(/^\[\d+\]\s*/, '')}</span>
                <span className={css.chips}>
                  {ref.evidence.map(id => <EvidenceChip key={id} id={id} view={record.evidence[id]} onOpen={openEvidence} t={t} />)}
                </span>
              </span>
            </li>
          ))}
        </ol>
      )}
      {unsupported.length > 0 && (
        <div className={css.block}>
          <button type="button" className={css.disclosure} aria-expanded={showUnsupported}
            onClick={() => { setShowUnsupported(v => !v) }}>
            <span className={css.evChevron} data-open={showUnsupported}>▸</span>
            {t('rc.tail.unsupported', { count: unsupported.length })}
          </button>
          {showUnsupported && (
            <ul className={css.list}>
              {unsupported.map(s => (
                <li key={s.index} className={css.sentence} data-status={s.status}>
                  <span>{s.text}</span>
                  {s.problems.length > 0 && <span className={css.muted}>{t('rc.answer.problems', { problems: problemsLabel(s.problems, t) })}</span>}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {record.conflicts.length > 0 && (
        <div className={css.block}>
          <div className={css.blockTitle}>{t('rc.tail.conflicts', { count: record.conflicts.length })}</div>
          {record.conflicts.map(c => (
            <div key={c.id} className={css.conflict} data-conflict={c.id}>
              <Tag tone="warning">{c.cause_label}</Tag>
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
        </div>
      )}
    </>
  )
}


/** One reasoning chain: hops with status, broken links with repairs, and the conclusion. */
export function ChainCard({ chain, t }: { chain: ChainView; t: T }) {
  const conclusion = chain.conclusion
  const broken = conclusion?.broken_hops ?? []
  return (
    <div className={css.card} data-research-chain={chain.id ?? ''}>
      <header className={css.head}>
        <span className={css.title}>{t('rc.chain.title')}</span>
        {chain.id !== undefined && <Tag tone="quiet">{chain.id}</Tag>}
      </header>
      <p className={css.question}>{chain.question}</p>
      <ol className={css.hops}>
        {chain.hops.map(hop => (
          <li key={hop.id} className={css.hop} data-hop={hop.id} data-status={hop.status}>
            <Tag tone={hopTone(hop.status)}>{`${hop.id} ${t(`rc.hop.${hop.status}` as ResearchKey)}`}</Tag>
            <div className={css.hopBody}>
              <span>{hop.subq}</span>
              {hop.answer !== undefined && hop.answer !== '' && <span className={css.hopAnswer}>{hop.answer}</span>}
              <span className={css.muted}>
                {t('rc.chain.evidence', { count: hop.evidence?.length ?? 0 })}
                {(hop.repair ?? []).length > 0 ? ` · ${t('rc.chain.repair', { actions: (hop.repair ?? []).join(' → ') })}` : ''}
              </span>
            </div>
          </li>
        ))}
      </ol>
      {conclusion?.text !== undefined && conclusion.text !== '' && (
        <div className={css.conclusion}>
          <span className={css.blockTitle}>{t('rc.chain.conclusion')}</span>
          <span>{conclusion.text}</span>
          <span className={css.muted}>
            {conclusion.strength !== undefined ? t('rc.chain.strength', { strength: conclusion.strength }) : ''}
            {broken.length > 0 ? ` · ${t('rc.chain.broken', { hops: broken.join(', ') })}` : ''}
          </span>
        </div>
      )}
    </div>
  )
}

/** A decision card whose pending state is checked against the live run card, so an old Turn's card stops offering buttons once decided. */
function LiveDecision({ decision, workspace, useResource, openResource, send, t }: {
  decision: DecisionView
  workspace: string | undefined
  useResource: ResearchTailProps['useResource']
  openResource: (address: string) => void
  send?: (text: string) => void
  t: T
}) {
  const runId = decision.runId
  const address = workspace !== undefined && runId !== undefined ? rcAddress({ kind: 'trace', workspace, id: runId }) : undefined
  const value = useResource<'rc'>(address ?? 'dsh-resource://rc/invalid').value
  const card = address !== undefined && value?.kind === 'trace' ? value.card : undefined
  const pendingLive = card === undefined ? undefined : (card.pending_checkpoints ?? []).some(c => c.id === decision.id)
  const openEvidence = (id: string) => { if (workspace !== undefined) openResource(rcAddress({ kind: 'evidence', workspace, id })) }
  return <DecisionCard decision={decision} pendingLive={pendingLive} workspace={workspace} openResource={openResource} openEvidence={openEvidence}
    {...send !== undefined ? { send } : {}} t={t} />
}

/**
 * Feedback notification (D2): what an experiment did to the literature — each change with its effect,
 * the literature evidence it is about (opens the evidence), the experiment's claim, the literature claims
 * and survey sentences resting on it — and the decisions flagged for review (opens topic memory).
 */
export function FeedbackCard({ note, workspace, openResource, t }: { note: FeedbackNote; workspace: string | undefined; openResource: (address: string) => void; t: T }) {
  const count = (e: string) => note.changes.filter(c => c.effect === e).length
  const open = (kind: 'evidence' | 'experiment' | 'memory' | 'map', id: string) => {
    if (workspace !== undefined) openResource(rcAddress({ kind, workspace, id }))
  }
  const experiments = [...new Set(note.changes.map(c => c.experiment).filter(x => x !== ''))]
  return (
    <div className={css.card} data-research-feedback>
      <header className={css.head}>
        <span className={css.title}>{t('rc.feedback.title')}</span>
        {(['strengthens', 'weakens', 'overturns'] as const).map(e => count(e) > 0 && (
          <Tag key={e} tone={effectTone(e)}>{t(`rc.feedback.count.${e}`, { count: count(e) })}</Tag>
        ))}
        <span className={css.spacer} />
        {workspace !== undefined && <Button size="sm" variant="ghost" onClick={() => { open('map', 'current') }}>{t('rc.feedback.map')}</Button>}
      </header>
      <ul className={css.list}>
        {note.changes.slice(0, 12).map(c => (
          <li key={c.id} className={css.sentence} data-feedback={c.id} data-effect={c.effect}>
            <span className={css.feedbackRow}>
              <Tag tone={effectTone(c.effect)}>{['strengthens', 'weakens', 'overturns'].includes(c.effect)
                ? t(`rc.feedback.effect.${c.effect as 'strengthens' | 'weakens' | 'overturns'}`) : c.effect}</Tag>
              <span className={css.muted}>{c.kind === 'order' || c.kind === 'reproduction' ? t(`rc.feedback.kind.${c.kind}`) : c.kind === 'value' ? t('rc.feedback.kind.value') : c.kind}</span>
              {c.targets.map(id => (
                <button key={id} type="button" className={css.chip} onClick={() => { open('evidence', id) }}>{id}</button>
              ))}
            </span>
            {c.reason !== undefined && c.reason !== '' && <span>{c.reason}</span>}
            <span className={css.muted}>
              {[c.claim !== undefined ? t('rc.feedback.ours', { id: c.claim }) : '',
                (c.claims ?? []).length > 0 ? t('rc.feedback.claims', { ids: (c.claims ?? []).join('、') }) : '',
                (c.survey ?? []).length > 0 ? t('rc.feedback.survey', { count: (c.survey ?? []).length }) : ''].filter(x => x !== '').join(' · ')}
            </span>
          </li>
        ))}
      </ul>
      <div className={css.chips}>
        {experiments.map(x => (
          <button key={x} type="button" className={css.chip} onClick={() => { open('experiment', x) }}>{t('rc.link.experiment', { id: x })}</button>
        ))}
        {note.decisions.length > 0 && (
          <button type="button" className={css.chip} data-feedback-review onClick={() => { open('memory', 'current') }}>
            {t('rc.feedback.review', { ids: note.decisions.join('、') })}
          </button>
        )}
      </div>
    </div>
  )
}

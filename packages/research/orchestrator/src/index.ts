/**
 * @research-copilot/dsh-rc-orchestrator — the thin dsh adapter over the
 * research-core runtime (Python, `research-copilot/research-core`). The stage
 * graph, gates, checkpoints, and pipelines all live in research-core and are
 * reached through the `rc_*` MCP tools; this plugin only connects them to the
 * host:
 *
 * 1. Job bridge — a tool result announcing a running pipeline
 *    (`rc_pipeline_start`, `rc_reason` past its wait, any `rc_*` result with
 *    `status: running` + `status_file`) becomes an owned `rc-pipeline` job.
 *    The job polls the status file, shows its progress line, settles with the
 *    pipeline's summary (the model is notified by the jobs controller), and a
 *    job kill writes research-core's cancel marker.
 * 2. State card — a runtime-context section with the active run's card
 *    (`.rc/runs/<id>/card.md`), running pipelines, and a pending handoff for
 *    the session's mode, so the model sees where the run stands each request.
 * 3. Run record — `rc/run` and `rc/pipeline` log-only events folded into the
 *    client-visible `rcRun` projection for the Web UI and resumed sessions.
 * 4. Stop reminder — when a research-preset agent is about to end its turn
 *    while its run's stage is still active (no submit, checkpoint, or running
 *    pipeline), it is steered once to submit, propose, or explain. A dialog
 *    stage (the Chat mentor's clarify and literature stages) advances one
 *    researcher reply at a time, so ending the turn on a question is its normal
 *    state: it is reminded only once its gates already pass, to submit it.
 *    Turn hold — when the agent is about to end its turn while one of its
 *    pipelines still runs, the turn stays open (the conversation keeps showing
 *    work in progress) until a pipeline settles, the user writes, or the turn
 *    is stopped; a settled pipeline is handed to the agent as steering so it
 *    continues in the same turn instead of being woken later by a new one.
 * 5. Answer contract — a verified-tier `rc_answer` that reports
 *    `needs_revision` is remembered; ending the turn without re-checking
 *    steers the agent once to revise and call `rc_answer(revision=1)`.
 * 6. Repeat guard — an identical call (same tool, same arguments) that keeps
 *    failing is refused with the last structured error, instead of being
 *    retried blindly.
 *
 * ⚑ D:5/CHINA FLAG: host is DeepSeek Harness (DeepSeek AI, MIT).
 * ⚠ COMPLIANCE REVIEW: derivative software. Subject to Legal/Export Compliance approval.
 * @module @research-copilot/dsh-rc-orchestrator
 */

import { statSync } from 'node:fs'
import type { Context } from '@deepseek-ai/cordis'
import z from '@deepseek-ai/schemastery'
import type { Agent } from '@deepseek-ai/dsh-agent'
import type { JobHandle, JobId, JobOutcome, JobView } from '@deepseek-ai/dsh-jobs'
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import type { Session, SessionEventMap, UserMessage } from '@deepseek-ai/dsh-session'
import type {} from '@deepseek-ai/dsh-session-projection'
import type {} from '@deepseek-ai/dsh-system-prompt'
import type { PostToolDecision, PreToolDecision } from '@deepseek-ai/dsh-tools'
import {
  activeRunId,
  clamp,
  errorClassOf,
  isRcTool,
  isRcWorkspace,
  modeOfPreset,
  parseToolJson,
  pipelineRefOf,
  rawToolName,
  readCard,
  readJson,
  rcPath,
  renderStateCard,
  RepeatGuard,
  statusFileExists,
  summarizeCard,
  summarizePipeline,
  workspaceArg,
  writeCancelMarker,
  type ActiveRunFile,
  type PipelineRef,
  type PipelineStatusFile,
} from './rc-files.ts'
import { applyRcEvent, rcRunStateSchema, type RcRunState } from './types.ts'

export * from './types.ts'
export * from './rc-files.ts'

declare module '@deepseek-ai/dsh-session-projection/types' {
  interface SessionProjectionStateMap {
    /** Owned by @deepseek-ai/dsh-agent-preset-registry; read here to tell research presets apart. */
    agentPreset: string | null
  }
}

export const name = 'rc-orchestrator'
export const inject = ['sessionProjections']

/** Plugin configuration. */
export interface Config {
  /** Status-file polling interval of bridged pipelines, ms. */
  pollIntervalMs: number
  /** A running pipeline whose status file has not changed for this long is failed as stalled, ms. */
  staleAfterMs: number
  /** After a kill, how long to wait for research-core to confirm cancellation before settling, ms. */
  cancelGraceMs: number
  /** Character cap of the state-card context. */
  stateCardMaxChars: number
  /** Steer a research-preset agent once when it stops while its run's stage is still active. */
  stopReminder: boolean
  /** Keep the turn open while the session's pipelines run, and continue it when one settles. */
  holdTurn: boolean
  /** Longest a turn is held for running pipelines before it closes (the pipeline then reports by itself), ms. */
  holdMaxMs: number
  /** Reminders per run stage round (across turns). */
  maxRemindersPerStage: number
  /** Which calls the repeat guard covers: research-core tools, every MCP tool, or none. */
  repeatGuard: 'rc' | 'mcp' | 'off'
  /** Consecutive identical failures before the guard refuses (fatal: 1, transient: this + 1). */
  repeatFailureLimit: number
}

export const Config: z<Config> = z.object({
  pollIntervalMs: z.number().min(200).default(2000),
  staleAfterMs: z.number().min(10_000).default(30 * 60_000),
  cancelGraceMs: z.number().min(0).default(60_000),
  stateCardMaxChars: z.number().min(400).default(3200),
  stopReminder: z.boolean().default(true),
  holdTurn: z.boolean().default(true),
  holdMaxMs: z.number().min(1000).default(6 * 60 * 60_000),
  maxRemindersPerStage: z.number().min(0).default(2),
  repeatGuard: z.union(['rc', 'mcp', 'off'] as const).default('mcp'),
  repeatFailureLimit: z.number().min(1).default(2),
})

/** research-core tools whose success changes the active run's state. */
const RUN_TOOLS = new Set([
  'rc_run_start', 'rc_stage_submit', 'rc_stage_propose', 'rc_checkpoint', 'rc_checkpoint_detail', 'rc_checkpoint_resolve',
  'rc_run_finalize', 'rc_stage_card', 'rc_handoff', 'rc_qcard_update',
])

/** Tools that count as progress on the active stage within a turn. */
const ADVANCING_TOOLS = new Set([
  'rc_run_start', 'rc_stage_submit', 'rc_stage_propose', 'rc_checkpoint', 'rc_checkpoint_detail', 'rc_checkpoint_resolve', 'rc_run_finalize',
  'rc_handoff',
])

const SOURCE = { kind: 'rc-orchestrator' } as const

/** A bridged pipeline and the session that owns its job. */
interface Bridged {
  id: string
  kind: string
  jobId: string
  progress: string
  sessionId: string
}

/** Per-session bookkeeping. */
interface SessionState {
  /** Research workspace last addressed by an rc tool call (else the session cwd). */
  workspace?: string
  /** When the agent's current turn started (agent/status → running). */
  turnStartedAt: number
  /** Last time an advancing run tool succeeded. */
  advancedAt: number
  /** Reminders sent per `<run>/<stage>/<round>`. */
  reminders: Map<string, number>
  /** Turn number of the last reminder. */
  remindedTurn: number
  /** A verified-tier answer that owes its one revision (from rc_answer). */
  pendingRevision?: { answerId: string; unsupported: string[] }
  /** Answers already reminded about. */
  revisionReminded: Set<string>
}

/**
 * Append one rc event; recording failure is logged and never breaks the call.
 * @param ctx - plugin context (for the logger).
 * @param session - the session to record into.
 * @param type - event type.
 * @param data - event data.
 */
function record<T extends 'rc/run' | 'rc/pipeline'>(ctx: Context, session: Session, type: T, data: SessionEventMap[T]): void {
  const append = session.append.bind(session) as <E extends 'rc/run' | 'rc/pipeline'>(event: E, value: SessionEventMap[E]) => void
  try {
    append(type, data)
  } catch (error: unknown) {
    ctx.logger.warn(`rc-orchestrator: ${type} append failed: ${String(error)}`)
  }
}

/** One plugin-sourced notice for the next model request. */
function notice(text: string, summary: string): UserMessage {
  return createUserMessage({ content: [{ type: 'text', text }], source: { ...SOURCE, form: 'notice', summary: clamp(summary, 120) } })
}

/** Status-file modification time, or 0. */
function mtimeOf(path: string): number {
  try {
    return statSync(path).mtimeMs
  } catch {
    return 0
  }
}

/** Model-facing completion text of a settled pipeline. */
export function outcomeText(st: PipelineStatusFile): string {
  const head = `ResearchCopilot 流水线 ${st.id}（${st.kind ?? ''}）`
  const stage = st.stage !== undefined && st.stage !== '' ? `\n它属于运行 ${st.run_id ?? ''} 的阶段 ${st.stage}：检查结果后调用 rc_stage_submit(stage="${st.stage}")。` : ''
  switch (st.status) {
    case 'done':
      return `${head}已完成：${st.summary ?? ''}\n结果：rc_pipeline_result(pipeline_id="${st.id}")${st.result_file !== undefined ? `（文件 ${st.result_file}）` : ''}${stage}`
    case 'failed':
      return `${head}失败（${st.error?.error_class ?? 'unknown'}）：${st.error?.message ?? ''}\n根据错误修正输入后重新启动，或改用其他方法。`
    case 'cancelled':
      return `${head}已取消。`
    default:
      return `${head}状态：${st.status}`
  }
}

/**
 * Track the answer contract: a verified-tier rc_answer that reports
 * `needs_revision` owes one revision; a later check without it settles it.
 * @param s - session bookkeeping.
 * @param value - parsed rc_answer result.
 */
export function trackAnswer(s: { pendingRevision?: { answerId: string; unsupported: string[] } }, value: Record<string, unknown>): void {
  const answerId = typeof value['answer_id'] === 'string' ? value['answer_id'] : ''
  if (answerId === '') return
  if (value['needs_revision'] === true) {
    const list = Array.isArray(value['unsupported']) ? value['unsupported'] : []
    const unsupported = list
      .map(u => (u !== null && typeof u === 'object' && typeof (u as Record<string, unknown>)['text'] === 'string' ? (u as Record<string, string>)['text'] : ''))
      .filter((t): t is string => t !== '')
    s.pendingRevision = { answerId, unsupported }
  } else {
    delete s.pendingRevision
  }
}

/** Steering text for an answer that owes its revision. */
export function revisionText(p: { answerId: string; unsupported: string[] }): string {
  return [
    `[ResearchCopilot] 回答 ${p.answerId} 按 verified 档核验后有较多句子未获原文支持，需要修订一次再给出：`,
    ...p.unsupported.slice(0, 6).map(t => `- ${clamp(t, 160)}`),
    '重读相关原文（rc_read_passage / rc_get_table），修正或删去这些句子（推测改标 [[MK]] 并说明），然后调用 rc_answer(text, tier="verified", revision=1)，输出它返回的 markdown。',
  ].join('\n')
}

/**
 * Plugin entry.
 * @param ctx - plugin context.
 * @param config - resolved configuration.
 */
export function apply(ctx: Context, config: Config): void {
  const sessions = new Map<string, SessionState>()
  const bridged = new Map<string, Bridged>()
  /** Model-facing outcome text of settled bridged jobs, by job id (read by the turn hold). */
  const outcomes = new Map<string, string>()
  /** Turn holds waiting for new input, by session id. */
  const inputWaiters = new Map<string, () => void>()
  const guard = new RepeatGuard(config.repeatFailureLimit)
  const timers = new Set<ReturnType<typeof setInterval>>()

  ctx.effect(() => () => {
    for (const t of timers) clearInterval(t)
    timers.clear()
  }, 'rc-orchestrator timers')

  const stateOf = (session: Session): SessionState => {
    let s = sessions.get(session.id)
    if (s === undefined) {
      s = { turnStartedAt: 0, advancedAt: 0, reminders: new Map(), remindedTurn: -1, revisionReminded: new Set() }
      sessions.set(session.id, s)
    }
    return s
  }

  const workspaceOf = (session: Session): string | undefined => sessions.get(session.id)?.workspace ?? session.header.cwd

  const presetOf = (session: Session): string | null => {
    try {
      return ctx.sessionProjections.stateOf(session, 'agentPreset') ?? null
    } catch {
      return null
    }
  }

  // ── run record projection ────────────────────────────────────────────────
  ctx.sessionProjections.register({
    key: 'rcRun',
    stateVersion: 1,
    stateSchema: rcRunStateSchema,
    init: (): RcRunState => ({ run: null, pipelines: [] }),
    apply: (state, event) => (event.type === 'rc/run' || event.type === 'rc/pipeline' ? applyRcEvent(state, event) : state),
    wire: { viewSchema: rcRunStateSchema, view: state => state },
  })

  // ── state card ───────────────────────────────────────────────────────────
  ctx.inject(['systemPrompt'], (scope: Context) => {
    scope.systemPrompt.context({
      name: 'rc:state-card',
      order: 130,
      text: (context) => {
        const session = context.agent?.session
        if (session === undefined) return ''
        try {
          const workspace = workspaceOf(session)
          if (workspace === undefined) return ''
          const running = [...bridged.values()]
            .filter(b => b.sessionId === session.id)
            .map(b => ({ id: b.id, kind: b.kind, progress: b.progress, jobId: b.jobId }))
          return renderStateCard({ workspace, mode: modeOfPreset(presetOf(session)), running, maxChars: config.stateCardMaxChars })
        } catch (error: unknown) {
          ctx.logger.warn(`rc-orchestrator: state card failed: ${String(error)}`)
          return ''
        }
      },
    })
  })

  // ── job bridge ───────────────────────────────────────────────────────────
  const bridge = (agent: Agent, ref: PipelineRef): string | undefined => {
    if (bridged.has(ref.id)) return bridged.get(ref.id)?.jobId
    const jobs = ctx.get('jobs')
    if (jobs === undefined) return undefined
    const first = readJson<PipelineStatusFile>(ref.statusFile)
    const kind = first?.kind ?? 'pipeline'
    const session = agent.session
    const entry: Bridged = { id: ref.id, kind, jobId: '', progress: first?.progress ?? '', sessionId: session.id }
    const jobId = jobs.start({
      kind: 'rc-pipeline',
      label: `${kind} ${ref.id}`,
      owner: agent.id,
      run: (job: JobHandle) => {
        let settle!: (outcome: JobOutcome) => void
        const done = new Promise<JobOutcome>((resolve) => { settle = resolve })
        let settled = false
        let lastChange = Date.now()
        let lastMtime = mtimeOf(ref.statusFile)
        let cancelAt = 0
        const finish = (outcome: JobOutcome, st?: PipelineStatusFile): void => {
          if (settled) return
          settled = true
          clearInterval(timer)
          timers.delete(timer)
          bridged.delete(ref.id)
          if (st !== undefined) record(ctx, session, 'rc/pipeline', summarizePipeline(st, String(job.id), new Date().toISOString()))
          outcomes.set(String(job.id), outcome.result ?? `ResearchCopilot 流水线 ${ref.id}：${outcome.detail ?? outcome.status}`)
          if (outcomes.size > 200) outcomes.delete(outcomes.keys().next().value as string)
          settle(outcome)
        }
        const poll = (): void => {
          if (settled) return
          if (!statusFileExists(ref.statusFile)) {
            finish({ status: 'failed', detail: 'status file disappeared', result: `ResearchCopilot 流水线 ${ref.id} 的状态文件已不存在（工作区被移动或删除）。` })
            return
          }
          const mtime = mtimeOf(ref.statusFile)
          if (mtime !== lastMtime) {
            lastMtime = mtime
            lastChange = Date.now()
          }
          const st = readJson<PipelineStatusFile>(ref.statusFile)
          if (st === undefined) return // mid-write; next tick
          if (st.status === 'running') {
            const line = st.progress ?? ''
            if (line !== entry.progress) {
              entry.progress = line
              job.updateProgress(line)
              job.append(`${line}\n`, { channel: 'log' })
            }
            if (cancelAt > 0 && Date.now() - cancelAt > config.cancelGraceMs) {
              finish({ status: 'killed', detail: 'cancel not confirmed by research-core' }, { ...st, status: 'cancelled' })
            } else if (cancelAt === 0 && Date.now() - lastChange > config.staleAfterMs) {
              finish({
                status: 'failed',
                detail: 'stalled',
                result: `ResearchCopilot 流水线 ${ref.id} 超过 ${Math.round(config.staleAfterMs / 60_000)} 分钟无进展（服务可能已重启）。可用 rc_pipeline_status 查看，必要时重新启动。`,
              }, { ...st, status: 'failed', error: { error_class: 'resource', message: 'stalled' } })
            }
            return
          }
          const text = outcomeText(st)
          if (st.status === 'done') finish({ status: 'completed', detail: clamp(st.summary ?? 'done', 160), result: text }, st)
          else if (st.status === 'cancelled') finish({ status: 'killed', detail: 'cancelled', result: text }, st)
          else finish({ status: 'failed', detail: clamp(`${st.error?.error_class ?? 'error'}: ${st.error?.message ?? ''}`, 160), result: text }, st)
        }
        const timer = setInterval(poll, config.pollIntervalMs)
        timers.add(timer)
        if (entry.progress !== '') job.updateProgress(entry.progress)
        return {
          cancel: (reason?: string) => {
            if (settled || cancelAt > 0) return
            cancelAt = Date.now()
            try {
              writeCancelMarker(ref.statusFile)
            } catch (error: unknown) {
              ctx.logger.warn(`rc-orchestrator: cancel marker for ${ref.id} failed: ${String(error)}`)
              finish({ status: 'killed', detail: reason ?? 'cancelled' })
            }
          },
          done,
        }
      },
    })
    entry.jobId = String(jobId)
    bridged.set(ref.id, entry)
    if (first !== undefined) record(ctx, session, 'rc/pipeline', summarizePipeline(first, entry.jobId, new Date().toISOString()))
    return entry.jobId
  }

  // ── run record + turn bookkeeping ────────────────────────────────────────
  const recordRun = (session: Session, workspace: string): void => {
    const active = readJson<ActiveRunFile>(rcPath(workspace, 'active_run.json'))
    const runId = active?.run_id !== undefined && active.run_id !== '' ? active.run_id : active?.last_run ?? ''
    const card = readCard(workspace, runId)
    if (card === undefined) return
    record(ctx, session, 'rc/run', summarizeCard(card, workspace, new Date().toISOString()))
  }

  ctx.on('agent/status', ({ agent, status }) => {
    if (status === 'running') stateOf(agent.session).turnStartedAt = Date.now()
  })

  ctx.on('agent/disposed', ({ agent }) => {
    sessions.delete(agent.session.id)
    guard.clearScope(agent.session.id)
  })

  // ── repeat guard (pre) ───────────────────────────────────────────────────
  const guarded = (toolName: string): boolean => {
    if (config.repeatGuard === 'off') return false
    if (config.repeatGuard === 'rc') return isRcTool(toolName)
    return rawToolName(toolName) !== undefined
  }

  ctx.on('tools/pre-execute', async (exec, next): Promise<PreToolDecision> => {
    if (exec.agent !== undefined && guarded(exec.name)) {
      const reason = guard.check(RepeatGuard.key(exec.agent.session.id, exec.name, exec.arguments))
      if (reason !== undefined) return { kind: 'deny', reason }
    }
    return next()
  })

  // ── post-execute: guard accounting, job bridge, run record ──────────────
  ctx.on('tools/post-execute', async (exec, result, next): Promise<PostToolDecision> => {
    const downstream = await next()
    const agent = exec.agent
    if (agent === undefined) return downstream
    const contexts: UserMessage[] = []
    try {
      if (guarded(exec.name)) {
        const key = RepeatGuard.key(agent.session.id, exec.name, exec.arguments)
        if (result.isError) {
          const { errorClass, message } = errorClassOf(result.content)
          guard.failed(key, errorClass, message)
        } else {
          guard.succeeded(key)
        }
      }
      const raw = rawToolName(exec.name)
      if (raw === undefined || !raw.startsWith('rc_') || result.isError) return downstream
      const s = stateOf(agent.session)
      const ws = workspaceArg(exec.arguments)
      if (ws !== undefined) s.workspace = ws
      const workspace = ws ?? workspaceOf(agent.session)
      const value = parseToolJson(result.content)
      if (raw === 'rc_answer' && value !== undefined) trackAnswer(s, value)
      const ref = pipelineRefOf(value)
      if (ref !== undefined) {
        const jobId = bridge(agent, ref)
        if (jobId !== undefined) {
          contexts.push(notice(
            config.holdTurn
              ? `流水线 ${ref.id} 已登记为后台任务 ${jobId}。本轮会保持进行中：你结束回复后程序等待它完成或失败，再把结果交给你在本轮继续。期间可以做不依赖它的工作；不要轮询 rc_pipeline_status，也不要用 job_output 等待它。`
              : `流水线 ${ref.id} 已登记为后台任务 ${jobId}，完成或失败时会自动通知。期间可以继续其他工作；不要轮询 rc_pipeline_status。`,
            `rc pipeline ${ref.id} → job ${jobId}`,
          ))
        }
      }
      if (RUN_TOOLS.has(raw) && workspace !== undefined && isRcWorkspace(workspace)) {
        if (ADVANCING_TOOLS.has(raw)) s.advancedAt = Date.now()
        recordRun(agent.session, workspace)
      }
    } catch (error: unknown) {
      ctx.logger.warn(`rc-orchestrator: post-execute bookkeeping failed for ${exec.name}: ${String(error)}`)
    }
    if (contexts.length === 0) return downstream
    return { ...downstream, additionalContexts: [...contexts, ...downstream.additionalContexts ?? []] } as PostToolDecision
  })

  // ── stop reminder ────────────────────────────────────────────────────────
  /** Steer once when the agent stops with a revision owed or its run's stage still open; returns whether it steered. */
  const remind = (agent: Agent, turn: number): boolean => {
    if (!config.stopReminder) return false
    const session = agent.session
    if (modeOfPreset(presetOf(session)) === '') return false
    const s = stateOf(session)
    if (s.remindedTurn === turn) return false
    const pending = s.pendingRevision
    if (pending !== undefined && !s.revisionReminded.has(pending.answerId)) {
      s.revisionReminded.add(pending.answerId)
      s.remindedTurn = turn
      agent.steer(createUserMessage({ content: [{ type: 'text', text: revisionText(pending) }], source: { ...SOURCE, form: 'notice', summary: `answer ${pending.answerId} owes a revision` } }))
      return true
    }
    const workspace = workspaceOf(session)
    if (workspace === undefined || !isRcWorkspace(workspace)) return false
    if (s.advancedAt >= s.turnStartedAt && s.turnStartedAt > 0) return false
    if ([...bridged.values()].some(b => b.sessionId === session.id)) return false
    const runId = activeRunId(workspace)
    const card = readCard(workspace, runId)
    if (card === undefined || card.status !== 'running') return false
    if (card.mode !== modeOfPreset(presetOf(session))) return false
    if ((card.pending_checkpoints ?? []).length > 0) return false
    const stage = card.active?.find(a => a.status === 'active')
    if (stage === undefined) return false
    const dialog = stage.type === 'dialog'
    if (dialog && stage.ready !== true) return false
    const key = `${runId}/${stage.id}/${stage.round ?? 0}`
    const sent = s.reminders.get(key) ?? 0
    if (sent >= config.maxRemindersPerStage) return false
    s.reminders.set(key, sent + 1)
    s.remindedTurn = turn
    const name = `运行 ${runId} 的阶段 ${stage.id}${stage.title !== undefined ? `（${stage.title}）` : ''}`
    const text = dialog
      ? [
          `[ResearchCopilot] ${name}的放行条件已满足（程序按问题卡检查）。`,
          `- 研究者没有新的补充：调用 rc_stage_submit(stage="${stage.id}", outputs={qcard: <问题卡 ID>})；`,
          '- 本轮刚向研究者提了问题、需要等回答：直接结束本轮，下一轮再提交。',
        ].join('\n')
      : [
          `[ResearchCopilot] ${name}仍在进行，本轮没有提交或请求确认。`,
          `- 已完成该阶段目标：调用 rc_stage_submit(stage="${stage.id}", outputs={…})，由程序检查门槛；`,
          '- 需要再来一轮、回退或跳过：调用 rc_stage_propose；',
          '- 需要用户决定：调用 rc_checkpoint 并停下等待；',
          '- 确实无法继续：向用户说明阻塞原因与已完成的部分。',
        ].join('\n')
    agent.steer(createUserMessage({ content: [{ type: 'text', text }], source: { ...SOURCE, form: 'notice', summary: `stage ${stage.id} still active` } }))
    return true
  }

  // ── turn hold ────────────────────────────────────────────────────────────
  ctx.on('agent/inbox/inserted', ({ agent }) => {
    inputWaiters.get(agent.session.id)?.()
  })

  /**
   * Keep the closing turn open while this session's pipelines run. Resolves when one settles (its outcome
   * is steered back so the agent continues in this turn; the registry marks an awaited settlement as
   * delivered, so no separate completion notice follows), when new input reaches the inbox (the loop
   * takes it), when the turn is stopped, or after `holdMaxMs` (the turn closes; the pipeline reports later).
   */
  const hold = async (agent: Agent, signal: AbortSignal): Promise<void> => {
    const session = agent.session
    const mine = [...bridged.values()].filter(b => b.sessionId === session.id && b.jobId !== '')
    if (mine.length === 0) return
    const jobs = ctx.get('jobs')
    if (jobs === undefined || typeof jobs.wait !== 'function') return
    if (agent.inbox.nextTurn.length > 0 || agent.inbox.nextStep.length > 0) return
    const stop = new AbortController()
    const onAbort = (): void => { stop.abort() }
    signal.addEventListener('abort', onAbort, { once: true })
    let wake!: () => void
    const woken = new Promise<void>((resolve) => { wake = resolve })
    inputWaiters.set(session.id, wake)
    const waits: Promise<{ b: Bridged; view: JobView } | undefined>[] = mine.map(b =>
      jobs.wait(b.jobId as JobId, config.holdMaxMs, agent.id, stop.signal).then(view => ({ b, view }), () => undefined))
    try {
      const stopped = new Promise<void>((resolve) => { stop.signal.addEventListener('abort', () => { resolve() }, { once: true }) })
      await Promise.race([...waits, woken, stopped])
    } finally {
      stop.abort()
      if (inputWaiters.get(session.id) === wake) inputWaiters.delete(session.id)
      signal.removeEventListener('abort', onAbort)
    }
    if (signal.aborted) return
    const settled = (await Promise.all(waits)).filter((w): w is { b: Bridged; view: JobView } =>
      w !== undefined && w.view.status !== 'running' && w.view.status !== 'stopping')
    if (settled.length === 0) return
    const text = [
      '[ResearchCopilot] 后台流水线已结束，本轮继续：',
      ...settled.map(w => outcomes.get(w.b.jobId) ?? `流水线 ${w.b.id}：${w.view.status}`),
    ].join('\n\n')
    agent.steer(createUserMessage({
      content: [{ type: 'text', text }],
      source: { ...SOURCE, form: 'notice', summary: clamp(`pipelines settled: ${settled.map(w => w.b.id).join(', ')}`, 120) },
    }))
  }

  ctx.on('agent/turn-stopping', async ({ agent, turn, signal }) => {
    if (signal.aborted) return
    if (remind(agent, turn)) return
    if (config.holdTurn) await hold(agent, signal)
  })
}

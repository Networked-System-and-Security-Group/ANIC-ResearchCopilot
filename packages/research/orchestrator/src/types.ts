/**
 * Session events, projection state, and module augmentations owned by the
 * rc-orchestrator plugin. Both events are log-only: they record what the
 * research-core runtime reported so the Web UI and a resumed session see the
 * same run state, and never enter the model transcript.
 * @module @research-copilot/dsh-rc-orchestrator/types
 */

import { z } from 'zod'
import type { ContextFormed } from '@deepseek-ai/dsh-llm'

/** Compact view of one stage-graph run, taken from `.rc/runs/<id>/card.json`. */
export interface RcRunSummary {
  runId: string
  mode: string
  graph: string
  /** `running` | `finalized` | `abandoned` … as research-core reports it. */
  status: string
  /** `<passed>/<total>` stages. */
  progress: string
  /** Deliverable level reached so far (anytime levels); empty before the first. */
  level: string
  /** The first active stage, or empty when none is active. */
  stage: string
  stageTitle: string
  stageStatus: string
  round: number
  maxRounds: number
  pendingCheckpoints: { id: string; question: string }[]
  /** Absolute research workspace the run belongs to. */
  workspace: string
  at: string
}

/** One background pipeline bridged into a dsh job. */
export interface RcPipelineSummary {
  id: string
  kind: string
  /** `running` | `done` | `failed` | `cancelled`. */
  status: string
  progress: string
  jobId: string
  summary: string
  at: string
}

/** Projection state of the `rcRun` unit: the latest run summary and recent pipelines. */
export interface RcRunState {
  run: RcRunSummary | null
  pipelines: RcPipelineSummary[]
}

export const rcRunSummarySchema = z.object({
  runId: z.string(),
  mode: z.string(),
  graph: z.string(),
  status: z.string(),
  progress: z.string(),
  level: z.string(),
  stage: z.string(),
  stageTitle: z.string(),
  stageStatus: z.string(),
  round: z.number(),
  maxRounds: z.number(),
  pendingCheckpoints: z.array(z.object({ id: z.string(), question: z.string() })),
  workspace: z.string(),
  at: z.string(),
})

export const rcPipelineSummarySchema = z.object({
  id: z.string(),
  kind: z.string(),
  status: z.string(),
  progress: z.string(),
  jobId: z.string(),
  summary: z.string(),
  at: z.string(),
})

export const rcRunStateSchema = z.object({
  run: rcRunSummarySchema.nullable(),
  pipelines: z.array(rcPipelineSummarySchema),
})

/** Pipelines kept in the projection (most recent last). */
export const MAX_PIPELINES = 20

/**
 * Pure fold of one rc event into the projection state; returns the same
 * reference for any other event.
 * @param state - state before the event.
 * @param event - one committed session event (only `type` and `data` are read).
 * @returns the next state.
 */
export function applyRcEvent(state: RcRunState, event: { type: string; data?: unknown }): RcRunState {
  if (event.type === 'rc/run') {
    return { ...state, run: event.data as RcRunSummary }
  }
  if (event.type === 'rc/pipeline') {
    const p = event.data as RcPipelineSummary
    const rest = state.pipelines.filter(x => x.id !== p.id)
    return { ...state, pipelines: [...rest, p].slice(-MAX_PIPELINES) }
  }
  return state
}

declare module '@deepseek-ai/dsh-session/types' {
  interface SessionEventMap {
    /** research-core reported a run state change (start, submit, checkpoint, finalize…). Log-only. */
    'rc/run': RcRunSummary
    /** A research-core background pipeline was registered or changed status. Log-only. */
    'rc/pipeline': RcPipelineSummary
  }
}

declare module '@deepseek-ai/dsh-session-projection/types' {
  interface SessionProjectionStateMap {
    rcRun: RcRunState
  }
  interface SessionProjectionMap {
    /** Latest ResearchCopilot run summary and recent background pipelines. */
    rcRun: RcRunState
  }
}

declare module '@deepseek-ai/dsh-llm' {
  interface MessageSourceMap {
    'rc-orchestrator': { kind: 'rc-orchestrator' } & ContextFormed
  }
}

declare module '@deepseek-ai/dsh-jobs' {
  interface JobKindMap {
    'rc-pipeline': 'rc-pipeline'
  }
}

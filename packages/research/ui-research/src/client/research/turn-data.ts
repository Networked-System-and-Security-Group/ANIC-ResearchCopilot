/**
 * Turn-scoped research facts: the answers checked with `rc_answer`, the
 * reasoning chains returned by `rc_reason` (or fetched with
 * `rc_pipeline_result`), handoffs recorded with `rc_handoff`, the workspace,
 * run, and experiment the Turn addressed, and the background pipelines it started. Published
 * as the `research` Turn value; the turn-tail card reads it.
 */
import type { TurnTailOwnerProps } from '@deepseek-ai/dsh-client-ui-chat/client'
import type { ConversationNodeDefinition } from '@deepseek-ai/dsh-client-ui-conversation/client'
import { foldCall, foldResult, type ResearchTurnData, type ResearchTurnState } from './data.ts'

declare module '@deepseek-ai/dsh-client-ui-conversation/client' {
  interface ConversationTurnDataMap {
    /** Checked answers, reasoning chains, workspace, and run of this Turn's research calls. */
    research: ResearchTurnData
  }
}

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** Turn accumulator over `tool/call` and `tool/result` of research-core tools; it publishes no view Node. */
export const researchTurnDefinition: ConversationNodeDefinition<ResearchTurnState> = {
  kind: 'research',
  match: (event) => {
    if (event.type === 'turn/start') return { id: String(event.data.turn), role: 'start' }
    if (event.type === 'tool/call' || event.type === 'tool/result') return { id: String(event.data.turn), role: 'update' }
    return null
  },
  start: (_context, match) => {
    if (match.event.type !== 'turn/start') throw new Error('research start requires turn/start')
    return { turn: match.event.data.turn, calls: new Map(), answers: [], chains: [] }
  },
  update: (context, match) => {
    const event = match.event
    if (event.type === 'tool/call') {
      const data = event.data as unknown
      if (!record(data)) return context.state
      return foldCall(context.state, String(data['callId']), data['name'], data['arguments'])
    }
    if (event.type === 'tool/result') {
      const message = (event.data as { message?: unknown }).message
      if (!record(message) || message['isError'] === true || !record(message['source'])) return context.state
      return foldResult(context.state, String(message['source']['callId']), message['content'])
    }
    return context.state
  },
  buildLocationData: (context, scope, previous) => {
    const state = context.state
    if (scope !== 'turn' || state === undefined) return null
    if (!hasResearch(state)) return null
    if (previous?.kind === 'turn' && previous.turn === state.turn && previous.key === 'research') {
      const v = previous.value as ResearchTurnData
      if (v.answers === state.answers && v.chains === state.chains && v.handoffs === state.handoffs
        && v.workspace === state.workspace && v.runId === state.runId && v.runTouched === state.runTouched && v.experiment === state.experiment
        && v.views === state.views && v.pipelines === state.pipelines && v.decisions === state.decisions && v.qcard === state.qcard
        && v.feedback === state.feedback) return previous
    }
    return {
      kind: 'turn',
      turn: state.turn,
      key: 'research',
      value: {
        answers: state.answers,
        chains: state.chains,
        ...state.handoffs !== undefined ? { handoffs: state.handoffs } : {},
        ...state.workspace !== undefined ? { workspace: state.workspace } : {},
        ...state.runId !== undefined ? { runId: state.runId } : {},
        ...state.runTouched === true ? { runTouched: true } : {},
        ...state.experiment !== undefined ? { experiment: state.experiment } : {},
        ...state.views !== undefined ? { views: state.views } : {},
        ...state.pipelines !== undefined ? { pipelines: state.pipelines } : {},
        ...state.decisions !== undefined ? { decisions: state.decisions } : {},
        ...state.qcard !== undefined ? { qcard: state.qcard } : {},
        ...state.feedback !== undefined ? { feedback: state.feedback } : {},
      },
    }
  },
}

/**
 * Claim a closing Turn that checked an answer or ran a reasoning chain.
 * @param owner - turn-tail owner props.
 * @returns the Turn's research data, or null.
 */
export function researchForClosing(owner: Pick<TurnTailOwnerProps, 'turn'>): ResearchTurnData | null {
  const data = owner.turn.data.get('research')
  return data === undefined || !hasResearch(data) ? null : data
}

/** Whether a Turn has anything the research card shows. */
function hasResearch(data: ResearchTurnData): boolean {
  return data.answers.length > 0 || data.chains.length > 0 || (data.handoffs ?? []).length > 0 || data.runTouched === true
    || (data.decisions ?? []).length > 0 || data.qcard !== undefined || data.feedback !== undefined
    || (data.workspace !== undefined
      && (data.experiment !== undefined || (data.views ?? []).length > 0 || (data.pipelines ?? []).length > 0))
}

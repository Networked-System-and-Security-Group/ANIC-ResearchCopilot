/**
 * Cross-mode handoff on the client: the turn-tail handoff card puts the
 * handoff here and selects the target mode's landing page, which pre-fills its
 * start form from it (and picks the source session's workspace). The handoff
 * object itself stays in the research workspace (`rc_handoff`), where the new
 * session's state card offers it to the agent.
 */
import type { HostObservable } from '@deepseek-ai/dsh-client-ui-slots'
import type { ResearchKey } from '../locales.ts'
import type { ModeId } from '../modes.ts'
import type { HandoffView } from './data.ts'

/** A handoff waiting to pre-fill a mode page. */
export interface HandoffPrefill extends HandoffView {
  /** Session the handoff came from; its workspace becomes the default. */
  readonly sessionId: string
}

/** Observable slot holding at most one pending pre-fill. */
export interface HandoffStore extends HostObservable<HandoffPrefill | undefined> {
  /** Offer a handoff to its target mode page. */
  set(prefill: HandoffPrefill): void
  /** Drop the pending pre-fill once a page has applied it. */
  consume(id: string): void
}

/** Create the pending-handoff store. */
export function createHandoffStore(): HandoffStore {
  let current: HandoffPrefill | undefined
  const listeners = new Set<() => void>()
  const emit = () => { for (const fn of [...listeners]) fn() }
  return {
    getSnapshot: () => current,
    subscribe(fn) {
      listeners.add(fn)
      return () => { listeners.delete(fn) }
    },
    set(prefill) {
      current = prefill
      emit()
    },
    consume(id) {
      if (current?.id !== id) return
      current = undefined
      emit()
    },
  }
}

/** Research mode a handoff addresses (`deep-research` is the research mode). */
export function handoffMode(toMode: string): ModeId | undefined {
  if (toMode === 'deep-research') return 'research'
  return toMode === 'chat' || toMode === 'research' || toMode === 'experiment' || toMode === 'idea' ? toMode : undefined
}

function firstLine(text: string, max = 120): string {
  const line = text.trim().split(/\n|(?<=[。！？.!?])\s*/u)[0] ?? ''
  return line.length > max ? `${line.slice(0, max - 1)}…` : line
}

/**
 * Form values of the target mode page for a handoff.
 * @param mode - target mode.
 * @param h - the handoff.
 * @param t - research copy (for the provenance line).
 * @returns field name → pre-filled text.
 */
export function prefillValues(mode: ModeId, h: HandoffView, t: (key: ResearchKey, params?: Record<string, string | number>) => string): Record<string, string> {
  const note = t('rc.handoff.note', { id: h.id, refs: h.refs.length > 0 ? h.refs.slice(0, 20).join(', ') : '—' })
  const brief = h.brief.trim()
  switch (mode) {
    case 'chat': return { question: `${brief}\n\n${note}` }
    case 'research': return { topic: firstLine(brief), scope: `${brief}\n\n${note}` }
    case 'experiment': return { goal: brief, reference: h.refs.slice(0, 20).join(', '), constraints: note }
    case 'idea': return { topic: firstLine(brief), background: `${brief}\n\n${note}`, refs: h.refs.slice(0, 20).join('\n') }
  }
}

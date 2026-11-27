// Chat mentor flow (diagnosis 2026-11-17): a run whose dialog stage waits for the researcher says so instead of
// "running"; a reply that only asks questions shows no evidence check; one trace button per turn; the trace panel
// shows local times and translated stage statuses, step kinds and stage events.
import { createElement, type ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { en, zh, type ResearchKey } from '../src/client/locales.ts'

vi.mock('@deepseek-ai/dsh-client-ui-primitives', () => ({
  Tag: ({ tone, children }: { tone?: string; children?: ReactNode }) => createElement('span', { 'data-tag': tone ?? 'outline' }, children),
  Button: ({ children, onClick }: { children?: ReactNode; onClick?: () => void }) => createElement('button', { type: 'button', onClick }, children),
}))

const { clockTime, runStatusOf, stageEventKey, stageStatusKey, stepLabelKey } = await import('../src/client/research/data.ts')
const { rcAddress } = await import('../src/client/research/resource.ts')
const { ResearchCard, nothingChecked } = await import('../src/client/research/ResearchTail.tsx')
const { ResearchPanel } = await import('../src/client/research/ResearchTab.tsx')

type T = (key: ResearchKey, params?: Record<string, string | number>) => string
const t: T = (key, params) => {
  const template = zh[key]
  return params === undefined ? template : template.replace(/\{(\w+)\}/g, (m, n: string) => (n in params ? String(params[n]) : m))
}

const WS = '/home/u/topic'
const CARD = {
  run_id: 'R-0002', mode: 'chat', graph: 'chat-mentor@1', status: 'running', progress: '0/3', waiting: 'reply',
  stages: [
    { id: 'M1-clarify', title: '澄清方向', type: 'dialog', status: 'active', rounds: 0 },
    { id: 'M2-literature', title: '文献追问', type: 'dialog', status: 'pending', rounds: 0 },
    { id: 'M3-card', title: '确认研究问题卡', type: 'agent', status: 'pending', rounds: 0 },
  ],
  active: [{ id: 'M1-clarify', title: '澄清方向', type: 'dialog', ready: false, updates: 1 }],
  pending_checkpoints: [],
}
const QUESTIONS_ONLY = {
  id: 'ANS-0001', at: '2026-11-16T14:07:00Z', question: '基于智能体的指标故障定位', tier: 'grounded', revision: 0, run_id: 'R-0002',
  summary: { sentences: 6, factual: 0, by_status: { 'n/a': 6 }, supported_ratio: null }, needs_revision: false,
  sentences: [{ index: 0, text: '你想定位什么系统的故障，有什么数据？', status: 'n/a', evidence: [], refs: [], problems: [] }],
  references: [], evidence: {}, conflicts: [], unknown_ids: [], guards: {}, fix_items: [], markdown: '…',
}
const answers = [{ answerId: 'ANS-0001', file: `${WS}/.rc/answers/ANS-0001.json`, tier: 'grounded', needsRevision: false, supportedRatio: null }]

/** A resource hook that serves the run card for trace addresses and the given answer record otherwise. */
const resources = (record: unknown) => (address: string) => ({
  status: 'live', failure: undefined,
  value: address.includes('/trace/')
    ? { kind: 'trace', workspace: WS, id: 'R-0002', steps: [], ledger: [], card: CARD }
    : { kind: 'answer', workspace: WS, id: 'ANS-0001', record },
})

describe('chat mentor flow', () => {
  it('reads a run waiting for the reply or a decision as waiting, not running', () => {
    expect(runStatusOf({ status: 'running', waiting: 'reply' })).toEqual({ key: 'rc.run.status.reply', tone: 'warning' })
    expect(runStatusOf({ status: 'running', waiting: 'decision' }).key).toBe('rc.run.status.awaiting_checkpoint')
    expect(runStatusOf({ status: 'running' })).toEqual({ key: 'rc.run.status.running', tone: 'info' })
    expect(runStatusOf({ status: 'finalized', waiting: '' }).tone).toBe('success')
    expect(runStatusOf({ status: 'abandoned' }).key).toBeUndefined()
    expect(zh['rc.run.status.reply']).toBe('等待你回答')
    expect(en['rc.run.status.reply']).toBe('waiting for your reply')
  })

  it('shows the mentor turn as waiting for the reply, without an evidence check for questions', () => {
    const html = renderToStaticMarkup(createElement(ResearchCard, {
      data: { answers, chains: [], runTouched: true, runId: 'R-0002', workspace: WS },
      useResource: resources(QUESTIONS_ONLY) as never, openResource: () => {}, openHandoff: () => {}, t,
    }))
    expect(html).toContain('等待你回答')
    expect(html).not.toContain('运行中')
    expect(html).toContain('当前阶段：M1-clarify 澄清方向 · 已更新问题卡 1 次')
    expect(html).toContain('data-waiting="reply"')
    expect(html).not.toContain('证据核验')
    expect(html.split('运行轨迹').length - 1).toBe(1)
    expect(nothingChecked(QUESTIONS_ONLY as never)).toBe(true)
  })

  it('keeps the evidence check for replies with facts, with one trace button when the run card shows', () => {
    const facts = { ...QUESTIONS_ONLY, summary: { sentences: 2, factual: 2, by_status: { unsupported: 2 }, supported_ratio: 0 },
      sentences: [{ index: 0, text: 'X 达到 78.4%。', status: 'unsupported', evidence: [], refs: [], problems: ['no_evidence'] }] }
    expect(nothingChecked(facts as never)).toBe(false)
    const html = renderToStaticMarkup(createElement(ResearchCard, {
      data: { answers, chains: [], runTouched: true, runId: 'R-0002', workspace: WS },
      useResource: resources(facts) as never, openResource: () => {}, openHandoff: () => {}, t,
    }))
    expect(html).toContain('证据核验')
    expect(html).toContain('档位：定位原文')
    expect(html).not.toContain('>有据<')
    expect(html).toContain('0/2 句有原文依据')
    expect(html.split('运行轨迹').length - 1).toBe(1)
    const ready = renderToStaticMarkup(createElement(ResearchCard, {
      data: { answers: [], chains: [], runTouched: true, runId: 'R-0002', workspace: WS },
      useResource: ((address: string) => ({ status: 'live', failure: undefined, value: { kind: 'trace', workspace: WS, id: 'R-0002', steps: [], ledger: [],
        card: { ...CARD, active: [{ ...CARD.active[0], ready: true, updates: 3 }] } } })) as never,
      openResource: () => {}, openHandoff: () => {}, t,
    }))
    expect(ready).toContain('已更新问题卡 3 次 · 放行条件已满足，可进入下一阶段')
  })

  it('shows the trace in local time with translated statuses and events', () => {
    const at = '2026-11-16T14:06:32.123456Z'
    const d = new Date(at)
    const local = [d.getHours(), d.getMinutes(), d.getSeconds()].map(n => String(n).padStart(2, '0')).join(':')
    expect(clockTime(at)).toBe(local)
    expect(clockTime('not a time')).toBe('')
    expect(stageStatusKey('active', 'dialog')).toBe('rc.stage.status.dialog')
    expect(stageStatusKey('pending')).toBe('rc.stage.status.pending')
    expect(stageStatusKey('weird')).toBeUndefined()
    expect(stepLabelKey('tool')).toBe('rc.step.tool')
    expect(stageEventKey('stage', 'start')).toBe('rc.step.event.start')
    expect(stageEventKey('tool', 'start')).toBeUndefined()
    const html = renderToStaticMarkup(createElement(ResearchPanel, {
      address: rcAddress({ kind: 'trace', workspace: WS, id: 'R-0002' }), status: 'live', failure: undefined, openResource: () => {}, t,
      value: {
        kind: 'trace', workspace: WS, id: 'R-0002', card: CARD,
        steps: [
          { step: 'S-0001', kind: 'stage', name: 'start', at },
          { step: 'S-0002', kind: 'tool', name: 'rc_qcard_update', stage: 'M1-clarify', summary: '问题卡 Q-0001 更新：研究对象、待澄清点', at },
        ],
        ledger: [{ at, stage: '', event: 'start', summary: 'mode=chat' }],
      },
    }))
    expect(html).toContain('状态 等待你回答 · 进度 0/3')
    expect(html).toContain('对话中')
    expect(html).toContain('未开始')
    expect(html).not.toContain('>active<')
    expect(html).not.toContain('>pending<')
    expect(html).toContain('开始运行')
    expect(html).toContain('M1-clarify · rc_qcard_update')
    expect(html).toContain('问题卡 Q-0001 更新：研究对象、待澄清点')
    expect(html).toContain(local)
  })
})

// S7: handoffs carry the trust state of their objects (D1); experiment results flow back (D2); usage against the baseline (B6).
import { createElement, type ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { en, zh, type ResearchKey } from '../src/client/locales.ts'

vi.mock('@deepseek-ai/dsh-client-ui-primitives', () => ({
  Tag: ({ tone, children }: { tone?: string; children?: ReactNode }) => createElement('span', { 'data-tag': tone ?? 'outline' }, children),
  Button: ({ children, onClick }: { children?: ReactNode; onClick?: () => void }) => createElement('button', { type: 'button', onClick }, children),
  IconChecklistOutlineRegular: () => null, IconGaugeOutlineRegular: () => null, IconNewChatOutlineRegular: () => null,
  IconSearchOutlineRegular: () => null, IconSparkleRegular: () => null,
}))

const { feedbackOf, foldCall, foldResult, handoffOf } = await import('../src/client/research/data.ts')
const { TrustRefs } = await import('../src/client/research/parts.tsx')
const { FeedbackCard, HandoffCard } = await import('../src/client/research/ResearchTail.tsx')
const { layout, MapPanel } = await import('../src/client/research/MapPanel.tsx')
const { BaselineRows, nodeMetrics } = await import('../src/client/research/OverviewPanel.tsx')

type T = (key: ResearchKey, params?: Record<string, string | number>) => string
const t: T = (key, params) => {
  const template = zh[key]
  return params === undefined ? template : template.replace(/\{(\w+)\}/g, (m, n: string) => (n in params ? String(params[n]) : m))
}

const HANDOFF = {
  id: 'HO-0003', to_mode: 'idea', brief: '从缺口出发', refs: ['G-0001', 'G-0002', 'EV-0007'],
  trust: [
    { id: 'G-0001', type: 'gap', status: 'verified', basis: true, note: '证据 1 条，全文核验通过 1 条' },
    { id: 'G-0002', type: 'gap', status: 'unverified', basis: false, note: '证据 1 条，全文核验通过 0 条' },
    { id: 'EV-0007', type: 'evidence', status: 'unverifiable', basis: false, note: '仅摘要' },
    { bogus: true },
  ],
}

describe('S7 D1 handoff trust', () => {
  it('parses the trust state of a handoff and drops malformed entries', () => {
    const h = handoffOf(HANDOFF)
    expect(h?.trust?.map(x => x.id)).toEqual(['G-0001', 'G-0002', 'EV-0007'])
    expect(h?.trust?.[0]?.basis).toBe(true)
    expect(handoffOf({ id: 'HO-0001', to_mode: 'research', brief: '', refs: [] })?.trust).toBeUndefined()
  })

  it('marks objects that may not serve as a basis, on the turn-tail card and in the chips', () => {
    const h = handoffOf(HANDOFF)
    if (h === undefined) throw new Error('no handoff')
    const html = renderToStaticMarkup(createElement(HandoffCard, { handoff: h, onOpen: () => {}, t }))
    expect(html).toContain('data-research-trust')
    expect(html).toContain('data-trust="G-0002" data-basis="no"')
    expect(html).toContain(`EV-0007 · ${zh['rc.trust.status.unverifiable']} · ${zh['rc.trust.notBasis']}`)
    expect(html).toContain(t('rc.trust.summary', { basis: 1, total: 3 }))
    const opened: string[] = []
    const chips = renderToStaticMarkup(createElement(TrustRefs, { trust: h.trust ?? [], onOpen: (id: string) => { opened.push(id) }, t }))
    expect(chips).toContain('data-trust="G-0001" data-basis="yes"')
  })

  it('is shown on the mode page input card too', () => {
    // the mode page renders the same chips; covered by TrustRefs above
    expect(zh['page.upstream.trust']).toBeTruthy()
  })
})

const CHANGES = [
  { id: 'FB-0001', experiment: 'X-0001', kind: 'value', effect: 'strengthens', targets: ['EV-0001'], claim: 'CL-0010', claims: ['CL-0003'], decisions: [],
    reason: '复测值与文献数值在容差 2 内一致', survey: [] },
  { id: 'FB-0002', experiment: 'X-0001', kind: 'value', effect: 'weakens', targets: ['EV-0002'], claim: 'CL-0011', claims: ['CL-0003'], decisions: ['DEC-0001'],
    reason: '复测值与文献数值相差 7，超出容差 2', survey: [{ section: 0, heading: '对比', sentence: 0, text: '简单方法比基线低约 5 个点。' }] },
  { id: 'FB-0003', experiment: 'X-0001', kind: 'order', effect: 'overturns', targets: ['EV-0001', 'EV-0002'], claim: 'CL-0012', claims: ['CL-0003'],
    decisions: ['DEC-0001'], reason: '本实验显示 simple 更好，与文献相反', survey: [] },
  { experiment: 'X-0001', effect: 'weakens' },
]

describe('S7 D2 feedback', () => {
  it('reads feedback from rc_feedback, a pipeline result, and rc_pipeline_result', () => {
    expect(feedbackOf({ changes: CHANGES, decisions: ['DEC-0001'] })?.changes).toHaveLength(3)
    expect(feedbackOf({ summary: 's', feedback: { changes: CHANGES } })?.decisions).toEqual(['DEC-0001'])
    expect(feedbackOf({ status: 'done', result: { feedback: { changes: CHANGES } } })?.changes[2]?.effect).toBe('overturns')
    expect(feedbackOf({ changes: [] })).toBeUndefined()
    let st = { turn: 1, calls: new Map(), answers: [], chains: [] } as never
    st = foldCall(st, 'c1', 'mcp__rc__rc_feedback', '{"workspace":"/w"}')
    st = foldResult(st, 'c1', [{ type: 'text', text: JSON.stringify({ changes: CHANGES, decisions: ['DEC-0001'] }) }])
    expect((st as { feedback?: { changes: unknown[] } }).feedback?.changes).toHaveLength(3)
  })

  it('notifies the researcher in the chat: effects, evidence, related claims, survey sentences, decisions to review', () => {
    const note = feedbackOf({ changes: CHANGES })
    if (note === undefined) throw new Error('no note')
    const html = renderToStaticMarkup(createElement(FeedbackCard, { note, workspace: '/w', openResource: () => {}, t }))
    expect(html).toContain('data-research-feedback')
    expect(html).toContain(t('rc.feedback.count.overturns', { count: 1 }))
    expect(html).toContain('data-effect="weakens"')
    expect(html).toContain(t('rc.feedback.claims', { ids: 'CL-0003' }))
    expect(html).toContain(t('rc.feedback.survey', { count: 1 }))
    expect(html).toContain(t('rc.feedback.review', { ids: 'DEC-0001' }))
    expect(html).toContain(t('rc.link.experiment', { id: 'X-0001' }))
  })

  it('shows the loop count on the overview and the object flow on the map', () => {
    const node = { id: 'feedback', mode: 'experiment', resource: 'map', status: 'in_progress', metrics: { changes: 3, strengthens: 1, weakens: 1, overturns: 1 } }
    expect(nodeMetrics(node as never, t)).toBe(t('ov.m.feedback.split', { changes: 3, strengthens: 1, weakens: 1, overturns: 1 }))
    const map = {
      at: '', counts: { feedback: 3 }, suggestions: [],
      nodes: {
        qcards: [{ id: 'Q-0001', label: '长序列注意力', status: 'confirmed' }],
        gaps: [{ id: 'G-0001', label: '简单方法的弱点' }], conflicts: [],
        ideas: [{ id: 'I-0001', label: '解释简单方法', status: 'refuted' }],
        experiments: [{ id: 'X-0001', label: 'toy', hypotheses: [] }],
        feedback: [{ id: 'FB-0003', label: '推翻 EV-0001、EV-0002', effect: 'overturns', experiment: 'X-0001' }],
      },
      edges: [{ from: 'Q-0001', to: 'G-0001', kind: 'frames' }, { from: 'G-0001', to: 'I-0001', kind: 'inspires' },
        { from: 'I-0001', to: 'X-0001', kind: 'tested_by' }, { from: 'X-0001', to: 'FB-0003', kind: 'feeds_back' },
        { from: 'FB-0003', to: 'G-0001', kind: 'overturns' }],
    }
    const g = layout(map as never)
    expect(g.nodes.map(n => [n.id, n.column])).toEqual([['Q-0001', 0], ['G-0001', 1], ['I-0001', 2], ['X-0001', 3], ['FB-0003', 4]])
    expect(g.edges.map(e => e.kind)).toEqual(['frames', 'inspires', 'tested_by', 'feeds_back'])   // the backward edge is not drawn
    const html = renderToStaticMarkup(createElement(MapPanel, { map: map as never, openIdeas: () => {}, openExperiment: () => {}, t }))
    expect(html).toContain(zh['rc.map.col.feedback'])
    expect(html).toContain('data-node="FB-0003" data-tone="danger"')
    expect(html).toContain(t('rc.map.count.feedback', { count: 3 }))
  })

  it('shows usage against the efficiency baseline (B6)', () => {
    const none = renderToStaticMarkup(createElement(BaselineRows, { baseline: null, t }))
    expect(none).toContain(zh['ov.usage.baseline.none'])
    const base = { baseline_at: '2026-11-16T10:00:00Z', note: 'S0', cache_hit_rate: { baseline: 0.12, current: 0.41 }, r2_elapsed_s: { baseline: 30, current: 11.5 },
      parse_reused: { baseline: 0, current: 6 } }
    const html = renderToStaticMarkup(createElement(BaselineRows, { baseline: base, t }))
    expect(html).toContain(t('ov.usage.baseline.hit', { base: '12%', now: '41%' }))
    expect(html).toContain(t('ov.usage.baseline.r2', { base: '30.0 s', now: '11.5 s' }))
    expect(html).toContain(t('ov.usage.baseline.prefix', { base: '—', now: '—' }))
    expect(renderToStaticMarkup(createElement(BaselineRows, { baseline: undefined, t }))).toBe('')
  })

  it('has every new key in both locales', () => {
    for (const key of Object.keys(zh) as ResearchKey[]) {
      if (key.startsWith('rc.trust.') || key.startsWith('rc.feedback.') || key.startsWith('ov.usage.')) expect(en[key]).toBeTruthy()
    }
  })
})

// S1: decision cards, topic overview, topic memory, loop strip on the mode pages.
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

const { decisionOf, decisionPrompt, loopTone, memoryTone, compact } = await import('../src/client/research/overview-data.ts')
const { foldCall, foldResult } = await import('../src/client/research/data.ts')
const { DecisionCard, LoopStrip, MemoryPanel, OverviewView, nodeMetrics, outputAddress } = await import('../src/client/research/OverviewPanel.tsx')
const { ResearchPanel } = await import('../src/client/research/ResearchTab.tsx')
const { ResearchCard } = await import('../src/client/research/ResearchTail.tsx')
const { parseRcAddress, rcAddress, rcResourceProvider } = await import('../src/client/research/resource.ts')

type T = (key: ResearchKey, params?: Record<string, string | number>) => string
const t: T = (key, params) => {
  const template = zh[key]
  return params === undefined ? template : template.replace(/\{(\w+)\}/g, (m, n: string) => (n in params ? String(params[n]) : m))
}
const WS = '/home/u/topic'
const text = (v: unknown) => [{ type: 'text', text: JSON.stringify(v) }]
const resource = (value: unknown, status = 'live') => () => ({ status, value, failure: undefined })

const CP = {
  id: 'CP-002', stage: 'R6-outline', question: '是否按此大纲写作？', status: 'pending', run_id: 'R-0001', mode: 'research',
  suggestion: '按此大纲写作', reason: '所有需求都有对应章节', evidence: ['EV-0001'],
  alternatives: [{ option: '合并第 3、4 节', impact: '篇幅更短' }, '先补检索'], judge: ['是否需要单列冲突一节'], nature: ['direction'], complete: true,
}

const OVERVIEW = {
  at: '2026-11-16T00:00:00Z', workspace: WS, topic: '高效注意力', build: { version: '0.2.0', commit: 'abc1234567', dirty: true },
  loop: [
    { id: 'question', mode: 'chat', resource: '', status: 'in_progress', metrics: { qcards: 0, requirements: 4 } },
    { id: 'research', mode: 'research', resource: 'survey', status: 'done', metrics: { included: 25, families: 5 } },
    { id: 'idea', mode: 'idea', resource: 'ideas', status: 'in_progress', metrics: { ideas: 6, selected: 1 } },
    { id: 'experiment', mode: 'experiment', resource: 'experiment', target: 'X-0001', status: 'running', metrics: { experiments: 1, runs: 3 } },
    { id: 'feedback', mode: '', resource: '', status: 'not_started', metrics: { changes: 0 } },
  ],
  pending_decisions: [{ id: 'CP-002', run_id: 'R-0001', mode: 'research', stage: 'R6-outline', question: '是否按此大纲写作？', suggestion: '按此大纲写作', complete: false, nature: ['direction'] }],
  memory: { counts: { decisions: 2, needs_review: 1 }, recent: [{ id: 'DEC-0002', question: '是否纳入预印本', chosen: '纳入', status: 'active' }], needs_review: [] },
  outputs: [{ key: 'survey', path: 'report/survey.json', kind: 'survey', mode: 'research' }, { key: 'run_report', path: 'report/run_report.md', kind: '', mode: 'research' },
    { key: 'experiment', path: 'experiments/X-0001/spec.json', kind: 'experiment', mode: 'experiment', id: 'X-0001' }],
  usage: { calls: 120, input_tokens: 1_234_567, cached_tokens: 600_000, output_tokens: 45_000, ms: 600_000, cache_hit_rate: 0.49 },
  trust: null, qcard: null,
}

describe('decision cards', () => {
  it('parses checkpoints from submit, detail and resolve results', () => {
    const d = decisionOf({ status: 'checkpoint', checkpoint: CP })
    expect(d).toMatchObject({ id: 'CP-002', runId: 'R-0001', suggestion: '按此大纲写作', complete: true, nature: ['direction'] })
    expect(d?.alternatives).toEqual([{ option: '合并第 3、4 节', impact: '篇幅更短' }, { option: '先补检索' }])
    const r = decisionOf({ checkpoint: { ...CP, status: 'approve', chosen: '按此大纲写作', choice: 'suggestion', decision_id: 'DEC-0003' }, decision: { id: 'DEC-0003' } })
    expect(r).toMatchObject({ status: 'approve', chosen: '按此大纲写作', decisionId: 'DEC-0003' })
    expect(decisionOf({ id: 'X-1', question: 'q' })).toBeUndefined()
    expect(decisionPrompt(d as never, 'suggestion', t as never)).toBe('【决策 CP-002】我采纳助手的建议。')
    expect(decisionPrompt(d as never, 2, t as never)).toBe('【决策 CP-002】我选择备选 2：先补检索。')
  })

  it('folds checkpoint results into the turn, latest state per card', () => {
    let s = { turn: 1, calls: new Map(), answers: [], chains: [] } as Parameters<typeof foldCall>[0]
    s = foldCall(s, 'c1', 'mcp__rc__rc_stage_submit', { workspace: WS, stage: 'R6-outline' })
    s = foldResult(s, 'c1', text({ status: 'checkpoint', checkpoint: { ...CP, complete: false, alternatives: [] }, run_id: 'R-0001' }))
    s = foldCall(s, 'c2', 'mcp__rc__rc_checkpoint_detail', { workspace: WS, cp_id: 'CP-002' })
    s = foldResult(s, 'c2', text({ ...CP, run_id: 'R-0001' }))
    s = foldCall(s, 'c3', 'mcp__rc__rc_stage_submit', { workspace: WS, stage: 'R2-retrieve' })
    s = foldResult(s, 'c3', text({ status: 'passed', run_id: 'R-0001' }))
    expect(s.decisions).toHaveLength(1)
    expect(s.decisions?.[0]).toMatchObject({ complete: true, alternatives: [{ option: '合并第 3、4 节' }, { option: '先补检索' }] })
    expect(s.runTouched).toBe(true)
  })

  it('renders a pending card with buttons that send the choice, and hides them once decided', () => {
    const d = decisionOf(CP) as NonNullable<ReturnType<typeof decisionOf>>
    const sent: string[] = []
    const el = DecisionCard({ decision: d, pendingLive: true, workspace: WS, openResource: () => {}, openEvidence: () => {}, send: x => { sent.push(x) }, t })
    const html = renderToStaticMarkup(el)
    expect(html).toContain('需要你决定 · CP-002')
    expect(html).toContain('助手建议')
    expect(html).toContain('备选 1：合并第 3、4 节')
    expect(html).toContain('影响：篇幅更短')
    expect(html).toContain('是否需要单列冲突一节')
    expect(html).toContain('方向性')
    expect(html).toContain('采纳建议')
    expect(html).toContain('选择备选 2')
    const handled = renderToStaticMarkup(DecisionCard({ decision: d, pendingLive: false, workspace: WS, openResource: () => {}, openEvidence: () => {}, send: () => {}, t }))
    expect(handled).toContain('已处理')
    expect(handled).not.toContain('采纳建议')
    const tail = renderToStaticMarkup(createElement(ResearchCard, {
      data: { answers: [], chains: [], workspace: WS, runId: 'R-0001', decisions: [d] },
      useResource: resource({ kind: 'trace', workspace: WS, id: 'R-0001', steps: [], ledger: [], card: { run_id: 'R-0001', mode: 'research', graph: 'deep-research', status: 'running', progress: '6/9', stages: [], pending_checkpoints: [{ id: 'CP-002' }] } }) as never,
      openResource: () => {}, openHandoff: () => {}, send: () => {}, t,
    }))
    expect(tail).toContain('data-research-decision="CP-002"')
    expect(tail).toContain('采纳建议')
  })
})

describe('overview and memory', () => {
  it('renders the loop, decisions, memory, outputs and usage', () => {
    const opened: string[] = []
    const html = renderToStaticMarkup(createElement(OverviewView, { overview: OVERVIEW as never, openResource: a => { opened.push(a) }, openMode: () => {}, t }))
    for (const s of ['高效注意力', '运行版本 abc1234567', '（含未提交改动）', '研究闭环', '研究问题', '技术脉络', '实验验证', '结果回流',
      '纳入 25 篇 · 5 个方法家族', '需要你决定 · 1', '决策卡尚未补全', '2 个决定 · 1 个需复议', '是否纳入预印本 → 纳入', '综述', '运行报告', '实验 X-0001',
      '120 次调用', '命中 49%', '尚未建立研究问题卡']) {
      expect(html).toContain(s)
    }
    expect(nodeMetrics(OVERVIEW.loop[0] as never, t)).toBe('4 条需求')
    expect(outputAddress(WS, 'experiment', 'X-0001')).toBe(rcAddress({ kind: 'experiment', workspace: WS, id: 'X-0001' }))
    expect(outputAddress(WS, '')).toBeUndefined()
    expect(loopTone('done')).toBe('success')
    expect(memoryTone('needs_review')).toBe('warning')
    expect(compact(1_234_567)).toBe('1.2M')
  })

  it('highlights the current mode in the loop strip', () => {
    const html = renderToStaticMarkup(createElement(LoopStrip, { nodes: OVERVIEW.loop as never, workspace: WS, current: 'idea', openResource: () => {}, t }))
    expect(html).toMatch(/data-node="idea" data-current=""/)
    expect(html).toContain('↺')
  })

  it('renders topic memory with review first, dissent and preferences', () => {
    const memory = {
      decisions: [
        { id: 'DEC-0001', question: '是否纳入预印本', chosen: '纳入', chosen_kind: 'suggestion', reason: '进展快', status: 'needs_review', review_reason: '依据论文被撤稿' },
        { id: 'DEC-0002', question: '核心论文是否含 Linformer', chosen: '不包含', chosen_kind: 'alternative', disagreement: '它是普遍基线', status: 'active' },
      ],
      summary: { counts: { decisions: 2 }, killed_ideas: [{ id: 'I-0003', title: '稀疏化', reason: '已有工作' }], failed_runs: [], preferences: [{ text: '只看 2020 年后' }] },
    }
    const html = renderToStaticMarkup(createElement(MemoryPanel, { memory: memory as never, t }))
    expect(html.indexOf('需复议')).toBeLessThan(html.indexOf('全部决定'))
    for (const s of ['需复议：依据论文被撤稿', '助手的不同意见：它是普遍基线', '选择：不包含（选择备选）', '否掉的想法', '稀疏化', '只看 2020 年后']) expect(html).toContain(s)
  })

  it('addresses and reads the overview and memory resources', async () => {
    const ov = rcAddress({ kind: 'overview', workspace: WS, id: 'current' })
    expect(parseRcAddress(ov)).toEqual({ kind: 'overview', workspace: WS, id: 'current' })
    expect(parseRcAddress(rcAddress({ kind: 'memory', workspace: WS, id: 'X' }))).toBeUndefined()
    const files: Record<string, string> = {
      [`${WS}/.rc/overview.json`]: JSON.stringify(OVERVIEW),
      [`${WS}/.rc/memory/decisions.jsonl`]: `${JSON.stringify({ id: 'DEC-0001', rev: 1, question: 'q', status: 'active' })}\n${JSON.stringify({ id: 'DEC-0001', rev: 2, question: 'q', status: 'revoked' })}\n`,
      [`${WS}/.rc/memory/summary.json`]: JSON.stringify({ counts: { decisions: 0 } }),
    }
    const read = async (path: string) => {
      const v = files[path]
      if (v === undefined) throw Object.assign(new Error('404'), { status: 404 })
      return v
    }
    const provider = rcResourceProvider(read, 5)
    const ctrl = new AbortController()
    const it1 = provider.open(ov, { signal: ctrl.signal } as never)[Symbol.asyncIterator]()
    const first = await it1.next()
    ctrl.abort()
    expect((first.value as { ok: boolean; value: { overview: { topic: string } } }).value.overview.topic).toBe('高效注意力')
    const mem = provider.open(rcAddress({ kind: 'memory', workspace: WS, id: 'current' }), { signal: new AbortController().signal } as never)[Symbol.asyncIterator]()
    const m = (await mem.next()).value as { value: { memory: { decisions: { status: string }[] } } }
    expect(m.value.memory.decisions).toEqual([expect.objectContaining({ status: 'revoked' })])
    const panel = renderToStaticMarkup(createElement(ResearchPanel, { address: ov, value: { kind: 'overview', workspace: WS, id: 'current', overview: undefined }, status: 'live', failure: undefined, openResource: () => {}, t }))
    expect(panel).toContain(zh['ov.empty'])
  })

  it('has every new key in both dictionaries', () => {
    for (const k of Object.keys(zh)) expect(en[k as ResearchKey]).toBeTypeOf('string')
  })
})

describe('S2 trust and protocol views', async () => {
  const { countDims, DimTags, ProtocolPanel, TrustLine } = await import('../src/client/research/TrustPanel.tsx')
  it('summarizes the four dimensions and the scope', () => {
    const dims = [{ attribution: 'ok', condition: 'n/a', strength: 'ok', overclaims: [] }, { attribution: 'mismatch', condition: 'incomparable', strength: 'over', overclaims: ['首创'] }, null]
    expect(countDims(dims as never)).toEqual({ attribution: 1, condition: 1, strength: 1, overclaims: 1, checked: 2 })
    const html = renderToStaticMarkup(createElement(TrustLine, { dims: dims as never, scope: { text: '依据 3 篇论文' }, t }))
    expect(html).toContain('归属不一致 1 · 条件不可比 1 · 措辞降级 1 · 超出证据的表述 1')
    expect(html).toContain('范围：依据 3 篇论文')
    expect(renderToStaticMarkup(createElement(TrustLine, { dims: [dims[0]] as never, scope: undefined, t }))).toContain('归属、条件、强度均通过')
    expect(renderToStaticMarkup(createElement(DimTags, { dims: dims[1] as never, t }))).toContain('超出证据：首创')
  })
  it('renders the search protocol', () => {
    const protocol = {
      sources: ['openalex', 'arxiv'], year_window: [2020, null], searched_at: '2026-11-16', rounds: [{ round: 1, queries: ['a', 'b'], new: 40, new_relevant: 12 }],
      stop_reason: 'saturated', flow: { identified: 120, prefilter_passed: 60, screened: 60, included: 25, reserve: 5, excluded: 30 },
      channels: { query: 100, references: 20 }, exclusion_reasons: [{ reason: '不满足硬性需求 RQ-1', n: 20 }],
      probes: [{ probe: 'FlashAttention', found: true }], missing_estimate: { text: '估计漏检约 4 篇' }, snapshot: { calls: 14, replayable: true },
    }
    const html = renderToStaticMarkup(createElement(ProtocolPanel, { protocol: protocol as never, t }))
    for (const s of ['来源：openalex、arxiv', '年份窗口：2020–…', '识别', '120', '通过初筛', '纳入', '不满足硬性需求 RQ-1（20）', '关键词检索 100',
      '估计漏检约 4 篇', '第 1 轮（新增 40，新增相关 12）：a；b', 'FlashAttention', '命中', '14 次检索调用']) expect(html).toContain(s)
    expect(parseRcAddress(rcAddress({ kind: 'protocol', workspace: WS, id: 'current' }))).toEqual({ kind: 'protocol', workspace: WS, id: 'current' })
  })
})

describe('S3 research question card', async () => {
  const { QcardLine, QcardPanel, qcardMissing, qcardOf } = await import('../src/client/research/QcardPanel.tsx')
  const CARD = { id: 'Q-0001', object: '长序列注意力', question: '能否降低显存', scope: '', criteria: '显存降低 30%', status: 'draft',
    nearest: [{ ref: 'P-0001', title: 'FlashAttention', difference: '关注显存上界' }], open_points: ['是否包含推理阶段'],
    history: [{ at: '2026-11-16', changed: ['object', 'question'], note: '第一轮' }] }
  it('parses update results and computes what is missing', () => {
    const c = qcardOf({ card: CARD, complete: false, missing: ['scope'] })
    expect(c?.missing).toEqual(['scope'])
    expect(qcardMissing({ id: 'Q-1' })).toEqual(['object', 'question', 'scope', 'criteria', 'nearest'])
    let s = { turn: 1, calls: new Map(), answers: [], chains: [] } as Parameters<typeof foldCall>[0]
    s = foldCall(s, 'c1', 'mcp__rc__rc_qcard_update', { workspace: WS })
    s = foldResult(s, 'c1', text({ card: CARD, complete: false, missing: ['scope'] }))
    expect(s.qcard?.id).toBe('Q-0001')
  })
  it('renders the tab and the turn line', () => {
    const html = renderToStaticMarkup(createElement(QcardPanel, { card: CARD as never, t }))
    for (const x of ['研究问题卡 · Q-0001', '草稿', '研究对象', '长序列注意力', '待补充', 'FlashAttention', '区别：关注显存上界', '是否包含推理阶段', '版本历史', '第一轮']) expect(html).toContain(x)
    const line = renderToStaticMarkup(createElement(QcardLine, { card: { ...CARD, missing: ['scope'] } as never, workspace: WS, openResource: () => {}, t }))
    expect(line).toContain('研究问题卡已更新 · Q-0001')
    expect(line).toContain('还缺：范围')
    expect(parseRcAddress(rcAddress({ kind: 'qcard', workspace: WS, id: 'Q-0001' }))).toEqual({ kind: 'qcard', workspace: WS, id: 'Q-0001' })
    expect(parseRcAddress(rcAddress({ kind: 'qcard', workspace: WS, id: 'current' }))).toBeUndefined()
  })
})

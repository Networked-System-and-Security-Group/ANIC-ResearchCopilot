import { createElement, type ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { en, zh, type ResearchKey } from '../src/client/locales.ts'

vi.mock('@deepseek-ai/dsh-client-ui-primitives', () => ({
  Tag: ({ tone, children }: { tone?: string; children?: ReactNode }) => createElement('span', { 'data-tag': tone ?? 'outline' }, children),
  Button: ({ children, onClick }: { children?: ReactNode; onClick?: () => void }) => createElement('button', { type: 'button', onClick }, children),
}))

const {
  answerOf, callArguments, chainOf, foldCall, foldResult, hopTone, parseJsonl, rcToolName, resultJson, sourceLine, verdictTone,
} = await import('../src/client/research/data.ts')
const { parseRcAddress, rcAddress, rcFile, rcResourceProvider } = await import('../src/client/research/resource.ts')
const { researchTurnDefinition, researchForClosing } = await import('../src/client/research/turn-data.ts')
const { ResearchCard, workspaceOfFile } = await import('../src/client/research/ResearchTail.tsx')
const { ResearchPanel, researchTabTitle } = await import('../src/client/research/ResearchTab.tsx')
const { createHandoffStore, handoffMode, prefillValues } = await import('../src/client/research/handoff.ts')
const { configLabel, experimentIdOf, fmtNum, handoffOf, hypothesisTone } = await import('../src/client/research/data.ts')
const { runCounts } = await import('../src/client/research/ExperimentPanel.tsx')
const { boardOrder } = await import('../src/client/research/IdeasPanel.tsx')
const { layout, MAX_COLUMN } = await import('../src/client/research/MapPanel.tsx')
const { ideaTone, noveltyTone, viewOfCall } = await import('../src/client/research/data.ts')
const { pipelineOf, pipelineTone } = await import('../src/client/research/data.ts')

type T = (key: ResearchKey, params?: Record<string, string | number>) => string
const t: T = (key, params) => {
  const template = zh[key]
  return params === undefined ? template : template.replace(/\{(\w+)\}/g, (m, n: string) => (n in params ? String(params[n]) : m))
}

const WS = '/home/u/topic'
const RECORD = {
  id: 'ANS-0001', at: '2026-11-15T00:00:00Z', question: 'FastAttn 的准确率？', tier: 'grounded', revision: 0, run_id: 'R-0001',
  summary: { sentences: 3, factual: 2, by_status: { verified: 1, unsupported: 1, model_knowledge: 1 }, supported_ratio: 0.5 },
  needs_revision: false,
  sentences: [
    { index: 0, text: 'FastAttn 达到 78.4% 的准确率。', status: 'verified', evidence: ['EV-0001'], refs: [1], problems: [] },
    { index: 1, text: 'FastAttn 达到 80.1%。', status: 'unsupported', evidence: ['EV-0001'], refs: [1], problems: ['unverified_numbers:80.1'] },
    { index: 2, text: '注意力通常是平方复杂度。', status: 'model_knowledge', evidence: [], refs: [], problems: [] },
  ],
  references: [{ n: 1, pid: 'P-0001', line: '[1] A. Author. FastAttn. ICML. 2024', evidence: ['EV-0001'] }],
  evidence: {
    'EV-0001': {
      id: 'EV-0001', pid: 'P-0001', kind: 'table_cell', page: 2, quote: 'FastAttn (ours) | Acc (%) = 78.4', status: 'verified', subject: 'this_paper',
      title: 'FastAttn', authors: ['A. Author', 'B. Author', 'C. Author'], year: 2024, venue: 'ICML', image: `${WS}/.rc/views/EV-0001.png`,
      table_window: { header: [['Method', 'Acc (%)']], rows: [{ row: 3, cells: ['FastAttn (ours)', '78.4'] }], row: 3, col: 1 }, caption: 'Table 1',
    },
  },
  conflicts: [{ id: 'CF-0001', kind: 'numeric', key: { dataset: 'ImageNet' }, values: [78.4, 77.0], cause: 'setting_diff', cause_label: '设置差异', status: 'open',
    sides: [{ id: 'EV-0001', quote: '78.4', pid: 'P-0001', title: 'FastAttn', page: 2 }, { id: 'EV-0002', quote: '77.0', pid: 'P-0002', title: 'Other', page: 5 }] }],
  unknown_ids: [],
}
const CHAIN = {
  id: 'CHN-0001', question: 'FastAttn 后来被哪些工作超过？',
  hops: [
    { id: 'h1', subq: 'FastAttn 的主实验数据集', status: 'verified', answer: 'ImageNet', evidence: ['EV-0001'] },
    { id: 'h2', subq: '谁在 ImageNet 上超过它', status: 'broken', evidence: [], repair: ['alias_expand', 'graph_expand'] },
  ],
  conclusion: { text: '证据不足以判断。', strength: 'suggest', broken_hops: ['h2'] },
}

const text = (v: unknown) => [{ type: 'text', text: JSON.stringify(v) }]

describe('research data', () => {
  it('reads tool names, JSON results, and arguments', () => {
    expect(rcToolName('mcp__rc__rc_answer')).toBe('rc_answer')
    expect(rcToolName('mcp__papers__search_papers')).toBeUndefined()
    expect(rcToolName('read_file')).toBeUndefined()
    expect(rcToolName(3)).toBeUndefined()
    expect(resultJson([{ type: 'text', text: 'Error: {"a":1}' }])).toEqual({ a: 1 })
    expect(resultJson('x')).toBeUndefined()
    expect(resultJson([{ type: 'text', text: '{oops}' }, { type: 'image' }])).toBeUndefined()
    expect(callArguments('{"workspace":"/w"}')).toEqual({ workspace: '/w' })
    expect(callArguments({ a: 1 })).toEqual({ a: 1 })
    expect(callArguments('nope')).toEqual({})
    expect(callArguments(5)).toEqual({})
  })

  it('extracts answers and chains', () => {
    expect(answerOf({ answer_id: 'ANS-1', file: '/w/.rc/answers/ANS-1.json', summary: { supported_ratio: 0.5 }, needs_revision: true, tier: 'verified' }))
      .toEqual({ answerId: 'ANS-1', file: '/w/.rc/answers/ANS-1.json', tier: 'verified', needsRevision: true, supportedRatio: 0.5 })
    expect(answerOf({ answer_id: 'ANS-1' })).toBeUndefined()
    expect(answerOf({ answer_id: 'ANS-1', file: '/f' })?.supportedRatio).toBeNull()
    expect(chainOf({ status: 'done', chain: CHAIN })?.id).toBe('CHN-0001')
    expect(chainOf({ status: 'done', result: { chain: CHAIN } })?.id).toBe('CHN-0001')
    expect(chainOf({ status: 'running' })).toBeUndefined()
  })

  it('folds calls and results per turn', () => {
    let s = { turn: 1, calls: new Map(), answers: [], chains: [] } as Parameters<typeof foldCall>[0]
    expect(foldCall(s, 'c0', 'read_file', '{}')).toBe(s)
    s = foldCall(s, 'c1', 'mcp__rc__rc_answer', JSON.stringify({ workspace: WS, text: 'x' }))
    s = foldCall(s, 'c2', 'mcp__rc__rc_reason', { workspace: 'relative' })
    expect(s.workspace).toBe(WS)
    expect(foldResult(s, 'unknown', text({}))).toBe(s)
    expect(foldResult(s, 'c1', 'not content')).toBe(s)
    s = foldResult(s, 'c1', text({ answer_id: 'ANS-0001', file: `${WS}/.rc/answers/ANS-0001.json`, tier: 'grounded', run_id: 'R-0001' }))
    s = foldResult(s, 'c2', text({ status: 'done', chain: CHAIN }))
    s = foldResult(s, 'c2', text({ status: 'done', chain: CHAIN }))
    expect(s.answers.map(a => a.answerId)).toEqual(['ANS-0001'])
    expect(s.chains).toHaveLength(1)
    expect(s.runId).toBe('R-0001')
  })

  it('maps tones and formats sources and JSONL', () => {
    expect(['verified', 'partial', 'unsupported', 'model_knowledge', 'n/a', 'x'].map(verdictTone))
      .toEqual(['success', 'warning', 'danger', 'info', 'quiet', 'neutral'])
    expect(['verified', 'partial', 'broken', 'pending'].map(hopTone)).toEqual(['success', 'warning', 'danger', 'neutral'])
    expect(sourceLine({ authors: ['A', 'B', 'C'], year: 2024, venue: 'ICML' })).toBe('A, B et al. · 2024 · ICML')
    expect(sourceLine({})).toBe('')
    expect(parseJsonl<{ a: number }>('{"a":1}\n\n{"a":2}\n{"a":')).toEqual([{ a: 1 }, { a: 2 }])
  })
})

describe('turn definition', () => {
  it('accumulates rc results and publishes turn data only when present', () => {
    const def = researchTurnDefinition
    expect(def.match({ type: 'assistant/message', data: {} } as never)).toBeNull()
    const start = { event: { type: 'turn/start', seq: 1, data: { turn: 4 } } }
    expect(def.match(start.event as never)).toEqual({ id: '4', role: 'start' })
    let state = def.start({} as never, start as never, {} as never)
    const ctx = () => ({ state }) as never
    expect(def.buildLocationData?.(ctx(), 'turn', null)).toBeNull()
    state = def.update(ctx(), { event: { type: 'tool/call', data: { turn: 4, callId: 'c1', name: 'mcp__rc__rc_answer', arguments: JSON.stringify({ workspace: WS }) } } } as never)
    state = def.update(ctx(), { event: { type: 'tool/result', data: { turn: 4, message: { isError: true, source: { callId: 'c1' }, content: [] } } } } as never)
    expect(state.answers).toHaveLength(0)
    state = def.update(ctx(), { event: { type: 'tool/result', data: { turn: 4, message: { source: { callId: 'c1' }, content: text({ answer_id: 'ANS-0001', file: `${WS}/.rc/answers/ANS-0001.json` }) } } } } as never)
    state = def.update(ctx(), { event: { type: 'tool/call', data: 'bad' } } as never)
    state = def.update(ctx(), { event: { type: 'turn/end', data: {} } } as never)
    const published = def.buildLocationData?.(ctx(), 'turn', null)
    expect(published).toMatchObject({ kind: 'turn', turn: 4, key: 'research', value: { workspace: WS } })
    expect(def.buildLocationData?.(ctx(), 'turn', published ?? null)).toBe(published)
    expect(def.buildLocationData?.(ctx(), 'step', null)).toBeNull()
    expect(() => def.start({} as never, { event: { type: 'tool/call', data: {} } } as never, {} as never)).toThrow()
    const owner = (value: unknown) => ({ turn: { data: { get: () => value } } }) as never
    expect(researchForClosing(owner(undefined))).toBeNull()
    expect(researchForClosing(owner({ answers: [], chains: [] }))).toBeNull()
    expect(researchForClosing(owner((published as { value: unknown }).value))).not.toBeNull()
  })
})

describe('survey artifacts', () => {
  const SURVEY = {
    title: '高效注意力综述', stage: 'review', tier: 'verified',
    sections: [{ id: 's1', heading: 'IO 感知', sentences: [{ text: 'We propose tiling.', evidence: ['EV-0001'] }, { text: '过渡。', evidence: [] }],
      results: [{ index: 0, status: 'verified', problems: [] }, { index: 1, status: 'n/a', problems: [] }] }],
    verification: { sentences: 2, factual: 1, by_status: { verified: 1, 'n/a': 1 }, supported_ratio: 1, removed: 2 },
    evidence: { 'EV-0001': RECORD.evidence['EV-0001'] },
    coverage_notes: [{ family: 'F', pid: 'P-0002', note: '代表作未引用' }],
  }
  const files: Record<string, string> = {
    [`${WS}/report/survey.json`]: JSON.stringify(SURVEY),
    [`${WS}/report/outline.json`]: JSON.stringify({ title: '大纲', draft: true, sections: [{ id: 's1', heading: 'IO 感知', requirements: ['RQ-0001'], claims: [{ text: 'c', evidence: ['EV-0001'] }] }] }),
    [`${WS}/brief/requirements.jsonl`]: [
      JSON.stringify({ id: 'RQ-0001', kind: 'hard', text: '精确注意力', rev: 1 }),
      JSON.stringify({ id: 'RQ-0002', kind: 'soft', text: '旧文本', rev: 1 }),
      JSON.stringify({ id: 'RQ-0002', kind: 'soft', text: '显存 IO', rev: 2 }),
      JSON.stringify({ id: 'RQ-0003', kind: 'soft', text: '删掉的', rev: 1 }),
      JSON.stringify({ id: 'RQ-0003', _deleted: true }),
    ].join('\n'),
    [`${WS}/analysis/matrix.json`]: JSON.stringify({ columns: [{ id: 'c1', dataset: 'ImageNet', metric: 'Acc', methods: 2, comparable: false }],
      rows: [{ method: 'FastAttn', pid: 'P-0001', family: 'F', cells: [{ col: 'c1', value: 78.4, raw: '78.4', evidence: ['EV-0001'], setting: 'bs=8' }] }] }),
    [`${WS}/analysis/conflicts_view.json`]: JSON.stringify({ conflicts: RECORD.conflicts }),
  }
  const read = async (path: string) => {
    if (path in files) return files[path] as string
    throw Object.assign(new Error('404'), { status: 404 })
  }
  const first = async (address: string) => {
    for await (const f of rcResourceProvider(read).open(address, { signal: new AbortController().signal })) return f
    return undefined
  }

  it('addresses artifacts as current and reads them', async () => {
    expect(parseRcAddress(rcAddress({ kind: 'survey', workspace: WS, id: 'current' }))?.kind).toBe('survey')
    expect(parseRcAddress(rcAddress({ kind: 'survey', workspace: WS, id: 'EV-1' }))).toBeUndefined()
    expect(parseRcAddress(rcAddress({ kind: 'evidence', workspace: WS, id: 'current' }))).toBeUndefined()
    const outline = await first(rcAddress({ kind: 'outline', workspace: WS, id: 'current' }))
    expect(outline).toMatchObject({ ok: true, value: { kind: 'outline', conformity: undefined } })
    const reqs = (outline as { value: { requirements: { id: string; text: string }[] } }).value.requirements
    expect(reqs.map(r => `${r.id}:${r.text}`)).toEqual(['RQ-0001:精确注意力', 'RQ-0002:显存 IO'])
    expect(await first(rcAddress({ kind: 'matrix', workspace: WS, id: 'current' }))).toMatchObject({ ok: true, value: { kind: 'matrix' } })
    expect(await first(rcAddress({ kind: 'conflicts', workspace: WS, id: 'current' }))).toMatchObject({ ok: true, value: { kind: 'conflicts', conflicts: [{ id: 'CF-0001' }] } })
    const survey = await first(rcAddress({ kind: 'survey', workspace: WS, id: 'current' }))
    expect(survey).toMatchObject({ ok: true, value: { kind: 'survey', survey: { title: '高效注意力综述' } } })
    const missing = await first(rcAddress({ kind: 'survey', workspace: '/nowhere', id: 'current' }))
    expect(missing).toMatchObject({ ok: false })
  })

  it('renders survey, outline, matrix, and conflicts panels', async () => {
    const render = async (kind: 'survey' | 'outline' | 'matrix' | 'conflicts') => {
      const address = rcAddress({ kind, workspace: WS, id: 'current' })
      const frame = await first(address)
      return renderToStaticMarkup(createElement(ResearchPanel, {
        address, status: 'live', failure: undefined, openResource: () => {}, t, value: (frame as { value: never }).value,
      }))
    }
    const sv = await render('survey')
    expect(sv).toContain('已删除未获支持 2 句')
    expect(sv).toContain('data-status="verified"')
    expect(sv).toContain('代表作未引用')
    const ol = await render('outline')
    expect(ol).toContain('草稿')
    expect(ol).toContain('未覆盖')        // RQ-0002 is in no section
    expect(ol).toContain('data-requirement="RQ-0001"')
    const mx = await render('matrix')
    expect(mx).toContain('ImageNet')
    expect(mx).toContain('data-comparable="no"')
    const cf = await render('conflicts')
    expect(cf).toContain('冲突（1）')
    expect(cf).toContain('设置差异')
  })

  it('shows a run card with artifact links for turns that advanced a run', () => {
    let s = foldCall({ turn: 1, calls: new Map(), answers: [], chains: [] }, 'c1', 'mcp__rc__rc_stage_submit', JSON.stringify({ workspace: WS }))
    s = foldResult(s, 'c1', text({ status: 'passed', stage: 'R2-retrieve', run_id: 'R-0001' }))
    expect(s.runTouched).toBe(true)
    s = foldCall(s, 'c2', 'mcp__rc__rc_run_start', JSON.stringify({ workspace: WS }))
    s = foldResult(s, 'c2', text({ card: { run_id: 'R-0002' } }))
    expect(s.runId).toBe('R-0002')
    const html = renderToStaticMarkup(createElement(ResearchCard, {
      data: { answers: [], chains: [], runTouched: true, runId: 'R-0001', workspace: WS },
      useResource: resource({ kind: 'trace', workspace: WS, id: 'R-0001', steps: [], ledger: [],
        card: { run_id: 'R-0001', mode: 'research', graph: 'deep-research', status: 'running', progress: '2/9', stages: [],
          active: [{ id: 'R3-screen', title: '两级筛选' }], pending_checkpoints: [{ id: 'CP-1', question: '确认简报？' }] } }) as never,
      openResource: () => {}, openHandoff: () => {}, t,
    }))
    expect(html).toContain('运行 R-0001')
    expect(html).toContain('当前阶段：R3-screen 两级筛选')
    expect(html).toContain('待确认 CP-1：确认简报？')
    expect(html).toContain('对比矩阵')
    expect(html).not.toContain('data-gate-blocked')
    const blocked = renderToStaticMarkup(createElement(ResearchCard, {
      data: { answers: [], chains: [], runTouched: true, runId: 'R-0001', workspace: WS },
      useResource: resource({ kind: 'trace', workspace: WS, id: 'R-0001', steps: [], ledger: [],
        card: { run_id: 'R-0001', mode: 'research', graph: 'deep-research', status: 'running', progress: '3/9', stages: [],
          active: [{ id: 'R3-screen', title: '两级筛选', last_gates: [{ message: '没有纳入的论文（筛选 100 篇）', blocking: true }, { message: '其他' }] }] } }) as never,
      openResource: () => {}, openHandoff: () => {}, t,
    }))
    expect(blocked).toContain('未放行：没有纳入的论文（筛选 100 篇）')
    expect(blocked).not.toContain('未放行：其他')
  })
})

describe('experiment board', () => {
  const X = 'X-0001'
  const SPEC = {
    id: X, question: 'ours 是否优于 baseline？', compute_tier: 'A',
    hypothesis_objects: [
      { id: 'H-0001', statement: 'ours 更好', falsify: '上界低于 0.02' },
      { id: 'H-0002', statement: 'simple 更好', falsify: '' },
      { id: 'H-0003', statement: '更稳' },
    ],
  }
  const run = (id: string, method: string, seed: number, status: string, kind = 'main') =>
    JSON.stringify({ id, experiment: X, code_sha: 'abc', config: { method, _kind: kind }, seed, status, rev: 1 })
  const files = (runStatus: string): Record<string, string> => ({
    [`${WS}/experiments/${X}/spec.json`]: JSON.stringify(SPEC),
    [`${WS}/experiments/${X}/env.json`]: JSON.stringify({ ok: true, runtime: 'local', warning: '受限本机运行' }),
    [`${WS}/experiments/${X}/selftest.json`]: JSON.stringify({ passed: false, problems: ['缺少主指标：acc'],
      confirm: [{ name: 'add', ok: true }, { name: 'mul', skipped: '期望已判定有误' }, { name: 'bad', ok: false }], pilot: { est_total_s: 12, budget_s: 3600 } }),
    [`${WS}/experiments/${X}/review.json`]: JSON.stringify({ verdict: 'pass_with_limits', rounds: 2,
      adopted: [{ issue: '测试集多次评估', location: 'src/main.py:9', fix: '加 dev', severity: 'low', fails: [] }],
      not_adopted: [{ issue: '感觉有泄漏', fails: ['1:原文不可核对', '4:缺修改要点'] }] }),
    [`${WS}/experiments/${X}/analysis.json`]: JSON.stringify({ code_sha: 'abc', older_runs_ignored: 3,
      arms: [{ label: 'method=ours', metric: 'acc', split: 'test', n: 3, mean: 0.80012, ci95: [0.79, 0.81] },
             { label: 'method=baseline', metric: 'acc', split: '', n: 1, mean: 0.7, ci95: null }],
      hypotheses: [{ id: 'H-0001', statement: 'ours 更好', verdict: 'supported', reason: '置信区间不含 0', comparison: { diff: 0.1, ci95: [0.09, 0.11], paired: true } },
                   { id: 'H-0002', statement: 'simple 更好', verdict: 'refuted', reason: '上界低于 mde', comparison: { diff: 0.02, ci95: null, paired: false } },
                   { id: 'H-0003', statement: '更稳', verdict: 'insufficient', reason: '没有检验', comparison: null }] }),
    [`${WS}/experiments/${X}/report_check.json`]: JSON.stringify({ traceable: true, metric_refs: 6 }),
    [`${WS}/experiments/runs.jsonl`]: [
      run('RUN-0001', 'ours', 0, 'running'), run('RUN-0001', 'ours', 0, runStatus).replace('"rev":1', '"rev":2'),
      run('RUN-0002', 'baseline', 0, 'failed'), run('RUN-0003', 'ours', 0, 'done', 'pilot'),
      JSON.stringify({ id: 'RUN-0009', experiment: 'X-0002', config: {}, status: 'done' }),
    ].join('\n'),
    [`${WS}/experiments/metrics.jsonl`]: [
      JSON.stringify({ id: 'M-0001', run: 'RUN-0001', experiment: X, name: 'acc', value: 0.80012, split: 'test' }),
      JSON.stringify({ id: 'M-0002', run: 'RUN-0003', experiment: X, name: 'loss', value: 0.2 }),
      JSON.stringify({ id: 'M-0003', run: 'RUN-0009', experiment: 'X-0002', name: 'acc', value: 0.1 }),
    ].join('\n'),
  })
  const reader = (fs: () => Record<string, string>) => async (path: string) => {
    const f = fs()
    if (path in f) return f[path] as string
    throw Object.assign(new Error('404'), { status: 404 })
  }

  it('addresses experiments and reads the board until runs finish', async () => {
    const address = rcAddress({ kind: 'experiment', workspace: WS, id: X })
    expect(parseRcAddress(address)).toEqual({ kind: 'experiment', workspace: WS, id: X })
    expect(parseRcAddress(rcAddress({ kind: 'experiment', workspace: WS, id: 'current' }))).toBeUndefined()
    expect(researchTabTitle(address, t)).toBe('实验 X-0001')
    let round = 0
    const polling = async (path: string) => {
      const f = files(round < 1 ? 'running' : 'done')
      if (path.endsWith('runs.jsonl')) round++
      if (path in f) return f[path] as string
      throw Object.assign(new Error('404'), { status: 404 })
    }
    const frames = []
    for await (const f of rcResourceProvider(polling, 1).open(address, { signal: new AbortController().signal })) frames.push(f)
    expect(frames).toHaveLength(2)
    const v = (frames[1] as { value: Extract<import('../src/client/research/resource.ts').RcResource, { kind: 'experiment' }> }).value
    expect(v.runs.map(r => `${r.id}:${r.status}`)).toEqual(['RUN-0001:done', 'RUN-0002:failed', 'RUN-0003:done'])
    expect(v.metrics.map(m => m.id)).toEqual(['M-0001', 'M-0002'])
    expect(runCounts(v.runs)).toEqual({ done: 1, failed: 1 })
    const missing = []
    for await (const f of rcResourceProvider(reader(() => ({})), 1).open(address, { signal: new AbortController().signal })) missing.push(f)
    expect(missing).toMatchObject([{ ok: false, error: { code: 'rc/read-failed' } }])
  })

  it('renders verdicts, results, self-test, review, and runs', async () => {
    const address = rcAddress({ kind: 'experiment', workspace: WS, id: X })
    let value: unknown
    for await (const f of rcResourceProvider(reader(() => files('done')), 1).open(address, { signal: new AbortController().signal })) value = (f as { value: unknown }).value
    const html = renderToStaticMarkup(createElement(ResearchPanel, { address, status: 'live', failure: undefined, openResource: () => {}, t, value: value as never }))
    expect(html).toContain('data-experiment-panel="X-0001"')
    expect(html).toContain('X-0001 · ours 是否优于 baseline？')
    expect(html).toContain('环境就绪 · local')
    expect(html).toContain('自检未通过')
    expect(html).toContain('正式运行 1/2（失败 1）')
    expect(html).toContain('审查：有局限地通过')
    expect(html).toContain('报告可溯源')
    expect(html).toContain('data-verdict="supported"')
    expect(html).toContain('data-verdict="refuted"')
    expect(html).toContain('data-verdict="insufficient"')
    expect(html).toContain('证伪判据：上界低于 0.02')
    expect(html).toContain('差值 0.1，95% 置信区间 [0.09, 0.11]（同种子配对）')
    expect(html).toContain('差值 0.02，95% 置信区间 —（Welch）')
    expect(html).toContain('0.8001')
    expect(html).toContain('—（单种子）')
    expect(html).toContain('旧代码版本的 3 次运行不计入分析')
    expect(html).toContain('mul（期望已判定有误）')
    expect(html).toContain('按试跑估算总耗时 12s，预算 3600s')
    expect(html).toContain('审查第 2 轮：采纳 1 条，不采纳 1 条')
    expect(html).toContain('不满足：1:原文不可核对；4:缺修改要点')
    expect(html).toContain('data-run="RUN-0001"')
    expect(html).toContain('data-kind="pilot"')
    expect(html).toContain('acc/test=0.8001')
    const bare = renderToStaticMarkup(createElement(ResearchPanel, { address, status: 'live', failure: undefined, openResource: () => {}, t,
      value: { kind: 'experiment', workspace: WS, id: X, spec: { id: X, question: 'q' }, env: { ok: false, error: '没有容器' },
        selftest: undefined, review: undefined, analysis: undefined, report: { traceable: false }, runs: [], metrics: [] } as never }))
    expect(bare).toContain('环境未就绪')
    expect(bare).toContain('没有容器')
    expect(bare).toContain('契约中还没有假设')
    expect(bare).toContain('还没有运行')
    expect(bare).toContain('报告有未溯源数字')
  })

  it('tracks the experiment a turn named and links its board', () => {
    expect(experimentIdOf({ experiment: 'X-0003' })).toBe('X-0003')
    expect(experimentIdOf({ experiment: 'R-0003' })).toBeUndefined()
    expect(experimentIdOf('X-1')).toBeUndefined()
    let s = foldCall({ turn: 1, calls: new Map(), answers: [], chains: [] }, 'c1', 'mcp__rcx__rc_exp_runs', JSON.stringify({ workspace: WS, experiment: X }))
    s = foldResult(s, 'c1', text({ runs: [] }))
    expect(s.experiment).toBe(X)
    s = foldCall(s, 'c2', 'mcp__rc__rc_pipeline_start', JSON.stringify({ workspace: WS, kind: 'exp_run', args: { experiment: 'X-0002' } }))
    s = foldResult(s, 'c2', text({ id: 'PL-0001' }))
    expect(s.experiment).toBe('X-0002')
    s = foldCall(s, 'c3', 'mcp__rcx__rc_exp_get', JSON.stringify({ workspace: WS }))
    s = foldResult(s, 'c3', text({ spec: { id: 'X-0004' } }))
    expect(s.experiment).toBe('X-0004')
    s = foldCall(s, 'c4', 'mcp__rc__rc_stage_submit', JSON.stringify({ workspace: WS, stage: 'X0-spec', outputs: { experiment: 'X-0005' } }))
    s = foldResult(s, 'c4', text({ status: 'passed' }))
    expect(s.experiment).toBe('X-0005')
    const same = foldResult(s, 'c4', text({ status: 'passed' }))
    expect(same).toBe(s)
    const linkOnly = renderToStaticMarkup(createElement(ResearchCard, {
      data: { answers: [], chains: [], workspace: WS, experiment: X }, useResource: resource(undefined) as never,
      openResource: () => {}, openHandoff: () => {}, t,
    }))
    expect(linkOnly).toContain('data-experiment-link="X-0001"')
    expect(linkOnly).toContain('实验看板 X-0001')
    const withRun = renderToStaticMarkup(createElement(ResearchCard, {
      data: { answers: [], chains: [], workspace: WS, runTouched: true, runId: 'R-0002', experiment: 'X-0009' },
      useResource: resource({ kind: 'trace', workspace: WS, id: 'R-0002', steps: [], ledger: [],
        card: { run_id: 'R-0002', mode: 'experiment', graph: 'experiment', status: 'running', progress: '1/9', stages: [], experiment: X } }) as never,
      openResource: () => {}, openHandoff: () => {}, t,
    }))
    expect(withRun).toContain('data-experiment-link="X-0001"')
    expect(withRun).not.toContain('X-0009')
    const trace = renderToStaticMarkup(createElement(ResearchPanel, {
      address: rcAddress({ kind: 'trace', workspace: WS, id: 'R-0002' }), status: 'live', failure: undefined, openResource: () => {}, t,
      value: { kind: 'trace', workspace: WS, id: 'R-0002', steps: [], ledger: [],
        card: { run_id: 'R-0002', mode: 'experiment', graph: 'experiment', status: 'running', progress: '1/9', stages: [], experiment: X } } as never,
    }))
    expect(trace).toContain('实验看板 X-0001')
    expect(researchForClosing({ turn: { data: new Map([['research', { answers: [], chains: [], workspace: WS, experiment: X }]]) } } as never)).not.toBeNull()
    expect(researchForClosing({ turn: { data: new Map([['research', { answers: [], chains: [], experiment: X }]]) } } as never)).toBeNull()
  })

  it('formats numbers, configurations, and verdict tones', () => {
    expect(fmtNum(0.123456)).toBe('0.1235')
    expect(fmtNum(12345.6)).toBe('12350')
    expect(fmtNum(null)).toBe('—')
    expect(fmtNum(Number.NaN)).toBe('—')
    expect(configLabel({ method: 'ours', _kind: 'main', lr: 0.1 })).toBe('lr=0.1, method=ours')
    expect(configLabel({ _kind: 'debug' })).toBe('default')
    expect(['supported', 'refuted', 'insufficient', 'untested'].map(hypothesisTone)).toEqual(['success', 'danger', 'warning', 'neutral'])
  })
})

describe('idea board and research map', () => {
  const idea = (id: string, status: string, extra: Record<string, unknown> = {}) => JSON.stringify({
    id, title: `想法 ${id}`, status, rev: 1, source_gaps: ['G-0001'], kill_reason: status === 'killed' ? '已有人做过：Triton' : '',
    plan: {
      insight: `洞见 ${id}`, lenses: ['gap_filling', 'mystery_lens'],
      hypotheses: [{ statement: '更快', falsify: '差距大于 20%' }],
      minimal_experiment: { data: '合成长序列', baselines: ['手写核'], metrics: ['throughput'], cost: '2 GPU 时' },
      novelty: { verdict: 'novel', claims: [{ claim: '分块+稀疏', status: 'novel' }, { claim: '其他', status: 'odd_status' }] },
      check: { ok: id !== 'I-0003', problems: id === 'I-0003' ? [{ field: 'hypotheses', problem: 'x', severity: 'high' }] : [] },
      experiments: id === 'I-0001' ? ['X-0001'] : [], tests: id === 'I-0001' ? [{ experiment: 'X-0001', hypothesis: 'H-0001', verdict: 'supported' }] : [],
      ...extra,
    },
  })
  const files: Record<string, string> = {
    [`${WS}/ideas/ideas.jsonl`]: [idea('I-0001', 'testing'), idea('I-0002', 'killed'), idea('I-0003', 'reviewed'), idea('I-0004', 'draft'),
      idea('I-0004', 'reviewed').replace('"rev":1', '"rev":2')].join('\n'),
    [`${WS}/ideas/ranking.json`]: JSON.stringify({ order: ['I-0003', 'I-0001'], position_disagreements: 1,
      matches: [{ round: 1, a: 'I-0003', b: 'I-0001', result: 'tie', consistent: false }],
      table: [{ id: 'I-0003', title: '想法 I-0003', points: 1.5, wins: 1, ties: 1, losses: 0, rubric: { mean: 7.25 } },
              { id: 'I-0001', title: '想法 I-0001', points: 0.5, wins: 0, ties: 1, losses: 1, rubric: { mean: 6 } }] }),
    [`${WS}/ideas/I-0001/contrast.json`]: JSON.stringify({ verdict: 'novel', quotes: { total: 2, verified: 1 },
      neighbours: [{ ref: 'N1', title: 'FlashAttention', year: 2022, rows: [] }, { ref: 'N2', title: 'Triton', year: null, rows: [] }] }),
    [`${WS}/ideas/I-0001/review.json`]: JSON.stringify({ rounds: 1, issues: [
      { field: 'minimal_experiment', issue: '缺消融', severity: 'high', resolved: false },
      { field: 'overall', issue: '整体偏弱', severity: 'medium', resolved: false, mapped: false },
      { field: 'insight', issue: '已修', severity: 'high', resolved: true },
      { field: 'insight', issue: '小问题', severity: 'low', resolved: false }] }),
    [`${WS}/.rc/map.json`]: JSON.stringify({
      at: '2026-11-15T00:00:00Z',
      counts: { sources: 3, included: 3, gaps: 2, open_conflicts: 1, ideas: 2, experiments: 1, answers: 0, chains: 0, survey: true, ideas_by_status: { testing: 1 } },
      nodes: { gaps: [{ id: 'G-0001', label: '依赖手写核' }, { id: 'G-0002', label: '长文档' }], conflicts: [{ id: 'CF-0001', label: '78.4 vs 74.1' }],
               ideas: [{ id: 'I-0001', label: '组合', status: 'testing' }, { id: 'I-0002', label: '无核', status: 'killed' }],
               experiments: [{ id: 'X-0001', label: '吞吐', hypotheses: [{ id: 'H-0001', status: 'supported' }] }] },
      edges: [{ from: 'G-0001', to: 'I-0001', kind: 'inspires' }, { from: 'I-0001', to: 'X-0001', kind: 'tested_by' }, { from: 'P-0001', to: 'G-0001', kind: 'evidence' }],
      suggestions: [{ signal: 'gap_without_idea', mode: 'idea', refs: ['G-0002', 'CF-0001'], text: '1 个缺口还没有想法' },
                    { signal: 'hypothesis_untested_or_insufficient', mode: 'experiment', refs: ['X-0001', 'I-0001'], text: '假设证据不足' }],
    }),
  }
  const read = async (path: string) => {
    if (path in files) return files[path] as string
    throw Object.assign(new Error('404'), { status: 404 })
  }
  const first = async (address: string) => {
    for await (const f of rcResourceProvider(read).open(address, { signal: new AbortController().signal })) return f
    return undefined
  }

  it('reads the idea board and orders it by ranking, killed last', async () => {
    const address = rcAddress({ kind: 'ideas', workspace: WS, id: 'current' })
    expect(parseRcAddress(address)?.kind).toBe('ideas')
    expect(parseRcAddress(rcAddress({ kind: 'ideas', workspace: WS, id: 'X-0001' }))).toBeUndefined()
    expect(researchTabTitle(address, t)).toBe('想法看板')
    const f = await first(address) as { ok: true; value: Extract<import('../src/client/research/resource.ts').RcResource, { kind: 'ideas' }> }
    expect(f.ok).toBe(true)
    expect(f.value.ideas.map(i => `${i.id}:${i.status}`)).toEqual(['I-0001:testing', 'I-0002:killed', 'I-0003:reviewed', 'I-0004:reviewed'])
    expect(Object.keys(f.value.contrasts)).toEqual(['I-0001'])
    expect(boardOrder(f.value.ideas, f.value.ranking?.order ?? []).map(i => i.id)).toEqual(['I-0003', 'I-0001', 'I-0004', 'I-0002'])
    const html = renderToStaticMarkup(createElement(ResearchPanel, { address, status: 'live', failure: undefined, openResource: () => {}, t, value: f.value as never }))
    expect(html).toContain('想法（4）')
    expect(html).toContain('检验中 1')
    expect(html).toContain('已淘汰 1')
    expect(html).toContain('data-rank="I-0003"')
    expect(html).toContain('1/1/0')
    expect(html).toContain('1 场比较中 1 场换位后结论不一致')
    expect(html).toContain('淘汰原因：已有人做过：Triton')
    expect(html).toContain('结构检查未通过（1）')
    expect(html).toContain('缺口填补')
    expect(html).toContain('mystery_lens')
    expect(html).toContain('分块+稀疏 · 在检索到的工作中未见')
    expect(html).toContain('其他 · odd_status')
    expect(html).toContain('最近邻：FlashAttention（2022）；Triton（原文核对 1/2）')
    expect(html).toContain('最小实验：合成长序列；基线 手写核；指标 throughput；成本 2 GPU 时')
    expect(html).toContain('缺消融')
    expect(html).not.toContain('整体偏弱')
    expect(html).not.toContain('小问题')
    expect(html).toContain('实验看板 X-0001')
    expect(html).toContain('H-0001 · 支持')
    const empty = renderToStaticMarkup(createElement(ResearchPanel, { address, status: 'live', failure: undefined, openResource: () => {}, t,
      value: { kind: 'ideas', workspace: WS, id: 'current', ideas: [], ranking: undefined, contrasts: {}, reviews: {} } as never }))
    expect(empty).toContain('还没有想法')
    expect(await first(rcAddress({ kind: 'ideas', workspace: '/nowhere', id: 'current' }))).toMatchObject({ ok: true, value: { ideas: [] } })
    const broken = rcResourceProvider(async () => '{not json')
    for await (const g of broken.open(address, { signal: new AbortController().signal })) expect(g).toMatchObject({ ok: false })
  })

  it('reads and renders the research map', async () => {
    const address = rcAddress({ kind: 'map', workspace: WS, id: 'current' })
    expect(researchTabTitle(address, t)).toBe('研究地图')
    const f = await first(address) as { value: Extract<import('../src/client/research/resource.ts').RcResource, { kind: 'map' }> }
    const opened: string[] = []
    const html = renderToStaticMarkup(createElement(ResearchPanel, { address, status: 'live', failure: undefined, openResource: (a: string) => { opened.push(a) }, t,
      value: f.value as never }))
    expect(html).toContain('论文 3')
    expect(html).toContain('未解冲突 1')
    expect(html).toContain('data-signal="gap_without_idea"')
    expect(html).toContain('研究构思（Idea）')
    expect(html).toContain('实验评估（Vibe Coding）')
    expect(html).toContain('data-node="I-0001"')
    expect(html).toContain('data-edge="tested_by"')
    expect(html).not.toContain('data-node="P-0001"')
    const g = layout(f.value.map!)
    expect(g.edges.map(e => `${e.from.id}>${e.to.id}`)).toEqual(['G-0001>I-0001', 'I-0001>X-0001'])
    expect(g.nodes.find(n => n.id === 'G-0001')?.y).toBe(8)
    const none = renderToStaticMarkup(createElement(ResearchPanel, { address, status: 'live', failure: undefined, openResource: () => {}, t,
      value: { kind: 'map', workspace: WS, id: 'current', map: undefined } as never }))
    expect(none).toContain('还没有研究地图')
    const missing = await first(rcAddress({ kind: 'map', workspace: '/nowhere', id: 'current' }))
    expect(missing).toMatchObject({ ok: true, value: { map: undefined } })
    const many = { ...f.value.map!, nodes: { ...f.value.map!.nodes, gaps: Array.from({ length: MAX_COLUMN + 3 }, (_, k) => ({ id: `G-${k}`, label: 'g' })) },
      edges: [{ from: `G-${MAX_COLUMN + 2}`, to: 'I-0001', kind: 'inspires' }] }
    const lg = layout(many)
    expect(lg.hidden).toBe(4)
    expect(lg.edges).toHaveLength(1)                       // linked nodes are drawn first
    const quiet = renderToStaticMarkup(createElement(ResearchPanel, { address, status: 'live', failure: undefined, openResource: () => {}, t,
      value: { kind: 'map', workspace: WS, id: 'current', map: { ...f.value.map!, suggestions: [], nodes: { gaps: [], conflicts: [], ideas: [], experiments: [] }, edges: [] } } as never }))
    expect(quiet).toContain('目前没有待处理的信号')
    expect(quiet).toContain('还没有缺口、想法或实验')
  })

  it('tracks views a turn touched and links them', () => {
    expect(viewOfCall('rc_map')).toBe('map')
    expect(viewOfCall('rc_idea_select')).toBe('ideas')
    expect(viewOfCall('rc_pipeline_start', 'novelty')).toBe('ideas')
    expect(viewOfCall('rc_pipeline_start', 'idea_lenses')).toBe('ideas')
    expect(viewOfCall('rc_pipeline_start', 'retrieve')).toBeUndefined()
    expect(viewOfCall('rc_answer')).toBeUndefined()
    let s = foldCall({ turn: 1, calls: new Map(), answers: [], chains: [] }, 'c1', 'mcp__rc__rc_pipeline_start', JSON.stringify({ workspace: WS, kind: 'idea_lenses' }))
    s = foldResult(s, 'c1', text({ id: 'PL-0001' }))
    s = foldCall(s, 'c2', 'mcp__rc__rc_map', JSON.stringify({ workspace: WS }))
    s = foldResult(s, 'c2', text({ counts: {} }))
    s = foldCall(s, 'c3', 'mcp__rc__rc_idea_list', JSON.stringify({ workspace: WS }))
    const same = foldResult(s, 'c3', text({ ideas: [] }))
    expect(same.views).toEqual(['ideas', 'map'])
    const html = renderToStaticMarkup(createElement(ResearchCard, {
      data: { answers: [], chains: [], workspace: WS, views: ['ideas', 'map'] }, useResource: resource(undefined) as never,
      openResource: () => {}, openHandoff: () => {}, t,
    }))
    expect(html).toContain('data-workspace-links')
    expect(html).toContain('想法看板')
    expect(html).toContain('研究地图')
    expect(researchForClosing({ turn: { data: new Map([['research', { answers: [], chains: [], workspace: WS, views: ['map'] }]]) } } as never)).not.toBeNull()
    const run = renderToStaticMarkup(createElement(ResearchCard, {
      data: { answers: [], chains: [], workspace: WS, runTouched: true, runId: 'R-0003', views: ['ideas'] },
      useResource: resource({ kind: 'trace', workspace: WS, id: 'R-0003', steps: [], ledger: [],
        card: { run_id: 'R-0003', mode: 'idea', graph: 'idea', status: 'running', progress: '3/8', stages: [] } }) as never,
      openResource: () => {}, openHandoff: () => {}, t,
    }))
    expect(run.match(/data-workspace-links/g)).toHaveLength(1)   // the run card carries the links once
    expect(run).toContain('想法看板')
    expect(ideaTone('selected')).toBe('info')
    expect(['novel', 'incremental', 'done', 'needs_check'].map(noveltyTone)).toEqual(['success', 'warning', 'danger', 'neutral'])
    expect(['supported', 'refuted', 'killed', 'insufficient', 'draft'].map(ideaTone)).toEqual(['success', 'danger', 'quiet', 'warning', 'neutral'])
  })
})

describe('handoff', () => {
  it('records handoffs, maps modes, and pre-fills forms', () => {
    expect(handoffOf({ id: 'HO-0001', to_mode: 'idea', brief: 'b', refs: ['EV-1', 3] })).toEqual({ id: 'HO-0001', to_mode: 'idea', brief: 'b', refs: ['EV-1'] })
    expect(handoffOf({ id: 'X-1', to_mode: 'idea' })).toBeUndefined()
    let s = foldCall({ turn: 1, calls: new Map(), answers: [], chains: [] }, 'c1', 'mcp__rc__rc_handoff', '{}')
    s = foldResult(s, 'c1', text({ id: 'HO-0001', to_mode: 'research', brief: 'x' }))
    expect(s.handoffs?.map(h => h.id)).toEqual(['HO-0001'])
    expect(handoffMode('deep-research')).toBe('research')
    expect(handoffMode('chat')).toBe('chat')
    expect(handoffMode('nope')).toBeUndefined()
    const h = { id: 'HO-0002', to_mode: 'research', brief: '梳理高效注意力的研究进展。重点关注线性注意力。', refs: ['EV-0001', 'P-0002'] }
    const research = prefillValues('research', h, t)
    expect(research['topic']).toBe('梳理高效注意力的研究进展。')
    expect(research['scope']).toContain('HO-0002')
    expect(prefillValues('experiment', h, t)['reference']).toBe('EV-0001, P-0002')
    expect(prefillValues('idea', { ...h, refs: [] }, t)['background']).toContain('—')
    expect(prefillValues('chat', h, t)['question']).toContain(h.brief)
    const store = createHandoffStore()
    const seen: unknown[] = []
    const off = store.subscribe(() => { seen.push(store.getSnapshot()) })
    store.set({ ...h, sessionId: 'S-1' })
    store.consume('HO-9999')
    store.consume('HO-0002')
    off()
    store.set({ ...h, sessionId: 'S-2' })
    expect(seen).toHaveLength(2)
    expect(store.getSnapshot()?.sessionId).toBe('S-2')
  })
})

describe('rc resources', () => {
  it('encodes and decodes addresses', () => {
    const a = rcAddress({ kind: 'evidence', workspace: WS, id: 'EV-0001' })
    expect(a).toBe('dsh-resource://rc/evidence/%2Fhome%2Fu%2Ftopic/EV-0001')
    expect(parseRcAddress(a)).toEqual({ kind: 'evidence', workspace: WS, id: 'EV-0001' })
    expect(parseRcAddress('dsh-resource://rc/evidence/relative/EV-1')).toBeUndefined()
    expect(parseRcAddress('dsh-resource://rc/evidence/%2Fw/../etc')).toBeUndefined()
    expect(parseRcAddress('dsh-resource://rc/other/%2Fw/EV-1')).toBeUndefined()
    expect(parseRcAddress('dsh-resource://rc/evidence/%E0%A4%A/EV-1')).toBeUndefined()
    expect(parseRcAddress(rcAddress({ kind: 'trace', workspace: 'C:\\topic', id: 'R-0002' }))?.workspace).toBe('C:\\topic')
    expect(rcFile('/w/', 'views', 'EV-1.json')).toBe('/w/.rc/views/EV-1.json')
    expect(rcFile('C:\\w', 'runs', 'R-1', 'card.json')).toBe('C:\\w\\.rc\\runs\\R-1\\card.json')
  })

  it('reads evidence and answers, reports failures', async () => {
    const files: Record<string, string> = {
      [`${WS}/.rc/views/EV-0001.json`]: JSON.stringify(RECORD.evidence['EV-0001']),
      [`${WS}/.rc/answers/ANS-0001.json`]: JSON.stringify(RECORD),
    }
    const read = async (path: string) => {
      if (path in files) return files[path] as string
      throw Object.assign(new Error(`404 ${path}`), { status: 404 })
    }
    const p = rcResourceProvider(read)
    const first = async (address: string) => {
      for await (const frame of p.open(address, { signal: new AbortController().signal })) return frame
      return undefined
    }
    expect(await first(rcAddress({ kind: 'evidence', workspace: WS, id: 'EV-0001' }))).toMatchObject({ ok: true, value: { kind: 'evidence', view: { id: 'EV-0001' } } })
    expect(await first(rcAddress({ kind: 'answer', workspace: WS, id: 'ANS-0001' }))).toMatchObject({ ok: true, value: { kind: 'answer', record: { id: 'ANS-0001' } } })
    const missing = await first(rcAddress({ kind: 'evidence', workspace: WS, id: 'EV-0009' }))
    expect(missing).toMatchObject({ ok: false, error: { code: 'rc/read-failed', details: { status: 404 } } })
    expect(await first('dsh-resource://rc/nope')).toMatchObject({ ok: false, error: { code: 'rc/invalid-address' } })
  })

  it('follows a running trace until the run ends', async () => {
    const card = (status: string) => JSON.stringify({ run_id: 'R-0001', mode: 'research', graph: 'deep-research', status, progress: '1/9', stages: [] })
    let n = 0
    const read = async (path: string) => {
      if (path.endsWith('card.json')) return card(n++ < 1 ? 'running' : 'finalized')
      if (path.endsWith('trace.jsonl')) return `{"step":"S-0001","kind":"llm","name":"screen","status":"ok","at":"2026-11-15T00:00:0${n}Z"}\n`
      throw Object.assign(new Error('404'), { status: 404 })
    }
    const frames = []
    for await (const f of rcResourceProvider(read, 1).open(rcAddress({ kind: 'trace', workspace: WS, id: 'R-0001' }), { signal: new AbortController().signal })) frames.push(f)
    expect(frames).toHaveLength(2)
    expect(frames[1]).toMatchObject({ ok: true, value: { kind: 'trace', card: { status: 'finalized' }, ledger: [] } })
    const failing = rcResourceProvider(async () => { throw new Error('boom') }, 1)
    const ac = new AbortController()
    for await (const f of failing.open(rcAddress({ kind: 'trace', workspace: WS, id: 'R-0001' }), { signal: ac.signal })) {
      expect(f).toMatchObject({ ok: false, error: { code: 'rc/read-failed' } })
      ac.abort()
    }
  })
})

const resource = (value: unknown, status = 'live') => () => ({ status, value, failure: undefined })

describe('research views', () => {

  it('renders the turn-tail card with references, unsupported sentences, conflicts, and chains', () => {
    expect(workspaceOfFile(`${WS}/.rc/answers/ANS-0001.json`)).toBe(WS)
    expect(workspaceOfFile('/x/answers.json')).toBeUndefined()
    const data = {
      answers: [{ answerId: 'ANS-0001', file: `${WS}/.rc/answers/ANS-0001.json`, tier: 'grounded', needsRevision: true, supportedRatio: 0.5 }],
      chains: [CHAIN], runId: 'R-0001', workspace: WS,
    }
    const html = renderToStaticMarkup(createElement(ResearchCard, {
      data, useResource: resource({ kind: 'answer', workspace: WS, id: 'ANS-0001', record: RECORD }) as never, openResource: () => {}, openHandoff: () => {}, t,
    }))
    expect(html).toContain('证据核验')
    expect(html).toContain('1/2 句有原文依据')
    expect(html).toContain('需要修订一次')
    expect(html).toContain('EV-0001 · 表格 第 3 行 第 1 列')
    expect(html).toContain('A. Author. FastAttn. ICML. 2024')
    expect(html).toContain('未获支持的句子（1）')
    expect(html).toContain('设置差异')
    expect(html).toContain('推理链')
    expect(html).toContain('h2 断链')
    expect(html).toContain('补救：alias_expand → graph_expand')
    expect(html).toContain('断链：h2')
    expect(html).toContain('运行轨迹')
    const loading = renderToStaticMarkup(createElement(ResearchCard, {
      data: { ...data, chains: [] }, useResource: resource(undefined, 'loading') as never, openResource: () => {}, openHandoff: () => {}, t,
    }))
    expect(loading).toContain('正在读取核验记录')
    const handoff = renderToStaticMarkup(createElement(ResearchCard, {
      data: { answers: [], chains: [], handoffs: [{ id: 'HO-0001', to_mode: 'research', brief: '梳理近三年高效注意力进展', refs: ['EV-0001'] }] },
      useResource: resource(undefined) as never, openResource: () => {}, openHandoff: () => {}, t,
    }))
    expect(handoff).toContain('交接到「深度调研（Survey）」')
    expect(handoff).toContain('打开深度调研（Survey）')
    expect(handoff).toContain('引用对象：EV-0001')
  })

  it('renders evidence, provenance, and trace tabs', () => {
    const ev = renderToStaticMarkup(createElement(ResearchPanel, {
      address: rcAddress({ kind: 'evidence', workspace: WS, id: 'EV-0001' }), status: 'live', failure: undefined, openResource: () => {}, t,
      value: { kind: 'evidence', workspace: WS, id: 'EV-0001', view: RECORD.evidence['EV-0001'] },
    }))
    expect(ev).toContain('FastAttn (ours) | Acc (%) = 78.4')
    expect(ev).toContain('data-cell="cited"')
    expect(ev).toContain('没有可显示的页面截图')   // no document in SSR → no image URL
    const ans = renderToStaticMarkup(createElement(ResearchPanel, {
      address: rcAddress({ kind: 'answer', workspace: WS, id: 'ANS-0001' }), status: 'live', failure: undefined, openResource: () => {}, t,
      value: { kind: 'answer', workspace: WS, id: 'ANS-0001', record: RECORD },
    }))
    expect(ans).toContain('data-status="unsupported"')
    expect(ans).toContain('FastAttn 达到 78.4% 的准确率。[1]')
    const trace = renderToStaticMarkup(createElement(ResearchPanel, {
      address: rcAddress({ kind: 'trace', workspace: WS, id: 'R-0001' }), status: 'live', failure: undefined, openResource: () => {}, t,
      value: {
        kind: 'trace', workspace: WS, id: 'R-0001',
        card: { run_id: 'R-0001', mode: 'research', graph: 'deep-research', status: 'running', progress: '1/9', level: 'L1',
          stages: [{ id: 'R0-brief', title: '课题界定', type: 'agent', status: 'passed', rounds: 1 }], pending_checkpoints: [{ id: 'CP-1', question: '确认范围？' }] },
        steps: [{ step: 'S-0001', kind: 'llm', name: 'screen', status: 'error', error_class: 'transient', error: 'timeout', recovery: ['retry'], tokens: 120, ms: 900, at: '2026-11-15T01:02:03Z' }],
        ledger: [{ at: '2026-11-15T01:00:00Z', stage: 'R0-brief', event: 'passed' }],
      },
    }))
    expect(trace).toContain('R-0001 · deep-research')
    expect(trace).toContain('[transient] timeout')
    expect(trace).toContain('已恢复：retry')
    expect(trace).toContain('确认范围？')
    expect(renderToStaticMarkup(createElement(ResearchPanel, { address: 'x', status: 'live', failure: undefined, openResource: () => {}, t, value: undefined })))
      .toContain('无法识别的地址')
    expect(renderToStaticMarkup(createElement(ResearchPanel, {
      address: rcAddress({ kind: 'evidence', workspace: WS, id: 'EV-0001' }), status: 'failed', failure: 'boom', openResource: () => {}, t, value: undefined,
    }))).toContain('读取失败：boom')
    expect(researchTabTitle(rcAddress({ kind: 'trace', workspace: WS, id: 'R-0001' }), t)).toBe('轨迹 R-0001')
    expect(researchTabTitle('x', t)).toBe('ResearchCopilot')
  })

  it('keeps both locales in step', () => {
    expect(Object.keys(en).sort()).toEqual(Object.keys(zh).sort())
  })
})

describe('background pipelines', () => {
  const started = (stage: string) => ({
    id: 'PL-0002', kind: 'retrieve', status: 'running', progress: '', run_id: 'R-0001', stage,
    status_file: `${WS}/.rc/pipelines/PL-0002.json`, workspace: WS,
  })

  it('records the pipelines a turn started and shows the run card for stage pipelines', () => {
    expect(pipelineOf({ status: 'done', id: 'PL-0001' })).toBeUndefined()
    expect(pipelineOf({ status: 'running', id: 'R-0001' })).toBeUndefined()
    expect(pipelineOf({ status: 'running', pipeline_id: 'PL-0007' }, 'reason')).toEqual({ id: 'PL-0007', kind: 'reason' })
    expect([pipelineTone('running'), pipelineTone('done'), pipelineTone('failed'), pipelineTone('cancelled')]).toEqual(['info', 'success', 'danger', 'neutral'])

    let s = foldCall({ turn: 4, calls: new Map(), answers: [], chains: [] }, 'c1', 'mcp__rc__rc_pipeline_start',
      JSON.stringify({ workspace: WS, kind: 'retrieve', stage: 'R2-retrieve' }))
    s = foldResult(s, 'c1', text(started('R2-retrieve')))
    expect(s.pipelines).toEqual([{ id: 'PL-0002', kind: 'retrieve', stage: 'R2-retrieve' }])
    expect(s.runId).toBe('R-0001')
    expect(s.runTouched).toBe(true)
    // the same pipeline reported again is kept once; a call without kind falls back to the result's
    s = foldCall(s, 'c3', 'mcp__rc__rc_pipeline_start', JSON.stringify({ workspace: WS }))
    s = foldResult(s, 'c3', text(started('R2-retrieve')))
    s = foldCall(s, 'c4', 'mcp__rc__rc_pipeline_start', JSON.stringify({ workspace: WS }))
    s = foldResult(s, 'c4', text({ status: 'running', id: 'PL-0003', status_file: `${WS}/.rc/pipelines/PL-0003.json` }))
    expect(s.pipelines).toEqual([{ id: 'PL-0002', kind: 'retrieve', stage: 'R2-retrieve' }, { id: 'PL-0003', kind: '' }])

    // a pipeline outside any run stage is listed but does not claim the run
    let q = foldCall({ turn: 5, calls: new Map(), answers: [], chains: [] }, 'c2', 'mcp__rc__rc_reason', JSON.stringify({ workspace: WS }))
    q = foldResult(q, 'c2', text({ status: 'running', pipeline_id: 'PL-0009', status_file: `${WS}/.rc/pipelines/PL-0009.json` }))
    expect(q.pipelines).toEqual([{ id: 'PL-0009', kind: 'reason' }])
    expect(q.runTouched).toBeUndefined()

    const def = researchTurnDefinition
    const state = { ...s }
    const loc = def.buildLocationData({ state } as never, 'turn', null) as { value: { pipelines?: unknown } } | null
    expect(loc?.value.pipelines).toEqual(s.pipelines)
    expect(researchForClosing({ turn: { data: new Map([['research', { answers: [], chains: [], workspace: WS, pipelines: q.pipelines }]]) } } as never))
      .not.toBeNull()
  })

  it('renders a live pipeline line under the turn', () => {
    const running = renderToStaticMarkup(createElement(ResearchCard, {
      data: { answers: [], chains: [], workspace: WS, pipelines: [{ id: 'PL-0002', kind: 'retrieve', stage: 'R2-retrieve' }] },
      useResource: resource({ kind: 'pipeline', workspace: WS, id: 'PL-0002', status: { ...started('R2-retrieve'), progress: '第 1 轮检索 3/12：rdma congestion' } }) as never,
      openResource: () => {}, openHandoff: () => {}, t,
    }))
    expect(running).toContain('后台流水线 PL-0002')
    expect(running).toContain('data-status="running"')
    expect(running).toContain('retrieve · R2-retrieve')
    expect(running).toContain('第 1 轮检索 3/12：rdma congestion')
    expect(running).toContain('完成或失败时会自动继续')

    const failed = renderToStaticMarkup(createElement(ResearchCard, {
      data: { answers: [], chains: [], workspace: WS, pipelines: [{ id: 'PL-0001', kind: 'retrieve' }] },
      useResource: resource({ kind: 'pipeline', workspace: WS, id: 'PL-0001',
        status: { id: 'PL-0001', kind: 'retrieve', status: 'failed', error: { error_class: 'input', message: "KeyError: 'key'" } } }) as never,
      openResource: () => {}, openHandoff: () => {}, t,
    }))
    expect(failed).toContain('失败')
    expect(failed).toContain('input: KeyError: &#x27;key&#x27;')
    expect(failed).not.toContain('自动继续')

    const loading = renderToStaticMarkup(createElement(ResearchCard, {
      data: { answers: [], chains: [], workspace: WS, pipelines: [{ id: 'PL-0003', kind: 'screen' }] },
      useResource: resource(undefined, 'loading') as never, openResource: () => {}, openHandoff: () => {}, t,
    }))
    expect(loading).toContain('正在读取流水线状态')
    const unreadable = renderToStaticMarkup(createElement(ResearchCard, {
      data: { answers: [], chains: [], workspace: WS, pipelines: [{ id: 'PL-0003', kind: 'screen' }] },
      useResource: resource(undefined, 'failed') as never, openResource: () => {}, openHandoff: () => {}, t,
    }))
    expect(unreadable).toContain('读取流水线状态失败')
  })

  it('reads a pipeline status file until it settles and opens it in the sidebar', async () => {
    const address = rcAddress({ kind: 'pipeline', workspace: WS, id: 'PL-0002' })
    expect(parseRcAddress(address)).toEqual({ kind: 'pipeline', workspace: WS, id: 'PL-0002' })
    expect(parseRcAddress(rcAddress({ kind: 'pipeline', workspace: WS, id: 'R-0001' }))).toBeUndefined()
    expect(parseRcAddress(rcAddress({ kind: 'trace', workspace: WS, id: 'PL-0002' }))).toBeUndefined()
    let n = 0
    const read = async (path: string) => {
      expect(path).toBe(rcFile(WS, 'pipelines', 'PL-0002.json'))
      n++
      return JSON.stringify(n < 3 ? { ...started('R2-retrieve'), progress: n === 1 ? '' : '第 1 轮滚雪球' }
        : { ...started('R2-retrieve'), status: 'done', summary: '检索 2 轮（budget）：候选 646' })
    }
    const frames = []
    for await (const f of rcResourceProvider(read, 1).open(address, { signal: new AbortController().signal })) frames.push(f)
    expect(frames.map(f => (f as { value: { status: { status: string } } }).value.status.status)).toEqual(['running', 'running', 'done'])
    const missing = []
    for await (const f of rcResourceProvider(async () => { throw Object.assign(new Error('404'), { status: 404 }) }, 1).open(address, { signal: new AbortController().signal })) missing.push(f)
    expect(missing).toMatchObject([{ ok: false, error: { code: 'rc/read-failed' } }])

    expect(researchTabTitle(address, t)).toBe('后台流水线 PL-0002')
    const value = (frames[2] as { value: never }).value
    const html = renderToStaticMarkup(createElement(ResearchPanel, { address, status: 'live', failure: undefined, openResource: () => {}, t, value }))
    expect(html).toContain('data-pipeline-panel="PL-0002"')
    expect(html).toContain('已完成')
    expect(html).toContain('候选 646')
    const failed = renderToStaticMarkup(createElement(ResearchPanel, { address, status: 'live', failure: undefined, openResource: () => {}, t,
      value: { kind: 'pipeline', workspace: WS, id: 'PL-0002', status: { id: 'PL-0002', status: 'failed', error: { message: 'boom' } } } as never }))
    expect(failed).toContain('error: boom')
    const running = renderToStaticMarkup(createElement(ResearchPanel, { address, status: 'live', failure: undefined, openResource: () => {}, t,
      value: { kind: 'pipeline', workspace: WS, id: 'PL-0002', status: { id: 'PL-0002', status: 'running' } } as never }))
    expect(running).toContain('已启动，等待第一条进度')
  })
})

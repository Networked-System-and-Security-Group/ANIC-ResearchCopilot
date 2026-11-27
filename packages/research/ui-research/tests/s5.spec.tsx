// S5: locked evaluation, tuning budgets, ablations, reproduction comparison.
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

const { ExperimentPanel } = await import('../src/client/research/ExperimentPanel.tsx')
const { ReproductionPanel, TuningTable } = await import('../src/client/research/ExperimentContract.tsx')
const { ResearchPanel, researchTabTitle } = await import('../src/client/research/ResearchTab.tsx')
const { parseRcAddress, rcAddress, rcResourceProvider } = await import('../src/client/research/resource.ts')

type T = (key: ResearchKey, params?: Record<string, string | number>) => string
const t: T = (key, params) => {
  const template = zh[key]
  return params === undefined ? template : template.replace(/\{(\w+)\}/g, (m, n: string) => (n in params ? String(params[n]) : m))
}
const WS = '/home/u/topic'

const SPEC = {
  id: 'X-0001', question: 'ours 是否优于 baseline', compute_tier: 'A',
  evaluation: { path: 'eval', sha: 'abcdef0123456789', locked_stage: 'X0-spec' },
  tuning: [{ method: 'ours', trials: 50, space: 'lr', config_source: '本文' }, { method: 'baseline', trials: 10, space: 'lr', config_source: '原文' }],
  tuning_exception: { decision: 'DEC-0002', reason: '基线已按原文调好' },
  reproduction: { level: 'cell', targets: [{ evidence: 'EV-0007' }] },
}
const ANALYSIS = {
  arms: [], hypotheses: [], evaluation: { sha: 'abcdef0123456789', intact: true }, reproduction: { level: 'cell', targets: 1, reproduced: 1, gaps: 0, not_run: 0 },
  ablations: [
    { id: 'AB1', component: 'tiling', metric: 'acc', full: { method: 'ours' }, ablated: { method: 'no_tiling' }, verdict: 'supported', reading: '移除后指标变差：该组件起作用', comparison: { diff: 0.1 } },
    { id: 'AB2', component: 'cache', metric: 'acc', full: { method: 'ours' }, ablated: { method: 'no_cache' }, verdict: 'not_run' },
  ],
}
const REPRO = {
  level: 'cell',
  targets: [{ evidence: 'EV-0007', paper: { title: 'FastAttn', caption: 'Table 1', row: 3, col: 1, value: 78.4, raw: '78.4' }, metric: 'acc',
    ours: { mean: 77.1, n: 3 }, diff: -1.3, tolerance: 0.5, status: 'gap', cause: 'setting', detail: '论文未写清的细节按假设取值（A1）', assumptions: ['A1'] }],
  assumptions: [{ id: 'A1', detail: '预热步数', value: '1000', basis: '作者代码默认值' }],
  summary: { targets: 1, reproduced: 0, gaps: 1, not_run: 0 },
}

describe('S5 honest experiments', () => {
  it('shows the locked evaluation, tuning budgets with the researcher decision, ablations and the reproduction chip', () => {
    const value = { kind: 'experiment', workspace: WS, id: 'X-0001', spec: SPEC, env: undefined, selftest: undefined, review: undefined, analysis: ANALYSIS,
      report: undefined, runs: [], metrics: [] }
    let opened = 0
    const html = renderToStaticMarkup(createElement(ExperimentPanel, { value: value as never, openReproduction: () => { opened += 1 }, t }))
    expect(html).toContain('评测已锁定 · abcdef01')
    expect(html).toContain('预算不对等：研究者决定 DEC-0002')
    expect(html).toContain('data-ablation="AB1"')
    expect(html).toContain('该组件起作用')
    expect(html).toContain('data-verdict="not_run"')
    expect(html).toContain('复现：单元格 1/1')
    expect(opened).toBe(0)
    const unlocked = renderToStaticMarkup(createElement(ExperimentPanel, { value: { ...value, spec: { ...SPEC, evaluation: { path: 'eval' } } } as never, t }))
    expect(unlocked).toContain(zh['exp.eval.unlocked'])
    const unequal = renderToStaticMarkup(createElement(TuningTable, { spec: { ...SPEC, tuning_exception: undefined } as never, t }))
    expect(unequal).toContain(zh['exp.tuning.unequal'])
  })

  it('renders the reproduction tab and reads it through the provider', async () => {
    const html = renderToStaticMarkup(createElement(ReproductionPanel, { id: 'X-0001', rep: REPRO, openEvidence: () => {}, t }))
    expect(html).toContain('data-status="gap"')
    expect(html).toContain('设置：论文未写清的细节')
    expect(html).toContain('预热步数')
    expect(html).toContain('data-evidence="EV-0007"')
    const a = rcAddress({ kind: 'reproduction', workspace: WS, id: 'X-0001' })
    expect(parseRcAddress(a)?.kind).toBe('reproduction')
    expect(parseRcAddress(rcAddress({ kind: 'reproduction', workspace: WS, id: 'current' }))).toBeUndefined()
    expect(researchTabTitle(a, t)).toBe('复现对比 X-0001')
    const read = async (path: string) => {
      if (path === `${WS}/experiments/X-0001/reproduction.json`) return JSON.stringify(REPRO)
      throw Object.assign(new Error('404'), { status: 404 })
    }
    const it1 = rcResourceProvider(read, 5).open(a, { signal: new AbortController().signal } as never)[Symbol.asyncIterator]()
    const frame = (await it1.next()).value as { ok: boolean; value: never }
    expect(frame.ok).toBe(true)
    const panel = renderToStaticMarkup(createElement(ResearchPanel, { address: a, value: frame.value, status: 'live', failure: undefined, openResource: () => {}, t }))
    expect(panel).toContain('data-reproduction-panel="X-0001"')
  })

  it('has every new key in both dictionaries', () => {
    for (const k of Object.keys(zh)) expect(en[k as ResearchKey]).toBeTypeOf('string')
  })
})

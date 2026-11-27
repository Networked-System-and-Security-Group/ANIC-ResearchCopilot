// S4: technical lineage, core papers, missed-paper estimate and prefilter audit, relation-graph gaps on the map.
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

const { CorePanel, LineagePanel, lineageLayout } = await import('../src/client/research/LineagePanel.tsx')
const { ResearchPanel, researchTabTitle } = await import('../src/client/research/ResearchTab.tsx')
const { ProtocolPanel } = await import('../src/client/research/TrustPanel.tsx')
const { nodeMetrics } = await import('../src/client/research/OverviewPanel.tsx')
const { MapPanel, layout } = await import('../src/client/research/MapPanel.tsx')
const { parseRcAddress, rcAddress, rcResourceProvider } = await import('../src/client/research/resource.ts')

type T = (key: ResearchKey, params?: Record<string, string | number>) => string
const t: T = (key, params) => {
  const template = zh[key]
  return params === undefined ? template : template.replace(/\{(\w+)\}/g, (m, n: string) => (n in params ? String(params[n]) : m))
}
const WS = '/home/u/topic'

const LINEAGE = {
  at: '2026-11-16T00:00:00Z',
  families: [{ name: 'IO 感知', papers: ['P-0001', 'P-0002'], first: 'P-0001', latest: 'P-0002' }, { name: '低秩近似', papers: ['P-0003'], first: 'P-0003', latest: 'P-0003' }],
  nodes: [
    { pid: 'P-0003', title: 'Linformer: Self-attention with linear complexity', short: 'Linformer', year: 2020, family: '低秩近似' },
    { pid: 'P-0001', title: 'FlashAttention: Fast and memory-efficient exact attention', short: 'FlashAttention', year: 2022, family: 'IO 感知' },
    { pid: 'P-0002', title: 'FlashAttention-2: Faster attention', short: 'FlashAttention-2', year: 2023, family: 'IO 感知' },
  ],
  edges: [
    { id: 'RL-0001', src: 'P-0002', dst: 'P-0001', kind: 'improves', condition: 'A100, same sequence length', quote: 'FlashAttention-2 improves FlashAttention by better work partitioning.', evidence: ['EV-0010'], status: 'verified' },
    { id: 'RL-0002', src: 'P-0001', dst: 'P-0003', kind: 'compares', condition: '', quote: 'We compare against Linformer [3].', evidence: ['EV-0011'], status: 'verified' },
    { id: 'RL-0003', src: 'P-0002', dst: 'P-0003', kind: 'related', quote: 'Linformer [5] approximates attention.', evidence: ['EV-0012'], status: 'verified', note: '引用原句未核对上，记为相关' },
  ],
  cites: [{ src: 'P-0003', dst: 'P-0001', how: 'api' }],
  stats: { papers: 3, relations: 3, typed: 2, cites: 4, branches: 2, by_kind: { improves: 1, compares: 1, related: 1 } },
}

const CORE = {
  status: 'proposed',
  papers: [
    { pid: 'P-0001', title: 'FlashAttention', year: 2022, family: 'IO 感知', state: 'proposed', by: 'program',
      roles: [{ role: 'founder', label: '开创分支', basis: { text: 'IO 感知家族中最早被沿用的工作', relations: ['RL-0001'], evidence: ['EV-0010'] } }],
      relevance: { score: 0.9, requirements: ['RQ-0001'] } },
    { pid: 'P-0004', title: 'Ring attention', state: 'confirmed', by: 'researcher', roles: [{ role: 'researcher', label: '研究者指定', basis: { text: '我们的直接基线' } }] },
    { pid: 'P-0005', title: 'Removed one', state: 'removed', reason: '不是我们的方向', roles: [] },
  ],
  filtered: [{ pid: 'P-0006', title: 'Low relevance', reason: '与方向的相关性不足（筛选符合度 0.30 < 0.50）', roles: [] }],
}

describe('S4 lineage and core papers', () => {
  it('addresses the new tabs', () => {
    for (const kind of ['lineage', 'core'] as const) {
      const a = rcAddress({ kind, workspace: WS, id: 'current' })
      expect(parseRcAddress(a)).toEqual({ kind, workspace: WS, id: 'current' })
      expect(parseRcAddress(rcAddress({ kind, workspace: WS, id: 'P-0001' }))).toBeUndefined()
    }
    expect(researchTabTitle(rcAddress({ kind: 'lineage', workspace: WS, id: 'current' }), t)).toBe('技术脉络')
    expect(researchTabTitle(rcAddress({ kind: 'core', workspace: WS, id: 'current' }), t)).toBe('核心论文')
  })

  it('lays out papers by year and family lane', () => {
    const g = lineageLayout(LINEAGE)
    const x = (pid: string) => g.nodes.find(n => n.pid === pid)?.x ?? -1
    const y = (pid: string) => g.nodes.find(n => n.pid === pid)?.y ?? -1
    expect(x('P-0003')).toBeLessThan(x('P-0001'))
    expect(x('P-0001')).toBeLessThan(x('P-0002'))
    expect(y('P-0001')).toBe(y('P-0002'))
    expect(y('P-0003')).not.toBe(y('P-0001'))
    expect(g.edges).toHaveLength(3)
    expect(g.plain).toHaveLength(1)
    expect(g.lanes.map(l => l.name)).toEqual(['IO 感知', '低秩近似'])
  })

  it('renders the lineage graph, legend and typed relations', () => {
    const html = renderToStaticMarkup(createElement(LineagePanel, { lineage: LINEAGE, openEvidence: () => {}, t }))
    expect(html).toContain('3 篇 · 2 个分支')
    expect(html).toContain('data-edge="improves"')
    expect(html).toContain('stroke-dasharray="4 3"')        // related edges are dashed
    expect(html).toContain('data-edge="cites"')
    expect(html).toContain('A100, same sequence length')
    expect(html).toContain(t('lin.related', { n: 1 }))
    expect(html).not.toContain('data-lineage-edge')             // the detail opens on click, not by itself
    const empty = renderToStaticMarkup(createElement(LineagePanel, { lineage: undefined, openEvidence: () => {}, t }))
    expect(empty).toContain(zh['lin.none'])
  })

  it('renders core papers with roles, basis, relevance and the researcher\'s changes', () => {
    const html = renderToStaticMarkup(createElement(CorePanel, { core: CORE, openEvidence: () => {}, t }))
    expect(html).toContain(zh['core.proposed'])
    expect(html).toContain('data-role="founder"')
    expect(html).toContain('data-evidence="EV-0010"')
    expect(html).toContain('筛选符合度 0.90 · 满足需求 RQ-0001')
    expect(html).toContain(zh['core.by.researcher'])
    expect(html).toContain('不是我们的方向')
    expect(html).toContain('相关性不足')
    expect(html).not.toContain('data-core-paper="P-0005"')
  })

  it('reads lineage and core files through the provider and the tab', async () => {
    const files: Record<string, string> = {
      [`${WS}/analysis/lineage.json`]: JSON.stringify(LINEAGE),
      [`${WS}/analysis/core_papers.json`]: JSON.stringify(CORE),
    }
    const read = async (path: string) => {
      const v = files[path]
      if (v === undefined) throw Object.assign(new Error('404'), { status: 404 })
      return v
    }
    const open = async (kind: 'lineage' | 'core') => {
      const it = rcResourceProvider(read, 5).open(rcAddress({ kind, workspace: WS, id: 'current' }), { signal: new AbortController().signal } as never)[Symbol.asyncIterator]()
      return (await it.next()).value as { ok: boolean; value: never }
    }
    const lin = await open('lineage')
    const core = await open('core')
    expect(lin.ok && core.ok).toBe(true)
    const a = renderToStaticMarkup(createElement(ResearchPanel, { address: rcAddress({ kind: 'lineage', workspace: WS, id: 'current' }), value: lin.value, status: 'live', failure: undefined, openResource: () => {}, t }))
    expect(a).toContain('data-lineage-graph')
    const b = renderToStaticMarkup(createElement(ResearchPanel, { address: rcAddress({ kind: 'core', workspace: WS, id: 'current' }), value: core.value, status: 'live', failure: undefined, openResource: () => {}, t }))
    expect(b).toContain('data-core-panel')
  })

  it('shows the missed-paper estimate with its interval, assumptions and the prefilter audit', () => {
    const protocol = {
      sources: ['openalex'], rounds: [], flow: { identified: 120, included: 25 }, channels: { query: 90, references: 40 }, exclusion_reasons: [], probes: [],
      missing_estimate: { estimable: true, missed: 6.4, missed_low: 1.2, missed_high: 14.8, reliable: true, text: '筛选纳入的论文（R3）：关键词检索命中 20 篇…',
        assumptions: ['两条途径相互独立：……估计值偏低'] },
      missing_estimate_prefilter: { text: '初筛通过的候选（R2）：…' },
      prefilter_audit: { text: '初筛淘汰 40 篇；抽检 12 篇，其中 1 篇判定符合需求（8%），估计初筛漏掉约 3 篇', items: [{ key: 'k1', title: 'Missed paper' }] },
    }
    const html = renderToStaticMarkup(createElement(ProtocolPanel, { protocol: protocol as never, t }))
    expect(html).toContain('估计漏检约 6 篇（区间 1–15）')
    expect(html).toContain('两条途径相互独立')
    expect(html).toContain('初筛通过的候选（R2）')
    expect(html).toContain('待人工判断：Missed paper')
  })

  it('shows branches and core papers on the loop strip and the origin of relation gaps on the map', () => {
    const node = { id: 'research', mode: 'research', resource: 'survey', status: 'done', metrics: { included: 25, families: 5, branches: 4, relations: 30, core: 6 } }
    expect(nodeMetrics(node as never, t)).toBe('纳入 25 篇 · 4 个分支 · 核心 6 篇')
    expect(nodeMetrics({ ...node, metrics: { included: 3, families: 1 } } as never, t)).toBe('纳入 3 篇 · 1 个方法家族')
    const map = {
      at: '', counts: {}, suggestions: [], edges: [],
      nodes: { gaps: [{ id: 'G-0001', label: '未见二者的组合', kind: 'uncombined_complements', origin: 'relations', relations: ['RL-1'] }], conflicts: [], ideas: [], experiments: [] },
    }
    expect(layout(map as never).nodes[0]?.origin).toBe('relations')
    const html = renderToStaticMarkup(createElement(MapPanel, { map: map as never, openIdeas: () => {}, openExperiment: () => {}, t }))
    expect(html).toContain('data-origin="relations"')
    expect(html).toContain(zh['rc.map.origin.relations'])
  })

  it('has every new key in both dictionaries', () => {
    for (const k of Object.keys(zh)) expect(en[k as ResearchKey]).toBeTypeOf('string')
  })
})

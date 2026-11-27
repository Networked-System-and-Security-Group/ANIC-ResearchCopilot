// S6: novelty check scope and routes, the researcher's first-of-its-kind judgement, trial results on idea cards.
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

const { NoveltyPanel } = await import('../src/client/research/NoveltyPanel.tsx')
const { IdeasPanel } = await import('../src/client/research/IdeasPanel.tsx')
const { ResearchPanel, researchTabTitle } = await import('../src/client/research/ResearchTab.tsx')
const { parseRcAddress, rcAddress, rcResourceProvider } = await import('../src/client/research/resource.ts')

type T = (key: ResearchKey, params?: Record<string, string | number>) => string
const t: T = (key, params) => {
  const template = zh[key]
  return params === undefined ? template : template.replace(/\{(\w+)\}/g, (m, n: string) => (n in params ? String(params[n]) : m))
}
const WS = '/home/u/topic'
const CONTRAST = {
  verdict: 'novel', reason: '', quotes: { total: 2, verified: 1 },
  scope: { text: '检索途径：课题语料关键词 3 篇、学术 API 关键词 5 篇、引用邻居 4 篇、语义近邻 未配置向量模型；共见到 12 篇，逐项对照最相近的 5 篇',
    queries: ['tiled attention memory'], routes: { corpus_keywords: 3, api_keywords: 5, citation_neighbours: 4, semantic: 0 } },
  neighbours: [{ ref: 'N1', title: 'Tiled attention memory reduction', year: 2022, origin: 'corpus', routes: ['corpus_keywords', 'citation_neighbours'],
    rows: [{ dim: 'mechanism', ours: '按显存上界分块', theirs: '按 SRAM 分块', quote: 'We tile attention to reduce memory traffic.', quote_ok: true },
      { dim: 'data', ours: 'LRA', theirs: 'GPT-2', quote: 'made up', quote_ok: false }] }],
  claims: [{ claim: '显存上界下的分块', status: 'novel', neighbours: ['N1'] }],
}
const IDEA = { id: 'I-0001', title: 'Tiled attention with memory budget', status: 'selected', plan: {
  novelty: { verdict: 'novel' }, trial: { experiment: 'X-0003', result: 'refuted', status: 'done' },
  first_judgement: { judgement: 'first_in_scope', label: '研究者判断：首创（在其所知范围内）', decision: 'DEC-0004', reason: '领域内没见过' } } }

describe('S6 idea novelty and trials', () => {
  it('shows the search scope, routes, contrast quotes and the researcher judgement', () => {
    const html = renderToStaticMarkup(createElement(NoveltyPanel, { id: 'I-0001', contrast: CONTRAST as never, idea: IDEA as never, t }))
    expect(html).toContain('引用邻居 4')
    expect(html).toContain('共见到 12 篇')
    expect(html).toContain('data-quote-ok=""')
    expect(html).toContain(zh['nov.quote.unverified'])
    expect(html).toContain('研究者判断：首创')
    expect(html).toContain('DEC-0004')
    expect(html).toContain(zh['nov.rule'])
    const pending = renderToStaticMarkup(createElement(NoveltyPanel, { id: 'I-0001', contrast: CONTRAST as never, idea: { ...IDEA, plan: {} } as never, t }))
    expect(pending).toContain(zh['nov.first.pending'])
  })

  it('shows trial results and the first judgement on idea cards, with the novelty tab one click away', () => {
    const value = { kind: 'ideas', workspace: WS, id: 'current', ideas: [IDEA], ranking: undefined, contrasts: { 'I-0001': CONTRAST }, reviews: {} }
    const html = renderToStaticMarkup(createElement(IdeasPanel, { value: value as never, openExperiment: () => {}, openNovelty: () => {}, t }))
    expect(html).toContain('data-idea-trial="refuted"')
    expect(html).toContain(zh['idea.trial.refuted'])
    expect(html).toContain('研究者判断：首创')
    expect(html).toContain('data-open-novelty="I-0001"')
  })

  it('addresses and reads the novelty tab', async () => {
    const a = rcAddress({ kind: 'novelty', workspace: WS, id: 'I-0001' })
    expect(parseRcAddress(a)?.kind).toBe('novelty')
    expect(parseRcAddress(rcAddress({ kind: 'novelty', workspace: WS, id: 'X-0001' }))).toBeUndefined()
    expect(researchTabTitle(a, t)).toBe('查新对照 I-0001')
    const read = async (path: string) => {
      if (path === `${WS}/ideas/I-0001/contrast.json`) return JSON.stringify(CONTRAST)
      if (path === `${WS}/ideas/ideas.jsonl`) return `${JSON.stringify(IDEA)}\n`
      throw Object.assign(new Error('404'), { status: 404 })
    }
    const it1 = rcResourceProvider(read, 5).open(a, { signal: new AbortController().signal } as never)[Symbol.asyncIterator]()
    const frame = (await it1.next()).value as { ok: boolean; value: never }
    const panel = renderToStaticMarkup(createElement(ResearchPanel, { address: a, value: frame.value, status: 'live', failure: undefined, openResource: () => {}, t }))
    expect(panel).toContain('data-novelty-panel="I-0001"')
    expect(panel).toContain('研究者判断：首创')
  })

  it('has every new key in both dictionaries', () => {
    for (const k of Object.keys(zh)) expect(en[k as ResearchKey]).toBeTypeOf('string')
  })
})

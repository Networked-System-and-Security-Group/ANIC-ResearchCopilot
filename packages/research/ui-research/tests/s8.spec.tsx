// S8 F4: the overview's outputs list every result (novelty contrasts, reproduction comparisons, question card) and
// the results bundle row links the zip, shows when it was generated, the traceability check and whether it is stale.
import { createElement, type ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { en, zh, type ResearchKey } from '../src/client/locales.ts'

vi.mock('@deepseek-ai/dsh-client-ui-primitives', () => ({
  Tag: ({ tone, children }: { tone?: string; children?: ReactNode }) => createElement('span', { 'data-tag': tone ?? 'outline' }, children),
  Button: ({ children, onClick }: { children?: ReactNode; onClick?: () => void }) => createElement('button', { type: 'button', onClick }, children),
}))

const { ExportRow, OverviewView, outputAddress } = await import('../src/client/research/OverviewPanel.tsx')
const { fileSize } = await import('../src/client/research/overview-data.ts')
const { clipLabel } = await import('../src/client/research/MapPanel.tsx')
const { SurveyPanel } = await import('../src/client/research/ArtifactPanels.tsx')
const { IdeasPanel } = await import('../src/client/research/IdeasPanel.tsx')

type T = (key: ResearchKey, params?: Record<string, string | number>) => string
const t: T = (key, params) => {
  const template = zh[key]
  return params === undefined ? template : template.replace(/\{(\w+)\}/g, (m, n: string) => (n in params ? String(params[n]) : m))
}

const EXPORT = {
  at: '2026-11-16T12:22:02Z', file: 'report/export/rc-results.zip', bytes: 28945, files: 30,
  sections: ['研究问题卡', '综述', '实验报告与复现对比', '可信统计'], trace: { ok: true, numbers: 113, ids: 32 }, untraced: 0, unresolved: 0, stale: false, commit: 'ca4cb4c079',
}

describe('S8 F4 results bundle', () => {
  it('links the bundle through the file route and reports the program check', () => {
    vi.stubGlobal('document', { baseURI: 'http://localhost:4000/' })
    const html = renderToStaticMarkup(createElement(ExportRow, { exp: EXPORT, workspace: '/ws/topic', t }))
    expect(html).toContain('href="http://localhost:4000/api/file?path=%2Fws%2Ftopic%2Freport%2Fexport%2Frc-results.zip"')
    expect(html).toContain('download="rc-results-20261116.zip"')
    expect(html).toContain('成果包生成于 2026-11-16 12:22 · 28 KB · 共 30 个文件')
    expect(html).toContain('113 个数字与 32 个对象编号均可追溯')
    expect(html).not.toContain('data-export-stale')
    const stale = renderToStaticMarkup(createElement(ExportRow, { exp: { ...EXPORT, stale: true, trace: { ok: false, numbers: 113, ids: 32 }, untraced: 2 }, workspace: '/ws/topic', t }))
    expect(stale).toContain('data-export-stale')
    expect(stale).toContain('2 个数字、0 个对象编号未能追溯')
    expect(renderToStaticMarkup(createElement(ExportRow, { exp: null, workspace: '/ws/topic', t }))).toContain('尚无成果包')
    vi.unstubAllGlobals()
  })

  it('lists novelty, reproduction and the question card among the outputs, each opening its own tab', () => {
    expect(outputAddress('/ws', 'novelty', 'I-0001')).toBe('dsh-resource://rc/novelty/%2Fws/I-0001')
    expect(outputAddress('/ws', 'reproduction', 'X-0002')).toBe('dsh-resource://rc/reproduction/%2Fws/X-0002')
    expect(outputAddress('/ws', 'qcard', 'Q-0001')).toBe('dsh-resource://rc/qcard/%2Fws/Q-0001')
    expect(outputAddress('/ws', 'novelty', '')).toBeUndefined()
    const overview = {
      at: '', workspace: '/ws', topic: '样例', loop: [], pending_decisions: [], export: EXPORT,
      outputs: [{ key: 'survey', path: 'report/survey.json', kind: 'survey', mode: 'research' },
        { key: 'novelty', path: 'ideas/I-0001/contrast.json', kind: 'novelty', mode: 'idea', id: 'I-0001' },
        { key: 'reproduction', path: 'experiments/X-0002/reproduction.json', kind: 'reproduction', mode: 'experiment', id: 'X-0002' },
        { key: 'qcard', path: 'brief/qcards.jsonl', kind: 'qcard', mode: 'chat', id: 'Q-0001' },
        { key: 'run_report', path: 'report/run_report.md', kind: '', mode: 'research' }],
    }
    const html = renderToStaticMarkup(createElement(OverviewView, { overview, openResource: () => {}, t }))
    for (const label of ['查新对照 I-0001', '复现对比 X-0002', '研究问题卡', '运行报告', '导出成果包']) expect(html).toContain(label)
    expect(fileSize(3 * 1024 * 1024)).toBe('3.0 MB')
  })

  it('has every new key in both languages', () => {
    for (const k of Object.keys(zh).filter(k => k.startsWith('ov.export') || k.startsWith('ov.out.'))) expect(en[k as ResearchKey]).toBeTruthy()
  })
})

// F5: problems found in the browser check of the synthetic topic, fixed and kept fixed.
describe('S8 F5 browser-check fixes', () => {
  it('clips map node labels to their box, counting CJK characters as wide', () => {
    const label = clipLabel('Q-0001 在 16k 以上序列长度下，能否在显存不超过分块注意力的前提下保持精度？', 180)
    expect(label.endsWith('…')).toBe(true)
    expect(label.length).toBeLessThan(24)
    expect(clipLabel('G-0001 short', 180)).toBe('G-0001 short')
  })

  it('renders a survey section without per-sentence results and a ranking row without a rubric', () => {
    const survey = { title: 'T', stage: 'review', sections: [{ id: 'S1', heading: 'H', sentences: [{ text: 'a.', evidence: [] }] }],
      verification: { sentences: 1, factual: 1, by_status: {} } }
    expect(() => renderToStaticMarkup(createElement(SurveyPanel, { survey: survey as never, openEvidence: () => {}, t }))).not.toThrow()
    const value = { ideas: [{ id: 'I-0001', title: 'x', status: 'selected', plan: {} }],
      ranking: { order: ['I-0001'], table: [{ id: 'I-0001', title: 'x', points: 1, wins: 1, ties: 0, losses: 0 }] }, contrasts: {}, reviews: {} }
    const html = renderToStaticMarkup(createElement(IdeasPanel, { value: value as never, openExperiment: () => {}, t }))
    expect(html).toContain('I-0001')
  })

  it('has run status copy in both languages', () => {
    for (const k of ['rc.run.status.running', 'rc.run.status.awaiting_checkpoint', 'rc.run.status.finalized'] as const) {
      expect(zh[k]).toBeTruthy()
      expect(en[k]).toBeTruthy()
    }
  })
})

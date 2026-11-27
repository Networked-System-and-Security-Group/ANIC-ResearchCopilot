import { describe, expect, it } from 'vitest'
import { en, zh, type ResearchKey } from '../src/client/locales.ts'
import { fieldSatisfied, MODES, type ResearchTranslate } from '../src/client/modes.ts'

function translator(dict: Record<ResearchKey, string>): ResearchTranslate {
  return (key, params) => {
    const template = dict[key]
    if (params === undefined) return template
    return template.replace(/\{(\w+)\}/g, (match, name: string) => name in params ? String(params[name]) : match)
  }
}

describe('research modes', () => {
  it('declares four modes with unique presets and panels', () => {
    expect(MODES.map(mode => mode.id)).toEqual(['chat', 'research', 'experiment', 'idea'])
    expect(new Set(MODES.map(mode => mode.presetId)).size).toBe(4)
    expect(new Set(MODES.map(mode => mode.panelId)).size).toBe(4)
  })

  it('has every referenced copy key in both locales', () => {
    for (const mode of MODES) {
      for (const suffix of ['nav', 'title', 'subtitle', 'cap1', 'cap2', 'cap3']) {
        const key = `mode.${mode.id}.${suffix}` as ResearchKey
        expect(zh[key], key).toBeTruthy()
        expect(en[key], key).toBeTruthy()
      }
      for (const field of mode.fields) {
        expect(zh[field.label]).toBeTruthy()
        if (field.kind === 'text' || field.kind === 'textarea') expect(en[field.placeholder]).toBeTruthy()
      }
    }
  })

  it('passes the chat question through unchanged', () => {
    const chat = MODES.find(mode => mode.id === 'chat')!
    expect(chat.buildPrompt({ question: 'What is KV cache?' }, translator(en))).toBe('What is KV cache?')
  })

  it('composes the deep research prompt with defaults for empty fields', () => {
    const research = MODES.find(mode => mode.id === 'research')!
    const prompt = research.buildPrompt({ topic: 'KV cache management', depth: 'quick', yearFrom: '2023' }, translator(zh))
    expect(prompt).toContain('课题：KV cache management')
    expect(prompt).toContain('关注点与范围：未指定')
    expect(prompt).toContain('时间范围：2023–…')
    expect(prompt).toContain('目标纳入约 10 篇')
    expect(prompt).not.toMatch(/\{\w+\}/)
  })

  it('lists idea reference papers one per line', () => {
    const idea = MODES.find(mode => mode.id === 'idea')!
    const prompt = idea.buildPrompt({ topic: 'X', refs: 'Paper A\n\n arXiv:1234 ', count: '5' }, translator(en))
    expect(prompt).toContain('Reference papers: \n- Paper A\n- arXiv:1234')
    expect(prompt).toContain('count=5')
  })

  it('requires only the marked fields', () => {
    const experiment = MODES.find(mode => mode.id === 'experiment')!
    const [goal, metrics] = experiment.fields
    expect(fieldSatisfied(goal!, { goal: '  ' })).toBe(false)
    expect(fieldSatisfied(goal!, { goal: 'run it' })).toBe(true)
    expect(fieldSatisfied(metrics!, {})).toBe(true)
  })
})

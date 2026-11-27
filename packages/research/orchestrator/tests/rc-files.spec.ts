import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import {
  errorClassOf,
  isRcTool,
  modeOfPreset,
  parseToolJson,
  pipelineRefOf,
  promptSafe,
  rawToolName,
  renderStateCard,
  RepeatGuard,
  stableJson,
  summarizeCard,
  workspaceArg,
  writeCancelMarker,
  type RunCard,
} from '../src/rc-files.ts'
import { applyRcEvent, MAX_PIPELINES, rcRunStateSchema, type RcRunState } from '../src/types.ts'

function workspace(): string {
  const dir = mkdtempSync(join(tmpdir(), 'rc-orch-'))
  mkdirSync(join(dir, '.rc', 'runs', 'R-0001'), { recursive: true })
  mkdirSync(join(dir, '.rc', 'pipelines'), { recursive: true })
  return dir
}

const CARD: RunCard = {
  run_id: 'R-0001',
  mode: 'research',
  graph: 'deep-research',
  status: 'running',
  progress: '2/9',
  level: 'L1',
  active: [{ id: 'R2-screen', title: '筛选', type: 'pipeline', status: 'active', round: 1, max_rounds: 3 }],
  pending_checkpoints: [{ id: 'CP-1', question: '确认纳入标准？' }],
}

describe('tool names and results', () => {
  it('extracts raw MCP names', () => {
    expect(rawToolName('mcp__rc__rc_verify')).toBe('rc_verify')
    expect(rawToolName('mcp__papers__search_papers')).toBe('search_papers')
    expect(rawToolName('read_file')).toBeUndefined()
    expect(isRcTool('mcp__rc__rc_pipeline_start')).toBe(true)
    expect(isRcTool('mcp__papers__search_papers')).toBe(false)
  })

  it('parses the first JSON object from text blocks', () => {
    expect(parseToolJson([{ type: 'image' }, { type: 'text', text: 'Error executing tool: {"error_class":"input","message":"bad"}' }]))
      .toEqual({ error_class: 'input', message: 'bad' })
    expect(parseToolJson([{ type: 'text', text: 'plain' }])).toBeUndefined()
    expect(parseToolJson([{ type: 'text', text: '[1,2]' }])).toBeUndefined()
  })

  it('detects running pipelines from both result shapes', () => {
    expect(pipelineRefOf({ id: 'PL-0003', status: 'running', status_file: '/w/.rc/pipelines/PL-0003.json' }))
      .toEqual({ id: 'PL-0003', statusFile: '/w/.rc/pipelines/PL-0003.json' })
    expect(pipelineRefOf({ status: 'running', pipeline_id: 'PL-0004', status_file: '/w/.rc/pipelines/PL-0004.json' }))
      .toEqual({ id: 'PL-0004', statusFile: '/w/.rc/pipelines/PL-0004.json' })
    expect(pipelineRefOf({ status: 'done', pipeline_id: 'PL-0004', status_file: '/w/x.json' })).toBeUndefined()
    expect(pipelineRefOf({ status: 'running', id: 'R-0001', status_file: '/w/x.json' })).toBeUndefined()
    expect(pipelineRefOf({ status: 'running', id: 'PL-1', status_file: 'relative.json' })).toBeUndefined()
  })

  it('reads the workspace argument only when absolute', () => {
    expect(workspaceArg({ workspace: '/home/u/topic' })).toBe('/home/u/topic')
    expect(workspaceArg({ workspace: 'topic' })).toBeUndefined()
    expect(workspaceArg(null)).toBeUndefined()
  })

  it('maps presets to modes', () => {
    expect(modeOfPreset('rc-deep-research')).toBe('research')
    expect(modeOfPreset('standard')).toBe('')
    expect(modeOfPreset(null)).toBe('')
  })
})

describe('state card', () => {
  it('is empty outside a research workspace', () => {
    expect(renderStateCard({ workspace: mkdtempSync(join(tmpdir(), 'plain-')), mode: 'chat', running: [], maxChars: 2000 })).toBe('')
  })

  it('combines the run card, running pipelines, and a matching handoff', () => {
    const ws = workspace()
    writeFileSync(join(ws, '.rc', 'active_run.json'), JSON.stringify({ run_id: 'R-0001', mode: 'research' }))
    writeFileSync(join(ws, '.rc', 'runs', 'R-0001', 'card.md'), '## ResearchCopilot 运行状态（R-0001）\n当前阶段 R2-screen')
    writeFileSync(join(ws, '.rc', 'pending_handoff.json'), JSON.stringify({ id: 'HO-0001', to_mode: 'experiment', brief: '复现表 2', refs: ['CL-0001'] }))
    const text = renderStateCard({
      workspace: ws,
      mode: 'experiment',
      running: [{ id: 'PL-0002', kind: 'screen', progress: '12/40', jobId: 'rc-pipeline-1' }],
      maxChars: 4000,
    })
    expect(text).toContain('当前阶段 R2-screen')
    expect(text).toContain('PL-0002 screen → 任务 rc-pipeline-1：12/40')
    expect(text).toContain('HO-0001')
    expect(text).toContain('CL-0001')
    // the trust state of the handed-over objects reaches the agent (D1)
    writeFileSync(join(ws, '.rc', 'pending_handoff.json'), JSON.stringify({ id: 'HO-0001', to_mode: 'experiment', brief: '复现表 2', refs: ['CL-0001', 'EV-0002'],
      trust: [{ id: 'CL-0001', status: 'verified', strength: 'show', basis: true, note: '全文核验通过' }, { id: 'EV-0002', status: 'unverifiable', basis: false, note: '仅摘要' }] }))
    const withTrust = renderStateCard({ workspace: ws, mode: 'experiment', running: [], maxChars: 4000 })
    expect(withTrust).toContain('CL-0001 verified · show：全文核验通过')
    expect(withTrust).toContain('EV-0002 unverifiable：仅摘要（不可作依据）')
    expect(withTrust).toContain('其中 1 个对象不可作依据')
    // a handoff addressed to another mode stays out
    const other = renderStateCard({ workspace: ws, mode: 'idea', running: [], maxChars: 4000 })
    expect(other).not.toContain('HO-0001')
    // the cap holds
    expect(renderStateCard({ workspace: ws, mode: 'experiment', running: [], maxChars: 400 }).length).toBeLessThanOrEqual(400)
  })

  it('never lets file or user text read as a prompt variable', () => {
    expect(promptSafe('引用 {{mean(M:acc, exp=X-0001)}} 与 {{M-0042}}')).not.toContain('{{')
    expect(promptSafe('{a: {b: 1}}')).toBe('{a: {b: 1}}')
    const ws = workspace()
    writeFileSync(join(ws, '.rc', 'active_run.json'), JSON.stringify({ run_id: 'R-0001', mode: 'experiment' }))
    writeFileSync(join(ws, '.rc', 'runs', 'R-0001', 'card.md'), '问题：{{x}} 是否成立')
    const text = renderStateCard({ workspace: ws, mode: 'experiment', running: [], maxChars: 4000 })
    expect(text).toContain('是否成立')
    expect(text).not.toContain('{{')
  })

  it('summarizes a card for the rc/run event', () => {
    const s = summarizeCard(CARD, '/w', '2026-11-15T00:00:00Z')
    expect(s).toMatchObject({ runId: 'R-0001', stage: 'R2-screen', round: 1, maxRounds: 3, level: 'L1' })
    expect(s.pendingCheckpoints).toEqual([{ id: 'CP-1', question: '确认纳入标准？' }])
  })
})

describe('projection fold', () => {
  it('keeps the latest run and a bounded pipeline list', () => {
    let state: RcRunState = { run: null, pipelines: [] }
    const run = summarizeCard(CARD, '/w', 't')
    state = applyRcEvent(state, { type: 'rc/run', data: run })
    expect(state.run?.runId).toBe('R-0001')
    for (let i = 0; i < MAX_PIPELINES + 5; i++) {
      state = applyRcEvent(state, { type: 'rc/pipeline', data: { id: `PL-${i}`, kind: 'k', status: 'running', progress: '', jobId: '', summary: '', at: 't' } })
    }
    state = applyRcEvent(state, { type: 'rc/pipeline', data: { id: 'PL-10', kind: 'k', status: 'done', progress: '', jobId: '', summary: 'ok', at: 't' } })
    expect(state.pipelines).toHaveLength(MAX_PIPELINES)
    expect(state.pipelines.at(-1)).toMatchObject({ id: 'PL-10', status: 'done' })
    expect(state.pipelines.filter(p => p.id === 'PL-10')).toHaveLength(1)
    const same = applyRcEvent(state, { type: 'turn/start', data: {} })
    expect(same).toBe(state)
    expect(rcRunStateSchema.parse(state)).toEqual(state)
  })
})

describe('repeat guard', () => {
  it('refuses an identical call after the class limit and clears on success', () => {
    const g = new RepeatGuard(2)
    const k = RepeatGuard.key('s1', 'mcp__rc__rc_get', { id: 'X', workspace: '/w' })
    expect(RepeatGuard.key('s1', 'mcp__rc__rc_get', { workspace: '/w', id: 'X' })).toBe(k)
    g.failed(k, 'input', 'unknown id X')
    expect(g.check(k)).toBeUndefined()
    g.failed(k, 'input', 'unknown id X')
    expect(g.check(k)).toContain('unknown id X')
    g.succeeded(k)
    expect(g.check(k)).toBeUndefined()
    const f = RepeatGuard.key('s1', 't', {})
    g.failed(f, 'fatal', 'disk full')
    expect(g.check(f)).toContain('fatal')
    const t = RepeatGuard.key('s1', 't2', {})
    g.failed(t, 'transient', 'timeout')
    g.failed(t, 'transient', 'timeout')
    expect(g.check(t)).toBeUndefined()
    g.failed(t, 'transient', 'timeout')
    expect(g.check(t)).toBeDefined()
    g.clearScope('s1')
    expect(g.check(t)).toBeUndefined()
  })

  it('evicts the oldest entries beyond its bound', () => {
    const g = new RepeatGuard(1, 3)
    for (let i = 0; i < 5; i++) g.failed(`k${i}`, 'input', 'x')
    expect(g.check('k0')).toBeUndefined()
    expect(g.check('k4')).toBeDefined()
  })

  it('reads the error class of research-core failures', () => {
    expect(errorClassOf([{ type: 'text', text: '{"tool":"rc_get","error_class":"input","message":"unknown id"}' }]))
      .toEqual({ errorClass: 'input', message: 'unknown id' })
    expect(errorClassOf([{ type: 'text', text: 'boom' }])).toEqual({ errorClass: 'unknown', message: 'boom' })
  })

  it('serializes keys stably', () => {
    expect(stableJson({ b: 1, a: [{ d: 2, c: 3 }] })).toBe('{"a":[{"c":3,"d":2}],"b":1}')
  })
})

describe('cancel marker', () => {
  it('writes <PL-id>.cancel beside the status file', () => {
    const ws = workspace()
    const status = join(ws, '.rc', 'pipelines', 'PL-0001.json')
    writeFileSync(status, '{}')
    writeCancelMarker(status)
    expect(readFileSync(join(ws, '.rc', 'pipelines', 'PL-0001.cancel'), 'utf8')).toMatch(/^\d{4}-/)
  })
})

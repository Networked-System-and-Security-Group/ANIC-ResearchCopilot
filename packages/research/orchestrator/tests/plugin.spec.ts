import { mkdirSync, mkdtempSync, writeFileSync, existsSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Config as ConfigT } from '../src/index.ts'

vi.mock('@deepseek-ai/dsh-llm', () => ({
  createUserMessage: (input: object) => ({ ...input, role: 'user', id: 'msg' }),
}))

const { apply, Config, outcomeText } = await import('../src/index.ts')

type Handler = (...args: any[]) => any

interface FakeJob {
  spec: any
  hooks: { cancel(reason?: string): void; done: Promise<any> }
  progress: string[]
}

function fakeHost(preset: string | null = 'rc-deep-research') {
  const handlers = new Map<string, Handler[]>()
  const disposers: (() => void)[] = []
  const contexts: any[] = []
  const projections: any[] = []
  const jobs: FakeJob[] = []
  const ctx: any = {
    logger: { warn: vi.fn() },
    effect: (fn: () => () => void) => { disposers.push(fn()) },
    on: (name: string, fn: Handler) => { handlers.set(name, [...handlers.get(name) ?? [], fn]) },
    inject: (_deps: string[], cb: (scope: any) => void) => cb({ systemPrompt: { context: (c: any) => contexts.push(c) } }),
    sessionProjections: {
      register: (def: any) => projections.push(def),
      stateOf: (_s: unknown, key: string) => (key === 'agentPreset' ? preset : undefined),
    },
    get: (name: string) => name === 'jobs'
      ? {
          start: (spec: any) => {
            const progress: string[] = []
            const id = `rc-pipeline-${jobs.length + 1}`
            const hooks = spec.run({ id, append: () => {}, updateProgress: (l: string) => progress.push(l) })
            jobs.push({ spec, hooks, progress })
            return id
          },
        }
      : undefined,
  }
  const emit = (name: string, ...args: any[]) => (handlers.get(name) ?? [])[0]?.(...args)
  return { ctx, emit, contexts, projections, jobs, dispose: () => disposers.forEach(d => d()) }
}

let sessionSeq = 0
function fakeAgent(cwd: string) {
  const events: { type: string; data: any }[] = []
  const steered: any[] = []
  const id = `S-${++sessionSeq}`
  const session = { id, header: { cwd }, append: (type: string, data: any) => events.push({ type, data }) }
  return { agent: { id, session, steer: (m: any) => steered.push(m) } as any, events, steered }
}

function workspace(): string {
  const ws = mkdtempSync(join(tmpdir(), 'rc-plugin-'))
  mkdirSync(join(ws, '.rc', 'runs', 'R-0001'), { recursive: true })
  mkdirSync(join(ws, '.rc', 'pipelines'), { recursive: true })
  return ws
}

function writeRun(ws: string, stageStatus = 'active', checkpoints: object[] = []) {
  writeFileSync(join(ws, '.rc', 'active_run.json'), JSON.stringify({ run_id: 'R-0001', mode: 'research', graph: 'deep-research' }))
  writeFileSync(join(ws, '.rc', 'runs', 'R-0001', 'card.md'), '## 运行状态 R-0001\n当前阶段 R1-retrieve')
  writeFileSync(join(ws, '.rc', 'runs', 'R-0001', 'card.json'), JSON.stringify({
    run_id: 'R-0001', mode: 'research', graph: 'deep-research', status: 'running', progress: '1/9', level: null,
    active: [{ id: 'R1-retrieve', title: '检索', status: stageStatus, round: 0, max_rounds: 2 }],
    pending_checkpoints: checkpoints,
  }))
}

const passthrough = <T>(value: T) => () => Promise.resolve(value)
const text = (value: unknown) => [{ type: 'text', text: JSON.stringify(value) }]
const config = (over: Partial<ConfigT> = {}): ConfigT => Config({ pollIntervalMs: 200, ...over } as ConfigT)

let host: ReturnType<typeof fakeHost> | undefined
afterEach(() => host?.dispose())

describe('rc-orchestrator plugin', () => {
  it('registers the rcRun projection and the state-card context', () => {
    host = fakeHost()
    apply(host.ctx, config())
    expect(host.projections[0]).toMatchObject({ key: 'rcRun', stateVersion: 1 })
    expect(host.contexts[0]).toMatchObject({ name: 'rc:state-card', order: 130 })
    const ws = workspace()
    writeRun(ws)
    const { agent } = fakeAgent(ws)
    expect(host.contexts[0].text({ agent })).toContain('当前阶段 R1-retrieve')
    expect(host.contexts[0].text({})).toBe('')
  })

  it('bridges a running pipeline into a job that settles with the summary', async () => {
    host = fakeHost()
    apply(host.ctx, config())
    const ws = workspace()
    const statusFile = join(ws, '.rc', 'pipelines', 'PL-0001.json')
    writeFileSync(statusFile, JSON.stringify({ id: 'PL-0001', kind: 'retrieve', status: 'running', progress: '' }))
    const { agent, events } = fakeAgent(ws)
    const exec = { name: 'mcp__rc__rc_pipeline_start', arguments: { workspace: ws, kind: 'retrieve' }, agent }
    const result = { isError: false, content: text({ id: 'PL-0001', kind: 'retrieve', status: 'running', status_file: statusFile }) }
    const decision = await host.emit('tools/post-execute', exec, result, passthrough({ kind: 'accept' }))
    expect(decision.kind).toBe('accept')
    expect(decision.additionalContexts[0].content[0].text).toContain('rc-pipeline-1')
    expect(host.jobs).toHaveLength(1)
    expect(host.jobs[0]!.spec).toMatchObject({ kind: 'rc-pipeline', owner: agent.id, label: 'retrieve PL-0001' })
    // the state card lists the running pipeline
    expect(host.contexts[0].text({ agent })).toContain('PL-0001 retrieve → 任务 rc-pipeline-1')

    writeFileSync(statusFile, JSON.stringify({ id: 'PL-0001', kind: 'retrieve', status: 'running', progress: '3/10 probes' }))
    await new Promise(r => setTimeout(r, 350))
    expect(host.jobs[0]!.progress).toContain('3/10 probes')

    writeFileSync(statusFile, JSON.stringify({ id: 'PL-0001', kind: 'retrieve', status: 'done', summary: '42 papers', result_file: '/r.json', stage: 'R1-retrieve', run_id: 'R-0001' }))
    const outcome = await host.jobs[0]!.hooks.done
    expect(outcome.status).toBe('completed')
    expect(outcome.result).toContain('42 papers')
    expect(outcome.result).toContain('rc_stage_submit(stage="R1-retrieve")')
    expect(events.filter(e => e.type === 'rc/pipeline').map(e => e.data.status)).toEqual(['running', 'done'])
    expect(host.contexts[0].text({ agent })).not.toContain('PL-0001')
  })

  it('also bridges rc_reason past its wait and maps failure and cancellation', async () => {
    host = fakeHost()
    apply(host.ctx, config({ cancelGraceMs: 0 }))
    const ws = workspace()
    const { agent } = fakeAgent(ws)
    const f1 = join(ws, '.rc', 'pipelines', 'PL-0002.json')
    writeFileSync(f1, JSON.stringify({ id: 'PL-0002', kind: 'reason', status: 'running' }))
    await host.emit('tools/post-execute', { name: 'mcp__rc__rc_reason', arguments: { workspace: ws }, agent },
      { isError: false, content: text({ status: 'running', pipeline_id: 'PL-0002', status_file: f1 }) }, passthrough({ kind: 'accept' }))
    writeFileSync(f1, JSON.stringify({ id: 'PL-0002', kind: 'reason', status: 'failed', error: { error_class: 'transient', message: 'timeout' } }))
    const failed = await host.jobs[0]!.hooks.done
    expect(failed.status).toBe('failed')
    expect(failed.detail).toContain('transient')

    const f2 = join(ws, '.rc', 'pipelines', 'PL-0003.json')
    writeFileSync(f2, JSON.stringify({ id: 'PL-0003', kind: 'screen', status: 'running' }))
    await host.emit('tools/post-execute', { name: 'mcp__rc__rc_pipeline_start', arguments: { workspace: ws }, agent },
      { isError: false, content: text({ id: 'PL-0003', status: 'running', status_file: f2 }) }, passthrough({ kind: 'accept' }))
    host.jobs[1]!.hooks.cancel('user')
    expect(existsSync(join(ws, '.rc', 'pipelines', 'PL-0003.cancel'))).toBe(true)
    const killed = await host.jobs[1]!.hooks.done
    expect(killed.status).toBe('killed')
  })

  it('records run state after run tools', async () => {
    host = fakeHost()
    apply(host.ctx, config())
    const ws = workspace()
    writeRun(ws)
    const { agent, events } = fakeAgent('/elsewhere')
    await host.emit('tools/post-execute', { name: 'mcp__rc__rc_run_start', arguments: { workspace: ws, mode: 'research' }, agent },
      { isError: false, content: text({ run_id: 'R-0001' }) }, passthrough({ kind: 'accept' }))
    expect(events.at(-1)).toMatchObject({ type: 'rc/run', data: { runId: 'R-0001', stage: 'R1-retrieve', workspace: ws } })
    // the workspace argument is remembered for the state card
    expect(host.contexts[0].text({ agent })).toContain('R1-retrieve')
  })

  it('refuses a blindly repeated failing call', async () => {
    host = fakeHost()
    apply(host.ctx, config())
    const { agent } = fakeAgent(workspace())
    const exec = { name: 'mcp__papers__get_paper', arguments: { id: 'bad' }, agent }
    const fail = { isError: true, content: [{ type: 'text', text: '{"error_class":"input","message":"no such paper"}' }] }
    for (let i = 0; i < 2; i++) {
      expect(await host.emit('tools/pre-execute', exec, passthrough({ kind: 'allow' }))).toEqual({ kind: 'allow' })
      await host.emit('tools/post-execute', exec, fail, passthrough({ kind: 'accept' }))
    }
    const denied = await host.emit('tools/pre-execute', exec, passthrough({ kind: 'allow' }))
    expect(denied.kind).toBe('deny')
    expect(denied.reason).toContain('no such paper')
    // other arguments are not affected
    expect(await host.emit('tools/pre-execute', { ...exec, arguments: { id: 'good' } }, passthrough({ kind: 'allow' }))).toEqual({ kind: 'allow' })
  })

  it('steers once when a research agent stops mid-stage', async () => {
    host = fakeHost()
    apply(host.ctx, config({ maxRemindersPerStage: 1 }))
    const ws = workspace()
    writeRun(ws)
    const { agent, steered } = fakeAgent(ws)
    const signal = new AbortController().signal
    host.emit('agent/status', { agent, status: 'running' })
    await host.emit('agent/turn-stopping', { agent, turn: 1, signal })
    expect(steered).toHaveLength(1)
    expect(steered[0].content[0].text).toContain('rc_stage_submit(stage="R1-retrieve"')
    await host.emit('agent/turn-stopping', { agent, turn: 1, signal })
    host.emit('agent/status', { agent, status: 'running' })
    await host.emit('agent/turn-stopping', { agent, turn: 2, signal })
    expect(steered).toHaveLength(1) // per-stage cap reached
  })

  it('lets a dialog stage wait for the researcher and reminds only once its gates pass', async () => {
    host = fakeHost('rc-chat')
    apply(host.ctx, config())
    const ws = workspace()
    const dialogRun = (ready: boolean) => {
      writeFileSync(join(ws, '.rc', 'active_run.json'), JSON.stringify({ run_id: 'R-0001', mode: 'chat', graph: 'chat-mentor' }))
      writeFileSync(join(ws, '.rc', 'runs', 'R-0001', 'card.json'), JSON.stringify({
        run_id: 'R-0001', mode: 'chat', graph: 'chat-mentor@1', status: 'running', progress: '0/3', level: null, waiting: 'reply',
        active: [{ id: 'M1-clarify', title: '澄清方向', type: 'dialog', status: 'active', round: 0, max_rounds: 6, ready, updates: 1 }],
        pending_checkpoints: [],
      }))
    }
    dialogRun(false)
    const { agent, steered } = fakeAgent(ws)
    const signal = new AbortController().signal
    host.emit('agent/status', { agent, status: 'running' })
    await host.emit('agent/turn-stopping', { agent, turn: 1, signal })
    expect(steered).toHaveLength(0) // asking and ending the turn is how a dialog stage advances

    dialogRun(true)
    host.emit('agent/status', { agent, status: 'running' })
    await host.emit('agent/turn-stopping', { agent, turn: 2, signal })
    expect(steered).toHaveLength(1)
    expect(steered[0].content[0].text).toContain('放行条件已满足')
    expect(steered[0].content[0].text).toContain('rc_stage_submit(stage="M1-clarify"')
    expect(steered[0].content[0].text).not.toContain('仍在进行')
  })

  it('refreshes the run record after a question-card update', async () => {
    host = fakeHost('rc-chat')
    apply(host.ctx, config())
    const ws = workspace()
    writeRun(ws)
    const { agent, events } = fakeAgent(ws)
    await host.emit('tools/post-execute', { name: 'mcp__rc__rc_qcard_update', arguments: { workspace: ws, object: 'x' }, agent },
      { isError: false, content: text({ card: { id: 'Q-0001' } }) }, passthrough({ kind: 'accept' }))
    expect(events.filter(e => e.type === 'rc/run')).toHaveLength(1)
  })

  it('does not steer after progress, at a checkpoint, or outside research presets', async () => {
    const signal = new AbortController().signal
    host = fakeHost()
    apply(host.ctx, config())
    const ws = workspace()
    writeRun(ws)
    const a = fakeAgent(ws)
    host.emit('agent/status', { agent: a.agent, status: 'running' })
    await new Promise(r => setTimeout(r, 5))
    await host.emit('tools/post-execute', { name: 'mcp__rc__rc_stage_submit', arguments: { workspace: ws, stage: 'R1-retrieve' }, agent: a.agent },
      { isError: false, content: text({ ok: true }) }, passthrough({ kind: 'accept' }))
    await host.emit('agent/turn-stopping', { agent: a.agent, turn: 1, signal })
    expect(a.steered).toHaveLength(0)

    const ws2 = workspace()
    writeRun(ws2, 'awaiting_checkpoint', [{ id: 'CP-1', question: 'ok?' }])
    const b = fakeAgent(ws2)
    host.emit('agent/status', { agent: b.agent, status: 'running' })
    await host.emit('agent/turn-stopping', { agent: b.agent, turn: 1, signal })
    expect(b.steered).toHaveLength(0)
    host.dispose()

    host = fakeHost('standard')
    apply(host.ctx, config())
    const c = fakeAgent(ws)
    host.emit('agent/status', { agent: c.agent, status: 'running' })
    await host.emit('agent/turn-stopping', { agent: c.agent, turn: 1, signal })
    expect(c.steered).toHaveLength(0)
  })

  it('steers once for a verified answer that owes a revision', async () => {
    host = fakeHost('rc-chat')
    apply(host.ctx, config())
    const ws = workspace()
    const { agent, steered } = fakeAgent(ws)
    const signal = new AbortController().signal
    const answer = (value: object) => host!.emit('tools/post-execute', { name: 'mcp__rc__rc_answer', arguments: { workspace: ws }, agent },
      { isError: false, content: text(value) }, passthrough({ kind: 'accept' }))
    await answer({ answer_id: 'ANS-0001', needs_revision: true, unsupported: [{ index: 1, text: 'Linformer 报告 74.1%' }, { index: 2 }] })
    await host.emit('agent/turn-stopping', { agent, turn: 1, signal })
    expect(steered).toHaveLength(1)
    expect(steered[0].content[0].text).toContain('ANS-0001')
    expect(steered[0].content[0].text).toContain('- Linformer 报告 74.1%')
    expect(steered[0].content[0].text).toContain('revision=1')
    await host.emit('agent/turn-stopping', { agent, turn: 2, signal })
    expect(steered).toHaveLength(1) // reminded once per answer; no run → no stage reminder
    await answer({ answer_id: 'ANS-0002', needs_revision: false })
    await answer({ needs_revision: true })  // malformed: ignored
    await host.emit('agent/turn-stopping', { agent, turn: 3, signal })
    expect(steered).toHaveLength(1)
  })

  it('renders outcome text per status', () => {
    expect(outcomeText({ id: 'PL-1', kind: 'k', status: 'cancelled' })).toContain('已取消')
    expect(outcomeText({ id: 'PL-1', kind: 'k', status: 'failed', error: { error_class: 'input', message: 'bad' } })).toContain('input')
  })
})

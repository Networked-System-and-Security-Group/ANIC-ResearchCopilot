import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Config as ConfigT } from '../src/index.ts'

vi.mock('@deepseek-ai/dsh-llm', () => ({
  createUserMessage: (input: object) => ({ ...input, role: 'user', id: 'msg' }),
}))

const { apply, Config } = await import('../src/index.ts')
const cfg = (over: Partial<ConfigT> = {}): ConfigT => Config(over as ConfigT)

type Handler = (...args: any[]) => any

function host(opts: { preset?: string | null; jobs?: boolean; presetThrows?: boolean } = {}) {
  const handlers = new Map<string, Handler>()
  const disposers: (() => void)[] = []
  const contexts: any[] = []
  const jobs: any[] = []
  const ctx: any = {
    logger: { warn: vi.fn() },
    effect: (fn: () => () => void) => { disposers.push(fn()) },
    on: (name: string, fn: Handler) => { handlers.set(name, fn) },
    inject: (_d: string[], cb: (scope: any) => void) => cb({ systemPrompt: { context: (c: any) => contexts.push(c) } }),
    sessionProjections: {
      register: () => {},
      stateOf: () => {
        if (opts.presetThrows === true) throw new Error('no projection')
        return opts.preset === undefined ? 'rc-chat' : opts.preset
      },
    },
    get: (name: string) => (name === 'jobs' && opts.jobs !== false)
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
  return { ctx, emit: (n: string, ...a: any[]) => handlers.get(n)?.(...a), contexts, jobs, dispose: () => disposers.forEach(d => d()) }
}

let seq = 0
function agentIn(cwd: string | undefined, appendThrows = false) {
  const steered: any[] = []
  const id = `E-${++seq}`
  const session = {
    id,
    header: cwd === undefined ? {} : { cwd },
    append: () => { if (appendThrows) throw new Error('closed') },
  }
  return { agent: { id, session, steer: (m: any) => steered.push(m) } as any, steered }
}

function workspace(): string {
  const ws = mkdtempSync(join(tmpdir(), 'rc-edge-'))
  mkdirSync(join(ws, '.rc', 'runs', 'R-0001'), { recursive: true })
  mkdirSync(join(ws, '.rc', 'pipelines'), { recursive: true })
  return ws
}

function card(ws: string, over: object = {}) {
  writeFileSync(join(ws, '.rc', 'active_run.json'), JSON.stringify({ run_id: 'R-0001' }))
  writeFileSync(join(ws, '.rc', 'runs', 'R-0001', 'card.json'), JSON.stringify({
    run_id: 'R-0001', mode: 'chat', graph: 'chat', status: 'running', progress: '0/1',
    active: [{ id: 'C1-answer', status: 'active' }], ...over,
  }))
}

const next = <T>(v: T) => () => Promise.resolve(v)
const json = (v: unknown) => [{ type: 'text', text: JSON.stringify(v) }]
const signal = new AbortController().signal

let h: ReturnType<typeof host> | undefined
afterEach(() => {
  h?.dispose()
  vi.useRealTimers()
})

async function startPipeline(hh: ReturnType<typeof host>, ws: string, id: string, agent: any, first: object = { status: 'running' }) {
  const file = join(ws, '.rc', 'pipelines', `${id}.json`)
  writeFileSync(file, JSON.stringify({ id, kind: 'parse', ...first }))
  await hh.emit('tools/post-execute', { name: 'mcp__rc__rc_pipeline_start', arguments: { workspace: ws }, agent },
    { isError: false, content: json({ id, status: 'running', status_file: file }) }, next({ kind: 'accept' }))
  return file
}

describe('job bridge edges', () => {
  it('fails a pipeline that stalls or whose status file disappears', async () => {
    vi.useFakeTimers()
    h = host()
    apply(h.ctx, cfg({ pollIntervalMs: 1000, staleAfterMs: 10_000 }))
    const ws = workspace()
    const { agent } = agentIn(ws)
    await startPipeline(h, ws, 'PL-0001', agent, { status: 'running', progress: '0/5' })
    expect(h.jobs[0].progress).toEqual(['0/5'])
    await vi.advanceTimersByTimeAsync(12_000)
    const stalled = await h.jobs[0].hooks.done
    expect(stalled).toMatchObject({ status: 'failed', detail: 'stalled' })

    const f2 = await startPipeline(h, ws, 'PL-0002', agent)
    rmSync(f2)
    await vi.advanceTimersByTimeAsync(1000)
    expect(await h.jobs[1].hooks.done).toMatchObject({ status: 'failed', detail: 'status file disappeared' })
  })

  it('settles a kill research-core never confirms, and a kill whose marker cannot be written', async () => {
    vi.useFakeTimers()
    h = host()
    apply(h.ctx, cfg({ pollIntervalMs: 1000, cancelGraceMs: 2000 }))
    const ws = workspace()
    const { agent } = agentIn(ws)
    await startPipeline(h, ws, 'PL-0003', agent)
    h.jobs[0].hooks.cancel('user')
    h.jobs[0].hooks.cancel('again') // idempotent
    await vi.advanceTimersByTimeAsync(4000)
    expect(await h.jobs[0].hooks.done).toMatchObject({ status: 'killed', detail: 'cancel not confirmed by research-core' })
    h.jobs[0].hooks.cancel('late') // after settlement: no-op

    const f = await startPipeline(h, ws, 'PL-0004', agent)
    rmSync(join(ws, '.rc', 'pipelines'), { recursive: true })
    h.jobs[1].hooks.cancel()
    expect(await h.jobs[1].hooks.done).toMatchObject({ status: 'killed', detail: 'cancelled' })
    expect(h.ctx.logger.warn).toHaveBeenCalled()
    expect(f).toContain('PL-0004')
  })

  it('tolerates a half-written status file and maps a cancelled pipeline', async () => {
    vi.useFakeTimers()
    h = host()
    apply(h.ctx, cfg({ pollIntervalMs: 1000 }))
    const ws = workspace()
    const { agent } = agentIn(ws)
    const f = await startPipeline(h, ws, 'PL-0005', agent)
    writeFileSync(f, '{"id": "PL-00')
    await vi.advanceTimersByTimeAsync(1000)
    writeFileSync(f, JSON.stringify({ id: 'PL-0005', status: 'cancelled' }))
    await vi.advanceTimersByTimeAsync(1000)
    expect(await h.jobs[0].hooks.done).toMatchObject({ status: 'killed', detail: 'cancelled' })
  })

  it('reuses the job of an already bridged pipeline and skips without a jobs service', async () => {
    h = host()
    apply(h.ctx, cfg({}))
    const ws = workspace()
    const { agent } = agentIn(ws)
    await startPipeline(h, ws, 'PL-0006', agent)
    const again = await h.emit('tools/post-execute', { name: 'mcp__rc__rc_pipeline_status', arguments: { workspace: ws }, agent },
      { isError: false, content: json({ id: 'PL-0006', status: 'running', status_file: join(ws, '.rc', 'pipelines', 'PL-0006.json') }) }, next({ kind: 'accept' }))
    expect(h.jobs).toHaveLength(1)
    expect(again.additionalContexts[0].content[0].text).toContain('rc-pipeline-1')
    h.dispose()

    h = host({ jobs: false })
    apply(h.ctx, cfg({}))
    const d = await startPipeline(h, ws, 'PL-0007', agent)
    expect(d).toContain('PL-0007')
  })

  it('keeps going when the session log refuses an append', async () => {
    h = host()
    apply(h.ctx, cfg({}))
    const ws = workspace()
    card(ws)
    const { agent } = agentIn(ws, true)
    await h.emit('tools/post-execute', { name: 'mcp__rc__rc_run_start', arguments: { workspace: ws }, agent },
      { isError: false, content: json({}) }, next({ kind: 'accept' }))
    expect(h.ctx.logger.warn).toHaveBeenCalledWith(expect.stringContaining('rc/run append failed'))
  })
})

describe('post-execute edges', () => {
  it('ignores agentless calls, failed rc calls, and non-rc tools, and keeps downstream contexts', async () => {
    h = host()
    apply(h.ctx, cfg({ repeatGuard: 'rc' }))
    const ws = workspace()
    const { agent } = agentIn(ws)
    const accept = { kind: 'accept', additionalContexts: [{ id: 'x' }] }
    expect(await h.emit('tools/post-execute', { name: 'mcp__rc__rc_get', arguments: {} }, { isError: false, content: [] }, next(accept))).toBe(accept)
    expect(await h.emit('tools/post-execute', { name: 'read_file', arguments: {}, agent }, { isError: false, content: [] }, next(accept))).toBe(accept)
    expect(await h.emit('tools/post-execute', { name: 'mcp__rc__rc_get', arguments: {}, agent }, { isError: true, content: [] }, next(accept))).toBe(accept)
    // papers tools are outside the 'rc' guard scope
    const p = { name: 'mcp__papers__get_paper', arguments: {}, agent }
    for (let i = 0; i < 3; i++) await h.emit('tools/post-execute', p, { isError: true, content: [] }, next(accept))
    expect(await h.emit('tools/pre-execute', p, next({ kind: 'allow' }))).toEqual({ kind: 'allow' })
    expect(await h.emit('tools/pre-execute', { ...p, agent: undefined }, next({ kind: 'allow' }))).toEqual({ kind: 'allow' })
    // a bridged pipeline notice is put before downstream contexts
    const file = join(ws, '.rc', 'pipelines', 'PL-0008.json')
    writeFileSync(file, JSON.stringify({ id: 'PL-0008', status: 'running' }))
    const d = await h.emit('tools/post-execute', { name: 'mcp__rc__rc_pipeline_start', arguments: { workspace: ws }, agent },
      { isError: false, content: json({ id: 'PL-0008', status: 'running', status_file: file }) }, next(accept))
    expect(d.additionalContexts.map((m: any) => m.id)).toEqual(['msg', 'x'])
  })

  it('turns bookkeeping errors into a warning', async () => {
    h = host()
    apply(h.ctx, cfg({}))
    const { agent } = agentIn(workspace())
    const bad = { name: 'mcp__rc__rc_get', get arguments(): unknown { throw new Error('boom') }, agent }
    const d = await h.emit('tools/post-execute', bad, { isError: false, content: [] }, next({ kind: 'accept' }))
    expect(d).toEqual({ kind: 'accept' })
    expect(h.ctx.logger.warn).toHaveBeenCalledWith(expect.stringContaining('bookkeeping failed'))
  })

  it('applies no guard when it is off', async () => {
    h = host()
    apply(h.ctx, cfg({ repeatGuard: 'off' }))
    const { agent } = agentIn(workspace())
    const e = { name: 'mcp__rc__rc_get', arguments: {}, agent }
    for (let i = 0; i < 4; i++) await h.emit('tools/post-execute', e, { isError: true, content: [] }, next({ kind: 'accept' }))
    expect(await h.emit('tools/pre-execute', e, next({ kind: 'allow' }))).toEqual({ kind: 'allow' })
  })

  it('records the last run after finalize via last_run, and nothing without a card', async () => {
    h = host()
    apply(h.ctx, cfg({}))
    const ws = workspace()
    card(ws, { status: 'finalized' })
    writeFileSync(join(ws, '.rc', 'active_run.json'), JSON.stringify({ run_id: '', last_run: 'R-0001' }))
    const events: any[] = []
    const { agent } = agentIn(ws)
    agent.session.append = (type: string, data: any) => events.push({ type, data })
    await h.emit('tools/post-execute', { name: 'mcp__rc__rc_run_finalize', arguments: {}, agent }, { isError: false, content: json({}) }, next({ kind: 'accept' }))
    expect(events[0]).toMatchObject({ type: 'rc/run', data: { status: 'finalized' } })
    writeFileSync(join(ws, '.rc', 'active_run.json'), JSON.stringify({}))
    await h.emit('tools/post-execute', { name: 'mcp__rc__rc_stage_card', arguments: {}, agent }, { isError: false, content: json({}) }, next({ kind: 'accept' }))
    expect(events).toHaveLength(1)
  })
})

describe('state card and reminder edges', () => {
  it('handles sessions without a cwd and provider failures', () => {
    h = host({ presetThrows: true })
    apply(h.ctx, cfg({}))
    expect(h.contexts[0].text({ agent: agentIn(undefined).agent })).toBe('')
    const ws = workspace()
    card(ws)
    writeFileSync(join(ws, '.rc', 'runs', 'R-0001', 'card.md'), 'card')
    expect(h.contexts[0].text({ agent: agentIn(ws).agent })).toContain('card')
  })

  it('logs and returns empty when rendering throws', () => {
    h = host()
    apply(h.ctx, cfg({}))
    const { agent } = agentIn('/nonexistent')
    Object.defineProperty(agent.session, 'id', { get() { throw new Error('gone') } })
    expect(h.contexts[0].text({ agent })).toBe('')
    expect(h.ctx.logger.warn).toHaveBeenCalledWith(expect.stringContaining('state card failed'))
  })

  it('skips the reminder when disabled, aborted, outside a workspace, without a run, or while a pipeline runs', async () => {
    const aborted = new AbortController()
    aborted.abort()
    h = host()
    apply(h.ctx, cfg({ stopReminder: false }))
    const ws = workspace()
    card(ws)
    const a = agentIn(ws)
    await h.emit('agent/turn-stopping', { agent: a.agent, turn: 1, signal })
    h.dispose()

    h = host()
    apply(h.ctx, cfg({}))
    await h.emit('agent/turn-stopping', { agent: a.agent, turn: 1, signal: aborted.signal })
    await h.emit('agent/turn-stopping', { agent: agentIn(undefined).agent, turn: 1, signal })
    await h.emit('agent/turn-stopping', { agent: agentIn(mkdtempSync(join(tmpdir(), 'plain-'))).agent, turn: 1, signal })
    const empty = workspace()
    await h.emit('agent/turn-stopping', { agent: agentIn(empty).agent, turn: 1, signal })
    const done = workspace()
    card(done, { active: [{ id: 'C1-answer', status: 'passed' }] })
    await h.emit('agent/turn-stopping', { agent: agentIn(done).agent, turn: 1, signal })
    const busy = agentIn(ws)
    await startPipeline(h, ws, 'PL-0009', busy.agent)
    await h.emit('agent/turn-stopping', { agent: busy.agent, turn: 1, signal })
    expect(a.steered).toHaveLength(0)
    expect(busy.steered).toHaveLength(0)

    // disposal forgets the session; the next turn may remind again
    const c = agentIn(ws)
    await h.emit('agent/turn-stopping', { agent: c.agent, turn: 1, signal })
    expect(c.steered).toHaveLength(1)
    expect(c.steered[0].content[0].text).not.toContain('（')
    h.emit('agent/disposed', { agent: c.agent })
    await h.emit('agent/turn-stopping', { agent: c.agent, turn: 1, signal })
    expect(c.steered).toHaveLength(2)
    h.emit('agent/status', { agent: c.agent, status: 'idle' })
  })
})

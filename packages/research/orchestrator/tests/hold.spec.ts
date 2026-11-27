import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Config as ConfigT } from '../src/index.ts'

vi.mock('@deepseek-ai/dsh-llm', () => ({
  createUserMessage: (input: object) => ({ ...input, role: 'user', id: 'msg' }),
}))

const { apply, Config } = await import('../src/index.ts')
const cfg = (over: Partial<ConfigT> = {}): ConfigT => Config({ pollIntervalMs: 200, ...over } as ConfigT)

type Handler = (...args: any[]) => any

/** Host whose job registry releases `wait` when the producer settles, like jobs-local. */
function host(opts: { wait?: boolean } = {}) {
  const handlers = new Map<string, Handler>()
  const disposers: (() => void)[] = []
  const jobs: { id: string; spec: any; hooks: any; status: string; waits: number }[] = []
  const ctx: any = {
    logger: { warn: vi.fn() },
    effect: (fn: () => () => void) => { disposers.push(fn()) },
    on: (name: string, fn: Handler) => { handlers.set(name, fn) },
    inject: (_d: string[], cb: (scope: any) => void) => cb({ systemPrompt: { context: () => {} } }),
    sessionProjections: { register: () => {}, stateOf: () => 'rc-deep-research' },
    get: (name: string) => name !== 'jobs' ? undefined : {
      start: (spec: any) => {
        const id = `rc-pipeline-${jobs.length + 1}`
        const job = { id, spec, hooks: undefined as any, status: 'running', waits: 0 }
        job.hooks = spec.run({ id, append: () => {}, updateProgress: () => {} })
        jobs.push(job)
        void job.hooks.done.then((o: any) => { job.status = o.status })
        return id
      },
      ...opts.wait === false ? {} : {
        wait: (id: string, timeoutMs: number, caller: string, signal?: AbortSignal) => {
          const job = jobs.find(j => j.id === id)!
          expect(caller).toBe(job.spec.owner)
          job.waits++
          return new Promise((resolve, reject) => {
            const t = setTimeout(() => { resolve({ id, status: job.status }) }, timeoutMs)
            void job.hooks.done.then((o: any) => { clearTimeout(t); resolve({ id, status: o.status }) })
            signal?.addEventListener('abort', () => { clearTimeout(t); reject(new Error('wait aborted')) }, { once: true })
          })
        },
      },
    },
  }
  return { ctx, emit: (n: string, ...a: any[]) => handlers.get(n)?.(...a), jobs, dispose: () => disposers.forEach(d => d()) }
}

let seq = 0
function agentIn(cwd: string) {
  const steered: any[] = []
  const id = `H-${++seq}`
  const inbox = { nextTurn: [] as unknown[], nextStep: [] as unknown[] }
  const session = { id, header: { cwd }, append: () => {} }
  return { agent: { id, session, inbox, steer: (m: any) => steered.push(m) } as any, steered, inbox }
}

function workspace(): string {
  const ws = mkdtempSync(join(tmpdir(), 'rc-hold-'))
  mkdirSync(join(ws, '.rc', 'pipelines'), { recursive: true })
  return ws
}

const text = (value: unknown) => [{ type: 'text', text: JSON.stringify(value) }]
const accept = () => Promise.resolve({ kind: 'accept' })

async function start(h: ReturnType<typeof host>, agent: any, ws: string, id: string, stage = 'R2-retrieve') {
  const file = join(ws, '.rc', 'pipelines', `${id}.json`)
  writeFileSync(file, JSON.stringify({ id, kind: 'retrieve', status: 'running', progress: '' }))
  const decision = await h.emit('tools/post-execute', { name: 'mcp__rc__rc_pipeline_start', arguments: { workspace: ws, kind: 'retrieve', stage }, agent },
    { isError: false, content: text({ id, kind: 'retrieve', status: 'running', status_file: file, stage, run_id: 'R-0001' }) }, accept)
  return { file, decision }
}

let h: ReturnType<typeof host> | undefined
afterEach(() => h?.dispose())

describe('turn hold while pipelines run', () => {
  it('keeps the turn open until the pipeline settles, then continues it with the outcome', async () => {
    h = host()
    apply(h.ctx, cfg())
    const ws = workspace()
    const { agent, steered } = agentIn(ws)
    const { file, decision } = await start(h, agent, ws, 'PL-0002')
    expect(decision.additionalContexts[0].content[0].text).toContain('本轮会保持进行中')
    let closed = false
    const stopping = Promise.resolve(h.emit('agent/turn-stopping', { agent, turn: 1, signal: new AbortController().signal }))
      .then(() => { closed = true })
    await new Promise(r => setTimeout(r, 300))
    expect(closed).toBe(false)            // still "processing"
    expect(steered).toHaveLength(0)
    writeFileSync(file, JSON.stringify({ id: 'PL-0002', kind: 'retrieve', status: 'done', summary: '候选 646', stage: 'R2-retrieve', run_id: 'R-0001' }))
    await stopping
    expect(steered).toHaveLength(1)
    const msg = steered[0].content[0].text as string
    expect(msg).toContain('后台流水线已结束，本轮继续')
    expect(msg).toContain('候选 646')
    expect(msg).toContain('rc_stage_submit(stage="R2-retrieve")')
    expect(steered[0].source.summary).toContain('PL-0002')
    // nothing left to wait for: the next stop closes the turn at once
    await h.emit('agent/turn-stopping', { agent, turn: 1, signal: new AbortController().signal })
    expect(steered).toHaveLength(1)
  })

  it('lets new user input through, and resumes holding at the next stop', async () => {
    h = host()
    apply(h.ctx, cfg())
    const ws = workspace()
    const { agent, steered } = agentIn(ws)
    const { file } = await start(h, agent, ws, 'PL-0003')
    const stopping = h.emit('agent/turn-stopping', { agent, turn: 1, signal: new AbortController().signal })
    await new Promise(r => setTimeout(r, 50))
    h.emit('agent/inbox/inserted', { agent: agentIn(ws).agent, message: {} })   // another session: ignored
    await new Promise(r => setTimeout(r, 50))
    let released = false
    void Promise.resolve(stopping).then(() => { released = true })
    await new Promise(r => setTimeout(r, 20))
    expect(released).toBe(false)
    h.emit('agent/inbox/inserted', { agent, message: {} })
    await stopping
    expect(steered).toHaveLength(0)       // the loop takes the user's message; the pipeline keeps running
    expect(h.jobs[0]!.status).toBe('running')
    const again = h.emit('agent/turn-stopping', { agent, turn: 1, signal: new AbortController().signal })
    writeFileSync(file, JSON.stringify({ id: 'PL-0003', kind: 'screen', status: 'failed', error: { error_class: 'input', message: 'bad' } }))
    await again
    expect(steered).toHaveLength(1)
    expect(steered[0].content[0].text).toContain('失败（input）')
  })

  it('does not hold when input is already pending, the turn is stopped, or holding is off', async () => {
    h = host()
    apply(h.ctx, cfg())
    const ws = workspace()
    const a = agentIn(ws)
    await start(h, a.agent, ws, 'PL-0004')
    a.inbox.nextTurn.push({})
    await h.emit('agent/turn-stopping', { agent: a.agent, turn: 1, signal: new AbortController().signal })
    a.inbox.nextTurn.length = 0
    expect(h.jobs[0]!.waits).toBe(0)

    const ac = new AbortController()
    const stopping = h.emit('agent/turn-stopping', { agent: a.agent, turn: 2, signal: ac.signal })
    await new Promise(r => setTimeout(r, 30))
    ac.abort()
    await stopping
    expect(a.steered).toHaveLength(0)
    expect(h.jobs[0]!.status).toBe('running')  // stopping the turn does not cancel the pipeline
    await h.emit('agent/turn-stopping', { agent: a.agent, turn: 3, signal: ac.signal })  // already aborted: returns at once

    const off = host()
    apply(off.ctx, cfg({ holdTurn: false }))
    const b = agentIn(ws)
    const { decision } = await start(off, b.agent, ws, 'PL-0005')
    expect(decision.additionalContexts[0].content[0].text).toContain('完成或失败时会自动通知')
    await off.emit('agent/turn-stopping', { agent: b.agent, turn: 1, signal: new AbortController().signal })
    expect(off.jobs[0]!.waits).toBe(0)
    off.dispose()

    const noWait = host({ wait: false })
    apply(noWait.ctx, cfg())
    const c = agentIn(ws)
    await start(noWait, c.agent, ws, 'PL-0006')
    await noWait.emit('agent/turn-stopping', { agent: c.agent, turn: 1, signal: new AbortController().signal })
    expect(c.steered).toHaveLength(0)
    noWait.dispose()
  })

  it('closes the turn after holdMaxMs and leaves the pipeline to report by itself', async () => {
    h = host()
    apply(h.ctx, cfg({ holdMaxMs: 1000 }))
    const ws = workspace()
    const { agent, steered } = agentIn(ws)
    await start(h, agent, ws, 'PL-0007')
    const t0 = Date.now()
    await h.emit('agent/turn-stopping', { agent, turn: 1, signal: new AbortController().signal })
    expect(Date.now() - t0).toBeGreaterThanOrEqual(900)
    expect(steered).toHaveLength(0)
  })

  it('with several pipelines, continues on the first and holds again for the rest', async () => {
    h = host()
    apply(h.ctx, cfg())
    const ws = workspace()
    const { agent, steered } = agentIn(ws)
    const one = await start(h, agent, ws, 'PL-0008')
    const two = await start(h, agent, ws, 'PL-0009', 'R3-screen')
    const first = h.emit('agent/turn-stopping', { agent, turn: 1, signal: new AbortController().signal })
    writeFileSync(one.file, JSON.stringify({ id: 'PL-0008', kind: 'retrieve', status: 'done', summary: 'A 完成' }))
    await first
    expect(steered).toHaveLength(1)
    expect(steered[0].content[0].text).toContain('A 完成')
    expect(steered[0].content[0].text).not.toContain('PL-0009')
    const second = h.emit('agent/turn-stopping', { agent, turn: 1, signal: new AbortController().signal })
    writeFileSync(two.file, JSON.stringify({ id: 'PL-0009', kind: 'screen', status: 'cancelled' }))
    await second
    expect(steered).toHaveLength(2)
    expect(steered[1].content[0].text).toContain('PL-0009')
    expect(steered[1].content[0].text).toContain('已取消')
    // nothing runs any more: the turn closes at once
    await h.emit('agent/turn-stopping', { agent, turn: 1, signal: new AbortController().signal })
    expect(steered).toHaveLength(2)
  })
})

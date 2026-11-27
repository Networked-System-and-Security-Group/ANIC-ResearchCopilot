/**
 * Entry of the view preview (see vite.config.ts). `?view=` selects one view:
 *   overview · mode-<chat|research|idea|experiment> · tab-<kind>[-<id>] · turn · gallery (all, stacked)
 */
import '../../../client/ui-theme/src/styles/design-platform.css'
import '../../../client/ui-theme/src/styles/base.css'
import { useEffect, useState, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import { zh, type ResearchKey } from '../src/client/locales.ts'
import { MODES } from '../src/client/modes.ts'
import { ModePage } from '../src/client/ModePage.tsx'
import { OverviewView } from '../src/client/research/OverviewPanel.tsx'
import { ResearchPanel } from '../src/client/research/ResearchTab.tsx'
import { ResearchCard } from '../src/client/research/ResearchTail.tsx'
import { foldCall, foldResult, type HandoffView, type ResearchTurnState } from '../src/client/research/data.ts'
import type { OverviewFile } from '../src/client/research/overview-data.ts'
import { apiFileReader, rcAddress, rcFile, rcResourceProvider, type RcResource, type RcResourceKind } from '../src/client/research/resource.ts'

type T = (key: ResearchKey, params?: Record<string, string | number>) => string
const t: T = (key, params) => {
  const template = zh[key] ?? key
  return params === undefined ? template : template.replace(/\{(\w+)\}/g, (m, n: string) => (n in params ? String(params[n]) : m))
}
const provider = rcResourceProvider(apiFileReader, 60_000)
const log = (what: string) => (address: string) => { console.info(`[preview] ${what} ${address}`) }

interface Fixture { workspace: string; ids: Record<string, unknown>; calls: { name: string; args: Record<string, unknown>; result: string }[] }

function useRc(address: string | undefined): { value: RcResource | undefined; status: string; failure?: string } {
  const [st, setSt] = useState<{ value: RcResource | undefined; status: string; failure?: string }>({ value: undefined, status: 'loading' })
  useEffect(() => {
    if (address === undefined) return undefined
    const ctrl = new AbortController()
    void (async () => {
      for await (const r of provider.open(address, { signal: ctrl.signal } as never)) {
        if (ctrl.signal.aborted) return
        setSt(r.ok ? { value: r.value, status: 'ready' } : { value: undefined, status: 'failed', failure: r.error.message })
      }
    })()
    return () => { ctrl.abort() }
  }, [address])
  return st
}

function Frame({ width, caption, children }: { width: 'sidebar' | 'main' | 'chat'; caption: string; children: ReactNode }) {
  return <div className="frame" data-width={width} data-view={caption}><div className="caption">{caption}</div>{children}</div>
}

function Tab({ address }: { address: string }) {
  const r = useRc(address)
  return <ResearchPanel address={address} value={r.value} status={r.status} failure={r.failure} openResource={log('open')} t={t} />
}

function turnState(fx: Fixture): ResearchTurnState {
  let state: ResearchTurnState = { turn: 1, calls: new Map(), answers: [], chains: [] }
  fx.calls.forEach((c, i) => {
    state = foldCall(state, `c${i}`, c.name, c.args)
    state = foldResult(state, `c${i}`, [{ type: 'text', text: c.result }])
  })
  return state
}

function Overview({ ws }: { ws: string }) {
  const [ov, setOv] = useState<OverviewFile | undefined>()
  useEffect(() => { void apiFileReader(rcFile(ws, 'overview.json'), new AbortController().signal).then(x => { setOv(JSON.parse(x) as OverviewFile) }) }, [ws])
  return ov === undefined ? <span>…</span> : <OverviewView overview={ov} openResource={log('open')} openMode={log('mode')} t={t} />
}

function Mode({ id, fx }: { id: string; fx: Fixture }) {
  const mode = MODES.find(m => m.id === id)!
  const state = turnState(fx)
  const handoff = state.handoffs?.find(h => h.to_mode === id)
  const workspaces = { items: [{ workspaceId: 'w1', title: '长序列注意力（合成样例）', path: fx.workspace, updatedAt: '2026-11-16T12:00:00Z', sessionIds: ['s1'] }], archivedSessionIds: [] }
  const sessions = { ids: [], byId: {} }
  const prefill = handoff === undefined ? undefined : { ...handoff, sessionId: 's1' }
  const props = {
    mode, t, useSessions: (sel: (v: unknown) => unknown) => sel(sessions), useWorkspaces: (sel: (v: unknown) => unknown) => sel(workspaces),
    usePrefill: (sel: (v: unknown) => unknown) => sel(prefill), consumePrefill: () => {}, start: async () => {}, open: () => {},
    addWorkspace: async () => undefined, listDirectory: async () => ({ path: '/', entries: [] }), addWorkspacePath: async () => 'w1',
    read: apiFileReader, openResource: log('open'), openMode: log('mode'),
  }
  return <ModePage {...(props as never)} />
}

function Turn({ fx }: { fx: Fixture }) {
  const data = turnState(fx)
  const useResource = ((address: string) => useRc(address)) as never
  return <ResearchCard data={data} useResource={useResource} openResource={log('open')} openHandoff={(h: HandoffView) => { log('handoff')(h.id) }} send={log('send')} t={t} />
}

function tabAddress(ws: string, spec: string): string {
  const [kind, ...rest] = spec.split('-')
  const id = rest.join('-') || 'current'
  return rcAddress({ kind: kind as RcResourceKind, workspace: ws, id })
}

export const TABS = ['overview', 'memory', 'qcard-Q-0001', 'survey', 'outline', 'protocol', 'lineage', 'core', 'matrix', 'conflicts', 'ideas', 'novelty-I-0001',
  'experiment-X-0002', 'reproduction-X-0002', 'map', 'evidence-EV-0006', 'answer-ANS-0001', 'trace-R-0001']

function App() {
  const [fx, setFx] = useState<Fixture | undefined>()
  useEffect(() => { void fetch('/fixture/turn.json').then(r => r.json()).then(x => { setFx(x as Fixture) }) }, [])
  if (fx === undefined) return <span>loading…</span>
  const view = new URLSearchParams(location.search).get('view') ?? 'gallery'
  const ws = fx.workspace
  if (view === 'overview') return <Frame width="main" caption="课题总览页"><Overview ws={ws} /></Frame>
  if (view.startsWith('mode-')) return <Frame width="main" caption={`模式页 ${view.slice(5)}`}><Mode id={view.slice(5)} fx={fx} /></Frame>
  if (view.startsWith('tab-')) return <Frame width="sidebar" caption={`右侧栏 ${view.slice(4)}`}><Tab address={tabAddress(ws, view.slice(4))} /></Frame>
  if (view === 'turn') return <Frame width="chat" caption="对话中的元素（回合尾卡片）"><Turn fx={fx} /></Frame>
  return (
    <div>
      <Frame width="main" caption="课题总览页"><Overview ws={ws} /></Frame>
      <Frame width="chat" caption="回合尾卡片"><Turn fx={fx} /></Frame>
      {TABS.map(s => <Frame key={s} width="sidebar" caption={s}><Tab address={tabAddress(ws, s)} /></Frame>)}
    </div>
  )
}

createRoot(document.getElementById('root')!).render(<App />)

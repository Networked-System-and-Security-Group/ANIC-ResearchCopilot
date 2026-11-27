/**
 * Topic overview page (main panel, left-sidebar entry): the research loop, question card, pending
 * decisions, memory, trust, outputs and usage of one research workspace, read from `.rc/overview.json`
 * (research-core rewrites it after every call) and re-read while the page is open.
 */
import { useEffect, useMemo, useState } from 'react'
import type { HostObservable, InjectFace, PropsLocale, PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots'
import type {} from '@deepseek-ai/dsh-client-ui-layout/client'
import type { WorkspaceSnapshot } from '@deepseek-ai/dsh-api-workspace-controller/client'
import type { WorkspaceId } from '@deepseek-ai/dsh-workspace/types'
import type { ResearchKey } from './locales.ts'
import { OverviewView } from './research/OverviewPanel.tsx'
import { normalizeOverview, type OverviewFile } from './research/overview-data.ts'
import { rcFile, type FileReader } from './research/resource.ts'
import css from './ModePage.module.css'

/** Data and actions injected by the plugin. */
export interface OverviewPageInjected {
  readonly hooks: { readonly workspaces: HostObservable<WorkspaceSnapshot> }
  /** Reads one workspace file (the `/api/file` route). */
  readonly read: FileReader
  readonly openResource: (address: string) => void
  /** Open a mode page (chat, research, idea, experiment). */
  readonly openMode: (mode: string) => void
}

/** Props of the overview page. */
export type OverviewPageProps = PropsRuntime<'main'> & InjectFace<OverviewPageInjected> & PropsLocale<'research'>

/** Re-read interval of the overview file. */
export const OVERVIEW_POLL_MS = 4000

/**
 * Keep reading one workspace's overview file.
 * @param read - file reader.
 * @param workspacePath - workspace root, or undefined.
 * @param pollMs - re-read interval.
 * @returns the overview, null when the workspace has none yet, undefined while loading.
 */
export function useOverview(read: FileReader, workspacePath: string | undefined, pollMs = OVERVIEW_POLL_MS): OverviewFile | null | undefined {
  const [value, setValue] = useState<OverviewFile | null | undefined>(undefined)
  useEffect(() => {
    setValue(undefined)
    if (workspacePath === undefined) return undefined
    const ctrl = new AbortController()
    let last = ''
    const tick = async () => {
      try {
        const text = await read(rcFile(workspacePath, 'overview.json'), ctrl.signal)
        if (ctrl.signal.aborted) return
        if (text !== last) {
          last = text
          setValue(normalizeOverview(JSON.parse(text)))
        }
      } catch {
        if (!ctrl.signal.aborted && last === '') setValue(null)
      }
    }
    void tick()
    const timer = setInterval(() => { void tick() }, pollMs)
    return () => { ctrl.abort(); clearInterval(timer) }
  }, [read, workspacePath, pollMs])
  return value
}

/**
 * Render the overview page.
 * @param props - framework props, injected face, and copy.
 * @returns the page.
 */
export function OverviewPage(props: OverviewPageProps) {
  const { useWorkspaces, read, openResource, openMode, t } = props
  const tr = t as (key: ResearchKey, params?: Record<string, string | number>) => string
  const workspaces = useWorkspaces(snapshot => snapshot)
  const sorted = useMemo(() => workspaces.items.toSorted((a, b) => Date.parse(b.updatedAt) - Date.parse(a.updatedAt)), [workspaces.items])
  const [workspaceId, setWorkspaceId] = useState<WorkspaceId | ''>('')
  useEffect(() => {
    if (workspaceId !== '' && workspaces.items.some(item => item.workspaceId === workspaceId)) return
    setWorkspaceId(sorted[0]?.workspaceId ?? '')
  }, [sorted, workspaceId, workspaces.items])
  const ws = sorted.find(item => item.workspaceId === workspaceId)
  const overview = useOverview(read, ws?.path)
  return (
    <div className={css.page} data-research-overview-page>
      <div className={css.scroll}>
        <div className={css.content}>
          <header className={css.heading}>
            <div>
              <h1 className={css.title}>{tr('ov.title')}</h1>
              <p className={css.subtitle}>{tr('ov.subtitle')}</p>
            </div>
          </header>
          <label className={css.field}>
            <span className={css.label}>{tr('ov.workspace')}</span>
            <select className={css.select} value={workspaceId} onChange={(event) => { setWorkspaceId(event.target.value as WorkspaceId) }}>
              {sorted.map(item => <option key={item.workspaceId} value={item.workspaceId}>{item.title}</option>)}
            </select>
          </label>
          <div className={css.card}>
            {overview === undefined && ws !== undefined && <span className={css.hint}>{tr('rc.tab.loading')}</span>}
            {(overview === null || ws === undefined) && <span className={css.hint}>{tr('ov.empty')}</span>}
            {overview !== undefined && overview !== null && <OverviewView overview={overview} openResource={openResource} openMode={openMode} t={tr} />}
          </div>
        </div>
      </div>
    </div>
  )
}

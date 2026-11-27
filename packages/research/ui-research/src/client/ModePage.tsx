/** Landing page of one research mode: start form plus the mode's recent sessions. */
import { useEffect, useMemo, useState, type FormEvent } from 'react'
import clsx from 'clsx'
import { Button, IconFolderOpenOutlineRegular, IconPlayOutlineRegular } from '@deepseek-ai/dsh-client-ui-primitives'
import type { HostObservable, InjectFace, PropsLocale, PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots'
import type {} from '@deepseek-ai/dsh-client-ui-layout/client'
import type { SessionListState, SessionSummary } from '@deepseek-ai/dsh-api-session-controller/client'
import type { WorkspaceSnapshot } from '@deepseek-ai/dsh-api-workspace-controller/client'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import type { WorkspaceId } from '@deepseek-ai/dsh-workspace/types'
import type { DirectoryListing } from '@deepseek-ai/dsh-api-remotes/client'
import { DirectoryBrowser } from './DirectoryBrowser.tsx'
import type { ResearchKey } from './locales.ts'
import { fieldSatisfied, type FieldSpec, type ModeSpec } from './modes.ts'
import { ModeIcon } from './icons.tsx'
import { prefillValues, type HandoffPrefill } from './research/handoff.ts'
import { LoopStrip, outputAddress } from './research/OverviewPanel.tsx'
import { QcardFields, type QcardView } from './research/QcardPanel.tsx'
import { rcAddress, type FileReader } from './research/resource.ts'
import { TrustRefs } from './research/parts.tsx'
import { useOverview } from './OverviewPage.tsx'
import css from './ModePage.module.css'

/** Mode-specific data and actions injected by the plugin. */
export interface ModePageInjected {
  readonly mode: ModeSpec
  readonly hooks: {
    readonly sessions: HostObservable<SessionListState>
    readonly workspaces: HostObservable<WorkspaceSnapshot>
    /** A handoff from another mode waiting to pre-fill this page. */
    readonly prefill: HostObservable<HandoffPrefill | undefined>
  }
  /** Mark a handoff pre-fill as applied. */
  readonly consumePrefill: (handoffId: string) => void
  /** Start a session of this mode in a workspace with the composed first prompt. */
  readonly start: (workspaceId: WorkspaceId, prompt: string) => Promise<void>
  /** Show an existing session. */
  readonly open: (sessionId: SessionId) => void
  /** Pick a Host directory with the native picker and register it; rejects when the Host has none. */
  readonly addWorkspace: () => Promise<WorkspaceId | undefined>
  /** List one Host directory level (in-app browser fallback). */
  readonly listDirectory: (path?: string) => Promise<DirectoryListing>
  /** Register a Host directory path as a workspace. */
  readonly addWorkspacePath: (path: string) => Promise<WorkspaceId>
  /** Reads workspace files (the topic overview); absent in tests. */
  readonly read?: FileReader
  /** Open a research resource in the right sidebar. */
  readonly openResource?: (address: string) => void
  /** Open another mode page or the overview page. */
  readonly openMode?: (mode: string) => void
}

/** Props of one mode landing page. */
export type ModePageProps = PropsRuntime<'main'> & InjectFace<ModePageInjected> & PropsLocale<'research'>

const MAX_RECENT = 30

function initialValues(fields: readonly FieldSpec[]): Record<string, string> {
  const values: Record<string, string> = {}
  for (const field of fields) {
    if (field.kind === 'choice') values[field.name] = field.initial
  }
  return values
}

function formatWhen(at: number, locale: string): string {
  const date = new Date(at)
  const now = new Date()
  const sameDay = date.toDateString() === now.toDateString()
  return sameDay
    ? date.toLocaleTimeString(locale, { hour: '2-digit', minute: '2-digit' })
    : date.toLocaleDateString(locale, { month: 'short', day: 'numeric' })
}

/**
 * Render the landing page of one mode.
 * @param props - framework props, injected mode face, and localized copy.
 * @returns the page element.
 */
export function ModePage(props: ModePageProps) {
  const { mode, useSessions, useWorkspaces, usePrefill, consumePrefill, start, open, addWorkspace, listDirectory, addWorkspacePath, t } = props
  const { read, openResource, openMode } = props
  const tr = t as (key: ResearchKey, params?: Record<string, unknown>) => string
  const sessions = useSessions(snapshot => snapshot)
  const workspaces = useWorkspaces(snapshot => snapshot)
  const [values, setValues] = useState<Record<string, string>>(() => initialValues(mode.fields))
  const [workspaceId, setWorkspaceId] = useState<WorkspaceId | ''>('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [browsing, setBrowsing] = useState(false)
  const locale = typeof document !== 'undefined' ? document.documentElement.lang || 'en' : 'en'

  const sortedWorkspaces = useMemo(
    () => workspaces.items.toSorted((a, b) => Date.parse(b.updatedAt) - Date.parse(a.updatedAt)),
    [workspaces.items],
  )

  // A handoff addressed to this mode pre-fills the form in the source session's workspace.
  const prefill = usePrefill(value => value)
  const [upstream, setUpstream] = useState<HandoffPrefill | undefined>(undefined)
  useEffect(() => {
    if (prefill === undefined || prefill.to_mode.replace('deep-research', 'research') !== mode.id) return
    setUpstream(prefill)
    setValues({ ...initialValues(mode.fields), ...prefillValues(mode.id, prefill, tr) })
    const source = workspaces.items.find(item => item.sessionIds.includes(prefill.sessionId as SessionId))
    if (source !== undefined) setWorkspaceId(source.workspaceId)
    consumePrefill(prefill.id)
  }, [prefill, mode.id, mode.fields, workspaces.items, consumePrefill, tr])

  // Default to the most recently touched workspace until the user picks one.
  useEffect(() => {
    if (workspaceId !== '' && workspaces.items.some(item => item.workspaceId === workspaceId)) return
    const first = sortedWorkspaces[0]
    setWorkspaceId(first === undefined ? '' : first.workspaceId)
  }, [sortedWorkspaces, workspaceId, workspaces.items])

  const recent = useMemo(() => {
    const archived = new Set<string>(workspaces.archivedSessionIds)
    const rows: SessionSummary[] = []
    for (const id of sessions.ids) {
      const summary = sessions.byId[id]
      if (summary === undefined || summary.blank || summary.parentId !== undefined || summary.origin === 'subagent') continue
      if (archived.has(id) || summary.projectionValues?.agentPreset !== mode.presetId) continue
      rows.push(summary)
    }
    return rows.toSorted((a, b) => b.updatedAt - a.updatedAt).slice(0, MAX_RECENT)
  }, [sessions, workspaces.archivedSessionIds, mode.presetId])

  const workspaceTitle = (summary: SessionSummary): string | undefined =>
    workspaces.items.find(item => item.sessionIds.includes(summary.id))?.title

  const setField = (name: string, value: string) => {
    setValues(previous => ({ ...previous, [name]: value }))
    if (error !== null) setError(null)
  }

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (busy) return
    const trimmed: Record<string, string> = {}
    for (const [name, value] of Object.entries(values)) trimmed[name] = value.trim()
    if (!mode.fields.every(field => fieldSatisfied(field, trimmed))) {
      setError(tr('page.required'))
      return
    }
    if (workspaceId === '') {
      setError(tr('page.workspace.none'))
      return
    }
    setBusy(true)
    setError(null)
    try {
      await start(workspaceId, mode.buildPrompt(trimmed, tr))
      setValues(initialValues(mode.fields))
    } catch (reason: unknown) {
      setError(tr('page.error', { message: reason instanceof Error ? reason.message : String(reason) }))
    } finally {
      setBusy(false)
    }
  }

  const pickWorkspace = async () => {
    setError(null)
    try {
      const id = await addWorkspace()
      if (id !== undefined) setWorkspaceId(id)
    } catch {
      // No native picker on this Host (remote or headless server): browse in-app.
      setBrowsing(true)
    }
  }

  const chooseDirectory = async (path: string) => {
    setError(null)
    try {
      setWorkspaceId(await addWorkspacePath(path))
      setBrowsing(false)
    } catch (reason: unknown) {
      setError(tr('page.error', { message: reason instanceof Error ? reason.message : String(reason) }))
    }
  }

  const prefix = `rc-${mode.id}`
  const workspacePath = workspaces.items.find(item => item.workspaceId === workspaceId)?.path
  const overview = useOverview(read ?? noRead, read === undefined ? undefined : workspacePath)
  const outputs = (overview?.outputs ?? []).filter(o => o.mode === mode.id).slice(-8)

  return (
    <div className={css.page} data-research-mode={mode.id}>
      <div className={css.scroll}>
        <div className={css.content}>
          <header className={css.heading}>
            <span className={css.headingIcon}><ModeIcon mode={mode.id} size={22} /></span>
            <div>
              <h1 className={css.title}>{tr(`mode.${mode.id}.title` as ResearchKey)}</h1>
              <p className={css.subtitle}>{tr(`mode.${mode.id}.subtitle` as ResearchKey)}</p>
            </div>
          </header>

          {overview !== undefined && overview !== null && openResource !== undefined && (
            <section className={css.card} data-research-loop-position>
              <span className={css.label}>{tr('page.loop')}</span>
              <LoopStrip nodes={overview.loop} workspace={overview.workspace} current={mode.id} openResource={openResource}
                {...openMode !== undefined ? { openMode } : {}} t={tr} />
              {outputs.length > 0 && (
                <>
                  <span className={css.label}>{tr('page.outputs')}</span>
                  <div className={css.choices}>
                    {outputs.map(o => {
                      const address = outputAddress(overview.workspace, o.kind, o.id)
                      const label = tr(`ov.out.${o.key}` as ResearchKey, { id: o.id ?? '' })
                      return address === undefined ? null
                        : <button key={`${o.key}/${o.id ?? o.path}`} type="button" className={css.choice} onClick={() => { openResource(address) }}>{label}</button>
                    })}
                  </div>
                </>
              )}
            </section>
          )}
          {mode.id === 'chat' && overview !== undefined && overview !== null && overview.qcard !== undefined && overview.qcard !== null && (
            <section className={css.card} data-research-qcard-summary>
              <span className={css.label}>{tr('page.qcard')}</span>
              <QcardFields c={overview.qcard as unknown as QcardView} t={tr} compact />
            </section>
          )}
          {upstream !== undefined && (
            <section className={css.card} data-research-upstream={upstream.id}>
              <span className={css.label}>{tr('page.upstream')}</span>
              <span>{upstream.brief}</span>
              {upstream.refs.length > 0 && (upstream.trust ?? []).length === 0 && <span className={css.hint}>{upstream.refs.join('、')}</span>}
              {(upstream.trust ?? []).length > 0 && (
                <>
                  <span className={css.hint}>{tr('page.upstream.trust')}</span>
                  <TrustRefs trust={upstream.trust ?? []} t={tr as (key: ResearchKey, params?: Record<string, string | number>) => string}
                    {...openResource !== undefined && workspacePath !== undefined
                      ? { onOpen: (id: string) => { openResource(rcAddress({ kind: 'evidence', workspace: workspacePath, id })) } } : {}} />
                </>
              )}
            </section>
          )}

          <section className={css.capabilities} aria-label={tr('page.capabilities')}>
            {(['cap1', 'cap2', 'cap3'] as const).map(cap => (
              <div key={cap} className={css.capability}>{tr(`mode.${mode.id}.${cap}` as ResearchKey)}</div>
            ))}
          </section>

          <form className={css.card} onSubmit={event => { void submit(event) }}>
            {mode.fields.map(field => {
              if (field.kind === 'years') {
                return (
                  <div key="years" className={css.field}>
                    <span className={css.label}>{tr(field.label)} <span className={css.optional}>({tr('page.optional')})</span></span>
                    <div className={css.row}>
                      <input
                        className={css.input}
                        inputMode="numeric"
                        aria-label={tr('mode.research.yearFrom')}
                        placeholder={tr('mode.research.yearFrom')}
                        value={values['yearFrom'] ?? ''}
                        onChange={event => { setField('yearFrom', event.target.value) }}
                      />
                      <span className={css.dash}>–</span>
                      <input
                        className={css.input}
                        inputMode="numeric"
                        aria-label={tr('mode.research.yearTo')}
                        placeholder={tr('mode.research.yearTo')}
                        value={values['yearTo'] ?? ''}
                        onChange={event => { setField('yearTo', event.target.value) }}
                      />
                    </div>
                  </div>
                )
              }
              const id = `${prefix}-${field.name}`
              if (field.kind === 'choice') {
                return (
                  <div key={field.name} className={css.field}>
                    <span className={css.label} id={`${id}-label`}>{tr(field.label)}</span>
                    <div className={css.choices} role="radiogroup" aria-labelledby={`${id}-label`}>
                      {field.options.map(option => {
                        const selected = (values[field.name] ?? field.initial) === option.value
                        const label = option.label.startsWith('mode.') ? tr(option.label as ResearchKey) : option.label
                        return (
                          <button
                            key={option.value}
                            type="button"
                            role="radio"
                            aria-checked={selected}
                            className={clsx(css.choice, selected && css.choiceSelected)}
                            onClick={() => { setField(field.name, option.value) }}
                          >
                            {label}
                          </button>
                        )
                      })}
                    </div>
                  </div>
                )
              }
              const label = (
                <label className={css.label} htmlFor={id}>
                  {tr(field.label)}
                  {field.required === true
                    ? <span className={css.required}> *</span>
                    : <span className={css.optional}> ({tr('page.optional')})</span>}
                </label>
              )
              return (
                <div key={field.name} className={css.field}>
                  {label}
                  {field.kind === 'textarea'
                    ? (
                      <textarea
                        id={id}
                        className={css.textarea}
                        rows={field.rows ?? 3}
                        placeholder={tr(field.placeholder)}
                        value={values[field.name] ?? ''}
                        onChange={event => { setField(field.name, event.target.value) }}
                        onKeyDown={event => {
                          if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
                            event.preventDefault()
                            event.currentTarget.form?.requestSubmit()
                          }
                        }}
                      />
                    )
                    : (
                      <input
                        id={id}
                        className={css.input}
                        placeholder={tr(field.placeholder)}
                        value={values[field.name] ?? ''}
                        onChange={event => { setField(field.name, event.target.value) }}
                      />
                    )}
                </div>
              )
            })}

            <div className={css.field}>
              <label className={css.label} htmlFor={`${prefix}-workspace`}>{tr('page.workspace')}</label>
              <div className={css.row}>
                {sortedWorkspaces.length > 0
                  ? (
                    <select
                      id={`${prefix}-workspace`}
                      className={css.select}
                      value={workspaceId}
                      onChange={event => { setWorkspaceId(event.target.value as WorkspaceId) }}
                    >
                      {sortedWorkspaces.map(item => (
                        <option key={item.workspaceId} value={item.workspaceId}>{`${item.title} — ${item.path}`}</option>
                      ))}
                    </select>
                  )
                  : <span className={css.hint}>{tr('page.workspace.none')}</span>}
                <Button variant="outline" size="sm" icon={<IconFolderOpenOutlineRegular size={16} />} onClick={() => { void pickWorkspace() }}>
                  {tr('page.workspace.pick')}
                </Button>
              </div>
              {browsing && (
                <DirectoryBrowser
                  listDirectory={listDirectory}
                  onChoose={path => { void chooseDirectory(path) }}
                  onCancel={() => { setBrowsing(false) }}
                  labels={{
                    use: tr('page.workspace.use'),
                    cancel: tr('page.cancel'),
                    loading: tr('page.loading'),
                    empty: tr('page.workspace.empty'),
                  }}
                />
              )}
            </div>

            {error !== null && <div className={css.error} role="alert">{error}</div>}

            <div className={css.actions}>
              <span className={css.hint}>{tr('page.model.hint')}</span>
              <Button
                type="submit"
                variant="primary"
                icon={<IconPlayOutlineRegular size={16} />}
                disabled={busy}
                data-research-start={mode.id}
              >
                {busy ? tr('page.starting') : tr('page.start')}
              </Button>
            </div>
          </form>

          <section className={css.recent}>
            <h2 className={css.sectionTitle}>{tr('page.recent')}</h2>
            {recent.length === 0
              ? <p className={css.hint}>{tr('page.recent.empty')}</p>
              : (
                <ul className={css.list}>
                  {recent.map(summary => (
                    <li key={summary.id}>
                      <button type="button" className={css.sessionRow} onClick={() => { open(summary.id) }}>
                        <span className={css.sessionTitle}>{summary.displayTitle}</span>
                        <span className={css.sessionMeta}>
                          {summary.running && <span className={css.running}>{tr('page.running')}</span>}
                          {workspaceTitle(summary) !== undefined && <span>{workspaceTitle(summary)}</span>}
                          <span>{formatWhen(summary.updatedAt, locale)}</span>
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
          </section>
        </div>
      </div>
    </div>
  )
}

/** Reader used when the page has none (tests): never resolves to data. */
const noRead: FileReader = async () => { throw Object.assign(new Error('no reader'), { status: 404 }) }

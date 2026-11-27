/**
 * ResearchCopilot Web UI, browser half.
 *
 * 1. Brand: fills the generic sidebar and conversation-hero brand slots with
 *    the ResearchCopilot mark and name, and swaps the page favicon.
 * 2. Modes: four sidebar entries (Chat, Deep Research, Experimental
 *    evaluation, Idea), each opening a main-panel landing page whose start
 *    form creates a session on the mode's agent preset (declared by the
 *    research bundle) and sends the composed first prompt.
 * 3. Research views: a turn-tail card under answers checked with `rc_answer`
 *    (verdicts, numbered references with evidence chips, unsupported
 *    sentences, conflicts) and under reasoning chains (`rc_reason`); one
 *    right-sidebar tab type for `dsh-resource://rc/…` — evidence card with the
 *    highlighted page crop, sentence-level provenance, and run trace — read
 *    from the research workspace through the `rc` resource provider.
 */
import { createElement } from 'react'
import type { Context as ClientContext } from '@deepseek-ai/cordis'
import type { PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots'
import type {} from '@deepseek-ai/dsh-client-locale/client'
import type {} from '@deepseek-ai/dsh-client-ui-renderer/client'
import type {} from '@deepseek-ai/dsh-client-ui-layout/client'
import type {} from '@deepseek-ai/dsh-client-ui-sidebar/client'
import type {} from '@deepseek-ai/dsh-client-ui-workspace/client'
import type {} from '@deepseek-ai/dsh-client-ui-conversation/client'
import type {} from '@deepseek-ai/dsh-api-remotes/client'
import type {} from '@deepseek-ai/dsh-api-session-controller/client'
import type {} from '@deepseek-ai/dsh-api-workspace-controller/client'
import type { SessionRequestId } from '@deepseek-ai/dsh-api-session-controller'
import type { PromptContentPart } from '@deepseek-ai/dsh-attachment'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import type { WorkspaceId } from '@deepseek-ai/dsh-workspace/types'
import { en, zh, type ResearchKey } from './locales.ts'
import { MODES, type ModeSpec } from './modes.ts'
import { BRAND_MARK_SVG, BrandMark, ModeIcon } from './icons.tsx'
import { ModePage, type ModePageInjected } from './ModePage.tsx'
import type {} from '@deepseek-ai/dsh-client-ui-chat/client'
import type {} from '@deepseek-ai/dsh-client-ui-sidebar-right/client'
import type {} from '@deepseek-ai/dsh-client-resources/client'
import { researchTurnDefinition } from './research/turn-data.ts'
import { evidenceUsageDefinition } from './research/EvidenceUsage.tsx'
import { apiFileReader, parseRcAddress, rcResourceProvider } from './research/resource.ts'
import { OverviewPage, type OverviewPageInjected } from './OverviewPage.tsx'
import type { MainPanelId } from '@deepseek-ai/dsh-client-ui-layout/client'
import { createHandoffStore, handoffMode } from './research/handoff.ts'
import { ResearchTail, type ResearchTailInjected } from './research/ResearchTail.tsx'
import { ResearchTab, ResearchTabTitle, researchTabTitle, type ResearchTabInjected } from './research/ResearchTab.tsx'

export type { ModePageInjected, ModePageProps } from './ModePage.tsx'
export type { OverviewPageInjected, OverviewPageProps } from './OverviewPage.tsx'
export type { ModeId, ModeSpec } from './modes.ts'
export type { ResearchKey } from './locales.ts'
export type { ResearchTailInjected } from './research/ResearchTail.tsx'
export type { ResearchTabInjected } from './research/ResearchTab.tsx'
export type { RcResource, RcAddress } from './research/resource.ts'
export type { ResearchTurnData, AnswerRecord, EvidenceView, ChainView } from './research/data.ts'

declare module '@deepseek-ai/dsh-client-ui-slots' {
  interface LocaleNamespaceMap {
    /** ResearchCopilot brand and research mode copy. */
    'research': ResearchKey
  }
}

/** Dictionary namespace owned by this plugin. */
const NS = 'research'

/** Services read by the brand and mode registrations. */
export const inject = [
  'slots', 'locale', 'layout', 'remote', 'remote.session', 'remote.agentPresets', 'sessions', 'workspaces', 'uiWorkspace',
  'uiConversation', 'resources', 'sidebarRight', 'sidebarRightTabs',
]

/** Main panel of the topic overview page. */
export const OVERVIEW_PANEL = 'rc-overview' as MainPanelId

/** Implementation id of the research turn-tail entry and the research tab type. */
const RESEARCH_ID = '@research-copilot/dsh-client-ui-research'

function requestId(): SessionRequestId {
  const cryptoApi = globalThis.crypto as Crypto | undefined
  if (cryptoApi !== undefined && typeof cryptoApi.randomUUID === 'function') return cryptoApi.randomUUID() as SessionRequestId
  const hex = Array.from({ length: 32 }, () => Math.floor(Math.random() * 16).toString(16)).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-4${hex.slice(13, 16)}-a${hex.slice(17, 20)}-${hex.slice(20, 32)}` as SessionRequestId
}

/** Replace the shell's favicon links with the ResearchCopilot mark. */
function applyFavicon(): () => void {
  if (typeof document === 'undefined') return () => {}
  const href = `data:image/svg+xml,${encodeURIComponent(BRAND_MARK_SVG)}`
  const links = Array.from(document.querySelectorAll<HTMLLinkElement>('link[rel~="icon"]'))
  const previous = links.map(link => [link, link.getAttribute('href'), link.getAttribute('media')] as const)
  for (const link of links) {
    link.setAttribute('href', href)
    link.removeAttribute('media')
  }
  if (links.length === 0) {
    const link = document.createElement('link')
    link.rel = 'icon'
    link.type = 'image/svg+xml'
    link.href = href
    link.dataset['researchFavicon'] = ''
    document.head.appendChild(link)
  }
  return () => {
    for (const [link, oldHref, oldMedia] of previous) {
      if (oldHref !== null) link.setAttribute('href', oldHref)
      if (oldMedia !== null) link.setAttribute('media', oldMedia)
    }
    document.head.querySelector('link[data-research-favicon]')?.remove()
  }
}

/**
 * Register the brand occupants and the four research modes.
 * @param ctx - client root context.
 */
export function apply(ctx: ClientContext): void {
  ctx.effect(() => ctx.locale.register(NS, { zh, en }), 'ui-research: dictionaries')
  ctx.effect(() => applyFavicon(), 'ui-research: favicon')
  const t = ctx.locale.bind(NS)

  // ── brand ────────────────────────────────────────────────────────────────
  ctx.slots.inject('sidebar.brand.mark', () =>
    ctx.slots.inject('sidebar.brand.name', function* () {
      yield ctx.slots.register({ name: 'sidebar.brand.mark' },
        ({ size }: PropsRuntime<'sidebar.brand.mark'>) => createElement(BrandMark, { size }))
      yield ctx.slots.register({ name: 'sidebar.brand.name', locale: NS },
        () => createElement('span', { 'data-research-brand-name': '' }, t('brand.name')))
    }))
  ctx.slots.inject('conversation.hero.brand.mark', () => ctx.slots.register(
    { name: 'conversation.hero.brand.mark' },
    ({ size, className }: PropsRuntime<'conversation.hero.brand.mark'>) => createElement(BrandMark, { size, className }),
  ))

  // ── research views ───────────────────────────────────────────────────────
  ctx.effect(() => ctx.uiConversation.events.register(researchTurnDefinition), 'ui-research: research turn data')
  ctx.effect(() => ctx.uiConversation.events.register(evidenceUsageDefinition), 'ui-research: evidence usage')
  ctx.effect(() => ctx.resources.register(rcResourceProvider()), 'ui-research: rc resources')
  ctx.effect(() => ctx.sidebarRightTabs.register({
    id: RESEARCH_ID,
    kind: 'rc-research',
    patterns: ['dsh-resource://rc/**'],
    canOpen: address => parseRcAddress(address) !== undefined,
    title: address => researchTabTitle(address, t),
  }), 'ui-research: research tab type')
  const openResource = (address: string): void => { ctx.sidebarRight.openResource(address) }
  const handoffs = createHandoffStore()
  const openMode = (id: string): void => {
    if (id === 'overview') { ctx.layout.selectPanel(OVERVIEW_PANEL); return }
    const mode = MODES.find(m => m.id === id)
    if (mode !== undefined) ctx.layout.selectPanel(mode.panelId)
  }
  const sendPrompt = (sessionId: string, text: string): void => {
    const content: PromptContentPart[] = [{ type: 'text', text }]
    const binding = ctx.sessions.binding(sessionId as SessionId)
    void (binding !== undefined
      ? binding.session.prompt(content, 'queue')
      : ctx.remote.session.prompt({ requestId: requestId(), sessionId: sessionId as SessionId, mode: 'queue', content }))
  }
  ctx.slots.inject('conversation.chat.turnTail', () => ctx.slots.register({
    name: 'conversation.chat.turnTail',
    id: RESEARCH_ID,
    locale: NS,
    inject: (): ResearchTailInjected => ({
      openResource,
      sendPrompt,
      openHandoff: (handoff, sessionId) => {
        const mode = MODES.find(m => m.id === handoffMode(handoff.to_mode))
        if (mode === undefined) return
        handoffs.set({ ...handoff, sessionId })
        ctx.layout.selectPanel(mode.panelId)
      },
    }),
  }, ResearchTail))
  ctx.slots.inject('sidebar.right.pane.tab', () => ctx.slots.register({
    name: 'sidebar.right.pane.tab',
    key: RESEARCH_ID,
    locale: NS,
    inject: (): ResearchTabInjected => ({ openResource }),
  }, ResearchTab))
  ctx.slots.inject('sidebar.right.pane.tab.title', () => ctx.slots.register({
    name: 'sidebar.right.pane.tab.title',
    key: RESEARCH_ID,
    locale: NS,
  }, ResearchTabTitle))

  // ── modes ────────────────────────────────────────────────────────────────
  const start = async (mode: ModeSpec, workspaceId: WorkspaceId, text: string): Promise<void> => {
    // The Workspace's reusable blank session (created when none is free),
    // switched to the mode's preset before its first prompt.
    const sessionId = await ctx.uiWorkspace.connectWorkspace(workspaceId)
    const selected = await ctx.remote.agentPresets.select(sessionId, mode.presetId)
    if (!selected.ok) {
      const { error } = selected
      const reason = 'reason' in error.details && typeof error.details.reason === 'string' ? error.details.reason : error.message
      throw new Error(reason)
    }
    ctx.uiWorkspace.openSession(sessionId)
    const content: PromptContentPart[] = [{ type: 'text', text }]
    const binding = ctx.sessions.binding(sessionId)
    const result = binding !== undefined
      ? await binding.session.prompt(content, 'queue')
      : await ctx.remote.session.prompt({ requestId: requestId(), sessionId, mode: 'queue', content })
    if (!result.ok) throw new Error(result.error.message)
  }

  const addWorkspace = async (): Promise<WorkspaceId | undefined> => {
    const path = await ctx.uiWorkspace.pickDirectory()
    if (path === null) return undefined
    return addWorkspacePath(path)
  }

  const addWorkspacePath = async (path: string): Promise<WorkspaceId> => {
    const existing = ctx.workspaces.list.getSnapshot().items.find(item => item.path === path)
    if (existing !== undefined) return existing.workspaceId
    return (await ctx.workspaces.create({ path })).workspaceId
  }
  const listDirectory = (path?: string) => ctx.uiWorkspace.listDirectory(path)

  // ── topic overview (left-sidebar entry; overall plan §3.8) ─────────────────
  const overviewInjected = (): OverviewPageInjected => ({
    hooks: { workspaces: ctx.workspaces.list }, read: apiFileReader, openResource, openMode,
  })
  ctx.slots.inject('main', () => ctx.slots.register({ name: 'main', key: OVERVIEW_PANEL, locale: NS, inject: overviewInjected }, OverviewPage))
  ctx.slots.inject('sidebar.panellist', () => ctx.slots.register({
    name: 'sidebar.panellist',
    id: OVERVIEW_PANEL,
    order: -50,
    locale: NS,
    label: () => t('overview.nav'),
  }, ({ size }: PropsRuntime<'sidebar.panellist'>) => createElement(ModeIcon, { mode: 'overview', size })))

  for (const mode of MODES) {
    const injected = (): ModePageInjected => ({
      mode,
      hooks: { sessions: ctx.sessions.list, workspaces: ctx.workspaces.list, prefill: handoffs },
      consumePrefill: (id: string) => { handoffs.consume(id) },
      start: (workspaceId, prompt) => start(mode, workspaceId, prompt),
      open: (sessionId: SessionId) => { ctx.uiWorkspace.openSession(sessionId) },
      addWorkspace,
      listDirectory,
      addWorkspacePath,
      read: apiFileReader,
      openResource,
      openMode,
    })
    ctx.slots.inject('main', () => ctx.slots.register({
      name: 'main',
      key: mode.panelId,
      locale: NS,
      inject: injected,
    }, ModePage))
    ctx.slots.inject('sidebar.panellist', () => ctx.slots.register({
      name: 'sidebar.panellist',
      id: mode.panelId,
      order: mode.order,
      locale: NS,
      label: () => t(`mode.${mode.id}.nav` as ResearchKey),
    }, ({ size }: PropsRuntime<'sidebar.panellist'>) => createElement(ModeIcon, { mode: mode.id, size })))
  }
}

/**
 * The four research modes: which agent preset a mode starts its sessions
 * with, which sidebar panel shows its landing page, the fields of its start
 * form, and how the form becomes the first prompt of a new session.
 */
import type { MainPanelId } from '@deepseek-ai/dsh-client-ui-layout/client'
import type { ResearchKey } from './locales.ts'

/** Stable identity of one research mode. */
export type ModeId = 'chat' | 'research' | 'experiment' | 'idea'

/** Translate function bound to this package's namespace. */
export type ResearchTranslate = (key: ResearchKey, params?: Record<string, unknown>) => string

/** One start-form field. */
export type FieldSpec =
  | {
    readonly kind: 'text' | 'textarea'
    readonly name: string
    readonly label: ResearchKey
    readonly placeholder: ResearchKey
    readonly required?: boolean
    readonly rows?: number
  }
  | {
    readonly kind: 'years'
    readonly label: ResearchKey
  }
  | {
    readonly kind: 'choice'
    readonly name: string
    readonly label: ResearchKey
    readonly options: readonly { readonly value: string; readonly label: ResearchKey | string }[]
    readonly initial: string
  }

/** Static description of one research mode. */
export interface ModeSpec {
  readonly id: ModeId
  /** Agent preset id declared by the research bundle. */
  readonly presetId: string
  /** Main panel key; also the sidebar entry id. */
  readonly panelId: MainPanelId
  /** Sidebar order (plugin entries such as Plugins use 0 and 10). */
  readonly order: number
  readonly fields: readonly FieldSpec[]
  /**
   * Turn the submitted form into the first user message of the session.
   * @param values - trimmed field values by name (years use yearFrom/yearTo).
   * @param t - namespace translate function.
   * @returns the prompt text.
   */
  buildPrompt(values: Readonly<Record<string, string>>, t: ResearchTranslate): string
}

const DEPTH_COUNT: Readonly<Record<string, number>> = { quick: 10, standard: 25, deep: 50 }

function orUnspecified(value: string | undefined, t: ResearchTranslate): string {
  return value !== undefined && value !== '' ? value : t('prompt.unspecified')
}

function yearsOf(values: Readonly<Record<string, string>>, t: ResearchTranslate): string {
  const from = values['yearFrom'] ?? ''
  const to = values['yearTo'] ?? ''
  if (from === '' && to === '') return t('prompt.anyYears')
  return `${from === '' ? '…' : from}–${to === '' ? '…' : to}`
}

/** Every mode, in sidebar order. */
export const MODES: readonly ModeSpec[] = [
  {
    id: 'chat',
    presetId: 'rc-chat',
    panelId: 'rc-chat' as MainPanelId,
    order: -40,
    fields: [
      { kind: 'textarea', name: 'question', label: 'mode.chat.question', placeholder: 'mode.chat.question.placeholder', required: true, rows: 5 },
    ],
    buildPrompt: values => values['question'] ?? '',
  },
  {
    id: 'research',
    presetId: 'rc-deep-research',
    panelId: 'rc-deep-research' as MainPanelId,
    order: -30,
    fields: [
      { kind: 'text', name: 'topic', label: 'mode.research.topic', placeholder: 'mode.research.topic.placeholder', required: true },
      { kind: 'textarea', name: 'scope', label: 'mode.research.scope', placeholder: 'mode.research.scope.placeholder', rows: 3 },
      { kind: 'years', label: 'mode.research.years' },
      {
        kind: 'choice',
        name: 'depth',
        label: 'mode.research.depth',
        initial: 'standard',
        options: [
          { value: 'quick', label: 'mode.research.depth.quick' },
          { value: 'standard', label: 'mode.research.depth.standard' },
          { value: 'deep', label: 'mode.research.depth.deep' },
        ],
      },
    ],
    buildPrompt: (values, t) => {
      const depth = values['depth'] ?? 'standard'
      const depthKey = `mode.research.depth.${depth}` as ResearchKey
      return t('prompt.research', {
        topic: values['topic'] ?? '',
        scope: orUnspecified(values['scope'], t),
        years: yearsOf(values, t),
        depth: t(depthKey).replace(/[（(].*$/, '').trim(),
        count: DEPTH_COUNT[depth] ?? 25,
        depthId: depth,
      })
    },
  },
  {
    id: 'experiment',
    presetId: 'rc-experiment',
    panelId: 'rc-experiment' as MainPanelId,
    order: -20,
    fields: [
      { kind: 'textarea', name: 'goal', label: 'mode.experiment.goal', placeholder: 'mode.experiment.goal.placeholder', required: true, rows: 4 },
      { kind: 'text', name: 'metrics', label: 'mode.experiment.metrics', placeholder: 'mode.experiment.metrics.placeholder' },
      { kind: 'textarea', name: 'constraints', label: 'mode.experiment.constraints', placeholder: 'mode.experiment.constraints.placeholder', rows: 2 },
      { kind: 'text', name: 'reference', label: 'mode.experiment.reference', placeholder: 'mode.experiment.reference.placeholder' },
    ],
    buildPrompt: (values, t) => t('prompt.experiment', {
      goal: values['goal'] ?? '',
      metrics: orUnspecified(values['metrics'], t),
      constraints: orUnspecified(values['constraints'], t),
      reference: orUnspecified(values['reference'], t),
    }),
  },
  {
    id: 'idea',
    presetId: 'rc-idea',
    panelId: 'rc-idea' as MainPanelId,
    order: -10,
    fields: [
      { kind: 'text', name: 'topic', label: 'mode.idea.topic', placeholder: 'mode.idea.topic.placeholder', required: true },
      { kind: 'textarea', name: 'background', label: 'mode.idea.background', placeholder: 'mode.idea.background.placeholder', rows: 3 },
      { kind: 'textarea', name: 'refs', label: 'mode.idea.refs', placeholder: 'mode.idea.refs.placeholder', rows: 3 },
      {
        kind: 'choice',
        name: 'count',
        label: 'mode.idea.count',
        initial: '3',
        options: [{ value: '3', label: 'mode.idea.count.3' }, { value: '5', label: 'mode.idea.count.5' }],
      },
    ],
    buildPrompt: (values, t) => t('prompt.idea', {
      topic: values['topic'] ?? '',
      background: orUnspecified(values['background'], t),
      refs: values['refs'] !== undefined && values['refs'] !== ''
        ? `\n${values['refs'].split('\n').map(line => line.trim()).filter(line => line !== '').map(line => `- ${line}`).join('\n')}`
        : t('prompt.unspecified'),
      count: values['count'] ?? '3',
    }),
  },
]

/**
 * Whether a field is satisfied for submission.
 * @param field - the field spec.
 * @param values - current form values.
 * @returns false only for an empty required text field.
 */
export function fieldSatisfied(field: FieldSpec, values: Readonly<Record<string, string>>): boolean {
  if (field.kind !== 'text' && field.kind !== 'textarea') return true
  return field.required !== true || (values[field.name] ?? '').trim() !== ''
}

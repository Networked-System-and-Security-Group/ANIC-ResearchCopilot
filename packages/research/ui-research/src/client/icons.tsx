/** Icons for the research modes and the ResearchCopilot brand mark. */
import {
  IconChecklistOutlineRegular, IconGaugeOutlineRegular, IconNewChatOutlineRegular, IconSearchOutlineRegular, IconSparkleRegular,
} from '@deepseek-ai/dsh-client-ui-primitives'
import type { ModeId } from './modes.ts'

/**
 * Render the glyph of one research mode.
 * @param props.mode - mode identity.
 * @param props.size - square edge in px.
 * @returns the mode icon.
 */
export function ModeIcon({ mode, size }: { mode: ModeId | 'overview'; size: number }) {
  switch (mode) {
    case 'overview': return <IconChecklistOutlineRegular size={size} />
    case 'chat': return <IconNewChatOutlineRegular size={size} />
    case 'research': return <IconSearchOutlineRegular size={size} />
    case 'experiment': return <IconGaugeOutlineRegular size={size} />
    case 'idea': return <IconSparkleRegular size={size} />
  }
}

/** SVG source of the brand mark: an open book under a magnifier lens. Also used as the favicon. */
export const BRAND_MARK_SVG = [
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" fill="none">',
  '<rect x="1" y="1" width="30" height="30" rx="8" fill="#2F6FED"/>',
  '<path d="M7 10.5c2.6-1.2 5.4-1.2 8 0v12c-2.6-1.2-5.4-1.2-8 0z" fill="#fff" fill-opacity=".92"/>',
  '<path d="M17 10.5c2.6-1.2 5.4-1.2 8 0v6.2a5.6 5.6 0 0 0-8 2.6z" fill="#fff" fill-opacity=".72"/>',
  '<circle cx="22" cy="21" r="3.4" stroke="#fff" stroke-width="1.8"/>',
  '<path d="m24.5 23.5 2.3 2.3" stroke="#fff" stroke-width="1.8" stroke-linecap="round"/>',
  '</svg>',
].join('')

/**
 * Render the ResearchCopilot brand mark.
 * @param props.size - square edge in px.
 * @param props.className - optional host class keeping the surrounding geometry.
 * @returns decorative brand mark.
 */
export function BrandMark({ size, className }: { size: number; className?: string | undefined }) {
  return (
    <svg
      className={className}
      width={size}
      height={size}
      viewBox="0 0 32 32"
      fill="none"
      aria-hidden="true"
      data-research-brand-mark=""
    >
      <rect x="1" y="1" width="30" height="30" rx="8" fill="#2F6FED" />
      <path d="M7 10.5c2.6-1.2 5.4-1.2 8 0v12c-2.6-1.2-5.4-1.2-8 0z" fill="#fff" fillOpacity=".92" />
      <path d="M17 10.5c2.6-1.2 5.4-1.2 8 0v6.2a5.6 5.6 0 0 0-8 2.6z" fill="#fff" fillOpacity=".72" />
      <circle cx="22" cy="21" r="3.4" stroke="#fff" strokeWidth="1.8" />
      <path d="m24.5 23.5 2.3 2.3" stroke="#fff" strokeWidth="1.8" strokeLinecap="round" />
    </svg>
  )
}

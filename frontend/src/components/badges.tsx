/**
 * Status pills, in one place.
 *
 * The status → (icon, tone, wording) mapping lives here and nowhere else, so
 * changing how "overdue" looks is a one-line edit rather than a hunt through
 * three pages. Every pill pairs an icon with a word: colour alone is not a
 * usable signal for a colourblind reader, and several of these tones are
 * deliberately close together.
 */
import { Badge } from '@/components/ui'
import {
  AlertTriangleIcon,
  DebtIcon,
  PauseIcon,
  PencilIcon,
  SparklesIcon,
} from '@/components/icons'

const ICON = { size: 12, strokeWidth: 2.5 } as const

/** Shown wherever an amount could not be converted to the base currency. */
export function NoRateBadge() {
  return (
    <Badge tone="warning" icon={<AlertTriangleIcon {...ICON} />}>
      no rate
    </Badge>
  )
}

export function StaleRatesBadge() {
  return (
    <Badge tone="warning" icon={<AlertTriangleIcon {...ICON} />}>
      FX rates are stale
    </Badge>
  )
}

export function ManualRateBadge() {
  return (
    <Badge tone="info" icon={<PencilIcon {...ICON} />}>
      manual
    </Badge>
  )
}

export function LiabilityBadge() {
  return (
    <Badge tone="critical" icon={<DebtIcon {...ICON} />}>
      liability
    </Badge>
  )
}

export function InactiveBadge() {
  return <Badge icon={<PauseIcon {...ICON} />}>inactive</Badge>
}

/** A category the LLM made up, waiting for you to keep or rename it. */
export function LlmBadge({ label = 'AI' }: { label?: string }) {
  return (
    <Badge tone="info" icon={<SparklesIcon {...ICON} />}>
      {label}
    </Badge>
  )
}

/**
 * A bucket's envelope. Overspent is loud; fine is a quiet dot — a page full
 * of green "all good" pills is noise, and the one red one should stand out.
 */
export function EnvelopeBadge({ over }: { over: boolean }) {
  return over ? (
    <Badge tone="critical" icon={<AlertTriangleIcon {...ICON} />}>
      overspent
    </Badge>
  ) : (
    <span className="inline-flex items-center gap-1.5 text-xs font-medium text-muted">
      <span aria-hidden="true" className="size-1.5 rounded-full bg-good" />
      on track
    </span>
  )
}

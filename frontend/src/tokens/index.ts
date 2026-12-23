/**
 * Bifrost design tokens — the single source of truth.
 *
 * `npm run build:tokens` renders this into src/styles/tokens.css (generated,
 * never hand-edited). Dark is the default, on :root; light redefines the variables
 * under `<html data-scheme="light">`, the attribute Audhumla's themes switch on —
 * never Tailwind `dark:` variants. An alias of an --au-* variable follows the theme by
 * itself: `light` below only holds the literals.
 *
 * Concept: "the bridge at night". Near-black blue sky, translucent hairlines,
 * and the aurora as a single thin line of light. The aurora gradient is
 * restricted by guard-tokens to src/layouts/.
 *
 * The web is moving onto Audhumla, whose `bifrost` theme is the source of the
 * shared values: every token with an Audhumla counterpart is an alias of its
 * --au-* variable (the app uses the same theme natively). What stays literal
 * is Bifrost's own: the aurora, the deep background, the hover line, the
 * secondary ink, "degraded", the metric hues and the motion scale.
 */

export const palette = {
  // Surfaces (night sky, blue tint)
  '--bf-bg': 'var(--au-canvas)',
  '--bf-bg-deep': '#070910',
  '--bf-surface': 'var(--au-surface)',
  '--bf-surface-raised': 'var(--au-surface-raised)',
  '--bf-surface-sunken': 'var(--au-surface-sunken)',
  '--bf-overlay': 'var(--au-scrim)',

  // Hairlines
  '--bf-line': 'var(--au-line)',
  '--bf-line-strong': 'var(--au-line-strong)',
  '--bf-line-hover': 'rgb(148 163 184 / 0.28)',

  // Ink
  '--bf-ink-strong': 'var(--au-ink-strong)',
  '--bf-ink': 'var(--au-ink)',
  '--bf-ink-secondary': 'rgb(231 235 244 / 0.72)',
  '--bf-ink-muted': 'var(--au-ink-muted)',
  '--bf-ink-faint': 'var(--au-ink-faint)',

  // Aurora (the motif — 5 stops green→pink, never full ROYGBIV)
  '--bf-aurora-1': '#34d399',
  '--bf-aurora-2': '#22d3ee',
  '--bf-aurora-3': '#60a5fa',
  '--bf-aurora-4': '#a78bfa',
  '--bf-aurora-5': '#f472b6',
  '--bf-aurora':
    'linear-gradient(90deg, var(--bf-aurora-1), var(--bf-aurora-2), var(--bf-aurora-3), var(--bf-aurora-4), var(--bf-aurora-5), var(--bf-aurora-1))',

  // Interactive accent — the bridge blue
  '--bf-brand': 'var(--au-accent)',
  '--bf-brand-hover': 'var(--au-accent-hover)',
  '--bf-brand-tint': 'var(--au-accent-subtle)',

  // Status (≥3:1 on --bf-surface; always paired with icon+text, never color alone)
  '--bf-status-up': 'var(--au-success)',
  '--bf-status-warn': 'var(--au-warning)',
  '--bf-status-degraded': '#ec835a',
  '--bf-status-down': 'var(--au-danger)',
  '--bf-status-unknown': 'rgb(231 235 244 / 0.35)',
  '--bf-status-up-tint': 'var(--au-success-subtle)',
  '--bf-status-warn-tint': 'var(--au-warning-subtle)',
  '--bf-status-degraded-tint': 'color-mix(in srgb, #ec835a 12%, transparent)',
  '--bf-status-down-tint': 'var(--au-danger-subtle)',

  // Chart series (validated against #121620: CVD-safe, all ≥3:1)
  '--bf-chart-1': 'var(--au-chart-1)',
  '--bf-chart-2': 'var(--au-chart-2)',
  '--bf-chart-3': 'var(--au-chart-3)',
  '--bf-chart-4': 'var(--au-chart-4)',
  '--bf-chart-5': 'var(--au-chart-5)',
  '--bf-chart-6': 'var(--au-chart-6)',
  '--bf-chart-7': 'var(--au-chart-7)',
  '--bf-chart-8': 'var(--au-chart-8)',
  '--bf-chart-grid': 'var(--au-chart-grid)',

  // Fixed hue → metric mapping (color follows the entity, app-wide)
  '--bf-metric-cpu': 'var(--bf-chart-1)',
  '--bf-metric-mem': 'var(--bf-chart-7)',
  '--bf-metric-net-rx': 'var(--bf-chart-3)',
  '--bf-metric-net-tx': 'var(--bf-chart-2)',
  '--bf-metric-disk': 'var(--bf-chart-4)',
  '--bf-metric-temp': 'var(--bf-chart-8)',

  // The terminal's black: a colour programs also write with, so it must show on its background
  '--bf-ansi-black': 'var(--bf-bg-deep)',
} as const;

/** The bridge by day: what the literals above become in light. */
export const light: Partial<Record<keyof typeof palette | '--bf-shimmer', string>> = {
  '--bf-bg-deep': '#e6ebf5',
  '--bf-line-hover': 'rgb(30 41 70 / 0.32)',
  '--bf-ink-secondary': 'rgb(27 34 54 / 0.82)',

  // The same five stops, deep enough to read as lines and labels on white
  '--bf-aurora-1': '#0c8f64',
  '--bf-aurora-2': '#0a7f97',
  '--bf-aurora-3': '#2563c9',
  '--bf-aurora-4': '#7048d6',
  '--bf-aurora-5': '#c22f7d',

  '--bf-status-degraded': '#b4521f',
  '--bf-status-unknown': 'rgb(27 34 54 / 0.55)',
  '--bf-status-degraded-tint': 'color-mix(in srgb, #b4521f 10%, transparent)',

  '--bf-ansi-black': 'var(--bf-ink-strong)',
  '--bf-shimmer': 'rgb(112 72 214 / 0.06)',
};

export const motion = {
  '--bf-ease-spring': 'var(--au-ease-spring)',
  '--bf-ease-bounce': 'var(--au-ease-bounce)',
  '--bf-dur-50': '50ms',
  '--bf-dur-150': '150ms',
  '--bf-dur-300': '300ms',
  '--bf-dur-500': '500ms',
  '--bf-dur-800': '800ms',
  '--bf-stagger-step': 'var(--au-stagger-step)',
} as const;

export const shape = {
  '--bf-radius-card': 'var(--au-radius-card)',
  '--bf-radius-ctl': 'var(--au-radius-ctl)',
  '--bf-radius-pill': 'var(--au-radius-pill)',
  '--bf-font-sans': 'var(--au-font-body)',
  '--bf-font-mono': 'var(--au-font-mono)',
  '--bf-shadow-lift': 'var(--au-shadow-overlay)',
  '--bf-shimmer': 'rgb(167 139 250 / 0.06)',
  '--bf-focus': '0 0 0 2px var(--bf-bg), 0 0 0 4px var(--bf-brand)',
} as const;

export const tokens = { ...palette, ...motion, ...shape } as const;

export type TokenName = keyof typeof tokens;

/** Each metric's own hue (the --bf-metric-* aliases) as an Audhumla series tone, for AuSparkline/AuTimeSeries. */
export const METRIC_TONE = {
  cpu: 'chart-1',
  mem: 'chart-7',
  temp: 'chart-8',
  netRx: 'chart-3',
  netTx: 'chart-2',
  disk: 'chart-4',
} as const;

/** Where a node's gauges turn warning and danger: the app's thresholds (mobile NodeView). */
export const GAUGE_LIMITS = {
  cpu: { warn: 75, danger: 90 },
  mem: { warn: 80, danger: 92 },
  temp: { warn: 70, danger: 85 },
} as const;

/** The web's status vocabulary in Audhumla's tones: the app's WEB_TONE (mobile/src/lib/tones.ts). */
export const WEB_TONE = {
  up: 'success',
  warn: 'warning',
  degraded: 'warning',
  down: 'danger',
  unknown: 'neutral',
  neutral: 'neutral',
  brand: 'accent',
} as const;

/** Node/card status → Audhumla tone, as the app's STATUS_TONE (mobile/src/domain/cards.ts). */
export const statusTone: Record<string, 'success' | 'warning' | 'danger' | 'neutral'> = {
  online: 'success',
  degraded: 'warning',
  pending: 'warning',
  offline: 'danger',
  new: 'neutral',
  disabled: 'neutral',
  unknown: 'neutral',
};

/** Node status → status token suffix, shared by Chip/NodeCard. */
export const statusToken: Record<string, string> = {
  online: 'up',
  degraded: 'degraded',
  offline: 'down',
  pending: 'warn',
  new: 'unknown',
  disabled: 'unknown',
  unknown: 'unknown',
};

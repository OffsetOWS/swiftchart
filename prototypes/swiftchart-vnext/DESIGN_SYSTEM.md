# SwiftChart vNext design system

## Product character

Calm confidence for time-sensitive decisions: technical, compact, dark-first, and unmistakably SwiftChart. Aqua is the product accent, not a universal success color.

## Type

- Display: 32/34, 720 weight, tight tracking
- Page title: 24/28, 700
- Section: 16/20, 650
- Body: 14/20, 450–550
- Caption: 12/16, 550
- Metric: 28/30, 720, tabular numerals
- Trading data: 13/16, 620, tabular numerals

System fonts keep loading instant. All numeric data uses `font-variant-numeric: tabular-nums slashed-zero`.

## Tokens

- Spacing: 4, 8, 12, 16, 20, 24, 32, 40
- Radius: 8 control, 12 group, 16 focused surface, 999 pill
- Background: `#070908`
- Surface: `#0d100f`
- Elevated: `#121614`
- Separator: `rgba(255,255,255,.08)`
- Text: `#f3f6f4`; secondary `#9aa49f`; tertiary `#66706b`
- Product accent/active: `#78ddd0`
- LONG/profit/TP: `#55d6a7`
- SHORT/loss/SL: `#ff7d83`
- Warning/waiting: `#e8bd68`
- No trade/disabled: `#7e8984`

## Interaction

- Buttons acknowledge pointer-down with `scale(.98)` in 120ms.
- Rows use background contrast, never vertical displacement.
- Tabs and segmented controls move their indicator in 180–220ms strong ease-out.
- Bottom navigation changes immediately; the small active marker transitions.
- Drawers/sheets enter from their physical edge in 240ms with a dim scrim.
- Dialogs remain center-origin; anchored menus originate at their trigger.
- Toasts arrive from the top edge and can be dismissed directly.
- Controls have at least 44px touch targets and visible focus rings.

## Surfaces

- Background carries ordinary content.
- Subtle surface groups a compact set of related controls.
- Elevated surface is reserved for the primary decision, sheet, or notification.
- Separators structure data lists; borders do not wrap every item.
- Shadow appears only on floating navigation, sheets, and toasts.

## Motion

- Ease-out: `cubic-bezier(.23,1,.32,1)`
- Ease-in-out: `cubic-bezier(.77,0,.175,1)`
- Press: 120ms
- Small state change: 160–200ms
- Sheet/toast: 220–260ms
- Scan perceived progress: bounded, linear fill with truthful stage labels
- Only transform and opacity animate in core UI; no decorative infinite loops
- Reduced motion replaces movement with short cross-fades

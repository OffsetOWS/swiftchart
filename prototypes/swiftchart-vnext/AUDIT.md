# SwiftChart mobile UI audit

| Before | After | Why |
| --- | --- | --- |
| Most sections are large 18–22px rounded cards | Use open sections, rows, and separators; reserve surfaces for grouped controls and focused decisions | Reduces the wall-of-cards effect and increases useful density |
| Uppercase 9–11px labels carry too much hierarchy | Use 12px captions sparingly and 15–17px section headings | Important labels remain readable at mobile viewing distance |
| Display, headings, metrics, and data use many unrelated sizes | Adopt a six-role scale with tabular numeric styles | Prices, scores, percentages, and R values become immediately comparable |
| Pills, cards, controls, and navigation use many radii | Limit product radii to 8, 12, 16, and full pill | Repetition makes the interface feel designed as one system |
| Gradients, inner highlights, glass, borders, and shadows frequently stack | Use flat near-black surfaces, one separator tone, and shadow only for floating layers | Preserves depth without generic “premium dashboard” chrome |
| Aqua appears on branding, controls, scores, and state | Reserve aqua for active/product actions; keep trading outcomes semantic | Product identity no longer competes with LONG/SHORT and profit/loss |
| LONG/SHORT is often a small colored word inside metadata | Use a compact directional rail and explicit direction badge | Direction is readable before the row copy is parsed |
| Entry, TP, and SL are displayed as disconnected values | Use a compact proportional price ladder | Risk and reward structure can be understood in seconds |
| Score dominates Home while actionable status is secondary | Lead with market state plus the best decision or active-trade change | A trader sees what deserves attention, not just a composite number |
| Scan controls and results share similar visual weight | Give setup controls a compact command surface and reserve the result panel for the outcome | The core product moment gains a clear beginning and end |
| Loading relies on generic progress and repeated looping ambience | Use skeleton structure, short status copy, and bounded perceived progress | Communicates work without fake complexity or battery-heavy motion |
| Empty/error states are generic or absent; Signal Detail capture is blank | Add local recovery action, cached-data label, and resilient detail fallback | Every state explains what happened and what the user can do next |
| Frequent tab/page content uses 320–500ms reveals | Switch frequent navigation instantly or with a 140ms opacity change | Daily navigation feels direct instead of staged |
| Important state changes appear without spatial explanation | Animate scan→result, notification arrival, TP progression, and sheets only | Motion teaches state change where it adds comprehension |
| Press feedback is inconsistent | Apply immediate 0.98/0.97 scale to pressable controls | Touch input feels acknowledged on pointer-down |
| Bottom navigation labels and icons compete with a large active capsule | Use quieter active color plus a small directional marker | Wayfinding stays clear without turning navigation into a card |
| Filters form multiple rows of undifferentiated pills | Use one horizontal filter rail plus a focused filter sheet | Mobile browsing stays compact and advanced filters remain available |
| Account is a stack of similarly prominent containers | Use restrained grouped rows and one small identity block | Settings feel familiar and appropriately secondary |
| Auth uses a large framed form over a decorative grid | Use a calm single-column form with progressive disclosure | Authentication becomes faster to understand and less visually noisy |

## Existing motion review

| Before | After | Why |
| --- | --- | --- |
| `tabReveal 420ms` and `fadeIn 500ms` on frequently visited UI | 0–160ms opacity response for navigation | Frequent actions should not make the product feel delayed |
| Splash ambient shapes loop for 8–11 seconds | One short logo/status entrance; no continuous ambience | Saves battery and keeps loading focused on actual progress |
| Several transitions use generic `ease` | Strong `cubic-bezier(0.23, 1, 0.32, 1)` ease-out for entrances | Immediate movement reads as a faster response |
| Some rules transition unspecified properties | Transition only `transform`, `opacity`, `color`, and `background-color` | Avoids accidental layout/paint animation |
| No consistent reduced-motion system across product UI | Cross-fade or remove positional movement under reduced motion | Preserves feedback without vestibular movement |

No production code was changed during this audit or prototype build.

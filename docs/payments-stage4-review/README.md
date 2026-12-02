# Stage 4 review: working tree, font impact, and validation

Before edits, `feat/payments` at `c118386f` had **227 status entries**:
41 modified tracked files, 26 tracked deletions and 160 untracked entries
covering 832 untracked files. The initial inventory was reported in chat before
any files were changed. [Full original inventory, including expanded untracked
paths](working-tree-before.txt). No unrelated source, research output, deletion,
credential file or project was staged into the payments commits.

## Proposed working-tree split

Only the Agent worker split was executed. Other entries below are proposals;
their working files remain available for their owners to review and separate.
Shared files require hunk-based splitting against this recorded baseline.

| Destination | Existing work that belongs there |
| --- | --- |
| `codex/crypto-lifecycle` | Crypto strategy `trade_ideas.py`, `bounce_long.py`, `edge_registry.py`; accounting/tracking/lifecycle modules; exchange/market-data/schema/database changes; crypto tests; bot scanner/formatter/BTC-context alert changes; root/backend crypto env settings. Split shared config/main/model/service/test hunks carefully. |
| `codex/forex-lifecycle` | `backend/app/forex/{lifecycle,market_data,models,storage}.py`, Forex architecture tests, TradingView indicator/parity/UX validation. Forex files were not edited by payment work. |
| `codex/agent-conversations` | Existing analysis/conditional-alert engine, conversation/history/eligibility modules; service/tools/scope/Hermes/response-context changes; conversation tests and docs; handler request/response logging. These engine changes were not copied to the worker branch. |
| `codex/agent-background-alerts` — created | The background delivery worker, lifecycle wiring and mandatory Pro check, together with 7 tests. Commit `8409559` initially, rebased onto the reviewed payments branch if noted below. Basic/expired/unlinked/service failures cannot send. |
| `codex/agent-deployment` | Existing Dockerfile, infra stack, deployment README, release-commit logging and polling recovery changes. Do not deploy an unreviewed engine/worker combination. |
| `codex/history-reliability` | Existing `paper_trades.py`, `paperTrades.js`, App auth-loading change, MobileDemo history/error/retry/polling changes and Vite/release asset changes. Split shared database/test hunks from crypto work. |
| Research source branches / restricted artifact store | Experiment scripts, Stage 1–7 research docs/tests and source helpers. Keep raw `analysis_outputs`, `exports`, deliverables and private evidence outside this repository's commits; its security hook blocks those directories. |
| Separate projects/repositories | `wallet_tracker`, portfolio, showcase archives/copies, ecosystem/product-hub projects and other unrelated directories. `.srl` and `tmp/` need owner review; they were not opened, deleted or committed. |

All **26 tracked deletions** are under `analysis_outputs`, covering the old Forex
TA/OOS/stateful reports and crypto MFE/decision/missed-long analyses. None is
confirmed intentional by available repository evidence. They remain uncommitted;
review and preserve required evidence before deciding whether to restore or
remove them in a separate cleanup. This review does not infer deletion intent.

The worker/startup path was removed from the original dirty payments checkout
and is isolated on its own branch. Other edits to Agent main (release logging,
polling behavior) remain uncommitted. A baseline snapshot of modified files was
kept outside Git during the split. The worker branch has no ungated delivery path:
it checks `has_access(chat, 'agent', delivery=True)` immediately before sending.
On a build without the separate conversation engine, it logs that the worker is
disabled. Tests use a provider/store fixture and no live model/bot/network calls.

## Font impact and fix

The previous global `@font-face` registrations changed screens even when their
CSS explicitly named Inter: Chrome could suddenly resolve it to the bundled
font instead of the original platform fallback. Switching the root `--sans`
also affected forms/docs/launch surfaces; loading IBM Plex Mono changed their
monospaced text. The difference is visible in headings, labels, weights and text
widths on Home and Scan, so the global change was reverted.

The audit below checks actual rendered fonts with Chrome's CSS platform-font
API, rather than trusting the declared CSS family. All 32 view families had
custom font glyphs before; all sampled text **outside** the payment/account
regions now uses the original system fonts. Nested dialogs/forms inherit their
view's typography. Docs articles share the Docs renderer; auth verification and
recovery states share the Auth renderer; launch steps share the Launch renderer.
`/`, `/app`, `/mobile-demo` and legacy commerce redirects resolve to those listed
screens rather than adding separate font surfaces.

The bundled files use private `SwiftChart Payment Sans`/`SwiftChart Payment Mono`
aliases inside `.payment-ui` and `.payment-account` only. Checkout, account plan/
Telegram section and admin retain their loaded fonts; the rest of Account and
the app retain the original platform families.

Before/after screenshots use identical isolated app source and mocked data;
only global font registration/root token are reconstructed for the before case.
The requested white navigation fix is held constant to isolate the font effect.
Original pre-global-font controls are also captured. No production data is used.

| Screen | Desktop before / after | Mobile before / after |
| --- | --- | --- |
| Home | [Before](desktop-home-before.png) · [After](desktop-home-after.png) | [Before](mobile-home-before.png) · [After](mobile-home-after.png) |
| Scan | [Before](desktop-scan-before.png) · [After](desktop-scan-after.png) | [Before](mobile-scan-before.png) · [After](mobile-scan-after.png) |

| Screen/view | Before: actual rendered fonts | After: actual rendered fonts |
| --- | --- | --- |
| home | Inter SemiBold | .SF NS |
| home-forex | Inter, Inter SemiBold | .SF NS |
| scan | Inter, Inter SemiBold | .SF NS |
| scan-forex | Inter, Inter SemiBold | .SF NS |
| history | Inter SemiBold | .SF NS |
| account-shell | Inter SemiBold | .SF NS |
| notifications | Inter, Inter SemiBold | .SF NS |
| signal-detail | Inter, Inter SemiBold | .SF NS |
| forex-pair | Inter, Inter SemiBold | .SF NS |
| currency-strength | Inter, Inter SemiBold | .SF NS |
| settings | Inter SemiBold | .SF NS |
| support | Inter SemiBold | .SF NS |
| settings-profile | Inter SemiBold | .SF NS |
| settings-notifications | Inter SemiBold | .SF NS |
| settings-trading | Inter SemiBold | .SF NS |
| settings-appearance | Inter SemiBold | .SF NS |
| settings-security | Inter SemiBold | .SF NS |
| settings-info | Inter, Inter SemiBold | .SF NS |
| support-help | Inter SemiBold | .SF NS |
| support-contact | Inter SemiBold | .SF NS |
| support-bug | Inter SemiBold | .SF NS |
| support-feature | Inter SemiBold | .SF NS |
| support-telegram | Inter, Inter SemiBold | .SF NS |
| support-docs | Inter, Inter SemiBold | .SF NS |
| support-legal | Inter, Inter SemiBold | .SF NS |
| docs | IBM Plex Mono, IBM Plex Mono Medium, Inter, Inter SemiBold | .SF NS, Courier |
| preview | Inter SemiBold | .SF NS |
| launch | IBM Plex Mono, IBM Plex Mono Medium, Inter SemiBold | .SF NS, Courier |
| login | IBM Plex Mono, IBM Plex Mono Medium, Inter SemiBold | .SF NS, Courier |
| signup | IBM Plex Mono, IBM Plex Mono Medium, Inter SemiBold | .SF NS, Courier |
| forgot-password | IBM Plex Mono, IBM Plex Mono Medium, Inter SemiBold | .SF NS, Courier |
| reset-password | IBM Plex Mono, IBM Plex Mono Medium, Inter SemiBold | .SF NS, Courier |

[Full machine-readable font audit](font-audit.json). [Account Telegram screenshots](../screenshots/payments/README.md).

## Other review fixes

- New migration `20261201_telegram_review.sql` limits expired notices to terms
  ending within the last two days, including a strict-boundary test.
- Entitlement/recipient failures fail closed and attempt one admin notice per
  15 minutes via `ADMIN_TELEGRAM_CHAT_ID`. A locked, durable operational timestamp
  coordinates concurrent callers/processes sharing the same temporary directory;
  failed/ambiguous sends are throttled too. Shared `TMPDIR` is needed across
  containers/hosts. Tests cover concurrency, boundary, restart and token redaction.
- Recipient lookup is async HTTP. Existing Forex sync resolvers consume only
  a task-local snapshot supplied by async prefetch; each send rechecks live access.
- Connected account controls have equal widths/heights on one row. Active bottom
  navigation is white. Both are checked in desktop/mobile browser QA.

Payment flag remains off by default. No live database, deployment, real bot
message or model invocation occurs in these checks.


## Validation results

Validated from an isolated checkout of the staged payments source, excluding all
pre-existing dirty source and untracked research:

- Full tracked backend suite: **407 passed**.
- Database: **169 passed** (100 schema/RLS, 45 settlement, 24 Telegram/review).
- Frontend: **60 passed**; builds pass with payments enabled and disabled.
- Browser: **35 checkout/account/admin scenarios passed**, including button
  geometry, white navigation, flag-off behavior and loaded screenshots.
- Font audit: **32 view families passed**, with Home/Scan desktop/mobile
  comparisons and no custom payment-font glyphs outside the allowed scope.
- Separate worker branch: **7 passed** before rebasing onto this review.

Remote CI was updated but not run here; no push/deployment is performed.

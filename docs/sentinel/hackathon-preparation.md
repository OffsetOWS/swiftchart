# Long Tail submission preparation

Official requirements checked on 2 December 2026 against the [Trading & Financial Markets track](https://superteam.fun/earn/listing/long-tail-trading-and-financial-markets-with-coingecko-data/) and [event page](https://superteam.fun/earn/hackathon/long-tail). This is a preparation note; no entry was submitted and no repository visibility changed.

The track requires a working demo/app, public GitHub source, a publicly viewable video up to three minutes, and a README covering setup, a credential-free `.env.example`, CoinGecko usage, Solana usage, two to four screenshots/GIFs, and what was newly built from 1 December for an existing project. Attribution must accompany displayed data. The event build window is 1–15 December. A trading profit claim is not required. Confirm the deadline and full access/eligibility terms again before submission.

Sentinel's new work began on 2 December: Solana pool discovery, conservative qualification/history, CoinGecko data handling, a spot-only adapter to the existing strategy and the native Sentinel navigation/view. Existing SwiftChart engines and the previously completed redesign must be described as pre-existing work. Do not imply they were created for this hackathon.

The qualification results and architecture documents explain actual provider use, canonical Solana mint/pool identity, missing-capitalization handling, historical candles, request budgets and known limits. No fabricated profitability or asset coverage should be added. Current live evidence has no fully qualified asset, so it does not yet support a complete trading-opportunity demonstration.

## Proposed three-minute demonstration

1. Explain the problem and show Home → Scan → center Sentinel navigation in the existing SwiftChart app.
2. Search a Solana mint, compare tier/qualification results, inspect liquidity/volume and explain an actual rejected asset.
3. Show a genuinely qualified asset's chart and existing-strategy long setup only after such a live example exists. Otherwise explicitly demonstrate the hold/exclusion reason rather than displaying a fixture as a real opportunity.
4. Briefly show the provider/universe architecture, observed counts and limitations.

## Still needed

- Completed qualification and release validation, protected staging review and a working public demonstration.
- Two to four approved screenshots from the final deployed demo. Local verification screenshots currently use captured real snapshots; qualified-state browser fixtures are test-only and cannot be presented as live results.
- Recorded video, final README and setup verification by an independent clean run.
- A deliberate public-source boundary. The official public-repository requirement must be met without publishing proprietary SwiftChart strategy code unnecessarily; a documented Sentinel package plus a clear adapter interface may be appropriate, but that package/export has not been prepared or published.
- Final track/deadline/attribution checks and submission by the owner. No social posts, emails or competition messages have been sent.

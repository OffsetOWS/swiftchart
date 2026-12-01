# Checkout and Telegram account screenshots

Local desktop (1440px), mobile (390px), and narrow mobile (320px) captures use
mocked API responses and existing development authentication. No live funds,
production accounts, bot messages, or model calls are involved. Account shots
wait for loaded plan data, bundled fonts, and the app splash to finish.

- [Desktop account](desktop-account.png) · [Mobile account](mobile-account.png)
- [Desktop linking](desktop-account-telegram-link.png) · [Mobile linking](mobile-account-telegram-link.png)
- [Desktop connected](desktop-account-telegram-connected.png) · [Mobile connected](mobile-account-telegram-connected.png)
- [Desktop unlinked](desktop-account-telegram-unlinked.png) · [Mobile unlinked](mobile-account-telegram-unlinked.png)
- [Desktop quote](desktop-quote.png) · [Mobile quote](mobile-quote.png)
- [Desktop admin](desktop-admin.png) · [Mobile admin](mobile-admin.png)

Other images cover plan selection, verification, pending confirmation/retry,
active access, expired quote, needs review, rejected, Pro conflict and session
recovery. QR images encode Base USDC EIP-681 transfers with exact micro-amounts.
Real-phone MetaMask and Coinbase Wallet acceptance remains a pre-launch check in
DEPLOYMENT.md.

[Browser results](results.json)

```bash
node frontend/verification/payments.mjs /tmp/swiftchart-payments-browser/node_modules/playwright/index.mjs docs/screenshots/payments
```

Run local previews on 5188 (payments enabled) and 5189 (disabled) with the existing
`VITE_DEV_AUTH_BYPASS=true` development setting. The verifier intercepts HTTP and
checks both feature-flag states, copy fallback, wallet URI, beneficiary validation,
link creation/refresh/unlink, pending retry, and checkout terminal states.

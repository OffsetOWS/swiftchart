# SwiftChartEA Troubleshooting

## Compile Errors

Check that the file is located at:

```text
MQL5/Experts/SwiftChart/SwiftChartEA.mq5
```

Open it in MetaEditor and compile from there. If MetaEditor reports a missing standard include, confirm this line exists and the MT5 installation is complete:

```mql5
#include <Trade/Trade.mqh>
```

## WebRequest Permissions

Error `4014` means MT5 blocked the HTTP request.

Fix:

1. Open `Tools > Options > Expert Advisors`.
2. Enable `Allow WebRequest for listed URL`.
3. Add the exact backend base URL including protocol, for example `http://127.0.0.1:8000` or `https://swiftchart.example.com`.
4. Restart the EA.

## Invalid API Key

Symptoms:

- `/api/ea/config` fails.
- Experts log shows HTTP `401` or `403`.

Fix:

- Confirm `InpEaApiKey` matches the SwiftChart EA key.
- Confirm there are no leading or trailing spaces.
- Confirm the backend has `EA_API_KEY` configured.

## Network Errors

Symptoms:

- `WebRequest failed`
- no config loaded
- no heartbeat

Fix:

- Confirm MT5 terminal is connected.
- Confirm the backend URL is reachable from the machine running MT5.
- Confirm firewall/VPS security groups allow HTTPS/HTTP to the backend.
- Confirm the backend URL in MT5 WebRequest permissions matches `InpApiBaseUrl`.
- If using local development, use `http://127.0.0.1:8000` as the EA API Base URL and whitelist that exact value in MT5.

## Connected But No Trades

If the Experts tab shows:

```text
Waiting for signals...
```

the EA is connected and idle. This is normal.

The EA polls `/api/ea/pending-signals` continuously, but it opens a trade only after the backend queue contains an approved pending signal. Adaptive polling slows down idle checks, retries backend errors on a shorter interval, and processes a returned pending signal immediately. In normal mode, empty polls are intentionally quiet. In Debug Mode, `No pending signals.` is logged at most once every 60 seconds.

## Symbol Not Found

Symptoms:

- EA reports `Invalid or unavailable broker symbol`.

Fix:

- Open Market Watch.
- Right-click and select `Show All`.
- Confirm the broker symbol matches the SwiftChart signal symbol.
- If broker uses suffixes like `EURUSD.a`, backend symbol mapping must be adjusted before demo testing.

## Trade Disabled

Symptoms:

- EA reports `Symbol trade mode disabled`.
- Broker rejects order.

Fix:

- Confirm the market is open.
- Confirm the symbol is tradeable on the selected account.
- Confirm the account is not read-only/investor mode.

## AutoTrading Disabled

Symptoms:

- EA reports `Auto trading is disabled in EA inputs`.
- MT5 top toolbar Algo Trading button is red/off.

Fix:

- Enable the MT5 toolbar `Algo Trading` button.
- In EA inputs, set `InpEnableAutoTrading=true` only after demo connectivity checks pass.
- Confirm `Allow algorithmic trading` is enabled for the EA.

## Broker Rejection

Symptoms:

- EA reports `failed`.
- Experts log shows broker retcode and description.

Common causes:

- lot size below broker minimum
- insufficient margin
- spread too wide
- stop loss or take profit too close to market
- market closed
- unsupported order filling mode

Fix the broker-side cause, then queue a new test signal.

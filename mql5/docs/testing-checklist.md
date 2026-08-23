# SwiftChartEA Demo Testing Checklist

Run this checklist on a demo account before live use.

## Startup

- [ ] EA compiles with `0 errors, 0 warnings`.
- [ ] EA loads successfully on a chart.
- [ ] Algo Trading is enabled in MT5.
- [ ] `InpEnableAutoTrading` is initially `false`.
- [ ] API base URL is listed under MT5 WebRequest permissions.
- [ ] API key is accepted by `/api/ea/config`.
- [ ] EA prints loaded backend config to the Experts log.

## Backend Connectivity

- [ ] Heartbeat reaches backend every 30 seconds.
- [ ] Backend shows terminal/account heartbeat metadata.
- [ ] EA fetches pending signals from `/api/ea/pending-signals`.
- [ ] Trade updates reach `/api/ea/trade-update`.

## Demo Trade Execution

- [ ] Enable `InpEnableAutoTrading=true` only after connectivity passes.
- [ ] Queue a BUY demo signal with valid `lot_size`.
- [ ] BUY order executes on demo account.
- [ ] Backend receives `executed` update for BUY.
- [ ] Queue a SELL demo signal with valid `lot_size`.
- [ ] SELL order executes on demo account.
- [ ] Backend receives `executed` update for SELL.

## Trade Management

- [ ] Break-even moves SL when trigger is reached.
- [ ] Backend receives `breakeven_moved`.
- [ ] Partial TP closes configured volume at TP1.
- [ ] Backend receives `partially_closed`.
- [ ] Trailing stop advances after break-even.
- [ ] Backend receives `trailing_updated`.
- [ ] Closed trades report `closed`.

## Recovery

- [ ] Restart MT5 while EA is attached.
- [ ] EA reloads successfully.
- [ ] Heartbeat resumes.
- [ ] EA fetches new pending signals after restart.
- [ ] No duplicate order is opened for already executed signal.


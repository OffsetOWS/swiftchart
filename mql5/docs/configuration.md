# SwiftChartEA Configuration

## Inputs

- `API Base URL`
  The SwiftChart backend URL, without a trailing slash. Example: `https://swiftchart.example.com`.

- `EA API Key`
  The per-user EA key from SwiftChart. The EA sends it as `X-SwiftChart-EA-Key`.

- `Poll Interval (seconds)`
  The base/default interval for checking `/api/ea/pending-signals`. SwiftChart can also return adaptive intervals for idle polling, backend-error retries, and active polling.

- `Enable Auto Trading`
  When `false`, the EA will validate and reject incoming signals locally instead of placing broker orders. Use this first.

- `Enable Break-even`
  Moves stop loss to entry plus/minus the configured buffer after the backend-configured progress trigger is reached.

- `Enable Trailing Stop`
  Advances stop loss after break-even is active.

- `Enable Partial TP`
  Closes the backend-configured partial percentage at TP1.

- `Debug Mode`
  Prints extra polling and heartbeat logs to the MT5 Experts tab.

## Adaptive Polling

The EA polls continuously. When connected and idle, it uses `idle_poll_interval_seconds` from `/api/ea/config` and prints `Waiting for signals...` once. Backend errors use `error_retry_interval_seconds`. After a pending signal is returned, the EA processes it immediately and uses `active_poll_interval_seconds` for the next active check. Empty pending-signal responses are quiet in normal mode and throttled in Debug Mode.

## MT5 Terminal Settings

In `Tools > Options > Expert Advisors`:

- Enable algo trading.
- Enable WebRequest for the SwiftChart backend base URL.
- Confirm the terminal is connected to the broker.

## Signal Requirements

The EA expects queued signals to include:

- `trade_id`
- `pair`
- `side`
- `entry`
- `stop_loss`
- `tp1`
- `tp2`, optional
- `lot_size`

If `lot_size` is missing or invalid, the EA reports `rejected` and does not place a trade.

## Production Safety

Use a demo account first. Then enable live trading only after:

- Heartbeats appear in SwiftChart.
- Config loads successfully.
- Pending signals are fetched.
- Local rejection behavior is understood.
- Broker symbol names match SwiftChart symbols.

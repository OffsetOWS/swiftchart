# SwiftChartEA API Mapping

All EA requests include:

```http
X-SwiftChart-EA-Key: <api_key>
```

## GET /api/ea/config

Called during EA initialization.

The EA reads:

- `poll_interval_seconds`
- `idle_poll_interval_seconds`
- `error_retry_interval_seconds`
- `active_poll_interval_seconds`
- `max_signals_per_poll`
- `risk.maximum_spread_pips`
- `risk.break_even_trigger_percent`
- `risk.break_even_buffer_pips`
- `risk.partial_close_percent`
- `risk.trailing_distance_pips`
- `risk.minimum_lot`
- `risk.maximum_lot`

## GET /api/ea/pending-signals

Called continuously using adaptive polling intervals from config.

If no signals are returned, the EA does nothing.

If signals are returned, the backend marks them `executing`, and the EA performs local checks before order placement:

- symbol exists and can be selected
- terminal connected
- trading allowed
- market/symbol trade mode enabled
- tick data available
- spread within config
- broker volume limits
- sufficient margin

## POST /api/ea/trade-update

Used for every lifecycle change:

- `executed`
- `rejected`
- `partially_closed`
- `breakeven_moved`
- `trailing_updated`
- `closed`
- `failed`

Execution payload includes:

```json
{
  "trade_id": "swiftchart-eurusd-h1-001",
  "status": "executed",
  "broker_order_id": "123456",
  "broker_position_id": "123456",
  "executed_price": 1.08452,
  "executed_volume": 0.3,
  "metadata": {
    "symbol": "EURUSD",
    "timestamp": "2026.07.08 18:32:16"
  }
}
```

## POST /api/ea/heartbeat

Sent every 30 seconds.

Payload includes:

- EA version
- MT5 build
- broker
- account number as `client_id`
- balance
- equity
- free margin
- open SwiftChart positions
- terminal connection/trading status

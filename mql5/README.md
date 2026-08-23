# SwiftChartEA

`SwiftChartEA.mq5` is the production-path MetaTrader 5 Expert Advisor for SwiftChart Forex auto-trading.

The EA runs inside the user's MT5 terminal. SwiftChart only validates and queues signals; broker execution happens locally through MetaTrader 5. SwiftChart does not store broker login, broker password, or terminal credentials.

## Files

- `Experts/SwiftChart/SwiftChartEA.mq5` - the Expert Advisor source file.
- `docs/configuration.md` - EA input guide.
- `docs/api-mapping.md` - backend endpoint mapping.
- `docs/compilation.md` - install and compile guide.
- `docs/testing-checklist.md` - demo testing checklist.
- `docs/troubleshooting.md` - common errors and fixes.

## Architecture

```text
SwiftChart Backend
-> Signal Validation Engine
-> Risk Engine
-> Pending Signal Queue
-> SwiftChartEA.mq5
-> User's MT5 Terminal
-> Broker
```

## Quick Install

1. Open MetaTrader 5.
2. Go to `File > Open Data Folder`.
3. Copy `Experts/SwiftChart/SwiftChartEA.mq5` into:

```text
MQL5/Experts/SwiftChart/SwiftChartEA.mq5
```

4. Open MetaEditor.
5. Compile `SwiftChartEA.mq5`.
6. In MT5, open `Tools > Options > Expert Advisors`.
7. Enable `Allow WebRequest for listed URL`.
8. Add the SwiftChart backend base URL, for example:

```text
https://swiftchart.example.com
```

9. Attach `SwiftChartEA` to a chart.
10. Enter the EA API key issued by SwiftChart.

Start with `Enable Auto Trading = false` to verify heartbeat, config loading, and signal polling before allowing live execution.

## Normal Idle Behavior

The EA polls SwiftChart continuously at the configured interval. This is expected and should stay enabled.

After a successful config load, the Experts tab prints:

```text
Waiting for signals...
```

That means the EA is connected and idle. Continuous polling is normal: the EA keeps checking SwiftChart for approved pending signals, but it will open a trade only when the backend queue contains one. Adaptive polling reduces unnecessary requests while staying responsive: idle checks use a slower interval, backend errors retry on a short interval, and new pending signals are processed immediately. In normal mode, the EA does not print a message on every empty poll. In Debug Mode, empty-poll and heartbeat logs are throttled so the Experts tab stays readable.

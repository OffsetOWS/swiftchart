# SwiftChartEA Installation Guide

Follow these steps for a clean demo-account installation.

## 1. Open MetaTrader 5

Launch MetaTrader 5 and log in to the broker demo account that will be used for testing.

## 2. Open MetaEditor

In MetaTrader 5, click:

```text
Tools > MetaQuotes Language Editor
```

or press `F4`.

## 3. Copy The EA Source

In MetaTrader 5, click:

```text
File > Open Data Folder
```

Open:

```text
MQL5/Experts/
```

Create this folder if it does not already exist:

```text
SwiftChart
```

Copy the source file to:

```text
MQL5/Experts/SwiftChart/SwiftChartEA.mq5
```

## 4. Compile

In MetaEditor:

1. Open `MQL5/Experts/SwiftChart/SwiftChartEA.mq5`.
2. Click `Compile`.
3. Confirm the Toolbox shows `0 errors, 0 warnings`.

## 5. Attach EA To A Chart

Return to MetaTrader 5.

1. Open a liquid Forex chart, such as `EURUSD`.
2. In Navigator, expand `Expert Advisors`.
3. Drag `SwiftChartEA` onto the chart.

## 6. Enable Algo Trading

Enable algo trading in both places:

1. Main MT5 toolbar: `Algo Trading` button must be enabled.
2. EA settings dialog: allow algorithmic trading for this EA.

## 7. Configure API URL And EA API Key

In the EA inputs:

- `InpApiBaseUrl`: SwiftChart backend URL, for example `https://swiftchart.example.com`.
- `InpEaApiKey`: EA API key from SwiftChart.
- `InpEnableAutoTrading`: keep `false` for the first connection test.

## 8. Allow WebRequest

In MT5:

```text
Tools > Options > Expert Advisors
```

Enable:

```text
Allow WebRequest for listed URL
```

Add the same backend base URL used in `InpApiBaseUrl`.

## 9. Verify Backend Connection

Open the `Experts` tab and confirm:

- SwiftChartEA starts.
- `/api/ea/config` loads successfully.
- Heartbeat logs appear every 30 seconds.
- No invalid API key or WebRequest permission errors appear.


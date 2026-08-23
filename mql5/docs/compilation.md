# Compiling SwiftChartEA

## Install Source

Copy:

```text
mql5/Experts/SwiftChart/SwiftChartEA.mq5
```

to the MT5 data folder:

```text
MQL5/Experts/SwiftChart/SwiftChartEA.mq5
```

Open MT5, then choose:

```text
File > Open Data Folder
```

to find the correct `MQL5` directory.

## Compile

1. Open MetaEditor.
2. Open `MQL5/Experts/SwiftChart/SwiftChartEA.mq5`.
3. Click `Compile`.
4. Confirm there are no errors.

Warnings should be reviewed before live use.

## Required MT5 Setup

In MT5:

```text
Tools > Options > Expert Advisors
```

Enable:

- `Allow algorithmic trading`
- `Allow WebRequest for listed URL`

Add the SwiftChart API base URL exactly as configured in the EA input.

## First Run Checklist

1. Attach EA to a liquid Forex symbol chart.
2. Set `Enable Auto Trading = false`.
3. Confirm `/api/ea/config` loads in the Experts log.
4. Confirm heartbeat appears in SwiftChart.
5. Queue a test signal.
6. Confirm the EA fetches it and reports local rejection or execution state.
7. Enable auto trading only after demo validation.

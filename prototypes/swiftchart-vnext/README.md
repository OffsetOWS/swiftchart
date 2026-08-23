# SwiftChart vNext — isolated design prototype

This is a standalone, mocked prototype. It does not import production components, call SwiftChart APIs, mutate user data, or execute trades.

## Run

```bash
python3 -m http.server 4174 -d prototypes/swiftchart-vnext
```

Open `http://127.0.0.1:4174/?v=1`.

The picker switches among three complete design directions:

1. **Signal First** — the next trading decision leads.
2. **Market Brief** — market context leads.
3. **Command Deck** — compact scan density leads.

Use number keys `1–3`, arrow keys, or the picker. Press `R` to replay state entrances.

## Safety

- All data is local fixture data.
- Scan, save, notification, and authentication interactions are mocked.
- “Take trade” records no trade and shows a prototype-only confirmation.
- Production routes, components, contracts, and styles are unchanged.

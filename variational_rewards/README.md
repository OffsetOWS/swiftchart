# Variational Trader Rewards matcher

This proof of concept collects masked Variational Trader Rewards entries, matches
them against address-bearing public trader leaderboards, and enriches unique
wallet candidates from explicit public identity records.

It never treats a partial address as proof of identity:

- `full_wallet` is populated only when exactly one collected public trader
  address matches both the visible prefix and suffix.
- `x_handle` is populated only from an explicit public wallet-to-X link. The
  enrichment pass checks ENS text records, Farcaster custody and signed profile
  data, Lens wallet-controlled profiles, and reviewed public claims.
- Ambiguous masks keep `full_wallet` empty and list the conflicting candidates in
  `evidence`.

## Run the top-100 proof of concept

```bash
python3 -m pip install -r variational_rewards/requirements.txt
python3 variational_rewards/identify_rewards.py \
  --limit 100 \
  --variational-input variational_rewards/data/variational_top100_raw.json \
  --hyperliquid-official-input /path/to/hyperliquid-leaderboard.json

python3 variational_rewards/enrich_identities.py
```

The explicit input option is used in this workspace because Cloudflare challenges
plain requests to Variational's API. The checked-in input was captured from the
public Trader Rewards UI. Outside the challenged environment, omit
`--variational-input`; the script calls the requested API and paginates by
`limit`, `offset`, `order_by=rank`, and `order=asc`.

To prepare for the full 10,000-row run:

```bash
python3 variational_rewards/identify_rewards.py --limit 10000
```

If Cloudflare blocks that run, export the public leaderboard JSON from a browser
session and pass it using `--variational-input`. The script fails closed rather
than attempting to bypass the challenge.

## Public sources

- Variational Trader Rewards UI/API
- HyperStats public Hyperliquid leaderboard/API
- Official Hyperliquid public leaderboard dataset
- EGOLDS public Hyperliquid leaderboard
- Beacon public Hyperliquid leaderboard
- LabelYX public Hyperliquid leaderboard
- HyprPulse public Hyperliquid trader page
- ENSData forward-verified names and text records
- Farcaster public Hub custody registry and signed user data
- Lens public GraphQL wallet-owned/managed profiles
- Indexed public pages/posts, used only for discovery until an explicit claim is
  reviewed and supplied through `--public-claims-input`

Identity classifications are conservative:

- `CONFIRMED`: a cryptographic or owner-controlled profile binding explicitly
  links the wallet and X handle.
- `HIGH`: the X account itself explicitly claims the full wallet, but without a
  cryptographic signature.
- `POSSIBLE`: a reviewed public profile/data page explicitly links both, without
  owner-controlled proof.
- `UNMATCHED`: no qualifying wallet-to-X evidence was found. A mask-only wallet
  match or a post that merely mentions an address remains `UNMATCHED`.

The output schema is exactly:

```text
rank | masked_wallet | full_wallet | x_handle | confidence | evidence
```

The POC also includes a portable, self-contained HTML report generated from the
reviewed CSV and summary JSON. Rebuild its canonical input with:

```bash
python3 variational_rewards/build_report_artifact.py
```

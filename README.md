# Aave V4 on Avalanche: Growth, Concentration and Risk

How much of Aave V4's growth on Avalanche is broad adoption, and how much is a few large positions?

Live: https://ali3n110.github.io/avalanche-aave-v4-dashboard/

A static page and a Python pipeline with no third-party packages. A GitHub Action refreshes the data once a day, with a second try a few hours later, and publishes only if every required check passes.

## What it shows

| Section | Content |
|---|---|
| Overview | The answer for the last 90 days, KPIs with 7 and 30 day changes, four findings written from the data |
| Who drives it | Deposits and debt split into largest borrower, next largest supplier, protocol contracts, everyone else |
| Growth | Deposits and borrows in USD (also at fixed prices), by asset, by spoke, and in tokens |
| Concentration | Share of the top 1, 5 and 10 addresses over time and per reserve, and the 15 largest positions |
| USDe loop | USDe supply, the share held by Aave V4, and what is borrowed in the Ethena Ecosystem spoke |
| Caps | Use against supply and borrow caps, their history, and recent changes with transaction links |
| Risk | Health factors, liquidity left, and three price scenarios with the oracle assumption stated |
| Rates, Activity, Context | Base rates and incentives apart, daily volumes and users, V3 against V4, Ethena Pay |

## Sources

| Data | Source | Second path |
|---|---|---|
| Deposits, debt, liquidity, by asset and spoke | Core Hub contract at the last block of each UTC day | Aave V4 API |
| Every user's position | All supply, withdraw, borrow, repay, liquidation and share transfer events (Routescan), replayed | `getUserPosition` and reserve totals from the contracts |
| Debt and health factor per account | Spoke contracts at the last block of each day | Recomputed from assets, prices and collateral factors |
| Prices | Aave's own oracle at the same block | none needed: this is the price the protocol uses |
| Caps | `UpdateSpokeConfig` events | Live configuration |
| Base rates | Computed from hub state | Aave V4 API |
| Incentives | Aave V4 API | single source |
| USDe supply | USDe token contract | DefiLlama (lags, logged only) |
| Stablecoin total, Ethena Pay | DefiLlama | single source |
| Aave V3 | V3 contracts | Aave V3 API (live, logged only) |

Contracts: Core Hub `0xd07369fAE4A5BB13c9Ce446B052c7867B1AbDf6e`. Assets, spokes, reserves and oracles are discovered from the hub on every run.

## Definitions

- **Day.** A UTC day. All numbers of a day are read at its last block. The unfinished day is left out. No value is interpolated.
- **Deposits** are gross. Supplying, borrowing and supplying again counts the same capital more than once, so deposits are not net new money.
- **Tokenized deposits** enter through ERC-4626 share tokens (Wrapped Aave Core). Aave's spoke list leaves them out; they are part of the hub total.
- **Largest borrower** is the address with the most debt on the last finished day. **Next largest supplier** is the address with the most deposits after it, protocol contracts excluded. Both are found again on every run and followed back in time.
- **Protocol contracts** are the GHO USAT GSM and the hub's fee receiver, each with a public source in `scripts/monitor/config.py`.
- **Active position:** an address with at least $1 supplied or borrowed.
- **Headline wording:** "not broad growth so far" when everyone else brought less than 10% of a 90 day increase, "partly" from 10% to 50%, "mostly" above 50%.

## Validation

The run fails, and the last good data stays live, if any of these does not hold:

- every day since launch is present and was read within two minutes of its end
- the sum of all spokes equals the hub for every asset on every day
- shares of all users, rebuilt from events, equal each reserve's total shares on every day, exactly
- every open position rebuilt from events equals the contract, exactly
- the debt of all users equals each reserve's total debt on every day
- hub and spoke totals match the Aave API within 1%
- recomputed health factors match the contract within 0.1%
- caps rebuilt from events match the live configuration
- base supply rates match the Aave API within 0.1 percentage points
- no negative values, and no 10x jump in totals within the last 30 days

Results are in `data/validation.json` and `data/health.json`. When a refresh fails, the page shows that its data is stale.

`python scripts/verify_headlines.py [live URL]` compares the KPIs with fresh direct queries through separate code.

## Limits

- Wallet owners are unknown, and no claim is made about them. An address is not a person.
- End-of-day readings can miss moves within a day.
- The public Avalanche RPC limits heavy use. A long limit ends the run, and the next run resumes from the cache.
- A low health factor describes a position. It does not mean a liquidation is coming.
- Price scenarios are simple what-ifs. They ignore liquidity, liquidation bonuses and reactions by users.
- Aave V4 reads USDe with a capped USDT/USD feed. The USDe scenario on the page is hypothetical and labelled so.
- DefiLlama is not used to check V4 totals: its V4 adapter leaves out the two largest wallets and does not count borrows.

## Run it

```
python scripts/build_data.py          # fetch what is new, validate, publish to data/
python -m unittest discover -s tests  # unit tests and page/data contract
python scripts/check_render.py        # draws every chart in headless Chrome or Edge
python -m http.server                 # then open http://localhost:8000
```

`data/cache` holds the event archive and one record per finished day, so a daily run only fetches the new day. Deleting it triggers a full rebuild from the chain.

Built by [Ali3N](https://x.com/0x_Ali3N). Not affiliated with Aave or Ethena. Not financial advice. MIT license.

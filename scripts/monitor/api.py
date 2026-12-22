"""Second sources: Aave's public GraphQL APIs and DefiLlama. Text fields are treated as data and never published as prose."""
import os

from . import config as K, series as S
from .chain import load, save
from .net import gql, http_json

HUB_Q = '{hubInput:{address:"%s",chainId:43114}}' % K.HUB


def hub_history():
    """Hub deposits, borrows and liquidity in USD. A sample dated D is the state at the end of D."""
    r = gql(K.AAVE_V4, "query{hubSummaryHistory(request:{query:%s,currency:USD,window:LAST_THREE_MONTHS}){date deposits{value} borrows{value} availableLiquidity{value}}}" % HUB_Q)["hubSummaryHistory"]
    return {k: {x["date"][:10]: float(x[k]["value"]) for x in r} for k in ("deposits", "borrows", "availableLiquidity")}


def spoke_history(address):
    r = gql(K.AAVE_V4, 'query{spokeSummaryHistory(request:{query:{spokeInput:{address:"%s",chainId:43114}},currency:USD,window:LAST_THREE_MONTHS}){date deposits{value} borrows{value}}}' % address)["spokeSummaryHistory"]
    return {k: {x["date"][:10]: float(x[k]["value"]) for x in r} for k in ("deposits", "borrows")}


def hub_assets():
    r = gql(K.AAVE_V4, "query{hubAssets(request:{query:{chainIds:[43114]},orderBy:{assetName:ASC}}){id onchainAssetId hub{address}}}")["hubAssets"]
    return {int(a["onchainAssetId"]): a["id"] for a in r if a["hub"]["address"].lower() == K.HUB}


def apy(asset_id, field, extra=""):
    r = gql(K.AAVE_V4, 'query{%s(request:{hubAsset:"%s",window:LAST_SIX_MONTHS%s}){date avgRate{normalized}}}' % (field, asset_id, extra))[field]
    return {x["date"][:10]: float(x["avgRate"]["normalized"]) for x in r}


def rates(cache, ids, lcd):
    """API supply APY without and with incentives, and borrow APY after incentives, in percent.
    The API only serves six months, so finished days are kept in data/cache/api_rates.json."""
    path = os.path.join(cache, "api_rates.json")
    keep = load(path, {})
    for i, aid in ids.items():
        m = keep.setdefault(str(i), {"supply": {}, "supply_rewards": {}, "borrow_net": {}})
        for k, f, e in (("supply", "supplyApyHistory", ",includeRewards:false"), ("supply_rewards", "supplyApyHistory", ",includeRewards:true"), ("borrow_net", "borrowApyHistory", "")):
            new = {d: round(v, 6) for d, v in apy(aid, f, e).items() if K.START <= d <= lcd}
            recent = S.add_days(lcd, -7)
            m[k].update({d: v for d, v in new.items() if d not in m[k] or d >= recent})
            m[k] = dict(sorted(m[k].items()))
    save(path, keep)
    return keep


def account(user):
    """Live health factor and totals of one address per spoke, for the largest-position cross-check."""
    r = gql(K.AAVE_V4, 'query{userPositions(request:{user:"%s",filter:{chainIds:[43114]},orderBy:{balance:DESC}}){spoke{address} healthFactor{current} totalSupplied(currency:USD){current{value}} totalDebt(currency:USD){current{value}}}}' % user)["userPositions"]
    return {x["spoke"]["address"].lower(): {"hf": float(x["healthFactor"]["current"] or 0), "supplied": float(x["totalSupplied"]["current"]["value"]),
                                             "debt": float(x["totalDebt"]["current"]["value"])} for x in r}


def v3_market():
    m = gql(K.AAVE_V3, 'query{market(request:{address:"%s",chainId:43114}){totalMarketSize reserves{borrowInfo{total{usd}}}}}' % K.V3_POOL)["market"]
    return float(m["totalMarketSize"]), sum(float(r["borrowInfo"]["total"]["usd"]) for r in m["reserves"] if r["borrowInfo"])


# ---------------------------------------------------------------- DefiLlama
def _stable(url, key):
    return {S.utc_day(int(x["date"])): float(sum(x[key].values())) for x in http_json(url)}


def stablecoins():
    """All stablecoins on Avalanche and USDe on Avalanche, as DefiLlama counts them (USD)."""
    base = "https://stablecoins.llama.fi/"
    usde = next(p["id"] for p in http_json(base + "stablecoins?includePrices=false")["peggedAssets"] if p["symbol"] == "USDe")
    return (_stable(base + "stablecoincharts/Avalanche", "totalCirculatingUSD"),
            _stable(f"{base}stablecoincharts/Avalanche?stablecoin={usde}", "totalCirculatingUSD"))


def ethena_pay():
    c = http_json("https://api.llama.fi/protocol/ethena-pay")["chainTvls"]
    t = c["Avalanche"]["tvl"]
    out = {}
    for x in t:                                               # the last point can be an intraday value: later rows win, today is cut by the caller
        out[S.utc_day(int(x["date"]))] = float(x["totalLiquidityUSD"])
    return out

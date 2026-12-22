#!/usr/bin/env python3
"""Compare every KPI with a fresh direct query, by a path that shares no code with scripts/monitor.

Contract column: single eth_call requests at the published block (no Multicall, own decoding).
API column: Aave's GraphQL API for the same day (its daily sample is the end of the day).
Usage: python scripts/verify_headlines.py [URL of the live site]   (default: the local data folder)
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RPC, GQL = "https://api.avax.network/ext/bc/C/rpc", "https://api.v4.aave.com/graphql"
HUB = "0xd07369fae4a5bb13c9ce446b052c7867b1abdf6e"
MAIN, ETHENA, AVAX = "0x435272ceff93a1e657e8abfdf0a13e95900a3a56", "0xaf22446124e566e54845f65b722e4dcbf12b650a", "0x3b517594277c67307cf2d7cbe6fe1d4399b68c41"
OR_MAIN, OR_ETH, OR_AVAX = "0x84b50b131a82da689c0205c00d603c1c92a5f8a4", "0xc918cc59e268000e93f63c5afff3e3cef98c6e97", "0xb2216b2b2dc77e027afeaaaf965e323012757fa0"
USDE = "0x5d3a1ff2b6bab83b63cd9ad0787074081a52ef34"
# asset id: (symbol, decimals, oracle, reserve id on that oracle)
ASSETS = {0: ("WAVAX", 18, OR_MAIN, 0), 1: ("BTC.b", 8, OR_MAIN, 1), 2: ("USDC", 6, OR_MAIN, 2), 3: ("USDT", 6, OR_MAIN, 3), 4: ("WETH.e", 18, OR_MAIN, 4),
          5: ("EURC", 6, OR_MAIN, 5), 6: ("sAVAX", 18, OR_AVAX, 0), 7: ("USDe", 18, OR_ETH, 0), 8: ("USAT", 6, OR_MAIN, 6)}
RES = {MAIN: [0, 1, 2, 3, 4, 5, 8], ETHENA: [7, 3, 2, 8]}


def post(url, body, tries=7):
    for i in range(tries):
        try:
            q = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json", "User-Agent": "Mozilla/5.0 (compatible; verify/1.0)"})
            with urllib.request.urlopen(q, timeout=25) as r:
                j = json.loads(r.read())
            if "error" not in j and not j.get("errors"):
                return j
            last = j
        except urllib.error.HTTPError as e:
            wait = e.headers.get("Retry-After", "")
            if e.code == 429 and wait.isdigit() and int(wait) > 60:
                raise SystemExit(f"{url}: rate limited, the server asks to wait {wait} s") from None
            last = e
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(1 + 2 * i)
    raise SystemExit(f"{url}: {str(last)[:200]}")


def call(to, selector, *args, block, word=0):
    d = "0x" + selector + "".join((f"{a:x}" if isinstance(a, int) else a[2:]).rjust(64, "0") for a in args)
    r = post(RPC, {"jsonrpc": "2.0", "id": 1, "method": "eth_call", "params": [{"to": to, "data": d}, hex(block)]})["result"]
    return int(r[2 + 64 * word:66 + 64 * word], 16)


def selectors():
    """Function selectors, hashed by the node itself (web3_sha3)."""
    sigs = {"added": "getAddedAssets(uint256)", "owed": "getAssetTotalOwed(uint256)", "liq": "getAssetLiquidity(uint256)", "price": "getReservePrice(uint256)",
            "sup": "getUserSuppliedAssets(uint256,address)", "debt": "getUserTotalDebt(uint256,address)", "count": "getAssetCount()"}
    return {k: post(RPC, {"jsonrpc": "2.0", "id": 1, "method": "web3_sha3", "params": ["0x" + s.encode().hex()]})["result"][2:10] for k, s in sigs.items()}


def main():
    base = sys.argv[1].rstrip("/") + "/" if len(sys.argv) > 1 else None

    def data(n):
        if base:
            with urllib.request.urlopen(f"{base}data/{n}.json?t={int(time.time())}", timeout=30) as r:
                return json.loads(r.read())
        with open(os.path.join(ROOT, "data", n + ".json"), encoding="utf-8") as f:
            return json.load(f)
    o, m, conc = data("overview"), data("meta"), data("concentration")
    k, b, day, a = o["kpis"], m["block"], m["last_complete_day"], o["a"]
    S = selectors()
    if call(HUB, S["count"], block=b) != len(ASSETS):
        raise SystemExit("the hub has a new asset: add it to ASSETS in this script")
    px = {i: call(x[2], S["price"], x[3], block=b) / 1e8 for i, x in ASSETS.items()}
    tot = {f: sum(call(HUB, S[f], i, block=b) / 10 ** x[1] * px[i] for i, x in ASSETS.items()) for f in ("added", "owed", "liq")}
    mine = {f: sum(call(s, S[f], r, a, block=b) / 10 ** ASSETS[i][1] * px[i] for s, ids in RES.items() for r, i in enumerate(ids)) for f in ("sup", "debt")}
    supply, held = call(USDE, "18160ddd", block=b), call(USDE, "70a08231", HUB, block=b)
    q = 'query{hubSummaryHistory(request:{query:{hubInput:{address:"%s",chainId:43114}},currency:USD,window:LAST_THREE_MONTHS}){date deposits{value} borrows{value} availableLiquidity{value}}}' % HUB
    h = {x["date"][:10]: x for x in post(GQL, {"query": q})["data"]["hubSummaryHistory"]}[day]
    api = {f: float(h[f]["value"]) for f in ("deposits", "borrows", "availableLiquidity")}
    rows = [("Deposits (USD)", k["deposits"]["value"], tot["added"], api["deposits"]), ("Borrows (USD)", k["borrows"]["value"], tot["owed"], api["borrows"]),
            ("Utilization (%)", k["utilization"]["value"], tot["owed"] / tot["added"] * 100, api["borrows"] / api["deposits"] * 100),
            ("Available liquidity (USD)", k["liquidity"]["value"], tot["liq"], api["availableLiquidity"]),
            ("Largest wallet's share of deposits (%)", k["largest_deposit_share"]["value"], mine["sup"] / tot["added"] * 100, None),
            ("Largest wallet's share of debt (%)", k["largest_debt_share"]["value"], mine["debt"] / tot["owed"] * 100, None),
            ("USDe held in Aave V4 (%)", k["usde_share"]["value"], held / supply * 100, None)]
    print(f"{'live site' if base else 'local data'}, day {day}, block {b}\n{'KPI':42}{'page':>18}{'contract':>18}{'Aave API':>18}  largest diff")
    bad = 0
    for n, p, c, x in rows:
        d = max(abs(p / v - 1) * 100 for v in (c, x) if v is not None)
        bad += d > 0.1
        print(f"{n:42}{p:>18,.4f}{c:>18,.4f}{x if x is None else format(x, ',.4f')!s:>18}  {d:.5f}% {'OK' if d <= 0.1 else 'MISMATCH'}")
    print(f"{'Active positions':42}{k['active']['value']:>18,.0f}   same as the last point of the daily series: {conc['active'][-1] == k['active']['value']}"
          "\n(active positions need the full event replay; build_data.py proves that replay against every reserve and every open position)")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()

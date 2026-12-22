"""Everything read straight from the contracts: which assets and spokes exist, and their state at the end of each UTC day.

The end of day D is the last block with a timestamp before D+1 00:00 UTC. Every number of a day is read at that one block.
"""
import json
import os
from concurrent.futures import ThreadPoolExecutor

from . import config as K, series as S
from .evm import addr, enc, last_block_before, block_ts, multicall, text, u


def load(path, default):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, separators=(",", ":"))
    os.replace(path + ".tmp", path)


# ---------------------------------------------------------------- which assets, spokes and reserves exist
def discover(cache, block):
    """Assets, spokes and reserves configured on the hub at `block`. Spoke order is append-only: event files use the index."""
    path = os.path.join(cache, "registry.json")
    old = load(path, {"spokes": []})
    n = u(multicall([(K.HUB, enc("getAssetCount()"))], block)[0])
    r = multicall([c for i in range(n) for c in ((K.HUB, enc("getAssetUnderlyingAndDecimals(uint256)", i)), (K.HUB, enc("getSpokeCount(uint256)", i)))], block)
    assets = [{"id": i, "token": addr(r[2 * i]), "decimals": u(r[2 * i], 1), "spokes": u(r[2 * i + 1])} for i in range(n)]
    for a, h in zip(assets, multicall([(a["token"], enc("symbol()")) for a in assets], block)):
        a["symbol"] = K.SYMBOLS.get(text(h), text(h))
    q = [(a["id"], k) for a in assets for k in range(a["spokes"])]
    pairs = [[i, addr(h)] for (i, _), h in zip(q, multicall([(K.HUB, enc("getSpokeAddress(uint256,uint256)", i, k)) for i, k in q], block))]
    spokes = list(old["spokes"])
    known = {s["address"] for s in spokes}
    new = sorted({a for _, a in pairs} - known)
    r = multicall([c for a in new for c in ((a, enc("getReserveCount()")), (a, enc("totalSupply()")), (a, enc("name()")))], block)
    for j, a in enumerate(new):
        kind = "lending" if u(r[3 * j]) is not None else "tokenization" if u(r[3 * j + 1]) is not None else "other"
        name = K.LENDING_SPOKES.get(a) or (K.PROTOCOL.get(a) or {}).get("name") or text(r[3 * j + 2]) or f"Spoke {a[:8]}"
        s = {"address": a, "kind": kind, "name": name}
        if kind == "tokenization":
            s["asset"] = next(i for i, b in pairs if b == a)
        spokes.append(s)
    lend = [s for s in spokes if s["kind"] == "lending"]
    r = multicall([c for s in lend for c in ((s["address"], enc("getReserveCount()")), (s["address"], enc("ORACLE()")))], block)
    reserves = []
    for j, s in enumerate(lend):
        s["oracle"] = addr(r[2 * j + 1])
        reserves += [{"spoke": s["address"], "rid": i} for i in range(u(r[2 * j]))]
    for x, h in zip(reserves, multicall([(x["spoke"], enc("getReserve(uint256)", x["rid"])) for x in reserves], block)):
        x["asset"] = u(h, 2)
    # V3 reserves are kept once seen, so a reserve removed later still counts on the days it existed
    v3 = v3_tokens(block)
    v3 += [x for x in old.get("v3", []) if x[0] not in {y[0] for y in v3}]
    reg = {"block": block, "assets": assets, "spokes": spokes, "pairs": pairs, "reserves": reserves, "v3": v3}
    save(path, reg)
    return reg


# ---------------------------------------------------------------- one record per finished UTC day
HUB_FIELDS = ("getAddedAssets(uint256)", "getAssetTotalOwed(uint256)", "getAssetLiquidity(uint256)", "getAssetDrawnRate(uint256)",
              "getAssetDrawnShares(uint256)", "getAssetPremiumData(uint256)", "getAssetDrawnIndex(uint256)")


def day_state(d, reg):
    end = S.day_start_ts(S.add_days(d, 1))
    b = last_block_before(end)
    oracle = {s["address"]: s.get("oracle") for s in reg["spokes"]}
    toks = [s for s in reg["spokes"] if s["kind"] == "tokenization"]
    calls = [(K.HUB, enc(f, a["id"])) for a in reg["assets"] for f in HUB_FIELDS]
    calls += [(K.HUB, enc("getAssetConfig(uint256)", a["id"])) for a in reg["assets"]]
    n1 = len(calls)
    calls += [(K.HUB, enc(f, i, s)) for i, s in reg["pairs"] for f in ("getSpokeAddedAssets(uint256,address)", "getSpokeTotalOwed(uint256,address)")]
    n2 = len(calls)
    for x in reg["reserves"]:
        calls += [(x["spoke"], enc(f, x["rid"])) for f in ("getReserveSuppliedAssets(uint256)", "getReserveSuppliedShares(uint256)", "getReserveTotalDebt(uint256)")]
        calls.append((oracle[x["spoke"]], enc("getReservePrice(uint256)", x["rid"])))
    n3 = len(calls)
    calls += [(s["address"], enc(f)) for s in toks for f in ("totalSupply()", "totalAssets()")]
    n4 = len(calls)
    calls += [(K.USDE, enc("totalSupply()")), (K.USDE, enc("balanceOf(address)", K.HUB))]
    n5 = len(calls)
    calls += [c for x, at, vd, _ in reg["v3"] for c in ((K.V3_ORACLE, enc("getAssetPrice(address)", x)), (at, enc("totalSupply()")), (vd, enc("totalSupply()")))]
    r = multicall(calls, b, chunk=400)
    v = [u(x) or 0 for x in r]
    m, na = len(HUB_FIELDS), len(reg["assets"])
    rec = {"d": d, "block": b, "ts": block_ts(b), "hub": {}, "spk": {}, "res": {}, "px": {}, "tok": {}, "usde": v[n4:n4 + 2]}
    for j, a in enumerate(reg["assets"]):
        rec["hub"][str(a["id"])] = v[m * j:m * j + m] + [u(r[m * na + j], 1) or 0]          # last item: protocol fee in bps
    for j, (i, s) in enumerate(reg["pairs"]):
        if v[n1 + 2 * j] or v[n1 + 2 * j + 1]:
            rec["spk"][f"{i}|{s}"] = v[n1 + 2 * j:n1 + 2 * j + 2]
    for j, x in enumerate(reg["reserves"]):
        a, sh, debt, px = v[n2 + 4 * j:n2 + 4 * j + 4]
        if a or sh or debt:
            rec["res"][f"{x['spoke']}|{x['rid']}"] = [a, sh, debt]
        if px:
            rec["px"].setdefault(str(x["asset"]), px)
    for j, s in enumerate(toks):
        if v[n3 + 2 * j]:
            rec["tok"][s["address"]] = v[n3 + 2 * j:n3 + 2 * j + 2]
    # Aave V3: USD value of all aTokens and all variable debt tokens at the V3 oracle's prices
    rec["v3"] = [round(sum(v[n5 + 3 * j] / 1e8 * v[n5 + 3 * j + k] / 10 ** x[3] for j, x in enumerate(reg["v3"])), 2) for k in (1, 2)]
    return rec


def v3_tokens(block):
    """Aave V3 reserves on Avalanche: [underlying, aToken, variable debt token, decimals]."""
    h = multicall([(K.V3_POOL, enc("getReservesList()"))], block)[0]
    t = [addr(h, 2 + i) for i in range(u(h, 1))]
    q = multicall([c for x in t for c in ((K.V3_POOL, enc("getReserveData(address)", x)), (x, enc("decimals()")))], block)
    return [[x, addr(q[2 * i], 8), addr(q[2 * i], 10), u(q[2 * i + 1])] for i, x in enumerate(t)]


class DayFile:
    """One JSON line per day, one file per month, so a daily run rewrites only the current month."""

    def __init__(self, folder):
        self.folder, self.rows = folder, {}
        os.makedirs(folder, exist_ok=True)
        for f in sorted(os.listdir(folder)):
            if f.endswith(".jsonl"):
                with open(os.path.join(folder, f), encoding="utf-8") as fh:
                    for line in fh:
                        r = json.loads(line)
                        self.rows[r["d"]] = r

    def put(self, recs):
        months = set()
        for r in recs:
            self.rows[r["d"]] = r
            months.add(r["d"][:7])
        for m in months:
            p = os.path.join(self.folder, m + ".jsonl")
            with open(p + ".tmp", "w", encoding="utf-8", newline="\n") as f:
                for d in sorted(x for x in self.rows if x[:7] == m):
                    f.write(json.dumps(self.rows[d], separators=(",", ":")) + "\n")
            os.replace(p + ".tmp", p)

    def fill(self, days, fn, workers=1, batch=4, log=print):
        """Compute the missing days in parallel, saving after every batch so an interrupted backfill resumes."""
        need = [d for d in days if d not in self.rows]
        for i in range(0, len(need), batch):
            with ThreadPoolExecutor(workers) as ex:
                self.put(list(ex.map(fn, need[i:i + batch])))
            log(f"  {os.path.basename(self.folder)}: {min(i + batch, len(need))}/{len(need)} days")
        return self.rows


# ---------------------------------------------------------------- accounts with debt at the end of a day
def accounts_state(d, block, debtors):
    """debtors: {(spoke index, spoke address, user index, user address): [reserve ids]} -> exact debts and health factors."""
    keys, calls = sorted(debtors), []
    for k in keys:
        calls.append((k[1], enc("getUserAccountData(address)", k[3])))
        calls += [(k[1], enc("getUserTotalDebt(uint256,address)", i, k[3])) for i in debtors[k]]
    r, j, out = multicall(calls, block, chunk=200) if calls else [], 0, []
    for k in keys:
        hf = u(r[j], 2)
        debts = [[i, u(r[j + 1 + n])] for n, i in enumerate(debtors[k])]
        j += 1 + len(debts)
        if hf is None or any(x[1] is None for x in debts):
            raise RuntimeError(f"{d}: account read failed for {k[3]}")
        out.append([k[0], k[2], round(hf / 1e18, 6) if hf < 2 ** 200 else None, debts])
    return {"d": d, "acc": out}


def positions_now(block, reg, holders):
    """Full detail for one block. holders: {(spoke address, reserve id): [user addresses]} from the event replay."""
    q = [(s, i, x) for (s, i), us in sorted(holders.items()) for x in us]
    r = multicall([c for s, i, x in q for c in ((s, enc("getUserPosition(uint256,address)", i, x)), (s, enc("getUserSuppliedAssets(uint256,address)", i, x)),
                                               (s, enc("getUserTotalDebt(uint256,address)", i, x)), (s, enc("getUserReserveStatus(uint256,address)", i, x)))], block)
    pos = [{"spoke": s, "rid": i, "user": x, "dshares": u(r[4 * j]), "sshares": u(r[4 * j], 3), "key": u(r[4 * j], 4), "supplied": u(r[4 * j + 1]),
            "debt": u(r[4 * j + 2]), "collateral": bool(u(r[4 * j + 3]))} for j, (s, i, x) in enumerate(q)]
    ks = sorted({(p["spoke"], p["rid"], p["key"]) for p in pos})
    cf = {k: (u(h) or 0) / 1e4 for k, h in zip(ks, multicall([(s, enc("getDynamicReserveConfig(uint256,uint32)", i, k)) for s, i, k in ks], block))}
    for p in pos:
        p["cf"] = cf[p["spoke"], p["rid"], p["key"]]
    us = sorted({(p["spoke"], p["user"]) for p in pos if p["debt"]})
    acct = {k: (u(h, 2) or 0) / 1e18 for k, h in zip(us, multicall([(s, enc("getUserAccountData(address)", x)) for s, x in us], block, chunk=200))}
    return pos, acct


def is_contract(addresses, block):
    """True for contract code; plain wallets and EIP-7702 delegated wallets are False."""
    from .net import rpc
    out = {}
    for a in addresses:
        code = rpc("eth_getCode", [a, hex(block)])
        out[a] = code not in ("0x", "0x0") and not code.startswith("0xef0100")
    return out


def cap_state(block, reg):
    r = multicall([(K.HUB, enc("getSpokeConfig(uint256,address)", i, s)) for i, s in reg["pairs"]], block)
    return {f"{i}|{s}": [u(h), u(h, 1), u(h, 3), u(h, 4)] for (i, s), h in zip(reg["pairs"], r)}


def price_sources(block, reg):
    """{(spoke, reserve id): price source address} plus the USDe/USDT comparison used by the oracle statement on the page."""
    oracle = {s["address"]: s.get("oracle") for s in reg["spokes"]}
    r = multicall([(oracle[x["spoke"]], enc("getReserveSource(uint256)", x["rid"])) for x in reg["reserves"]], block)
    return {(x["spoke"], x["rid"]): addr(h) for x, h in zip(reg["reserves"], r)}

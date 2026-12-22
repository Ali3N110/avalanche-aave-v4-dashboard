"""Health factors recomputed from each account's own legs, health factor bands and price scenarios. Pure functions."""
from . import config as K


def health(coll, debt, factor=lambda s: 1.0):
    """coll: [(symbol, USD value, collateral factor)], debt: [(symbol, USD value)]. None when there is no debt."""
    d = sum(v * factor(s) for s, v in debt)
    return sum(v * cf * factor(s) for s, v, cf in coll) / d if d > 0 else None


def legs(pos, asset_of, sym, value):
    """{(spoke, user): (collateral legs, debt legs)} from the detailed positions of one block."""
    out = {}
    for p in pos:
        c, d = out.setdefault((p["spoke"], p["user"]), ([], []))
        a = asset_of[p["spoke"], p["rid"]]
        if p["collateral"] and p["supplied"]:
            c.append((sym[a], value(a, p["supplied"]), p["cf"]))
        if p["debt"]:
            d.append((sym[a], value(a, p["debt"])))
    return out


def band_of(hf):
    if hf is None:
        return len(K.BANDS) - 1
    return next(i for i, (_, lo, hi) in enumerate(K.BANDS) if lo <= hf < hi)


SCENARIOS = {
    "crypto": lambda x: (lambda s: 1 - x if s in K.CRYPTO else 1.0),
    "usde": lambda x: (lambda s: 1 - x if s == "USDe" else 1.0),
    "savax": lambda x: (lambda s: 1 - x if s == "sAVAX" else 1.0),
}


def stress(accounts, largest):
    """For each scenario and shock: debt (at current prices) of accounts whose recomputed health factor would be below 1."""
    out = {}
    for name, make in SCENARIOS.items():
        rows = []
        for pct in K.SHOCKS:
            f = make(pct / 100)
            hit = []
            for k, (c, d) in accounts.items():
                h = health(c, d, f)
                if h is not None and h < 1:
                    hit.append((k, sum(v for _, v in d)))
            rows.append({"shock": pct, "debt": round(sum(v for _, v in hit), 2), "accounts": sum(1 for _, v in hit if v >= K.DUST),
                         "largest": any(k[1] == largest for k, _ in hit)})
        out[name] = rows
    return out


def drop_to_one(c, d, symbol):
    """How far one collateral asset's own price would have to fall, alone, for this account's health factor to reach 1."""
    debt = sum(v for _, v in d)
    other = sum(v * cf for s, v, cf in c if s != symbol)
    own = sum(v * cf for s, v, cf in c if s == symbol)
    if own <= 0 or debt <= other:
        return None
    return (1 - (debt - other) / own) * 100

"""Read the contracts, derive every published number, validate, then atomically publish to /data.

Nothing in /data changes unless every hard check passes. data/health.json is written on failure so the page can say
that the last refresh failed and which data it is still showing.
"""
import json
import math
import os
import shutil
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone

from . import api as A, chain as C, config as K, events as E, findings as F, risk as R, series as S
from .evm import last_block_before
from .validate import Report

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA = os.path.join(ROOT, "data")
CACHE = os.path.join(DATA, "cache")
FILES = ("overview", "split", "growth", "tokens", "concentration", "positions", "usde", "caps", "risk", "rates", "activity", "context")
ASSETS = ["USDe", "USDT", "USDC", "WAVAX", "BTC.b", "USAT", "WETH.e", "sAVAX"]     # fixed chart order and colour; the rest is "other"
SPOKES = [("main", "Main"), ("ethena", "Ethena Ecosystem"), ("forex", "Forex"), ("avax", "AVAX Correlated"), ("tokenized", "Tokenized deposits and fees")]


def log(*a):
    print(*a, flush=True)


def key(sym):
    return sym.replace(".", "").lower()


def build(now=None):
    now = now or datetime.now(timezone.utc)
    lcd = S.last_complete_day(now)
    days = S.day_range(K.START, lcd)
    rep, out = Report(lcd), {}

    # ================================================================ contracts: registry, daily state, events
    log("contracts: registry")
    b_end = last_block_before(S.day_start_ts(S.add_days(lcd, 1)))
    reg = C.discover(CACHE, b_end)
    assets = {a["id"]: a for a in reg["assets"]}
    sym = {i: a["symbol"] for i, a in assets.items()}
    aid = {v: k for k, v in sym.items()}
    spokes = reg["spokes"]
    sname = {s["address"]: s["name"] for s in spokes}
    asset_of = {(x["spoke"], x["rid"]): x["asset"] for x in reg["reserves"]}
    unknown = sorted(set(sym.values()) - K.CRYPTO - K.STABLE)
    rep.note("asset_classes", "Every hub asset has a price group for the stress table", not unknown, f"treated as stable: {unknown}")

    log("contracts: daily state")
    st = C.DayFile(os.path.join(CACHE, "state")).fill(days, lambda d: C.day_state(d, reg), log=log)
    miss = [d for d in days if d not in st]
    rep.require("state_complete", f"Contract state read at the end of every UTC day since {K.START}", not miss, f"{len(days)} days, missing={miss[:5]}")
    late = [d for d in days if not 0 < S.day_start_ts(S.add_days(d, 1)) - st[d]["ts"] <= 120]
    rep.require("state_fresh", "Each day is read within two minutes of its end, and the last finished day is present", not late, f"block {st[lcd]['block']}, late={late[:5]}")

    log("events: every share movement")
    ar = E.Archive(CACHE)
    ar.update(reg, b_end, log=log)
    ends = [(d, st[d]["block"]) for d in days]

    px = {d: {int(i): p / 1e8 for i, p in st[d]["px"].items()} for d in days}
    dec = {i: 10 ** a["decimals"] for i, a in assets.items()}

    def usd(d, i, amount):
        return amount / dec[i] * px[d][i] if amount else 0.0

    unpriced = [(d, sym[int(i)]) for d in days for i, h in st[d]["hub"].items() if h[0] and int(i) not in px[d]]
    rep.require("prices", "Every asset with deposits has an Aave oracle price on every day", not unpriced, f"{unpriced[:5]}")
    if unpriced:
        return None, rep

    # ================================================================ totals by asset and spoke
    hub = {f: {i: {d: st[d]["hub"].get(str(i), [0] * 8)[n] for d in days} for i in sym} for n, f in enumerate(("dep", "bor", "liq", "rate", "dsh", "psh", "idx", "fee"))}
    dep_a = {i: {d: usd(d, i, hub["dep"][i][d]) for d in days} for i in sym}
    bor_a = {i: {d: usd(d, i, hub["bor"][i][d]) for d in days} for i in sym}
    liq_a = {i: {d: usd(d, i, hub["liq"][i][d]) for d in days} for i in sym}
    dep, bor, liq = ({d: sum(m[i][d] for i in sym) for d in days} for m in (dep_a, bor_a, liq_a))
    group = {s["address"]: next((k for k, n in SPOKES if n == s["name"]), None) if s["kind"] == "lending" else "tokenized" for s in spokes}
    extra = sorted(sname[a] for a, g in group.items() if g is None)
    rep.note("known_spokes", "Every lending spoke has its own series on the page", not extra, f"shown under 'other': {extra}")
    dep_s, bor_s, worst = {k: defaultdict(float) for k, _ in SPOKES + [("other", "")]}, {k: defaultdict(float) for k, _ in SPOKES + [("other", "")]}, (0.0, "")
    for d in days:
        raw = defaultdict(lambda: [0, 0])
        for k2, (a, o) in st[d]["spk"].items():
            i, s = k2.split("|")
            i, g = int(i), group.get(s) or "other"
            dep_s[g][d] += usd(d, i, a)
            bor_s[g][d] += usd(d, i, o)
            raw[i][0] += a
            raw[i][1] += o
        for i in sym:
            for n, f in enumerate(("dep", "bor")):
                gap = abs(raw[i][n] - hub[f][i][d]) / dec[i]
                worst = max(worst, (gap * px[d].get(i, 0), f"{sym[i]} {d}: {gap:.6f} tokens"))
    rep.require("spokes_vs_hub", f"Sum of all spokes equals the hub for every asset, deposits and debt, on all {len(days)} days (gap below $1)", worst[0] < 1.0, f"largest gap ${worst[0]:.4f}, {worst[1]}")
    for n, s in (("deposits", dep), ("borrows", bor), ("liquidity", liq)):
        rep.sanity_nonneg(n, s)
        if n != "liquidity":
            rep.flag_jumps(n, s)
    over = [d for d in days if bor[d] > dep[d] + 1]
    rep.require("borrow_le_deposit", "Debt never exceeds deposits", not over, str(over[:5]))

    # ================================================================ every user, every day
    log("users: replay and exact debts")
    acc = C.DayFile(os.path.join(CACHE, "accounts"))
    need, snap = {d for d in days if d not in acc.rows}, {}
    share_gap, sup_day, tot_share = [], {}, 0
    other = [s for s in spokes if s["kind"] == "other"]
    for d, sup, drawn in ar.replay(ends):
        v = defaultdict(float)
        tot, tok = st[d]["res"], st[d]["tok"]
        for (si, rid), m in sup.items():
            s = spokes[si]
            if s["kind"] == "lending":
                a, sh, _ = tot.get(f"{s['address']}|{rid}", [0, 0, 0])
                i = asset_of[s["address"], rid]
            else:
                sh, a = tok.get(s["address"], [0, 0])
                i = s["asset"]
            tot_share += 1
            if sum(m.values()) != sh or any(x < 0 for x in m.values()):
                share_gap.append((d, s["name"], rid, sum(m.values()) - sh))
            for uid, x in m.items():
                v[ar.users[uid]] += usd(d, i, x * a // sh) if sh else 0.0
        for s in other:
            for i in sym:
                q = st[d]["spk"].get(f"{i}|{s['address']}")
                if q:
                    v[s["address"]] += usd(d, i, q[0])
        sup_day[d] = dict(v)
        if d in need or d == lcd:
            t = defaultdict(list)
            for (si, rid), m in sorted(drawn.items()):
                for uid in m:
                    t[si, spokes[si]["address"], uid, ar.users[uid]].append(rid)
            snap[d] = dict(t)
    rep.require("users_vs_reserves", f"Shares of all users, rebuilt from events, equal each reserve's total shares on all {len(days)} days (exact)",
                not share_gap, f"{tot_share} reserve-days compared, {len(ar.users)} addresses ever, mismatches={share_gap[:4]}")
    if share_gap:
        return None, rep                                       # the event files are not saved, so the next run fetches them again
    acc.fill(days, lambda d: C.accounts_state(d, st[d]["block"], snap[d]), log=log)

    debt_day, hf_day, dworst = {}, {}, (0.0, "")
    for d in days:
        v, h, per = defaultdict(float), [], defaultdict(int)
        for si, uid, hf, debts in acc.rows[d]["acc"]:
            tot = 0.0
            for rid, x in debts:
                i = asset_of[spokes[si]["address"], rid]
                per[spokes[si]["address"], rid] += x
                tot += usd(d, i, x)
            v[ar.users[uid]] += tot
            h.append((ar.users[uid], spokes[si]["address"], hf, tot))
        debt_day[d], hf_day[d] = dict(v), h
        for k2, (_, _, t) in st[d]["res"].items():
            s, rid = k2.split("|")
            i = asset_of[s, int(rid)]
            gap = abs(per[s, int(rid)] - t) / dec[i] * px[d][i]
            dworst = max(dworst, (gap, f"{sname[s]} {sym[i]} {d}"))
    rep.require("debts_vs_reserves", f"Debt of all users equals each reserve's total debt on all {len(days)} days (gap below $1)", dworst[0] < 1.0, f"largest gap ${dworst[0]:.6f}, {dworst[1]}")
    rep.compare_series("users_vs_hub", "Deposits of all addresses together vs the hub's own total, every day", {d: sum(sup_day[d].values()) for d in days}, dep, days, tol_pct=0.01)

    log("users: full positions at the last finished day")
    holders = defaultdict(set)
    for _, sup, drawn in ar.replay(ends[-1:]):
        want = {}
        for n, m in (("s", sup), ("d", drawn)):
            for (si, rid), us in m.items():
                if spokes[si]["kind"] == "lending":
                    for uid, x in us.items():
                        holders[spokes[si]["address"], rid].add(ar.users[uid])
                        want[n, spokes[si]["address"], rid, ar.users[uid]] = x
    pos, acct = C.positions_now(b_end, reg, {k: sorted(v) for k, v in holders.items()})
    bad = [p["user"] for p in pos if p["sshares"] != want.get(("s", p["spoke"], p["rid"], p["user"]), 0) or p["dshares"] != want.get(("d", p["spoke"], p["rid"], p["user"]), 0)]
    rep.require("users_vs_positions", "Shares rebuilt from events equal getUserPosition for every open position (exact)", not bad, f"{len(pos)} positions compared, mismatches={bad[:4]}")
    if bad:
        return None, rep
    ar.commit(reg)

    # ================================================================ the largest positions (found again on every run)
    a_ = max(debt_day[lcd], key=debt_day[lcd].get)
    b_ = max((x for x in sup_day[lcd] if x != a_ and x not in K.PROTOCOL), key=sup_day[lcd].get)
    of = lambda m, x: {d: m[d].get(x, 0.0) for d in days}  # noqa: E731
    dep_A, dep_B, debt_A, debt_B = of(sup_day, a_), of(sup_day, b_), of(debt_day, a_), of(debt_day, b_)
    dep_P = {d: sum(sup_day[d].get(x, 0.0) for x in K.PROTOCOL) for d in days}
    dep_R = {d: dep[d] - dep_A[d] - dep_B[d] - dep_P[d] for d in days}
    debt_R = {d: bor[d] - debt_A[d] - debt_B[d] for d in days}
    rep.sanity_nonneg("deposits_everyone_else", {d: v + 0.01 for d, v in dep_R.items()})
    rep.sanity_nonneg("debt_everyone_else", {d: v + 0.01 for d, v in debt_R.items()})
    enter = lambda s: next((d for d in days if s[d] >= 1e6), None)  # noqa: E731
    out["split"] = {**S.to_columns({"dep_a": dep_A, "dep_b": dep_B, "dep_p": dep_P, "dep_rest": dep_R, "debt_a": debt_A, "debt_b": debt_B, "debt_rest": debt_R,
                                    "dep": dep, "debt": bor}, days, 2),
                    "events": [e for e in ({"date": enter(dep_A), "name": "Largest borrower above $1M"}, {"date": enter(dep_B), "name": "Next supplier above $1M"}) if e["date"]]}

    # ================================================================ growth
    fixed = {d: sum(hub["dep"][i][d] / dec[i] * px[lcd].get(i, 0) for i in sym) for d in days}
    fixed_b = {d: sum(hub["bor"][i][d] / dec[i] * px[lcd].get(i, 0) for i in sym) for d in days}
    cols = {"dep": dep, "bor": bor, "liq": liq, "dep_fixed": fixed, "bor_fixed": fixed_b, "util": {d: bor[d] / dep[d] * 100 for d in days if dep[d]}}
    rest = [i for i in sym if sym[i] not in ASSETS]
    for n, m in (("dep", dep_a), ("bor", bor_a), ("liq", liq_a)):
        for s in ASSETS:
            cols[f"{n}_{key(s)}"] = m[aid[s]] if s in aid else {d: 0.0 for d in days}
        cols[f"{n}_other"] = {d: sum(m[i][d] for i in rest) for d in days}
    for g, _ in SPOKES + [("other", "")]:
        cols[f"dep_sp_{g}"], cols[f"bor_sp_{g}"] = {d: dep_s[g][d] for d in days}, {d: bor_s[g][d] for d in days}
    out["growth"] = S.to_columns(cols, days, 2)
    order = sorted(sym, key=lambda i: -dep_a[i][lcd])
    out["tokens"] = {"options": [{"id": key(sym[i]), "label": sym[i]} for i in order],
                     **{key(sym[i]): S.to_columns({"dep": {d: hub["dep"][i][d] / dec[i] for d in days}, "bor": {d: hub["bor"][i][d] / dec[i] for d in days}}, days, 6) for i in order}}

    # ================================================================ concentration
    def tops(m, total):
        v = sorted(m.values(), reverse=True)
        return [sum(v[:n]) / total * 100 if total else None for n in (1, 5, 10)]
    big = [d for d in days if dep[d] >= K.MIN_RESERVE]
    tc = {d: tops(sup_day[d], dep[d]) + (tops(debt_day[d], bor[d]) if bor[d] >= K.MIN_RESERVE else [None] * 3) for d in big}
    active = {d: len({x for m in (sup_day[d], debt_day[d]) for x, v in m.items() if v >= K.DUST and x not in K.PROTOCOL}) for d in days}
    out["concentration"] = S.to_columns({**{k: {d: tc[d][n] for d in big} for n, k in enumerate(("dep_top1", "dep_top5", "dep_top10", "debt_top1", "debt_top5", "debt_top10"))},
                                         "active": active, "suppliers": {d: sum(v >= K.DUST for x, v in sup_day[d].items() if x not in K.PROTOCOL) for d in days},
                                         "borrowers": {d: sum(v >= K.DUST for v in debt_day[d].values()) for d in days}}, days, 4)
    by = defaultdict(lambda: ({}, {}))
    for p in pos:
        i = asset_of[p["spoke"], p["rid"]]
        for n, f in enumerate(("supplied", "debt")):
            v = usd(lcd, i, p[f])
            if v >= 0.005:
                by[sname[p["spoke"]], sym[i]][n][p["user"]] = v
    hold = defaultdict(lambda: defaultdict(float))                 # tokenized deposits per holder and asset
    for _, sup, _ in ar.replay(ends[-1:]):
        for (si, rid), m in sup.items():
            s = spokes[si]
            if s["kind"] == "tokenization":
                sh, a = st[lcd]["tok"].get(s["address"], [0, 0])
                for uid, x in m.items():
                    v = usd(lcd, s["asset"], x * a // sh)
                    by["Tokenized deposits", sym[s["asset"]]][0][ar.users[uid]] = v
                    hold[ar.users[uid]][sym[s["asset"]]] += v
    rows = []
    for (s, a), (sp, de) in by.items():
        for side, m in (("supply", sp), ("debt", de)):
            t = sum(m.values())
            if t >= K.MIN_RESERVE:
                rows.append({"spoke": s, "asset": a, "side": side, "usd": round(t, 2), "holders": sum(v >= K.DUST for v in m.values()),
                             "top1": round(tops(m, t)[0], 2), "top5": round(tops(m, t)[1], 2), "top10": round(tops(m, t)[2], 2)})
    rows.sort(key=lambda r: (r["side"] != "supply", -r["usd"]))

    first = {}
    for r in ar.rows:
        if r[4] in ("S", "W", "B", "R", "TI"):
            first.setdefault(r[6], S.utc_day(r[2]))
    size = {x: max(sup_day[lcd].get(x, 0), debt_day[lcd].get(x, 0)) for x in set(sup_day[lcd]) | set(debt_day[lcd])}
    top = sorted(size, key=lambda x: -size[x])[:15]
    code = C.is_contract([x for x in top if x not in K.PROTOCOL], b_end)
    held = defaultdict(lambda: (defaultdict(float), defaultdict(float)))
    for p in pos:
        i = asset_of[p["spoke"], p["rid"]]
        held[p["user"]][0][sym[i]] += usd(lcd, i, p["supplied"])
        held[p["user"]][1][sym[i]] += usd(lcd, i, p["debt"])
    for x, m in hold.items():
        for a, v in m.items():
            held[x][0][a] += v
    for s in other:
        for i in sym:
            held[s["address"]][0][sym[i]] += usd(lcd, i, st[lcd]["spk"].get(f"{i}|{s['address']}", [0])[0])
    mix = lambda m: [[a, round(v, 2)] for a, v in sorted(m.items(), key=lambda t: -t[1]) if v >= max(1000.0, 0.01 * sum(m.values()))][:4]  # noqa: E731
    table = []
    for x in top:
        hfs = [h for y, _, h, v in hf_day[lcd] if y == x and h is not None and v >= K.DUST]
        table.append({"address": x, "kind": "protocol" if x in K.PROTOCOL else "contract" if code[x] else "wallet", "name": (K.PROTOCOL.get(x) or {}).get("name"),
                      "role": "largest borrower" if x == a_ else "next largest supplier" if x == b_ else None,
                      "supplied": round(sup_day[lcd].get(x, 0), 2), "supplied_pct": round(sup_day[lcd].get(x, 0) / dep[lcd] * 100, 3),
                      "debt": round(debt_day[lcd].get(x, 0), 2), "debt_pct": round(debt_day[lcd].get(x, 0) / bor[lcd] * 100, 3),
                      "supplied_mix": mix(held[x][0]), "debt_mix": mix(held[x][1]), "hf": round(min(hfs), 4) if hfs else None,
                      "since": first.get(ar.uid.get(x, -1))})
    out["positions"] = {"as_of": lcd, "block": b_end, "top": table, "reserves": rows, "protocol": [{"address": k, **v} for k, v in K.PROTOCOL.items()]}

    # ================================================================ USDe loop
    us, uh = {d: st[d]["usde"][0] / 1e18 for d in days}, {d: st[d]["usde"][1] / 1e18 for d in days}
    ul = [d for d in days if d >= K.USDE_FIRST_LISTED]
    i_u = aid["USDe"]
    rep.compare_series("usde_hub", "USDe held by the hub (token balance) vs USDe deposits in hub accounting, since the first $100K", uh, {d: hub["dep"][i_u][d] / 1e18 for d in days},
                       [d for d in ul if uh[d] > 1e5], tol_pct=0.01)
    eth = lambda s: {d: usd(d, aid[s], st[d]["spk"].get(f"{aid[s]}|{K.ETHENA_SPOKE}", [0, 0])[1]) if s in aid else 0.0 for d in days}  # noqa: E731
    log("defillama: stablecoins, Ethena Pay")
    stables, llama_usde = A.stablecoins()
    lag = [d for d in days if d not in stables]
    rep.require("stables_days", "DefiLlama stablecoin total present for every day", not lag, f"missing={lag[:5]}")
    rep.reconcile("usde_llama", f"USDe supply on Avalanche: token contract at the end of {lcd} vs DefiLlama's daily point (known to lag, logged only)", us[lcd], llama_usde.get(lcd), tol_pct=5.0, hard=False)
    out["usde"] = S.to_columns({"supply": us, "in_aave": {d: uh[d] for d in days}, "elsewhere": {d: us[d] - uh[d] for d in days}, "share": {d: uh[d] / us[d] * 100 for d in days if us[d]},
                                "loop_usdt": eth("USDT"), "loop_usat": eth("USAT"), "loop_usdc": eth("USDC"),
                                "loop": {d: bor_s["ethena"][d] for d in days},
                                "stables": {d: stables.get(d) for d in days},
                                "share_of_stables": {d: us[d] / (stables[d] - llama_usde.get(d, 0) + us[d]) * 100 for d in days if stables.get(d)}}, days, 4)

    # ================================================================ caps
    log("caps: replay vs live configuration")
    caps = E.caps_at(ar.caps, [st[d]["block"] for d in days])
    live = C.cap_state(b_end, reg)
    diff = [k2 for k2, v in live.items() if ((caps.get((int(k2.split("|")[0]), k2.split("|")[1])) or [None])[-1] or [0, 0]) != v[:2]]
    rep.require("caps_replay", "Caps rebuilt from hub events equal the live configuration for every asset and spoke", not diff, f"{len(live)} pairs, {len(ar.caps)} events, mismatches={diff[:3]}")
    crow, opts, hist = [], [], {}
    for k2, (ac, dc, on, halted) in live.items():
        i, s = int(k2.split("|")[0]), k2.split("|")[1]
        a, o = (x / dec[i] for x in st[lcd]["spk"].get(k2, [0, 0]))
        if s in K.PROTOCOL or (not a and not o and not ac and not dc):
            continue
        cap = lambda c: None if c == K.UNCAPPED else c  # noqa: E731
        crow.append({"asset": sym[i], "spoke": sname[s].replace("Wrapped Aave Core", "Tokenized"), "added": round(a, 4), "add_cap": cap(ac), "add_pct": round(a / ac * 100, 2) if ac and cap(ac) else None,
                     "drawn": round(o, 4), "draw_cap": cap(dc), "draw_pct": round(o / dc * 100, 2) if dc and cap(dc) else None, "added_usd": round(usd(lcd, i, a * dec[i]), 2),
                     "drawn_usd": round(usd(lcd, i, o * dec[i]), 2), "halted": bool(halted), "active": bool(on)})
        ser = caps.get((i, s)) or [None] * len(days)
        for n, side in enumerate(("add", "draw")):
            used = {d: st[d]["spk"].get(k2, [0, 0])[n] / dec[i] for d in days}
            if usd(lcd, i, used[lcd] * dec[i]) < K.MIN_RESERVE:
                continue
            kk = f"{key(sym[i])}_{key(sname[s].split()[0]) if sname[s] in K.LENDING_SPOKES.values() else 'tokenized'}_{side}"
            opts.append((usd(lcd, i, used[lcd] * dec[i]), {"id": kk, "label": f"{sym[i]} {'supplied' if n == 0 else 'borrowed'}, {crow[-1]['spoke']}"}))
            hist[kk] = S.to_columns({"used": used, "cap": {d: (None if c is None or c[n] == K.UNCAPPED else float(c[n])) for d, c in zip(days, ser)}}, days, 4)
    crow.sort(key=lambda r: -(r["added_usd"] + r["drawn_usd"]))
    chg, prev = [], {}
    for c in sorted(ar.caps, key=lambda c: (c["block"], c["log"])):
        k2, new = (c["asset"], c["spoke"]), (c["add"], c["draw"])
        old = prev.get(k2)
        prev[k2] = new
        if old and old != new:
            f = lambda v: None if v == K.UNCAPPED else v  # noqa: E731
            chg.append({"time": datetime.fromtimestamp(c["ts"], timezone.utc).strftime("%Y-%m-%d %H:%M"), "asset": sym.get(c["asset"], str(c["asset"])),
                        "spoke": sname.get(c["spoke"], c["spoke"]).replace("Wrapped Aave Core", "Tokenized"), "add": [f(old[0]), f(new[0])], "draw": [f(old[1]), f(new[1])], "tx": c["tx"]})
    out["caps"] = {"as_of": lcd, "table": crow, "changes": chg[::-1][:25], "n_changes": len(chg), "options": [o for _, o in sorted(opts, key=lambda t: -t[0])], **hist}

    # ================================================================ risk
    log("risk: health factors, bands, scenarios")
    val = lambda i, x: usd(lcd, i, x)  # noqa: E731
    al = {k2: v for k2, v in R.legs(pos, asset_of, sym, val).items() if v[1]}
    dv = {k2: sum(v for _, v in d) for k2, (_, d) in al.items()}
    hw = max(((abs(R.health(*al[k2]) / acct[k2] - 1) * 100, k2[1]) for k2 in al if dv[k2] >= K.DUST and acct[k2] < 1e6), default=(0, ""))
    rep.require("health_factor", "Health factors recomputed from each account's assets, prices and collateral factors vs the contract (debts of $1 or more, tolerance 0.1%)", hw[0] <= 0.1,
                f"{sum(v >= K.DUST for v in dv.values())} accounts, largest difference {hw[0]:.4f}%")
    bands = {d: [0.0] * len(K.BANDS) for d in days}
    for d in days:
        for _, _, h, v in hf_day[d]:
            bands[d][R.band_of(h)] += v
    spoke_a = max(((v, s) for x, s, h, v in hf_day[lcd] if x == a_))[1]
    hf_A = {d: next((h for x, s, h, v in hf_day[d] if x == a_ and s == spoke_a and v >= 1000), None) for d in days}
    src = C.price_sources(b_end, reg)
    rid = lambda s, a: next((x["rid"] for x in reg["reserves"] if x["spoke"] == s and x["asset"] == aid.get(a)), None)  # noqa: E731
    same = src.get((K.ETHENA_SPOKE, rid(K.ETHENA_SPOKE, "USDe"))) == src.get((K.ETHENA_SPOKE, rid(K.ETHENA_SPOKE, "USDT")))
    n_band = [sum(1 for x, s, h, v in hf_day[lcd] if v >= K.DUST and R.band_of(h) == j) for j in range(len(K.BANDS))]
    ca, da = al[spoke_a, a_]
    out["risk"] = {"as_of": lcd, "daily": S.to_columns({**{k2: {d: sum(v for (_, lo, _), v in zip(K.BANDS, bands[d]) if a0 <= lo < a1) for d in days}
                                                       for k2, a0, a1 in (("hf_to105", 0, 1.05), ("hf_to125", 1.05, 1.25), ("hf_to2", 1.25, 2), ("hf_over2", 2, 99))}, "debt": bor, "hf_a": hf_A}, days, 4),
                   "bands": [{"label": lab, "debt": round(bands[lcd][j], 2), "accounts": n_band[j]} for j, (lab, _, _) in enumerate(K.BANDS)],
                   "stress": R.stress(al, a_), "debt_total": round(bor[lcd], 2), "oracle_shared": same, "usde_source": src.get((K.ETHENA_SPOKE, rid(K.ETHENA_SPOKE, "USDe"))),
                   "usde_drop_to_one": (lambda x: None if x is None else round(x, 2))(R.drop_to_one(ca, da, "USDe")),
                   "liquidity": [{"asset": sym[i], "tokens": round(hub["liq"][i][lcd] / dec[i], 4), "usd": round(liq_a[i][lcd], 2), "deposits": round(dep_a[i][lcd], 2),
                                  "pct": round(liq_a[i][lcd] / dep_a[i][lcd] * 100, 2) if dep_a[i][lcd] else None} for i in order]}

    # ================================================================ rates
    log("aave api: rates and history")
    ids = A.hub_assets()
    rates = A.rates(CACHE, ids, lcd)
    rc, rnow, rgap = {}, [], []
    for i in order:
        k2, live_days = key(sym[i]), [d for d in days if dep_a[i][d] >= 1000]
        bb = {d: math.expm1(hub["rate"][i][d] / 1e27) * 100 for d in live_days}
        sb = {d: math.expm1(hub["rate"][i][d] / 1e27 * (hub["dsh"][i][d] + hub["psh"][i][d]) * hub["idx"][i][d] / 1e27 / hub["dep"][i][d] * (1 - hub["fee"][i][d] / 1e4)) * 100 for d in live_days}
        q = rates.get(str(i), {"supply": {}, "supply_rewards": {}, "borrow_net": {}})
        rgap += [(abs(sb[d] - q["supply"][d]), sym[i], d) for d in live_days[-30:] if d in q["supply"]]
        si = {d: max(0.0, q["supply_rewards"][d] - q["supply"][d]) for d in live_days if d in q["supply_rewards"] and d in q["supply"]}
        bi = {d: max(0.0, bb[d] - q["borrow_net"][d]) for d in live_days if d in q["borrow_net"]}
        clean = lambda m: {d: (0.0 if v < 0.02 else v) for d, v in m.items()}  # noqa: E731
        rc[f"sup_{k2}"], rc[f"bor_{k2}"], rc[f"sinc_{k2}"], rc[f"binc_{k2}"] = sb, bb, clean(si), clean(bi)
        rnow.append({"asset": sym[i], "supply": _r(sb.get(lcd)), "supply_inc": _r(clean(si).get(lcd)), "borrow": _r(bb.get(lcd)) if hub["bor"][i][lcd] else None, "borrow_inc": _r(clean(bi).get(lcd)),
                     "util": _r(bor_a[i][lcd] / dep_a[i][lcd] * 100 if dep_a[i][lcd] else None)})
    w = max(rgap, default=(9, "", ""))
    rep.require("supply_apy", "Base supply APY computed from contract state vs the Aave API, last 30 days, every asset (tolerance 0.1 percentage points)", w[0] <= 0.1 and len(rgap) >= 100,
                f"{len(rgap)} asset-days, largest gap {w[0]:.4f} pp, {w[1]} {w[2]}")
    out["rates"] = {**S.to_columns(rc, days, 4), "now": rnow}

    # ================================================================ activity (lending spokes only)
    vol = {k2: defaultdict(float) for k2 in ("S", "W", "B", "R", "LD", "S_x", "W_x", "B_x", "R_x")}
    act, new, seen, nliq = defaultdict(set), defaultdict(int), set(), defaultdict(int)
    for bl, _, ts, si, typ, rid_, uid, _, amt in ar.rows:
        d = S.utc_day(ts)
        if typ not in ("S", "W", "B", "R", "LD") or d < K.START or d > lcd:
            continue
        i = asset_of[spokes[si]["address"], rid_]
        v = amt / dec[i] * px[d].get(i, 0)
        vol[typ][d] += v
        if typ == "LD":
            nliq[d] += 1
            continue
        if ar.users[uid] not in (a_, b_):
            vol[typ + "_x"][d] += v
        act[d].add(uid)
        if uid not in seen:
            seen.add(uid)
            new[d] += 1
    full = lambda m: {d: float(m.get(d, 0)) for d in days}  # noqa: E731
    out["activity"] = S.to_columns({"supply": full(vol["S"]), "withdraw": full(vol["W"]), "borrow": full(vol["B"]), "repay": full(vol["R"]), "liquidated": full(vol["LD"]),
                                    "supply_x": full(vol["S_x"]), "withdraw_x": full(vol["W_x"]), "borrow_x": full(vol["B_x"]), "repay_x": full(vol["R_x"]),
                                    "liquidations": full(nliq), "users": {d: float(len(act[d])) for d in days}, "new_users": full(new)}, days, 2)

    # ================================================================ context: V3 and Ethena Pay
    pay = {d: v for d, v in A.ethena_pay().items() if d <= lcd}
    pd = S.day_range(min(pay), max(pay))
    gap = [d for d in pd if d not in pay]
    rep.note("pay_days", "DefiLlama's Ethena Pay series has no missing days", not gap, f"missing={gap[:5]}")
    v3d, v3b = {d: st[d]["v3"][0] for d in days}, {d: st[d]["v3"][1] for d in days}
    out["context"] = {"v3v4": S.to_columns({"v3_dep": v3d, "v3_bor": v3b, "v4_dep": dep, "v4_bor": bor}, days, 2), "pay": S.to_columns({"balance": pay}, pd, 2)}
    size_v3, bor_v3 = A.v3_market()
    rep.reconcile("v3_deposits", f"Aave V3 deposits: contracts at the end of {lcd} vs the live V3 API (different times, logged only)", v3d[lcd], size_v3, tol_pct=5.0, hard=False)
    rep.reconcile("v3_borrows", f"Aave V3 borrows: contracts at the end of {lcd} vs the live V3 API (different times, logged only)", v3b[lcd], bor_v3, tol_pct=5.0, hard=False)

    # ================================================================ second path for the key figures: the Aave API
    h = A.hub_history()
    l60 = [d for d in S.day_range(S.add_days(lcd, -59), lcd) if d >= K.START]
    for f, mine in (("deposits", dep), ("borrows", bor), ("availableLiquidity", liq)):
        rep.compare_series(f"api_{f}", f"Hub {'available liquidity' if f[0] == 'a' else f}: contracts at the end of each day vs the Aave API, last {len(l60)} days", mine, h[f], l60, tol_pct=1.0)
    l30 = l60[-30:]
    for s in spokes:
        g = group.get(s["address"])
        if s["kind"] == "lending" and g:
            q = A.spoke_history(s["address"])
            rep.compare_series(f"api_spoke_{g}", f"{s['name']} spoke deposits: contracts vs the Aave API, last 30 days", dep_s[g], q["deposits"], [d for d in l30 if dep_s[g][d] > 1e5], tol_pct=1.0)
            rep.compare_series(f"api_spoke_{g}_debt", f"{s['name']} spoke borrows: contracts vs the Aave API, last 30 days", bor_s[g], q["borrows"], [d for d in l30 if bor_s[g][d] > 1e5], tol_pct=1.0)
    q = A.account(a_).get(spoke_a)
    rep.reconcile("api_largest_hf", f"Health factor of the largest borrower: contract at the end of {lcd} vs the live Aave API (different times, logged only)", hf_A[lcd], q and q["hf"], tol_pct=1.0, hard=False)

    # ================================================================ KPIs, answer and findings
    sh_a, sd_a = {d: dep_A[d] / dep[d] * 100 for d in days if dep[d]}, {d: debt_A[d] / bor[d] * 100 for d in days if bor[d]}
    share_u = {d: uh[d] / us[d] * 100 for d in days if us[d]}

    def kpi(s, pts=False):
        r = {"value": _r(s[lcd], 4)}
        for n in (7, 30):
            p = s.get(S.add_days(lcd, -n))
            r[f"d{n}"] = None if p is None else _r(s[lcd] - p, 4) if pts else _r(S.pct_change(s[lcd], p), 2)
        r["points"] = pts
        return r
    kp = {"deposits": kpi(dep), "borrows": kpi(bor), "utilization": kpi(cols["util"], True), "liquidity": kpi(liq), "active": kpi({d: float(v) for d, v in active.items()}),
          "largest_deposit_share": kpi(sh_a, True), "largest_debt_share": kpi(sd_a, True), "usde_share": kpi(share_u, True)}

    def change(n):
        p = None if n is None else S.add_days(lcd, -n)
        z = lambda s: s[lcd] - (s[p] if p else 0.0)  # noqa: E731
        return {"days": n, "from": p, "dep": {k2: _r(z(s), 2) for k2, s in (("total", dep), ("a", dep_A), ("b", dep_B), ("protocol", dep_P), ("rest", dep_R))},
                "debt": {k2: _r(z(s), 2) for k2, s in (("total", bor), ("a", debt_A), ("b", debt_B), ("rest", debt_R))}}
    ch = [change(n) for n in (7, 30, 90, None)]
    verdict, sentence = F.answer(ch[2]["dep"], 90)
    p90, p30 = S.add_days(lcd, -90), S.add_days(lcd, -30)
    capped = [dict(asset=r["asset"], spoke=r["spoke"], side=side, used=r[u_], cap=r[c_], pct=r[p_]) for r in crow for side, u_, c_, p_, v_ in
              (("supply", "added", "add_cap", "add_pct", "added_usd"), ("borrow", "drawn", "draw_cap", "draw_pct", "drawn_usd")) if r[p_] is not None and r[v_] >= 1e6]
    out["overview"] = {"kpis": kp, "changes": ch, "verdict": verdict, "sentence": sentence,
                       "now": {"dep": ch[3]["dep"], "debt": ch[3]["debt"]},
                       "findings": F.build(dict(rest_then=dep_R[p90], rest_now=dep_R[lcd], days=90, a=a_, a_dep_share=sh_a[lcd], a_debt_share=sd_a[lcd], a_hf=hf_A[lcd], day=lcd, usde_share=share_u[lcd],
                                                usde_share_prev=share_u.get(p30), usde_in=uh[lcd], usde_supply=us[lcd], cap=max(capped, key=lambda c: c["pct"], default=None))),
                       "a": a_, "b": b_, "a_also_top_supplier": sup_day[lcd].get(a_, 0) >= max(sup_day[lcd].values())}
    s3 = sum(ch[3]["dep"][k2] for k2 in ("a", "b", "protocol", "rest"))
    rep.reconcile("split_sums", "The four groups of the headline chart add up to hub deposits", s3, dep[lcd], tol_pct=0.0001)
    out["meta"] = {"generated_at": _iso(now), "last_complete_day": lcd, "start": K.START, "block": b_end, "block_time": _iso(datetime.fromtimestamp(st[lcd]["ts"], timezone.utc)),
                   "hub": K.HUB, "assets": len(assets), "spokes": len(spokes), "addresses_ever": len(ar.users), "events": len(ar.rows)}
    return out, rep


def _r(x, n=4):
    return None if x is None else round(x, n)


def _iso(t):
    return t.isoformat(timespec="seconds").replace("+00:00", "Z")


def _dump(obj, path, **kw):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, allow_nan=False, **kw)
        f.write("\n")


def publish(out, rep):
    """Write to a staging folder, then move each file into /data. When no published number changed, nothing is touched."""
    def current(name):
        return C.load(os.path.join(DATA, f"{name}.json"), None)
    if all(current(n) == json.loads(json.dumps(out[n])) for n in FILES) and (current("health") or {}).get("status") == "ok":
        return False
    stage = os.path.join(DATA, ".staging")
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)
    for name in FILES + ("meta",):
        _dump(out[name], os.path.join(stage, f"{name}.json"), separators=(",", ":"))
    _dump(rep.as_dict(), os.path.join(stage, "validation.json"), indent=1)
    for name in os.listdir(stage):
        os.replace(os.path.join(stage, name), os.path.join(DATA, name))
    os.rmdir(stage)
    return True


def write_health(status, rep, err=None):
    p = os.path.join(DATA, "health.json")
    prev = C.load(p, {})
    now = _iso(datetime.now(timezone.utc))
    checks = rep.checks if rep else []
    _dump({"status": status, "checked_at": now, "last_success": now if status == "ok" else prev.get("last_success"),
           "last_good_day": rep.last_day if status == "ok" else prev.get("last_good_day"),
           "failed_checks": [c for c in checks if c["status"] == "fail"], "passed": sum(c["status"] == "pass" for c in checks),
           "warnings": sum(c["status"] == "warn" for c in checks), "error": err}, p, indent=1)


def main():
    t = time.time()
    os.makedirs(CACHE, exist_ok=True)
    rep = None
    try:
        out, rep = build()
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        write_health("error", rep, f"{type(e).__name__}: {e}"[:300])
        return 1
    rep.print()
    fp = os.path.join(DATA, "validation_failed.json")
    if rep.failed():
        log("validation failed: keeping the last good data")
        _dump(rep.as_dict(), fp, indent=1)
        write_health("failed", rep)
        return 2
    changed = publish(out, rep)
    if os.path.exists(fp):
        os.remove(fp)
    if changed:
        write_health("ok", rep)
    log(f"ok in {time.time() - t:.0f}s, data through {out['meta']['last_complete_day']}" + ("" if changed else ", nothing changed"))
    return 0


if __name__ == "__main__":
    sys.exit(main())

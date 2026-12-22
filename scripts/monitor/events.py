"""Event archive: every share movement of every address since launch, kept as small monthly CSV files.

Replaying it gives each address's exact shares at any block, which is how all users are enumerated.
The fetch position only moves forward after the replay has been reconciled with the contracts (see build.py),
so a gap in the log API can never become permanent.
"""
import os
from bisect import bisect_right
from collections import defaultdict

from . import config as K, series as S
from .chain import load, save
from .evm import logs, topic, words

SUPPLY = topic("Supply(uint256,address,address,uint256,uint256)")
WITHDRAW = topic("Withdraw(uint256,address,address,uint256,uint256)")
BORROW = topic("Borrow(uint256,address,address,uint256,uint256)")
REPAY = topic("Repay(uint256,address,address,uint256,uint256,(int256,int256,uint256))")
LIQUIDATION = topic("LiquidationCall(uint256,uint256,address,address,bool,uint256,uint256,(int256,int256,uint256),uint256,uint256,uint256)")
DEFICIT = topic("ReportDeficit(uint256,address,uint256,(int256,int256,uint256))")
TRANSFER = topic("Transfer(address,address,uint256)")
CAPS = topic("UpdateSpokeConfig(uint256,address,(uint40,uint40,uint24,bool,bool))")
SIMPLE = {SUPPLY: ("S", 1), WITHDRAW: ("W", -1), BORROW: ("B", 1), REPAY: ("R", -1)}
SUPPLY_SIDE = {"S", "W", "LC", "LR", "TI", "TO"}             # rows that move supplied shares
DEBT_SIDE = {"B", "R", "LD", "X"}                            # rows that move drawn shares


def decode(log, kind):
    """One log -> rows (type, reserve id, user, signed share change, token amount)."""
    t, w = log["topics"], words(log["data"])
    if kind == "tokenization":
        if t[0] != TRANSFER:
            return []
        a, b = "0x" + t[1][-40:].lower(), "0x" + t[2][-40:].lower()
        zero = "0x" + "0" * 40
        return ([("TO", 0, a, -w[0], 0)] if a != zero else []) + ([("TI", 0, b, w[0], 0)] if b != zero else [])
    if t[0] in SIMPLE:
        name, sign = SIMPLE[t[0]]
        return [(name, int(t[1], 16), "0x" + t[3][-40:].lower(), sign * w[0], w[1])]
    if t[0] == LIQUIDATION:
        # data: liquidator, receiveShares, debt restored, drawn shares, (3 premium words), collateral amount, collateral shares, shares to liquidator
        coll, debt, user = int(t[1], 16), int(t[2], 16), "0x" + t[3][-40:].lower()
        rows = [("LD", debt, user, -w[3], w[2]), ("LC", coll, user, -w[8], w[7])]
        if w[1]:
            rows.append(("LR", coll, "0x" + format(w[0], "040x"), w[9], 0))
        return rows
    if t[0] == DEFICIT:
        return [("X", int(t[1], 16), "0x" + t[2][-40:].lower(), -w[0], 0)]
    return []


class Archive:
    def __init__(self, cache):
        self.dir, self.cursor_path = os.path.join(cache, "events"), os.path.join(cache, "cursor.json")
        self.users_path = os.path.join(cache, "users.txt")
        os.makedirs(self.dir, exist_ok=True)
        self.cursor = load(self.cursor_path, {})
        self.users = open(self.users_path, encoding="utf-8").read().split() if os.path.exists(self.users_path) else []
        self.uid = {a: i for i, a in enumerate(self.users)}
        self.rows, self.caps, self.dirty = [], load(os.path.join(cache, "cap_events.json"), []), set()
        self.caps_path = os.path.join(cache, "cap_events.json")
        for f in sorted(os.listdir(self.dir)):
            if f.endswith(".csv"):
                with open(os.path.join(self.dir, f), encoding="utf-8") as fh:
                    for line in fh:
                        p = line.rstrip("\n").split(",")
                        self.rows.append((int(p[0]), int(p[1]), int(p[2]), int(p[3]), p[4], int(p[5]), int(p[6]), int(p[7]), int(p[8])))

    def update(self, reg, end, log=print):
        """Fetch logs of every spoke from its cursor to block `end`. Nothing is written to disk until commit()."""
        self.end, seen = end, {(r[0], r[1]) for r in self.rows}
        for i, s in enumerate(reg["spokes"]):
            if s["kind"] == "other":
                continue
            frm = self.cursor.get(s["address"], K.HUB_FIRST_BLOCK - 1) + 1
            if frm > end:
                continue
            got = logs(s["address"], frm, end)
            for r in got:
                if r["_k"] in seen:
                    continue
                ts = int(r["timeStamp"], 16)
                for typ, rid, user, dsh, amt in decode(r, s["kind"]):
                    if user not in self.uid:
                        self.uid[user] = len(self.users)
                        self.users.append(user)
                    self.rows.append((r["_k"][0], r["_k"][1], ts, i, typ, rid, self.uid[user], dsh, amt))
                    self.dirty.add(S.utc_day(ts)[:7])
            log(f"  {s['name']}: {len(got)} new logs")
        self.rows.sort(key=lambda r: (r[0], r[1]))
        frm = self.cursor.get("caps", K.HUB_FIRST_BLOCK - 1) + 1
        if frm <= end:
            for r in logs(K.HUB, frm, end, CAPS):
                w = words(r["data"])
                self.caps.append({"block": r["_k"][0], "log": r["_k"][1], "ts": int(r["timeStamp"], 16), "asset": int(r["topics"][1], 16),
                                  "spoke": "0x" + r["topics"][2][-40:].lower(), "add": w[0], "draw": w[1], "tx": r["transactionHash"]})

    def commit(self, reg):
        """Called only after the replay matched the contracts."""
        for m in self.dirty:
            p = os.path.join(self.dir, m + ".csv")
            with open(p + ".tmp", "w", encoding="utf-8", newline="\n") as f:
                for r in self.rows:
                    if S.utc_day(r[2])[:7] == m:
                        f.write(",".join(map(str, r)) + "\n")
            os.replace(p + ".tmp", p)
        with open(self.users_path, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(self.users) + "\n")
        save(self.caps_path, self.caps)
        for s in reg["spokes"]:
            self.cursor[s["address"]] = self.end
        self.cursor["caps"] = self.end
        save(self.cursor_path, self.cursor)

    def replay(self, ends):
        """ends: [(day, last block)] in order. Yields (day, supplied, drawn), each {(spoke index, reserve id): {user index: shares}}.
        The dictionaries are reused between days: copy what must be kept."""
        sup, debt, k = defaultdict(lambda: defaultdict(int)), defaultdict(lambda: defaultdict(int)), 0
        for d, b in ends:
            while k < len(self.rows) and self.rows[k][0] <= b:
                _, _, _, s, typ, rid, uid, dsh, _ = self.rows[k]
                m = (sup if typ in SUPPLY_SIDE else debt)[s, rid]
                m[uid] += dsh
                if m[uid] == 0:
                    del m[uid]
                k += 1
            yield d, sup, debt


def caps_at(caps, blocks):
    """{(asset, spoke): [[add, draw] at each block]}; None before the first configuration."""
    by = defaultdict(list)
    for c in sorted(caps, key=lambda c: (c["block"], c["log"])):
        by[c["asset"], c["spoke"]].append(c)
    out = {}
    for k, ev in by.items():
        bs = [e["block"] for e in ev]
        out[k] = [None if (n := bisect_right(bs, b)) == 0 else [ev[n - 1]["add"], ev[n - 1]["draw"]] for b in blocks]
    return out

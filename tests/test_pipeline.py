"""Offline unit tests: hashing and decoding, event replay, health factors, wording, validation and publishing."""
import io
import os
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from monitor import build as B, chain as C, config as K, events as E, evm, findings as F, net, risk as R, series as S  # noqa: E402
from monitor.validate import Report  # noqa: E402

A1, A2, LIQ = "0x" + "a1" * 20, "0x" + "a2" * 20, "0x" + "bb" * 20


def word(*xs):
    return "0x" + "".join(evm.pad(x) for x in xs)


def log(topics, *data):
    return {"topics": [topics[0]] + ["0x" + evm.pad(t) for t in topics[1:]], "data": word(*data)}


class Evm(unittest.TestCase):
    def test_keccak_known_values(self):
        self.assertEqual(evm.keccak(b"").hex(), "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470")
        self.assertEqual(evm.sel("totalSupply()"), "18160ddd")
        self.assertEqual(evm.sel("balanceOf(address)"), "70a08231")
        self.assertEqual(E.TRANSFER, "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef")

    def test_reverted_and_short_results(self):
        self.assertIsNone(evm.u(None))
        self.assertIsNone(evm.u("0x"))
        self.assertIsNone(evm.u(word(7), 1))
        self.assertEqual(evm.u(word(7, 9), 1), 9)

    def test_logs_paging_has_no_gaps_or_duplicates(self):
        chain = [{"blockNumber": hex(b), "logIndex": hex(i) if i else "0x", "n": (b, i)} for b in range(10, 30) for i in range(3)]
        old = evm.http_json

        def fake(url, **k):
            q = dict(p.split("=") for p in url.split("?")[1].split("&"))
            hit = [dict(r) for r in chain if int(q["fromBlock"]) <= int(r["blockNumber"], 16) <= int(q["toBlock"])]
            return {"status": "1", "result": hit[:int(q["offset"])]}
        evm.http_json = fake
        try:
            got = evm.logs("0x0", 10, 29, page=7)
        finally:
            evm.http_json = old
        self.assertEqual([r["n"] for r in got], [r["n"] for r in chain])


class RateLimit(unittest.TestCase):
    def run_with(self, retry_after):
        """The first answer is HTTP 429, the second is fine. Returns (result or error text, requests sent, pause set)."""
        sent, old = [], (net.urllib.request.urlopen, net._wait, dict(net._next))

        def fake(req, timeout=0):
            sent.append(req)
            if len(sent) == 1:
                raise net.urllib.error.HTTPError("https://x", 429, "slow down", {"Retry-After": retry_after}, None)
            return io.BytesIO(b'{"ok": 1}')
        net.urllib.request.urlopen, net._wait = fake, lambda kind: None
        net._next.clear()
        try:
            t = time.time()
            try:
                res = net.http_json("https://x?q=1", kind="rpc")
            except net.FetchError as e:
                res = str(e)
            return res, len(sent), net._next.get("rpc", t) - t
        finally:
            net.urllib.request.urlopen, net._wait = old[:2]
            net._next.clear()
            net._next.update(old[2])

    def test_short_wait_is_kept_in_full(self):
        res, sent, pause = self.run_with("120")
        self.assertEqual((res, sent), ({"ok": 1}, 2))
        self.assertGreaterEqual(pause, 119)

    def test_long_wait_stops_instead_of_retrying(self):
        res, sent, _ = self.run_with("3591")
        self.assertIn("wait 3591 s", res)
        self.assertEqual(sent, 1)


class Replay(unittest.TestCase):
    def rows(self, *logs):
        return [r for x in logs for r in E.decode(x, "lending")]

    def test_supply_borrow_signs(self):
        r = self.rows(log([E.SUPPLY, 3, 0, A1], 100, 110), log([E.WITHDRAW, 3, 0, A1], 40, 44), log([E.BORROW, 1, 0, A1], 9, 10))
        self.assertEqual(r, [("S", 3, A1, 100, 110), ("W", 3, A1, -40, 44), ("B", 1, A1, 9, 10)])

    def test_liquidation_moves_shares_to_liquidator_only_when_asked(self):
        data = (int(LIQ, 16), 1, 500, 480, 0, 0, 0, 600, 590, 550)
        r = self.rows(log([E.LIQUIDATION, 1, 2, A1], *data))
        self.assertEqual(r, [("LD", 2, A1, -480, 500), ("LC", 1, A1, -590, 600), ("LR", 1, LIQ, 550, 0)])
        self.assertEqual(len(self.rows(log([E.LIQUIDATION, 1, 2, A1], data[0], 0, *data[2:]))), 2)

    def test_token_mint_transfer_burn(self):
        z = "0x" + "0" * 40
        d = lambda a, b, v: E.decode(log([E.TRANSFER, a, b], v), "tokenization")  # noqa: E731
        self.assertEqual(d(z, A1, 5), [("TI", 0, A1, 5, 0)])
        self.assertEqual(d(A1, A2, 3), [("TO", 0, A1, -3, 0), ("TI", 0, A2, 3, 0)])
        self.assertEqual(d(A2, z, 3), [("TO", 0, A2, -3, 0)])

    def test_replay_stops_at_each_day_and_archive_round_trips(self):
        with tempfile.TemporaryDirectory() as t:
            a = E.Archive(t)
            a.users, a.uid, a.end, a.dirty = [A1, A2], {A1: 0, A2: 1}, 30, {"2026-08"}
            ts = S.day_start_ts("2026-08-01")
            a.rows = [(10, 0, ts, 0, "S", 0, 0, 100, 1), (20, 0, ts, 0, "S", 0, 1, 50, 1), (25, 1, ts, 0, "W", 0, 0, -100, 1)]
            a.commit({"spokes": [{"address": "0xs"}]})
            b = E.Archive(t)
            self.assertEqual(b.rows, a.rows)
            self.assertEqual(b.cursor["0xs"], 30)
            seen = [(d, dict(sup[0, 0])) for d, sup, _ in b.replay([("d1", 15), ("d2", 24), ("d3", 30)])]
            self.assertEqual(seen, [("d1", {0: 100}), ("d2", {0: 100, 1: 50}), ("d3", {1: 50})])

    def test_caps_at(self):
        ev = [dict(block=10, log=0, asset=1, spoke="s", add=5, draw=0), dict(block=20, log=0, asset=1, spoke="s", add=9, draw=2)]
        self.assertEqual(E.caps_at(ev, [9, 10, 19, 25])[1, "s"], [None, [5, 0], [5, 0], [9, 2]])


class Risk(unittest.TestCase):
    looper = ([("USDe", 259.0, 0.93)], [("USDT", 230.0)])

    def test_health(self):
        self.assertAlmostEqual(R.health(*self.looper), 259 * 0.93 / 230)
        self.assertIsNone(R.health([("USDe", 1, 0.9)], []))

    def test_scenarios_move_only_their_own_assets(self):
        acc = {("s", "loop"): self.looper, ("s", "avax"): ([("WAVAX", 100.0, 0.7)], [("USDC", 65.0)]), ("s", "lst"): ([("sAVAX", 100.0, 0.95)], [("WAVAX", 93.0)])}
        r = R.stress(acc, "loop")
        at = lambda k, p: next(x for x in r[k] if x["shock"] == p)  # noqa: E731
        self.assertEqual(at("crypto", 10)["debt"], 65.0)          # sAVAX and WAVAX fall together, the looper is untouched
        self.assertFalse(at("crypto", 10)["largest"])
        self.assertEqual(at("usde", 3)["debt"], 0)
        self.assertEqual((at("usde", 5)["debt"], at("usde", 5)["largest"]), (230.0, True))
        self.assertEqual(at("savax", 3)["debt"], 93.0)

    def test_drop_to_one(self):
        x = R.drop_to_one(*self.looper, "USDe")
        self.assertAlmostEqual(R.health(*self.looper, lambda s: 1 - x / 100 if s == "USDe" else 1), 1)
        self.assertIsNone(R.drop_to_one([("WAVAX", 9, .5)], [("USDT", 1)], "USDe"))

    def test_bands_cover_everything(self):
        self.assertEqual([R.band_of(h) for h in (0.5, 1, 1.0199, 1.02, 1.99, 2, 1e9, None)], [0, 1, 1, 2, 6, 7, 7, 7])


class Wording(unittest.TestCase):
    def ch(self, a, b, p, r):
        return {"total": a + b + p + r, "a": a, "b": b, "protocol": p, "rest": r}

    def test_direction_and_verdict(self):
        v, s = F.answer(self.ch(50e6, 40e6, 5e6, 5e6), 90)
        self.assertEqual(v, "Not broad growth so far")
        self.assertIn("grew by $100.0M in the last 90 days: 50% from the largest borrower", s)
        self.assertEqual(F.answer(self.ch(10e6, 0, 0, 90e6), 90)[0], "Mostly broad growth")
        self.assertEqual(F.answer(self.ch(60e6, 0, 0, 40e6), 90)[0], "Partly broad growth")

    def test_shrinking_and_mixed_signs_use_amounts(self):
        v, s = F.answer(self.ch(-50e6, 0, 0, 10e6), 90)
        self.assertEqual(v, "Deposits are shrinking")
        self.assertIn("fell by $40.0M", s)
        self.assertIn("everyone else +$10.0M", s)
        v, s = F.answer(self.ch(50e6, 0, 0, -10e6), 90)
        self.assertEqual(v, "Not broad growth so far")
        self.assertNotIn("%", s)

    def facts(self, **k):
        x = dict(rest_then=50e6, rest_now=56e6, days=90, a=A1, a_dep_share=45.0, a_debt_share=93.0, a_hf=1.0443, day="2026-12-21", usde_share=90.0, usde_share_prev=80.0,
                 usde_in=9e6, usde_supply=10e6, cap=dict(asset="USDC", spoke="Main", side="supply", used=5e6, cap=10e6, pct=50.0))
        x.update(k)
        return " ".join(f["text"] for f in F.build(x))

    def test_findings_follow_the_data(self):
        self.assertIn("rose from $50.0M to $56.0M (+12.0%)", self.facts())
        self.assertIn("fell from $50.0M to $40.0M (-20.0%)", self.facts(rest_now=40e6))
        self.assertIn("were little changed", self.facts(rest_now=50e6))
        self.assertIn("up from 80.0%", self.facts())
        self.assertIn("down from 95.0%", self.facts(usde_share_prev=95.0))
        near = dict(asset="WAVAX", spoke="AVAX Correlated", side="borrow", used=1238750.0, cap=1.25e6, pct=99.1)
        self.assertIn("1.24M of 1.25M WAVAX, 99.1%", self.facts(cap=near))
        self.assertIn("12.5 of 300.0 WETH.e", self.facts(cap=dict(near, asset="WETH.e", used=12.5, cap=300.0)))
        self.assertEqual(len(F.build(dict(rest_then=1, rest_now=2, days=90, a=A1, a_dep_share=1, a_debt_share=1, a_hf=None, day="d", usde_share=1, usde_share_prev=None, usde_in=1, usde_supply=1, cap=None))), 3)

    def test_no_causes_or_owners(self):
        for bad in ("because", "due to", "owned", "liquidation is", "\u2014", "\u2013"):
            self.assertNotIn(bad, self.facts())


class ValidateAndPublish(unittest.TestCase):
    def test_tolerance_and_missing(self):
        r = Report("2026-01-02")
        r.compare_series("x", "x", {"a": 100, "b": 100}, {"a": 100.5, "b": 102}, ["a", "b"], tol_pct=1.0)
        r.compare_series("y", "y", {"a": 1}, {}, ["a"], tol_pct=1.0)
        r.compare_series("z", "z", {"a": 100}, {"a": 200}, ["a"], tol_pct=1.0, hard=False)
        self.assertEqual([c["status"] for c in r.checks], ["fail", "fail", "warn"])
        self.assertTrue(r.failed())

    def test_failure_keeps_last_good_data(self):
        with tempfile.TemporaryDirectory() as t:
            old = B.DATA, B.CACHE, B.build
            B.DATA, B.CACHE = t, os.path.join(t, "cache")
            try:
                good, bad = Report("2026-01-01"), Report("2026-01-02")
                good.require("a", "a", True)
                bad.require("a", "a", False, "broken")
                data = {n: {"v": 1} for n in B.FILES + ("meta",)}
                data["meta"] = {"last_complete_day": "2026-01-01"}
                B.build = lambda: (data, good)
                self.assertEqual(B.main(), 0)
                before = {f: C.load(os.path.join(t, f), None) for f in os.listdir(t) if f.endswith(".json")}
                self.assertEqual(B.main(), 0)                      # same numbers: nothing is rewritten
                self.assertEqual(before, {f: C.load(os.path.join(t, f), None) for f in os.listdir(t) if f.endswith(".json")})
                B.build = lambda: ({n: {"v": 2} for n in B.FILES + ("meta",)}, bad)
                self.assertEqual(B.main(), 2)
                self.assertEqual(C.load(os.path.join(t, "growth.json"), None), {"v": 1})
                h = C.load(os.path.join(t, "health.json"), None)
                self.assertEqual((h["status"], h["last_good_day"], len(h["failed_checks"])), ("failed", "2026-01-01", 1))

                def boom():
                    raise RuntimeError("source down")
                B.build = boom
                self.assertEqual(B.main(), 1)
                self.assertEqual(C.load(os.path.join(t, "health.json"), None)["status"], "error")
                B.build = lambda: (data, good)
                self.assertEqual(B.main(), 0)                      # recovery clears the failed state even if the numbers did not change
                self.assertEqual(C.load(os.path.join(t, "health.json"), None)["status"], "ok")
            finally:
                B.DATA, B.CACHE, B.build = old

    def test_day_file_months(self):
        with tempfile.TemporaryDirectory() as t:
            f = C.DayFile(t)
            f.fill(["2026-07-31", "2026-08-01"], lambda d: {"d": d, "v": 1}, workers=1, log=lambda *_: None)
            self.assertEqual(sorted(os.listdir(t)), ["2026-07.jsonl", "2026-08.jsonl"])
            self.assertEqual(sorted(C.DayFile(t).rows), ["2026-07-31", "2026-08-01"])

    def test_config_sane(self):
        self.assertFalse(K.CRYPTO & K.STABLE)
        self.assertTrue(all(a == a.lower() for a in list(K.PROTOCOL) + list(K.LENDING_SPOKES)))
        self.assertEqual([hi for _, _, hi in K.BANDS][:-1], [lo for _, lo, _ in K.BANDS][1:])


if __name__ == "__main__":
    unittest.main()

"""The published JSON must hold every column the page reads, day by day, and the parts must add up to the totals.

Also: every chart placed in index.html is defined, every defined chart is placed, and no long dashes reach the page.
"""
import json
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as f:
        return f.read()


def data(name):
    return json.loads(read("data", name + ".json"))


def charts():
    src = read("assets", "charts.js")
    return json.loads(src[src.index("window.CHARTS =") + len("window.CHARTS ="):].strip().rstrip(";"))


class FrontendContract(unittest.TestCase):
    def test_every_column_exists_and_has_every_day(self):
        problems, cache = [], {}
        for cid, c in charts().items():
            f = cache.setdefault(c["file"], data(c["file"]))
            blocks = [(o["id"], f.get(o["id"])) for o in f["options"]] if c.get("select") else [(c.get("path", ""), f.get(c["path"]) if c.get("path") else f)]
            self.assertTrue(blocks, cid)
            for name, b in blocks:
                if not b or "dates" not in b:
                    problems.append(f"{cid}: block '{name}' missing")
                    continue
                keys = {s[0] for v in c["views"] for s in v["series"]} | {v["total"] for v in c["views"] if v.get("total")}
                problems += [f"{cid}/{name}: column '{k}' missing or wrong length" for k in keys if len(b.get(k, [])) != len(b["dates"])]
        self.assertEqual(problems, [], "\n" + "\n".join(problems))

    def test_stacks_add_up_to_their_total(self):
        cache = {}
        for cid, c in charts().items():
            for v in c["views"]:
                if v["type"] != "stack":
                    continue
                f = cache.setdefault(c["file"], data(c["file"]))
                b = f[c["path"]] if c.get("path") else f
                for i, d in enumerate(b["dates"]):
                    t = b[v["total"]][i] or 0
                    s = sum(b[k[0]][i] or 0 for k in v["series"])
                    self.assertAlmostEqual(s, t, delta=max(1.0, abs(t) * 1e-6), msg=f"{cid} {v.get('id', '')} {d}")

    def test_page_places_every_chart_once(self):
        placed = re.findall(r'data-chart="(\w+)"', read("index.html"))
        self.assertEqual(len(placed), len(set(placed)))
        self.assertEqual(set(placed), set(charts()))

    def test_all_files_cover_the_same_days(self):
        m = data("meta")
        for n in ("split", "growth", "concentration", "usde", "rates", "activity"):
            d = data(n)["dates"]
            self.assertEqual((d[0], d[-1]), (m["start"], m["last_complete_day"]), n)

    def test_plain_text(self):
        text = read("index.html") + read("assets", "app.js") + read("assets", "charts.js") + read("README.md") + json.dumps(data("overview"), ensure_ascii=False)
        self.assertNotRegex(text, "[\u2013\u2014]")

    def test_overview(self):
        o = data("overview")
        self.assertGreaterEqual(len(o["findings"]), 3)
        self.assertEqual([c["days"] for c in o["changes"]], [7, 30, 90, None])
        for c in o["changes"]:
            self.assertAlmostEqual(sum(c["dep"][k] for k in ("a", "b", "protocol", "rest")), c["dep"]["total"], delta=1)


if __name__ == "__main__":
    unittest.main()

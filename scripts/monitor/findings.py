"""Sentences for the top of the page. Wording follows the sign of the data; it describes changes and never gives causes."""


def money(v):
    a = abs(v)
    s = f"${a / 1e9:.2f}B" if a >= 999.95e6 else f"${a / 1e6:.1f}M" if a >= 1e6 else f"${a / 1e3:.0f}K" if a >= 1e3 else f"${a:.0f}"
    return s


def amount(v):
    """Token amounts with enough digits to tell use from cap."""
    return f"{v / 1e6:.2f}M" if v >= 1e6 else f"{v / 1e3:.1f}K" if v >= 1e3 else f"{v:.1f}"


def signed(v):
    return ("+" if v >= 0 else "-") + money(v)


def moved(a, b, noun="", eps=0.0005):
    """'rose from X to Y' / 'fell from X to Y' / 'was little changed at Y'."""
    if a and abs(b / a - 1) < eps:
        return f"{noun}was little changed at {money(b)}"
    return f"{noun}{'rose' if b > a else 'fell'} from {money(a)} to {money(b)}"


def pct_of(x, total):
    p = x / total * 100
    return "less than 1%" if 0 < p < 1 else f"{p:.0f}%"


def short(a):
    return a[:6] + "..." + a[-4:]


def answer(change, days):
    """change: {total, a, b, protocol, rest} in USD over `days`. Returns (verdict, sentence)."""
    t, parts = change["total"], [change["a"], change["b"], change["protocol"], change["rest"]]
    names = ["the largest borrower", "the next largest supplier", "protocol contracts", "everyone else"]
    span = f"in the last {days} days"
    if t > 0:
        share = change["rest"] / t
        verdict = ("Mostly broad growth" if share > 0.5 else "Partly broad growth" if share >= 0.1 else "Not broad growth so far")
        if all(p >= 0 for p in parts):
            body = ", ".join(f"{pct_of(p, t)} from {n}" for p, n in zip(parts, names) if p > 0)
            return verdict, f"Deposits grew by {money(t)} {span}: {body}."
    elif t < 0:
        verdict = "Deposits are shrinking"
    else:
        return "No change", f"Deposits did not change {span}."
    body = ", ".join(f"{n} {signed(p)}" for p, n in zip(parts, names))
    return verdict, f"Deposits {'grew' if t > 0 else 'fell'} by {money(t)} {span}: {body}."


def build(x):
    """x: plain numbers prepared by build.py. Returns four findings, each {title, text}."""
    out = []
    a, b = x["rest_then"], x["rest_now"]
    ch = f" ({(b / a - 1) * 100:+.1f}%)" if a else ""
    out.append({"title": "Everyone else", "text":
                f"Without the largest borrower, the next largest supplier and protocol contracts, {moved(a, b, 'deposits ').replace('was little', 'were little')}{ch} in {x['days']} days."})
    s = f"One wallet, {short(x['a'])}, holds {x['a_dep_share']:.1f}% of deposits and {x['a_debt_share']:.1f}% of debt."
    if x.get("a_hf"):
        s += f" Its health factor was {x['a_hf']:.4f} at the end of {x['day']}."
    out.append({"title": "Concentration", "text": s})
    n, p = x["usde_share"], x["usde_share_prev"]
    if p is None:
        tail = "."
    elif abs(n - p) < 0.05:
        tail = f", unchanged from 30 days earlier."
    else:
        tail = f", {'up' if n > p else 'down'} from {p:.1f}% 30 days earlier."
    out.append({"title": "USDe", "text": f"{n:.1f}% of all USDe on Avalanche ({x['usde_in'] / 1e6:.1f}M of {x['usde_supply'] / 1e6:.1f}M) sits in Aave V4{tail}"})
    c = x["cap"]
    if c:
        out.append({"title": "Caps", "text": f"The fullest cap in use is the {c['asset']} {c['side']} cap on {c['spoke']}: {amount(c['used'])} of {amount(c['cap'])} {c['asset']}, {c['pct']:.1f}%."})
    return out

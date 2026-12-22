"""Keccak, ABI encoding, Multicall3 at a fixed block, day boundaries and paged event logs. Standard library only."""
from . import config as K
from .net import FetchError, http_json, rpc

MULTICALL = "0xca11bde05977b3631167028862be2a173976ca11"
_ROT = [[0, 36, 3, 41, 18], [1, 44, 10, 45, 2], [62, 6, 43, 15, 61], [28, 55, 25, 21, 56], [27, 20, 39, 8, 14]]
_M = (1 << 64) - 1


def _round_constants():
    out, r = [], 1
    for _ in range(24):
        c = 0
        for j in range(7):
            if r & 1:
                c ^= 1 << ((1 << j) - 1)
            r = (r << 1) ^ (0x171 if r & 0x80 else 0)
        out.append(c)
    return out


_RC = _round_constants()


def _rol(x, n):
    return ((x << n) | (x >> (64 - n))) & _M if n else x


def keccak(b):
    a, rate = [[0] * 5 for _ in range(5)], 136
    p = bytearray(b) + b"\x01"
    p += bytes(-len(p) % rate)
    p[-1] |= 0x80
    for o in range(0, len(p), rate):
        for i in range(17):
            a[i % 5][i // 5] ^= int.from_bytes(p[o + 8 * i:o + 8 * i + 8], "little")
        for rc in _RC:
            c = [a[x][0] ^ a[x][1] ^ a[x][2] ^ a[x][3] ^ a[x][4] for x in range(5)]
            d = [c[x - 1] ^ _rol(c[(x + 1) % 5], 1) for x in range(5)]
            a = [[a[x][y] ^ d[x] for y in range(5)] for x in range(5)]
            t = [[0] * 5 for _ in range(5)]
            for x in range(5):
                for y in range(5):
                    t[y][(2 * x + 3 * y) % 5] = _rol(a[x][y], _ROT[x][y])
            a = [[t[x][y] ^ ((~t[(x + 1) % 5][y]) & _M & t[(x + 2) % 5][y]) for y in range(5)] for x in range(5)]
            a[0][0] ^= rc
    return b"".join(a[i % 5][i // 5].to_bytes(8, "little") for i in range(4))


_sel = {}


def sel(sig):
    if sig not in _sel:
        _sel[sig] = keccak(sig.encode()).hex()[:8]
    return _sel[sig]


def topic(sig):
    return "0x" + keccak(sig.encode()).hex()


def pad(x):
    return (format(x, "x") if isinstance(x, int) else x.lower().replace("0x", "")).rjust(64, "0")


def enc(sig, *args):
    return sel(sig) + "".join(pad(a) for a in args)


def words(h):
    h = h[2:]
    return [int(h[i:i + 64], 16) for i in range(0, len(h) - 63, 64)]


def u(h, i=0):
    """i-th 32-byte word of a call result as an integer; None when the call reverted or returned nothing."""
    return None if h is None or len(h) < 66 + 64 * i else int(h[2 + 64 * i:66 + 64 * i], 16)


def addr(h, i=0):
    return None if h is None or len(h) < 66 + 64 * i else "0x" + h[2 + 64 * i + 24:66 + 64 * i].lower()


def text(h):
    if h is None or len(h) < 130:
        return None
    b = bytes.fromhex(h[2:])
    n = int.from_bytes(b[32:64], "big")
    return b[64:64 + n].decode(errors="replace")


def multicall(calls, block, chunk=250):
    """[(address, calldata)] -> [hex result or None when that call reverted], all read at one block."""
    out = []
    for c0 in range(0, len(calls), chunk):
        part = calls[c0:c0 + chunk]
        heads, body, off = [], "", 32 * len(part)
        for to, d in part:
            n = len(d) // 2
            t = pad(to) + pad(1) + pad(96) + pad(n) + d + "00" * (-n % 32)
            heads.append(pad(off))
            body += t
            off += len(t) // 2
        data = "0x" + sel("aggregate3((address,bool,bytes)[])") + pad(32) + pad(len(part)) + "".join(heads) + body
        r = rpc("eth_call", [{"to": MULTICALL, "data": data}, hex(block)])[2:]

        def w(i, r=r):
            return int(r[2 * i:2 * i + 64], 16)
        base = w(0)
        if w(base) != len(part):
            raise FetchError("multicall: wrong number of results")
        for i in range(len(part)):
            p = base + 32 + w(base + 32 + 32 * i)
            q = p + w(p + 32)
            out.append("0x" + r[2 * q + 64:2 * q + 64 + 2 * w(q)] if w(p) else None)
    return out


_ts = {}


def block_ts(n):
    if n not in _ts:
        _ts[n] = int(rpc("eth_getBlockByNumber", [hex(n), False])["timestamp"], 16)
    return _ts[n]


def last_block_before(ts):
    """Last block with timestamp < ts. Routescan gives a hint; the answer is always confirmed with RPC timestamps."""
    lo, hi = K.HUB_FIRST_BLOCK, None
    try:
        j = http_json(f"{K.ROUTESCAN}?module=block&action=getblocknobytime&closest=after&timestamp={ts}", kind="routescan", tries=3)
        n = int(j["result"])
        for _ in range(12):
            if block_ts(n) < ts:
                n += 1
            elif block_ts(n - 1) >= ts:
                n -= 1
            else:
                return n - 1
    except (FetchError, ValueError, KeyError, TypeError):
        pass
    hi = int(rpc("eth_blockNumber", []), 16)
    if block_ts(hi) < ts:
        raise FetchError(f"chain head is before {ts}")
    while hi - lo > 1:                                        # block_ts(lo) < ts <= block_ts(hi)
        mid = (lo + hi) // 2
        lo, hi = (mid, hi) if block_ts(mid) < ts else (lo, mid)
    return lo


def logs(address, start, end, topic0=None, page=1000):
    """Every log of a contract in [start, end] from Routescan: block-range paging, de-duplicated, in chain order."""
    out, frm = {}, start
    t = f"&topic0={topic0}" if topic0 else ""
    while frm <= end:
        j = http_json(f"{K.ROUTESCAN}?module=logs&action=getLogs&address={address}{t}&fromBlock={frm}&toBlock={end}&page=1&offset={page}",
                      kind="routescan", timeout=90)
        rows = j.get("result")
        if not isinstance(rows, list) or (not rows and "no records" not in str(j.get("message", "")).lower() and str(j.get("status")) != "1"):
            raise FetchError(f"routescan logs: {str(j)[:200]}")
        for r in rows:
            i = r["logIndex"]
            r["_k"] = (int(r["blockNumber"], 16), int(i, 16) if len(i) > 2 else 0)
            out[r["_k"]] = r
        if len(rows) < page:
            break
        last = max(r["_k"][0] for r in rows)
        if last == frm:
            raise FetchError(f"block {frm} alone fills a page of logs")
        frm = last                                            # re-read the last block: it may be cut by the page end
    return [out[k] for k in sorted(out)]

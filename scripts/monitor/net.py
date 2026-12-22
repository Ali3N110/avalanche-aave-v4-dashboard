"""HTTP, JSON-RPC and GraphQL helpers: timeouts, retries with backoff, one rate limit per host. No third-party packages."""
import json
import random
import threading
import time
import urllib.error
import urllib.request

from . import config as K

UA = "Mozilla/5.0 (compatible; data-pipeline/1.0)"
RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504, 520, 522, 524}
GAP = {"rpc": 1.0, "routescan": 0.4, "api": 0.15}            # seconds between requests, shared by all threads
MAX_WAIT = 600                                               # a longer Retry-After ends the run; the next run resumes from the cache
_lock, _next = threading.Lock(), {}


class FetchError(RuntimeError):
    pass


def _wait(kind):
    with _lock:
        t = max(time.time(), _next.get(kind, 0.0))
        _next[kind] = t + GAP[kind]
    d = t - time.time()
    if d > 0:
        time.sleep(d)


def _pause(kind, seconds):
    with _lock:
        _next[kind] = max(_next.get(kind, 0.0), time.time() + seconds)


def http_json(url, body=None, kind="api", tries=8, timeout=60, base_delay=1.5):
    """GET (or POST when body is given) and parse JSON. Retries network errors and retryable statuses."""
    data = json.dumps(body).encode() if body is not None else None
    h = {"User-Agent": UA, "Accept": "application/json"}
    if data is not None:
        h["Content-Type"] = "application/json"
    last = None
    for attempt in range(tries):
        _wait(kind)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=timeout) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}"
            if e.code not in RETRY_STATUS:
                break
            if e.code == 429:                                  # rate limited: every thread pauses, not only this one
                ra = e.headers.get("Retry-After") if e.headers else None
                wait = int(ra) if ra and ra.isdigit() else min(5 * 2 ** attempt, 60)
                if wait > MAX_WAIT:
                    raise FetchError(f"{url.split('?')[0]}: rate limited, the server asks to wait {wait} s") from None
                _pause(kind, wait)
                continue
        except Exception as e:  # noqa: BLE001 (network, timeout, bad JSON)
            last = f"{type(e).__name__}: {e}"
        if attempt < tries - 1:
            time.sleep(min(base_delay * (2 ** attempt), 30) + random.random())
    raise FetchError(f"{url.split('?')[0]}: {last}")


def rpc(method, params, tries=6):
    last = None
    for attempt in range(tries):
        j = http_json(K.RPC, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, kind="rpc", timeout=60)
        if "error" not in j:
            return j["result"]
        last = str(j["error"])[:200]
        if not any(w in last.lower() for w in ("time", "rate", "limit", "busy", "unavailable", "internal")):
            break
        time.sleep(1.5 * (2 ** attempt) + random.random())
    raise FetchError(f"{method}: {last}")


def gql(url, query, variables=None):
    j = http_json(url, {"query": query, "variables": variables or {}})
    if j.get("errors") or not j.get("data"):
        raise FetchError(f"{url}: {json.dumps(j.get('errors'))[:300]}")
    return j["data"]

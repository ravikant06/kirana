"""
Steady shopping traffic for Kirana (K4): the "normal" that logs, metrics and alerts are compared to.

Runs as one pod (infra/k8s/external/traffic.yaml) and calls the backend and payment-mock the way
shoppers and their browsers do. Python standard library only.

Every few seconds it re-reads /config/traffic.json (a ConfigMap): change the rate there and the
generator follows within about a minute (the time Kubernetes takes to update a mounted ConfigMap).

One session = one shopper visit, picked from the mix:
  browse   list a product page, open 1-3 products
  cart     browse, add 1-2 products to the cart, leave (the cart stays: a real abandoned cart)
  buy      browse, add 1-3 products, place an order, then pay: success / declined / walk away
           (walk away leaves the order CREATED; the backend's expiry job closes it later)
  chat     one question to the AI assistant (costs a Gemini call: default rate 0)

Each shopper account is used by one session at a time (the backend rate-limits per shopper, D43).
A restocker tops up any product whose stock falls below a threshold, so hours of orders never run
the shop dry. A summary line every minute: sessions, orders, paid, declined, errors, p95 latency.
"""
import json
import os
import queue
import random
import threading
import time
import urllib.error
import urllib.request
import uuid

API = os.getenv("API_URL", "http://backend-web.kirana:8080")
AI = os.getenv("AI_URL", "http://ai-api.kirana:8000")
PAY = os.getenv("PAY_URL", "http://payment-mock.external:8090")     # the checkout page's origin
CONFIG = os.getenv("CONFIG_FILE", "/config/traffic.json")
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "ravi@kirana.test")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "kirana123")
SHOPPER_PASSWORD = "traffic-pass-123"

DEFAULTS = {
    "sessions_per_minute": 30,
    "mix": {"browse": 0.5, "cart": 0.15, "buy": 0.35, "chat": 0.0},
    "pay": {"success": 0.9, "declined": 0.05, "walk_away": 0.05},
    "shoppers": 20,                # accounts, and the most sessions running at once
    "restock_below": 20,
    "restock_to": 200,
    "chat_questions": ["Can I return a damaged item?", "How long does delivery take?",
                       "Do you have basmati rice?", "What is your refund policy?"],
}

# --------------------------------------------------------------------------- config (hot reload)
_config = dict(DEFAULTS)
_config_mtime = 0.0


def config():
    global _config, _config_mtime
    try:
        mtime = os.stat(CONFIG).st_mtime
        if mtime != _config_mtime:
            with open(CONFIG) as f:
                _config = {**DEFAULTS, **json.load(f)}
            _config_mtime = mtime
            log(f"config loaded: {json.dumps(_config, separators=(',', ':'))}")
    except FileNotFoundError:
        pass
    except Exception as e:                       # a broken edit keeps the last good config
        log(f"config error, keeping the previous one: {e}")
    return _config


def log(msg):
    print(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), msg, flush=True)


# --------------------------------------------------------------------------- stats
class Stats:
    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        self.counts = {}
        self.latencies = []

    def add(self, key, n=1):
        with self.lock:
            self.counts[key] = self.counts.get(key, 0) + n

    def latency(self, ms):
        with self.lock:
            self.latencies.append(ms)

    def take(self):
        with self.lock:
            counts, lat = self.counts, sorted(self.latencies)
            self.reset()
        p95 = lat[int(len(lat) * 0.95) - 1] if lat else 0
        return counts, len(lat), p95


stats = Stats()


# --------------------------------------------------------------------------- HTTP
class HttpError(Exception):
    def __init__(self, status, body):
        super().__init__(f"HTTP {status}: {body[:200]}")
        self.status = status


def call(method, url, body=None, token=None, idempotent=False, timeout=30, stream=False):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if idempotent:
        headers["Idempotency-Key"] = str(uuid.uuid4())
    if stream:
        headers["Accept"] = "text/event-stream"
    data = json.dumps(body).encode() if body is not None else None
    started = time.monotonic()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, method=method, headers=headers),
                                    timeout=timeout) as r:
            raw = r.read()
        stats.latency((time.monotonic() - started) * 1000)
        return raw.decode() if stream else (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        stats.latency((time.monotonic() - started) * 1000)
        stats.add("5xx" if e.code >= 500 else f"{e.code}")
        raise HttpError(e.code, e.read().decode(errors="replace"))
    except Exception:
        stats.add("conn_error")                  # refused, reset, timeout
        raise


# --------------------------------------------------------------------------- accounts
def login(email, password):
    return call("POST", f"{API}/auth/login", {"email": email, "password": password})["accessToken"]


class Shoppers:
    """A pool of shopper accounts; a session borrows one and gives it back."""

    def __init__(self):
        self.free = queue.Queue()
        self.count = 0

    def grow_to(self, n):
        while self.count < n:
            email = f"traffic-shopper-{self.count + 1:03d}@kirana.test"
            try:
                call("POST", f"{API}/users", {"name": f"Traffic Shopper {self.count + 1}", "email": email,
                                              "password": SHOPPER_PASSWORD})
            except HttpError as e:
                if e.status != 409:              # 409: the account exists from an earlier run
                    raise
            self.free.put({"email": email, "token": login(email, SHOPPER_PASSWORD)})
            self.count += 1

    def borrow(self):
        try:
            return self.free.get(timeout=5)
        except queue.Empty:
            return None


shoppers = Shoppers()


def with_relogin(user, fn):
    """Tokens expire; on a 401 sign in again and retry once."""
    try:
        return fn(user["token"])
    except HttpError as e:
        if e.status != 401:
            raise
        user["token"] = login(user["email"], SHOPPER_PASSWORD)
        return fn(user["token"])


# --------------------------------------------------------------------------- sessions
_products = []                                   # in-stock product ids, refreshed by browsing


def browse(token):
    page = call("GET", f"{API}/products?page={random.randint(0, 3)}&size=12", token=token)
    ids = [p["id"] for p in page["content"] if p.get("stock", 0) > 0]
    if ids:
        _products[:] = ids
    for pid in random.sample(ids, min(len(ids), random.randint(1, 3))):
        call("GET", f"{API}/products/{pid}", token=token)
    return ids


def fill_cart(token, ids, n):
    for pid in random.sample(ids, min(len(ids), n)):
        call("POST", f"{API}/cart/items", {"productId": pid, "quantity": random.randint(1, 2)},
             token=token, idempotent=True)


def empty_cart(token):
    for item in call("GET", f"{API}/cart", token=token)["items"]:
        call("DELETE", f"{API}/cart/items/{item['productId']}", token=token)


def buy(token, ids):
    cfg = config()
    empty_cart(token)                            # a left-over abandoned cart would join this order
    fill_cart(token, ids, random.randint(1, 3))
    placed = call("POST", f"{API}/orders", {"paymentProvider": "mock"}, token=token, idempotent=True)
    stats.add("orders")
    order, session = placed["order"], placed["payment"]
    if session is None:                          # gateway unavailable: "pay later"
        stats.add("pay_unavailable")
        return
    outcome = random.choices(list(cfg["pay"]), weights=list(cfg["pay"].values()))[0]
    if outcome == "walk_away":
        stats.add("walked_away")
        return
    # What the checkout page in the browser does (payment-mock's own origin), then the shop's verify.
    result = call("POST", f"{PAY}/checkout/{session['gatewayOrderId']}/attempt",
                  {"outcome": "success" if outcome == "success" else "failed"})
    if "error" in result:
        stats.add("declined")
        return
    call("POST", f"{API}/orders/{order['id']}/payment/verify",
         {"gatewayOrderId": result["razorpay_order_id"], "paymentId": result["razorpay_payment_id"],
          "signature": result["razorpay_signature"]}, token=token)
    stats.add("paid")


def chat(token):
    question = random.choice(config()["chat_questions"])
    call("POST", f"{AI}/v1/chat", {"message": question}, token=token, timeout=120, stream=True)
    stats.add("chats")


def session(kind, user):
    def run(token):
        if kind == "chat":
            return chat(token)
        ids = browse(token)
        if kind == "cart" and ids:
            fill_cart(token, ids, random.randint(1, 2))
        elif kind == "buy" and ids:
            buy(token, ids)

    try:
        with_relogin(user, run)
        stats.add(f"session_{kind}")
    except Exception as e:
        stats.add("failed_sessions")
        log(f"session {kind} failed for {user['email']}: {e}")
    finally:
        shoppers.free.put(user)


# --------------------------------------------------------------------------- background loops
def restocker():
    admin = {"email": ADMIN_EMAIL, "token": None}
    while True:
        cfg = config()
        try:
            if admin["token"] is None:
                admin["token"] = login(ADMIN_EMAIL, ADMIN_PASSWORD)
            page = call("GET", f"{API}/products?page=0&size=100", token=admin["token"])
            for p in page["content"]:
                if p.get("stock", 0) < cfg["restock_below"]:
                    call("PUT", f"{API}/products/{p['id']}/inventory", {"quantity": cfg["restock_to"]},
                         token=admin["token"])
                    stats.add("restocked")
        except HttpError as e:
            if e.status == 401:
                admin["token"] = None
            log(f"restock failed: {e}")
        except Exception as e:
            log(f"restock failed: {e}")
        time.sleep(60)


def reporter():
    while True:
        time.sleep(60)
        counts, requests, p95 = stats.take()
        errors = counts.get("5xx", 0) + counts.get("conn_error", 0)
        rate = config()["sessions_per_minute"]
        log(f"summary rate_target={rate}/min requests={requests} errors={errors} p95_ms={p95:.0f} "
            + " ".join(f"{k}={v}" for k, v in sorted(counts.items())))


def main():
    log(f"traffic generator: api={API} pay={PAY} config={CONFIG}")
    cfg = config()
    while True:                                  # the backend may not be up yet
        try:
            shoppers.grow_to(cfg["shoppers"])
            break
        except Exception as e:
            log(f"waiting for the backend: {e}")
            time.sleep(5)
    threading.Thread(target=restocker, daemon=True).start()
    threading.Thread(target=reporter, daemon=True).start()
    log(f"{shoppers.count} shoppers ready")

    while True:
        cfg = config()
        shoppers.grow_to(cfg["shoppers"])
        rate = cfg["sessions_per_minute"]
        if rate <= 0:
            time.sleep(5)
            continue
        # Poisson arrivals: random gaps averaging 60/rate seconds, like independent shoppers.
        time.sleep(random.expovariate(rate / 60))
        user = shoppers.borrow()
        if user is None:                         # every shopper busy: the system is slower than the load
            stats.add("skipped_busy")
            continue
        kind = random.choices(list(cfg["mix"]), weights=list(cfg["mix"].values()))[0]
        threading.Thread(target=session, args=(kind, user), daemon=True).start()


if __name__ == "__main__":
    main()

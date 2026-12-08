"""
Steady load through the Gateway while something happens (a rollout), then a count of what failed.

    python3 infra/k8s/tests/rollout_load.py --seconds 60 --workers 10 [--url http://localhost/api/products]

Prints one summary line, e.g. "total 4123  ok 4120  failed 3  {'503': 3}", and exits 1 if anything failed.
A failure is any non-200 status or a connection error/timeout.
"""
import argparse
import collections
import threading
import time
import urllib.error
import urllib.request

ap = argparse.ArgumentParser()
ap.add_argument("--url", default="http://localhost/api/products")
ap.add_argument("--seconds", type=float, default=60)
ap.add_argument("--workers", type=int, default=10)
args = ap.parse_args()

counts = collections.Counter()
lock = threading.Lock()
end = time.time() + args.seconds


def worker():
    while time.time() < end:
        try:
            with urllib.request.urlopen(args.url, timeout=5) as r:
                r.read()
                key = str(r.status)
        except urllib.error.HTTPError as e:
            key = str(e.code)
        except Exception as e:                       # refused, reset, timeout
            key = type(e).__name__
        with lock:
            counts[key] += 1


threads = [threading.Thread(target=worker) for _ in range(args.workers)]
for t in threads:
    t.start()
for t in threads:
    t.join()

total = sum(counts.values())
failed = total - counts["200"]
print(f"total {total}  ok {counts['200']}  failed {failed}  {dict((k, v) for k, v in counts.items() if k != '200')}")
raise SystemExit(1 if failed else 0)

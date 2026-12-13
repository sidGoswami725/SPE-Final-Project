#!/usr/bin/env python3
"""CPU load for the backend HorizontalPodAutoscaler demonstration (docs/kubernetes.md, "Autoscaling").

Sends concurrent GET /api/matches/<id>/replay requests through the Kubernetes frontend (localhost:8090,
which proxies /api to the backend Service and so spreads them over all backend pods). The replay endpoint
is not cached: every request recomputes the win probability for every ball of the chase, so it costs real
backend CPU. The match ids come from GET /api/matches and are used in turn.

At the same time it checks GET /health once per --health-interval seconds, so the run also records whether
the application stayed healthy. Progress is printed every --report seconds; a summary at the end.
It stops by itself after --duration seconds (or on Ctrl+C / SIGTERM) and leaves nothing running.

This script only produces load. Whether CPU actually rose and the HPA reacted must be checked separately
(kubectl top, kubectl get hpa; see scripts/hpa_watch.sh).

Python 3.8+ standard library only; runs in WSL and on Windows.

Examples:
  python3 scripts/hpa_load.py --duration 240 --concurrency 8
  python3 scripts/hpa_load.py --duration 30 --concurrency 1      # short measurement

Exit status: 0 if every load request and every health check succeeded, 1 otherwise, 2 on usage errors.
"""

import argparse
import json
import signal
import sys
import threading
import time
import urllib.error
import urllib.request

STOP = threading.Event()


def _request_stop(signum, frame):  # noqa: ARG001 - signal handler signature
    STOP.set()


def get(url, timeout):
    """GET url; returns (HTTP status or None, seconds, error text or None). Never raises."""
    started = time.monotonic()
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            resp.read()
            return resp.status, time.monotonic() - started, None
    except urllib.error.HTTPError as exc:
        return exc.code, time.monotonic() - started, None
    except Exception as exc:  # noqa: BLE001 - timeouts, refused connections: recorded, not raised
        return None, time.monotonic() - started, type(exc).__name__


class Stats:
    def __init__(self):
        self.lock = threading.Lock()
        self.ok = 0
        self.failed = 0
        self.errors = {}
        self.latencies = []

    def add(self, status, seconds, error):
        with self.lock:
            if status == 200:
                self.ok += 1
                self.latencies.append(seconds)
            else:
                self.failed += 1
                key = f"HTTP {status}" if status is not None else error
                self.errors[key] = self.errors.get(key, 0) + 1

    def snapshot(self):
        with self.lock:
            return self.ok, self.failed, dict(self.errors), list(self.latencies)


def percentile(values, pct):
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(pct / 100 * (len(ordered) - 1))))]


def load_worker(base, match_ids, offset, step, timeout, stats):
    i = offset
    while not STOP.is_set():
        mid = match_ids[i % len(match_ids)]
        stats.add(*get(f"{base}/api/matches/{mid}/replay", timeout))
        i += step


def health_worker(base, interval, timeout, stats):
    while not STOP.is_set():
        stats.add(*get(f"{base}/health", timeout))
        STOP.wait(interval)


def fetch_match_ids(base, timeout, limit):
    with urllib.request.urlopen(f"{base}/api/matches", timeout=timeout) as resp:
        data = json.load(resp)
    ids = [m["match_id"] for m in data["matches"]]
    return ids[:limit] if limit else ids


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default="http://localhost:8090")
    parser.add_argument("--duration", type=float, default=240, help="seconds of load (default 240)")
    parser.add_argument("--concurrency", type=int, default=8, help="parallel load requests (default 8)")
    parser.add_argument("--timeout", type=float, default=30.0, help="per-request timeout in seconds (default 30)")
    parser.add_argument("--matches", type=int, default=50, help="number of match ids to cycle through (default 50)")
    parser.add_argument("--health-interval", type=float, default=1.0, help="seconds between /health checks")
    parser.add_argument("--report", type=float, default=15.0, help="seconds between progress lines")
    args = parser.parse_args(argv)
    if args.duration <= 0 or args.concurrency < 1 or args.matches < 1:
        parser.error("--duration must be > 0, --concurrency and --matches >= 1")

    signal.signal(signal.SIGINT, _request_stop)
    signal.signal(signal.SIGTERM, _request_stop)
    base = args.base_url.rstrip("/")
    try:
        match_ids = fetch_match_ids(base, args.timeout, args.matches)
    except Exception as exc:  # noqa: BLE001
        print(f"cannot read {base}/api/matches: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    if not match_ids:
        print("no matches returned by /api/matches", file=sys.stderr)
        return 1

    load, health = Stats(), Stats()
    threads = [threading.Thread(target=load_worker, daemon=True,
                                args=(base, match_ids, n, args.concurrency, args.timeout, load))
               for n in range(args.concurrency)]
    threads.append(threading.Thread(target=health_worker, daemon=True,
                                    args=(base, args.health_interval, min(args.timeout, 5.0), health)))
    started = time.monotonic()
    print(f"{time.strftime('%H:%M:%S')} start: {args.concurrency} parallel replay requests over "
          f"{len(match_ids)} matches via {base}, {args.duration:.0f} s; /health every {args.health_interval:g} s",
          flush=True)
    for t in threads:
        t.start()

    last_ok, last_t = 0, started
    while not STOP.is_set():
        STOP.wait(min(args.report, max(0.0, started + args.duration - time.monotonic())))
        now = time.monotonic()
        if now >= started + args.duration:
            STOP.set()
        ok, failed, _, lat = load.snapshot()
        h_ok, h_failed, _, _ = health.snapshot()
        rate = (ok - last_ok) / max(now - last_t, 1e-9)
        recent = lat[last_ok:]
        print(f"{time.strftime('%H:%M:%S')} t={now - started:5.0f}s  replay ok={ok} failed={failed} "
              f"rate={rate:5.1f}/s p50={percentile(recent, 50) * 1000:6.0f}ms "
              f"p95={percentile(recent, 95) * 1000:6.0f}ms | health ok={h_ok} failed={h_failed}", flush=True)
        last_ok, last_t = ok, now

    for t in threads:
        t.join(timeout=args.timeout + 1)
    elapsed = time.monotonic() - started
    ok, failed, errors, lat = load.snapshot()
    h_ok, h_failed, h_errors, h_lat = health.snapshot()
    print(f"{time.strftime('%H:%M:%S')} done after {elapsed:.0f} s")
    print(f"  replay : {ok} ok, {failed} failed {errors or ''}; {ok / max(elapsed, 1e-9):.1f}/s; "
          f"p50 {percentile(lat, 50) * 1000:.0f} ms, p95 {percentile(lat, 95) * 1000:.0f} ms")
    print(f"  health : {h_ok} ok, {h_failed} failed {h_errors or ''}; "
          f"max {max(h_lat, default=0) * 1000:.0f} ms")
    return 0 if failed == 0 and h_failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

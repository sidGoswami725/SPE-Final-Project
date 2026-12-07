#!/usr/bin/env python3
"""Continuous HTTP probe that measures availability during a rolling update.

Sends one GET request every --interval seconds to --url (default: /version through the Kubernetes
frontend at localhost:8090, which proxies it to the backend), records every result, and prints a
summary when it stops (after --duration seconds, or on Ctrl+C / SIGTERM). Because /version reports the
commit that answered, the summary shows when traffic moved from the old version to the new one (and
which pods served it, for images whose /version also reports an "instance").

A request counts as failed if it gets anything other than HTTP 200, times out, or the connection
fails. "Zero downtime" means: failed == 0 for the whole run.

Modes:
  new        (default) a new TCP connection per request, like independent clients
  keepalive  one persistent connection, reconnecting after errors (a long-lived client)

Optional, keepalive mode only:
  --retry-reused  when a request on a *reused* connection fails without any HTTP response (the server
                  closed the idle connection), retry it once on a fresh connection, as browsers and
                  most HTTP clients do for idempotent requests. The original failure is still recorded
                  and counted as failed; the retry outcome is reported separately ("retry" section).

Python 3.8+ standard library only; runs in WSL and on Windows.

Examples:
  python3 scripts/rollout_probe.py --duration 60 --csv /tmp/probe.csv
  python3 scripts/rollout_probe.py --mode keepalive --interval 0.05      # stop with Ctrl+C
  python3 scripts/rollout_probe.py --mode keepalive --retry-reused --duration 60

Exit status: 0 if every request succeeded on its first attempt, 1 if any first attempt failed (even if
a retry recovered it), 2 on usage errors.
"""

import argparse
import csv
import http.client
import json
import signal
import sys
import time
from datetime import datetime
from urllib.parse import urlsplit

_stop = False


def _request_stop(signum, frame):  # noqa: ARG001 - signal handler signature
    global _stop
    _stop = True


def _iso(ts):
    return datetime.fromtimestamp(ts).isoformat(timespec="milliseconds")


def _short(commit):
    return commit[:12] if commit else "-"


class Prober:
    def __init__(self, url, timeout, keepalive):
        parts = urlsplit(url)
        if parts.scheme != "http" or not parts.hostname:
            raise ValueError("only http://host[:port]/path URLs are supported")
        self.host = parts.hostname
        self.port = parts.port or 80
        self.path = (parts.path or "/") + (("?" + parts.query) if parts.query else "")
        self.timeout = timeout
        self.keepalive = keepalive
        self.conn = None

    def _close(self):
        if self.conn is not None:
            try:
                self.conn.close()
            except OSError:
                pass
        self.conn = None

    def request(self):
        started = time.monotonic()
        wall = time.time()
        # A connection is only kept between requests after it has served one, so an existing
        # connection object means this request reuses a keep-alive connection.
        result = {"ts": wall, "ok": False, "status": 0, "latency_ms": 0.0,
                  "git_commit": "", "instance": "", "error": "", "reused": self.conn is not None}
        try:
            if self.conn is None:
                self.conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
            self.conn.request("GET", self.path,
                              headers={"Connection": "keep-alive" if self.keepalive else "close"})
            response = self.conn.getresponse()
            body = response.read()
            result["status"] = response.status
            result["ok"] = response.status == 200
            if not result["ok"]:
                result["error"] = "HTTP %d" % response.status
            try:
                data = json.loads(body.decode("utf-8"))
                result["git_commit"] = str(data.get("git_commit", ""))
                result["instance"] = str(data.get("instance", ""))
            except (ValueError, UnicodeDecodeError, AttributeError):
                pass
            if not self.keepalive or response.will_close:
                self._close()
        except (OSError, http.client.HTTPException) as exc:
            result["error"] = "%s: %s" % (type(exc).__name__, str(exc)[:120])
            self._close()
        result["latency_ms"] = round((time.monotonic() - started) * 1000, 1)
        return result


def probe_once(prober, retry_reused=False):
    """Send one logical request and return its result.

    With retry_reused, a failure with no HTTP response (status 0) on a reused keep-alive connection is
    retried once. The failed connection was already closed by Prober.request, so the retry always uses
    a fresh connection. The original result keeps ok=False; the retry is attached under "retry".
    """
    result = prober.request()
    if retry_reused and not result["ok"] and result["reused"] and result["status"] == 0:
        result["retry"] = prober.request()
    return result


def _max_gap(timestamps):
    max_gap, gap_at = 0.0, None
    for previous, current in zip(timestamps, timestamps[1:]):
        if current - previous > max_gap:
            max_gap, gap_at = current - previous, previous
    return max_gap, gap_at


def summarise_retries(results):
    """Separate report for --retry-reused. Initial outcomes are not changed by retries."""
    initial_failures = [r for r in results if not r["ok"]]
    retried = [r for r in results if "retry" in r]
    recovered = [r for r in retried if r["retry"]["ok"]]
    final_success_ts = sorted([r["ts"] for r in results if r["ok"]] + [r["retry"]["ts"] for r in recovered])
    gap, gap_at = _max_gap(final_success_ts)
    return {
        "enabled": True,
        "initial_failures": len(initial_failures),
        "retries_attempted": len(retried),
        "retries_recovered": len(recovered),
        "final_unrecovered_failures": len(initial_failures) - len(recovered),
        "max_gap_between_final_successes_s": round(gap, 3),
        "max_gap_final_started_at": _iso(gap_at) if gap_at else None,
        "retried_requests": [
            {"time": _iso(r["ts"]), "original_error": r["error"],
             "retry_ok": r["retry"]["ok"], "retry_status": r["retry"]["status"],
             "retry_latency_ms": r["retry"]["latency_ms"], "retry_error": r["retry"]["error"],
             "retry_git_commit": _short(r["retry"]["git_commit"]),
             "retry_instance": r["retry"]["instance"]}
            for r in retried],
    }


def _percentile(values, pct):
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(pct / 100.0 * (len(ordered) - 1)))))
    return ordered[index]


def summarise(results, started, finished):
    ok = [r for r in results if r["ok"]]
    failed = [r for r in results if not r["ok"]]

    max_gap, gap_at = 0.0, None
    for previous, current in zip(ok, ok[1:]):
        gap = current["ts"] - previous["ts"]
        if gap > max_gap:
            max_gap, gap_at = gap, previous["ts"]

    errors = {}
    for r in failed:
        errors[r["error"]] = errors.get(r["error"], 0) + 1

    commits = {}
    for r in ok:
        c = commits.setdefault(r["git_commit"] or "unknown",
                               {"count": 0, "first_seen": r["ts"], "last_seen": r["ts"], "instances": set()})
        c["count"] += 1
        c["last_seen"] = r["ts"]
        if r["instance"]:
            c["instances"].add(r["instance"])

    instances = {}
    for r in ok:
        if r["instance"]:
            i = instances.setdefault(r["instance"], {"count": 0, "commit": _short(r["git_commit"]),
                                                     "first_seen": r["ts"], "last_seen": r["ts"]})
            i["count"] += 1
            i["last_seen"] = r["ts"]

    ordered = sorted(commits.items(), key=lambda kv: kv[1]["first_seen"])
    transitions = []
    for (old, o), (new, n) in zip(ordered, ordered[1:]):
        transitions.append({"from": _short(old), "to": _short(new),
                            "first_new": _iso(n["first_seen"]), "last_old": _iso(o["last_seen"]),
                            "overlap_s": round(o["last_seen"] - n["first_seen"], 3)})

    latencies = [r["latency_ms"] for r in ok]
    elapsed = max(finished - started, 1e-9)
    return {
        "started": _iso(started), "finished": _iso(finished), "duration_s": round(elapsed, 1),
        "requests": len(results), "succeeded": len(ok), "failed": len(failed),
        "success_rate_pct": round(100.0 * len(ok) / len(results), 3) if results else 0.0,
        "requests_per_s": round(len(results) / elapsed, 1),
        "errors": errors,
        "first_failure": _iso(failed[0]["ts"]) if failed else None,
        "last_failure": _iso(failed[-1]["ts"]) if failed else None,
        "max_gap_between_successes_s": round(max_gap, 3),
        "max_gap_started_at": _iso(gap_at) if gap_at else None,
        "latency_ms": {"p50": _percentile(latencies, 50), "p95": _percentile(latencies, 95),
                       "max": max(latencies) if latencies else 0.0},
        "commits": {_short(k): {"count": v["count"], "first_seen": _iso(v["first_seen"]),
                                "last_seen": _iso(v["last_seen"]), "instances": sorted(v["instances"])}
                    for k, v in ordered},
        "instances": {k: {"count": v["count"], "commit": v["commit"], "first_seen": _iso(v["first_seen"]),
                          "last_seen": _iso(v["last_seen"])}
                      for k, v in sorted(instances.items(), key=lambda kv: kv[1]["first_seen"])},
        "transitions": transitions,
    }


def print_summary(s, url, mode):
    print("\n========== rollout_probe summary ==========")
    print("URL / mode       : %s (%s connection per request)" % (url, "new" if mode == "new" else "one keep-alive"))
    print("Window           : %s -> %s (%.1fs)" % (s["started"], s["finished"], s["duration_s"]))
    print("Requests         : %d sent, %d succeeded, %d FAILED (%.3f%% success, %.1f req/s)"
          % (s["requests"], s["succeeded"], s["failed"], s["success_rate_pct"], s["requests_per_s"]))
    if s["failed"]:
        print("Failures         : %s (first %s, last %s)" % (s["errors"], s["first_failure"], s["last_failure"]))
    print("Longest gap      : %.3fs between successful responses%s"
          % (s["max_gap_between_successes_s"],
             (" (from %s)" % s["max_gap_started_at"]) if s["max_gap_started_at"] else ""))
    print("Latency (ms)     : p50 %.1f, p95 %.1f, max %.1f"
          % (s["latency_ms"]["p50"], s["latency_ms"]["p95"], s["latency_ms"]["max"]))
    for commit, c in s["commits"].items():
        print("Commit %-12s : %5d responses, %s -> %s, pods: %s"
              % (commit, c["count"], c["first_seen"], c["last_seen"], ", ".join(c["instances"]) or "not reported"))
    for t in s["transitions"]:
        print("Transition       : %s -> %s, first new %s, last old %s, overlap %.3fs"
              % (t["from"], t["to"], t["first_new"], t["last_old"], t["overlap_s"]))
    retry = s.get("retry")
    if retry:
        print("Retry (reused)   : initial failures %d, retries attempted %d, recovered %d, final unrecovered %d"
              % (retry["initial_failures"], retry["retries_attempted"], retry["retries_recovered"],
                 retry["final_unrecovered_failures"]))
        print("Longest gap incl.: %.3fs between successful responses, counting recovered retries"
              % retry["max_gap_between_final_successes_s"])
        for x in retry["retried_requests"]:
            print("  retried %s: %s -> retry %s in %.1f ms%s"
                  % (x["time"], x["original_error"], "OK" if x["retry_ok"] else "FAILED (%s)" % x["retry_error"],
                     x["retry_latency_ms"],
                     (" via %s" % x["retry_instance"]) if x["retry_instance"] else ""))
    result = "ZERO FAILED REQUESTS" if s["failed"] == 0 and s["requests"] else "%d FAILED REQUESTS" % s["failed"]
    if retry and s["failed"]:
        result += " (%d recovered by one retry on a fresh connection, %d unrecovered)" % (
            retry["retries_recovered"], retry["final_unrecovered_failures"])
    print("RESULT           : %s" % result)


CSV_COLUMNS = ["time", "ok", "status", "latency_ms", "git_commit", "instance", "error"]
# Appended only with --retry-reused; the first columns keep their meaning (the first attempt).
CSV_RETRY_COLUMNS = ["reused", "retried", "retry_ok", "retry_status", "retry_latency_ms",
                     "retry_git_commit", "retry_instance", "retry_error"]


def write_csv(path, results, retry_reused=False):
    with open(path, "w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(CSV_COLUMNS + (CSV_RETRY_COLUMNS if retry_reused else []))
        for r in results:
            row = [_iso(r["ts"]), int(r["ok"]), r["status"], r["latency_ms"], r["git_commit"], r["instance"], r["error"]]
            if retry_reused:
                x = r.get("retry")
                row += [int(r["reused"]), int(x is not None)] + (
                    [int(x["ok"]), x["status"], x["latency_ms"], x["git_commit"], x["instance"], x["error"]]
                    if x else ["", "", "", "", "", ""])
            writer.writerow(row)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://localhost:8090/version")
    parser.add_argument("--interval", type=float, default=0.1, help="seconds between requests (default 0.1)")
    parser.add_argument("--duration", type=float, default=0, help="seconds to run; 0 = until Ctrl+C/SIGTERM")
    parser.add_argument("--timeout", type=float, default=2.0, help="per-request timeout in seconds (default 2)")
    parser.add_argument("--mode", choices=["new", "keepalive"], default="new")
    parser.add_argument("--csv", help="write every request to this CSV file")
    parser.add_argument("--summary-json", help="write the summary to this JSON file")
    parser.add_argument("--retry-reused", action="store_true",
                        help="keepalive mode only: retry once on a fresh connection when a reused connection "
                             "fails without a response; the original failure is still reported")
    args = parser.parse_args(argv)
    if args.interval <= 0 or args.timeout <= 0 or args.duration < 0:
        parser.error("--interval and --timeout must be > 0, --duration >= 0")
    if args.retry_reused and args.mode != "keepalive":
        parser.error("--retry-reused only applies to --mode keepalive")

    try:
        prober = Prober(args.url, args.timeout, args.mode == "keepalive")
    except ValueError as exc:
        parser.error(str(exc))

    signal.signal(signal.SIGINT, _request_stop)
    signal.signal(signal.SIGTERM, _request_stop)

    print("rollout_probe: %s every %.3fs (%s mode%s)%s - Ctrl+C to stop"
          % (args.url, args.interval, args.mode, ", retry-reused" if args.retry_reused else "",
             (", for %.0fs" % args.duration) if args.duration else ""),
          flush=True)

    results, seen, last_beat = [], set(), time.monotonic()
    started = time.time()
    next_at = time.monotonic()
    while not _stop:
        r = probe_once(prober, args.retry_reused)
        results.append(r)
        if not r["ok"]:
            print("%s FAIL  %s (%.1f ms)" % (_iso(r["ts"]), r["error"], r["latency_ms"]), flush=True)
            if "retry" in r:
                x = r["retry"]
                print("%s RETRY %s (%.1f ms)%s" % (_iso(x["ts"]), "OK" if x["ok"] else "FAILED: " + x["error"],
                                                   x["latency_ms"], (" via %s" % x["instance"]) if x["instance"] else ""),
                      flush=True)
        elif (r["git_commit"], r["instance"]) not in seen:
            seen.add((r["git_commit"], r["instance"]))
            print("%s first response from commit %s via %s" % (_iso(r["ts"]), _short(r["git_commit"]),
                                                                r["instance"] or "unknown instance"), flush=True)
        if time.monotonic() - last_beat >= 5:
            last_beat = time.monotonic()
            print("%s %d requests, %d failed" % (_iso(time.time()), len(results),
                                                 sum(1 for x in results if not x["ok"])), flush=True)
        if args.duration and time.time() - started >= args.duration:
            break
        next_at += args.interval
        delay = next_at - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        else:
            next_at = time.monotonic()
    finished = time.time()

    if args.csv:
        write_csv(args.csv, results, args.retry_reused)

    summary = summarise(results, started, finished)
    if args.retry_reused:
        summary["retry"] = summarise_retries(results)
    print_summary(summary, args.url, args.mode)
    if args.summary_json:
        with open(args.summary_json, "w") as handle:
            json.dump(summary, handle, indent=2)
    return 0 if summary["failed"] == 0 and summary["requests"] > 0 else 1


if __name__ == "__main__":
    sys.exit(main())

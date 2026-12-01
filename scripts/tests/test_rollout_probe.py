"""Tests for scripts/rollout_probe.py (standard library only).

Run from the repository root:
    python3 -m unittest discover -s scripts/tests -v

A local HTTP/1.1 test server either keeps connections open, or closes each connection after one
response *without* a "Connection: close" header, which reproduces a terminating pod closing an idle
keep-alive connection: the client still believes the connection is reusable, and its next request on
it fails without any HTTP response.
"""

import contextlib
import csv
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import rollout_probe  # noqa: E402

COMMIT = "0123456789abcdef0123456789abcdef01234567"

ORIGINAL_CSV_COLUMNS = ["time", "ok", "status", "latency_ms", "git_commit", "instance", "error"]
ORIGINAL_SUMMARY_KEYS = {
    "started", "finished", "duration_s", "requests", "succeeded", "failed", "success_rate_pct",
    "requests_per_s", "errors", "first_failure", "last_failure", "max_gap_between_successes_s",
    "max_gap_started_at", "latency_ms", "commits", "instances", "transitions",
}


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def handle(self):  # called once per TCP connection
        with self.server.lock:
            self.server.connections += 1
            self.connection_number = self.server.connections
        super().handle()

    def do_GET(self):  # noqa: N802
        body = json.dumps({"git_commit": COMMIT, "instance": "conn-%d" % self.connection_number}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        if self.server.close_after_response:
            self.close_connection = True  # close silently: no "Connection: close" header was sent

    def log_message(self, *args):
        pass


class _Server:
    def __init__(self, close_after_response):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.httpd.daemon_threads = True
        self.httpd.lock = threading.Lock()
        self.httpd.connections = 0
        self.httpd.close_after_response = close_after_response
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.url = "http://127.0.0.1:%d/version" % self.httpd.server_address[1]
        self.stopped = False

    @property
    def connections(self):
        return self.httpd.connections

    def stop(self):
        if not self.stopped:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.stopped = True


def _send(prober, count, retry_reused=False, pause=0.05):
    results = []
    for _ in range(count):
        results.append(rollout_probe.probe_once(prober, retry_reused))
        time.sleep(pause)  # let the server finish closing a connection before the next request
    return results


class ProbeBehaviourTests(unittest.TestCase):
    def setUp(self):
        self.servers = []

    def tearDown(self):
        for server in self.servers:
            server.stop()

    def server(self, close_after_response):
        server = _Server(close_after_response)
        self.servers.append(server)
        return server

    def prober(self, url, timeout, keepalive):
        prober = rollout_probe.Prober(url, timeout=timeout, keepalive=keepalive)
        self.addCleanup(prober._close)  # close a kept keep-alive connection when the test ends
        return prober

    def test_normal_keepalive_requests_reuse_one_connection(self):
        server = self.server(close_after_response=False)
        prober = self.prober(server.url, timeout=2, keepalive=True)

        results = _send(prober, 5, retry_reused=True)

        self.assertTrue(all(r["ok"] for r in results))
        self.assertEqual([r["reused"] for r in results], [False, True, True, True, True])
        self.assertTrue(all("retry" not in r for r in results))
        self.assertEqual(server.connections, 1)
        self.assertEqual({r["git_commit"] for r in results}, {COMMIT})

    def test_reused_connection_closed_by_server_fails_without_retry_when_disabled(self):
        server = self.server(close_after_response=True)
        prober = self.prober(server.url, timeout=2, keepalive=True)

        first, second, third = _send(prober, 3, retry_reused=False)

        self.assertTrue(first["ok"])
        self.assertFalse(second["ok"])
        self.assertTrue(second["reused"])
        self.assertEqual(second["status"], 0)
        self.assertNotEqual(second["error"], "")
        self.assertNotIn("retry", second)
        self.assertTrue(third["ok"])          # the prober reconnects on its own afterwards
        self.assertFalse(third["reused"])

    def test_retry_on_fresh_connection_recovers_but_original_failure_is_kept(self):
        server = self.server(close_after_response=True)
        prober = self.prober(server.url, timeout=2, keepalive=True)

        first, second = _send(prober, 2, retry_reused=True)

        self.assertTrue(first["ok"])
        self.assertFalse(second["ok"], "the original failed attempt must stay a failure")
        self.assertTrue(second["reused"])
        self.assertIn("retry", second)
        self.assertTrue(second["retry"]["ok"])
        self.assertFalse(second["retry"]["reused"], "the retry must use a fresh connection")
        self.assertEqual(second["retry"]["git_commit"], COMMIT)

        summary = rollout_probe.summarise([first, second], first["ts"], time.time())
        retry = rollout_probe.summarise_retries([first, second])
        self.assertEqual(summary["failed"], 1, "raw failure count must not be reduced by the retry")
        self.assertEqual(summary["succeeded"], 1)
        self.assertEqual((retry["initial_failures"], retry["retries_attempted"], retry["retries_recovered"],
                          retry["final_unrecovered_failures"]), (1, 1, 1, 0))

    def test_retry_that_also_fails_is_reported_as_unrecovered(self):
        server = self.server(close_after_response=True)
        prober = self.prober(server.url, timeout=1, keepalive=True)
        first = rollout_probe.probe_once(prober, retry_reused=True)
        server.stop()                          # nothing is listening any more
        time.sleep(0.05)

        second = rollout_probe.probe_once(prober, retry_reused=True)

        self.assertTrue(first["ok"])
        self.assertFalse(second["ok"])
        self.assertIn("retry", second)
        self.assertFalse(second["retry"]["ok"])
        self.assertNotEqual(second["retry"]["error"], "")
        retry = rollout_probe.summarise_retries([first, second])
        self.assertEqual((retry["initial_failures"], retry["retries_attempted"], retry["retries_recovered"],
                          retry["final_unrecovered_failures"]), (1, 1, 0, 1))

    def test_new_connection_mode_is_unchanged_and_never_retries(self):
        server = self.server(close_after_response=False)
        prober = self.prober(server.url, timeout=1, keepalive=False)

        results = _send(prober, 3, retry_reused=True)
        self.assertTrue(all(r["ok"] for r in results))
        self.assertEqual(server.connections, 3, "new mode opens one connection per request")
        self.assertTrue(all(not r["reused"] for r in results))

        server.stop()
        failure = rollout_probe.probe_once(prober, retry_reused=True)
        self.assertFalse(failure["ok"])
        self.assertNotIn("retry", failure, "a fresh connection failure is never retried")

        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            rollout_probe.main(["--retry-reused", "--url", server.url])
        self.assertEqual(raised.exception.code, 2, "--retry-reused is rejected outside keepalive mode")


class OutputCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.server = _Server(close_after_response=False)
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.server.stop()
        self.tmp.cleanup()

    def _run(self, *extra):
        csv_path = os.path.join(self.tmp.name, "probe.csv")
        json_path = os.path.join(self.tmp.name, "probe.json")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = rollout_probe.main(["--url", self.server.url, "--duration", "0.3", "--interval", "0.1",
                                       "--csv", csv_path, "--summary-json", json_path, *extra])
        with open(csv_path, newline="") as handle:
            header = next(csv.reader(handle))
        with open(json_path) as handle:
            summary = json.load(handle)
        return code, header, summary, out.getvalue()

    def test_option_disabled_keeps_original_csv_json_and_console_output(self):
        for mode in ("new", "keepalive"):
            with self.subTest(mode=mode):
                code, header, summary, console = self._run("--mode", mode)
                self.assertEqual(code, 0)
                self.assertEqual(header, ORIGINAL_CSV_COLUMNS)
                self.assertEqual(set(summary), ORIGINAL_SUMMARY_KEYS)
                self.assertNotIn("retry", console.lower().replace("retry-reused", ""))
                self.assertIn("RESULT           : ZERO FAILED REQUESTS", console)

    def test_option_enabled_appends_retry_columns_and_summary_section(self):
        code, header, summary, console = self._run("--mode", "keepalive", "--retry-reused")
        self.assertEqual(code, 0)
        self.assertEqual(header[:len(ORIGINAL_CSV_COLUMNS)], ORIGINAL_CSV_COLUMNS)
        self.assertEqual(header[len(ORIGINAL_CSV_COLUMNS):], rollout_probe.CSV_RETRY_COLUMNS)
        self.assertEqual(set(summary) - {"retry"}, ORIGINAL_SUMMARY_KEYS)
        self.assertEqual(summary["retry"]["initial_failures"], 0)
        self.assertEqual(summary["retry"]["retries_attempted"], 0)
        self.assertIn("Retry (reused)", console)

    def test_exit_status_stays_failed_when_a_retry_recovers(self):
        self.server.stop()
        self.server = _Server(close_after_response=True)
        code, _, summary, console = self._run("--mode", "keepalive", "--retry-reused")
        self.assertEqual(code, 1, "a recovered retry must not hide the original failure")
        self.assertGreaterEqual(summary["failed"], 1)
        self.assertEqual(summary["retry"]["final_unrecovered_failures"], 0)
        self.assertIn("recovered by one retry", console)


if __name__ == "__main__":
    unittest.main()

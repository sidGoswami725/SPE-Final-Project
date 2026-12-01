"""Tests for scripts/rollout_watch.sh, using a fake `kubectl` placed first on PATH.

Run from the repository root (needs bash, e.g. in WSL):
    python3 -m unittest discover -s scripts/tests -v

The fake kubectl plays back a scripted rollout (one step per `get pods` call) and returns events with
the timestamp shapes Kubernetes produces: lastTimestamp set with eventTime null, eventTime set with
lastTimestamp null, and neither set.
"""

import os
import shutil
import subprocess
import tempfile
import textwrap
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "rollout_watch.sh")

FAKE_KUBECTL = textwrap.dedent(r"""
    #!/usr/bin/env bash
    # Fake kubectl for rollout_watch.sh tests.
    args="$*"
    if [[ "$args" == *"get deploy"* ]]; then echo "2 0 1"; exit 0; fi
    if [[ "$args" == *"get events"* ]]; then
      printf '2099-01-01T00:00:01Z\tnull\tScalingReplicaSet\tScaled up replica set new from 0 to 1\n'
      printf 'null\t2099-01-01T00:00:09.123456Z\tScalingReplicaSet\tScaled down replica set old from 2 to 1\n'
      printf '\tnull\tScalingReplicaSet\tevent without any timestamp\n'
      printf '2000-01-01T00:00:00Z\tnull\tScalingReplicaSet\tevent from before the run\n'
      exit 0
    fi
    if [[ "$args" == *"get pods"* ]]; then
      step=$(cat "$FAKE_STATE" 2>/dev/null || echo 0); echo $((step + 1)) > "$FAKE_STATE"
      O1="old-aaaaa|oldhash|True||repo:old"; O2="old-bbbbb|oldhash|True||repo:old"
      N1N="new-ccccc|newhash|False||repo:new"; N1R="new-ccccc|newhash|True||repo:new"
      N2N="new-ddddd|newhash|False||repo:new"; N2R="new-ddddd|newhash|True||repo:new"
      O1T="old-aaaaa|oldhash|True|2099-01-01T00:00:10Z|repo:old"; O2T="old-bbbbb|oldhash|False|2099-01-01T00:00:20Z|repo:old"
      if [[ "$FAKE_SCENARIO" == good ]]; then
        seq=("$O1\n$O2" "$O1\n$O2\n$N1N" "$O1\n$O2\n$N1R" "$O1T\n$O2\n$N1R\n$N2N" "$O2\n$N1R\n$N2R" "$O2T\n$N1R\n$N2R" "$N1R\n$N2R")
      else  # an old pod goes away before its replacement is Ready, then a 4th pod appears
        seq=("$O1\n$O2" "$O1\n$O2\n$N1N" "$O2\n$N1N" "$O2\n$N1R\n$N2N\nextra-eeeee|newhash|False||repo:new")
      fi
      idx=$(( step < ${#seq[@]} ? step : ${#seq[@]} - 1 ))
      printf "${seq[$idx]}\n"; exit 0
    fi
    echo "fake kubectl: unexpected args: $args" >&2; exit 1
""").lstrip()


@unittest.skipUnless(shutil.which("bash") and os.name != "nt", "needs bash on a POSIX system (run in WSL)")
class RolloutWatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        fake = os.path.join(self.tmp.name, "kubectl")
        with open(fake, "w", newline="\n") as handle:
            handle.write(FAKE_KUBECTL)
        os.chmod(fake, 0o755)

    def tearDown(self):
        self.tmp.cleanup()

    def run_watch(self, scenario, *extra):
        env = dict(os.environ, PATH=self.tmp.name + os.pathsep + os.environ.get("PATH", ""),
                   FAKE_SCENARIO=scenario, FAKE_STATE=os.path.join(self.tmp.name, "step"))
        csv_path = os.path.join(self.tmp.name, "watch.csv")
        proc = subprocess.run(["bash", SCRIPT, "-i", "0.1", "-t", "1", "-o", csv_path, *extra],
                              env=env, capture_output=True, text=True, timeout=30)
        return proc, csv_path

    def event_lines(self, output):
        section = output.split("ReplicaSet events during the run:")[1].split("RESULT")[0]
        return [line.strip() for line in section.splitlines() if line.strip()]

    def test_good_rollout_holds_the_limits(self):
        proc, csv_path = self.run_watch("good")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("Min Ready pods   : 2 (limit >= 2)", proc.stdout)
        self.assertIn("Max running pods : 3 (limit <= 3)", proc.stdout)
        self.assertIn("RESULT           : LIMITS HELD", proc.stdout)
        self.assertIn("ready=2 active=3 terminating=1", proc.stdout)  # surge pod plus one old pod leaving
        with open(csv_path) as handle:
            rows = handle.read().splitlines()
        self.assertEqual(rows[0], "time,pod,template_hash,ready,terminating,image")
        self.assertIn(",old-aaaaa,oldhash,True,false,repo:old", rows[1])

    def test_limit_violations_are_detected(self):
        proc, _ = self.run_watch("bad")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("Min Ready pods   : 1 (limit >= 2)", proc.stdout)
        self.assertIn("Max running pods : 4 (limit <= 3)", proc.stdout)
        self.assertIn("LIMIT BROKEN", proc.stdout)
        self.assertIn("RESULT           : LIMITS BROKEN", proc.stdout)

    def test_event_timestamps_use_last_timestamp_or_event_time_and_never_print_null(self):
        proc, _ = self.run_watch("good")
        events = self.event_lines(proc.stdout)
        self.assertNotIn("null", proc.stdout)
        self.assertEqual(events, [
            "2099-01-01T00:00:01Z\tScalingReplicaSet\tScaled up replica set new from 0 to 1",
            "2099-01-01T00:00:09.123456Z\tScalingReplicaSet\tScaled down replica set old from 2 to 1",
        ])  # the event without a timestamp and the one from before the run are left out


if __name__ == "__main__":
    unittest.main()

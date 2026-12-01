import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from replay import HERE, check_deliveries, json_bytes, replay


class WitnessTests(unittest.TestCase):
    def test_four_arms_and_same_tick_boundary(self):
        result = replay()
        self.assertTrue(result["baseline_matches_original_trace_and_metrics"])
        arms = result["arms"]
        self.assertEqual(
            [(arm["order_arrival_tick"], arm["commit_accepted"], arm["net_value"]) for arm in arms],
            [(10, True, 44), (10, True, 44), (12, True, 44), (13, False, 0)],
        )
        last = arms[-1]
        self.assertEqual(last["locked_attempts"], 1)
        self.assertEqual(last["locked_moves"], 0)
        self.assertEqual(last["assignment"], "AAAA")
        at_boundary = [event["event"] for event in last["events"] if event["tick"] == 13]
        self.assertEqual(at_boundary, ["start", "receive", "commit", "send"])
        replies = [next(event["tick"] for event in arm["events"]
                        if event["event"] == "receive" and event["kind"] == "direct_reply") for arm in arms]
        self.assertEqual(replies, [5, 8, 5, 5])

    def test_independent_transport_catches_extra_delivery_change(self):
        arm = replay()["arms"][2]
        cache_push = next(event for event in arm["events"]
                          if event["event"] == "receive" and event["kind"] == "cache_push")
        cache_push["tick"] += 1
        with self.assertRaisesRegex(ValueError, "Unexpected transport timing"):
            check_deliveries(arm["events"], 1, arm["delayed_packet"], arm["extra_delivery_ticks"])

    def test_isolated_cli_reproduces_reference_bytes_and_checks_hashes(self):
        expected = (HERE / "expected.json").read_bytes()
        self.assertEqual(json_bytes(replay()), expected)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            copied = shutil.copytree(HERE, root / "witness", ignore=shutil.ignore_patterns("__pycache__"))
            output = root / "replayed.json"
            command = [sys.executable, "-B", str(copied / "replay.py"), "--out", str(output)]
            subprocess.run(command, cwd=root, check=True, capture_output=True)
            self.assertEqual(output.read_bytes(), expected)

            case_file = copied / "fixtures" / "case.json"
            case = json.loads(case_file.read_bytes())
            case["latency"] += 1
            case_file.write_bytes(json_bytes(case))
            attempted = subprocess.run(command, cwd=root, capture_output=True)
            self.assertNotEqual(attempted.returncode, 0)
            self.assertIn(b"Freeze mismatch for fixtures/case.json", attempted.stderr)


if __name__ == "__main__":
    unittest.main()

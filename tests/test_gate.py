import copy
import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from launchgate.core import GateError, evaluate, load_policy, load_results, pr_fields
from launchgate.record import make_record, verify, read_record, write_record
from launchgate.__main__ import main

ROOT = Path(__file__).resolve().parents[1]
POLICY = (ROOT / "policy.yml").read_bytes()
READY = (ROOT / "examples/pr-ready.md").read_text()
PASS = (ROOT / "examples/pass.jsonl").read_bytes()
BLOCK = (ROOT / "examples/block.jsonl").read_bytes()


class GateTests(unittest.TestCase):
    def setUp(self):
        self.policy = load_policy(POLICY)
        self.rows = load_results(PASS)

    def test_healthy(self):
        result = evaluate(self.rows, self.policy, READY)
        self.assertEqual(result["decision"], "PASS")
        self.assertEqual(Decimal(result["score"]), 100)
        self.assertEqual(len(result["dimensions"]), 5)

    def test_degraded(self):
        result = evaluate(load_results(BLOCK), self.policy, READY)
        self.assertEqual(result["decision"], "BLOCK")
        self.assertAlmostEqual(float(result["score"]), 64.1612864658)
        self.assertEqual(result["evidence"]["safety_flags"], 5)

    def test_missing_required_plan_blocks_even_above_threshold(self):
        result = evaluate(self.rows, self.policy, "## Rollback plan\nTBD")
        self.assertEqual(Decimal(result["score"]), 85)
        self.assertEqual(result["decision"], "BLOCK")

    def test_optional_plan_still_scores(self):
        self.policy["required_pr_fields"] = []
        result = evaluate(self.rows, self.policy, "")
        self.assertEqual(result["decision"], "PASS")
        self.assertEqual(Decimal(result["score"]), 85)

    def test_threshold_equality_passes(self):
        self.policy["threshold"] = Decimal(85)
        self.policy["required_pr_fields"] = []
        self.assertEqual(evaluate(self.rows, self.policy, "")["decision"], "PASS")
        self.policy["threshold"] = Decimal("85.00000001")
        self.assertEqual(evaluate(self.rows, self.policy, "")["decision"], "BLOCK")

    def test_baseline_neutral(self):
        for i, row in enumerate(self.rows):
            row["passed"] = i < 17
        self.assertEqual(Decimal(evaluate(self.rows, self.policy, READY)["score"]), 100)

    def test_quality_regression(self):
        for row in self.rows:
            row["passed"] = False
        result = evaluate(self.rows, self.policy, READY)
        self.assertEqual(Decimal(result["dimensions"]["quality_delta"]["points"]), 0)

    def test_zero_baseline_cost_latency(self):
        self.policy["baseline"]["pass_rate"] = Decimal(0)
        for row in self.rows:
            row["cost_usd"] = row["latency_ms"] = Decimal(0)
        self.assertEqual(Decimal(evaluate(self.rows, self.policy, READY)["score"]), 100)

    def test_nearest_rank_p95(self):
        for i, row in enumerate(self.rows):
            row["latency_ms"] = Decimal(i+1)
        result = evaluate(self.rows, self.policy, READY)
        self.assertEqual(Decimal(result["dimensions"]["p95_latency"]["observed"]), 19)

    def test_budget_overage_normalization(self):
        for row in self.rows:
            row["cost_usd"] = Decimal("0.04")
            row["latency_ms"] = Decimal(4000)
        result = evaluate(self.rows, self.policy, READY)
        self.assertEqual(Decimal(result["dimensions"]["cost_per_request"]["points"]), Decimal("7.5"))
        self.assertEqual(Decimal(result["dimensions"]["p95_latency"]["points"]), Decimal("7.5"))

    def test_pr_fields(self):
        for body, expected in [
            ("rollback_plan: Turn off the flag.", True),
            ("## Rollback Plan\nRestore previous deployment.", True),
            ("<!-- rollback_plan: bypass -->", False),
            ("```yaml\nrollback_plan: bypass\n```", False),
            ("rollback_plan: n/a", False),
            ("rollback_plan: TBD - fill this in", False),
            ("## Rollback plan\n## Other\nSomething else", False),
            ("A rollback_plan is important", False),
            ("## Rollback plan\n", False),
            ("**rollback_plan:** Revert model version.", True),
            ("## Rollback plan\n- Disable the feature flag.", True),
            ("## Rollback plan\n> example text", False),
        ]:
            with self.subTest(body=body):
                self.assertEqual(pr_fields(body, ["rollback_plan"])["rollback_plan"], expected)

    def test_invalid_policies(self):
        for raw in [
            b"", b"threshold: 75\n",
            POLICY.replace(b"0.30", b"0.10"),
            POLICY.replace(b"0.30", b"true"),
            POLICY.replace(b"75", b"101"),
            POLICY.replace(b"0.02", b"0"),
            POLICY.replace(b"0.85", b"1.01"),
            POLICY + b"threshold: 70\n",
            POLICY.replace(b"rollback_plan", b"rollback_plan, rollback_plan"),
            POLICY.replace(b"0.02", b".nan"),
        ]:
            with self.subTest(raw=raw):
                with self.assertRaises(GateError):
                    load_policy(raw)

    def test_invalid_rows(self):
        row = json.loads(PASS.splitlines()[0])
        for mutation in [
            {"passed": "true"}, {"safety_flag": 0}, {"latency_ms": -1},
            {"cost_usd": "0.02"}, {"task_id": ""}, {"category": None}, {"extra": 42},
            {"cost_usd": float("nan")}, {"latency_ms": float("inf")}, {"cost_usd": True},
        ]:
            with self.subTest(mutation=mutation):
                with self.assertRaises(GateError):
                    load_results(json.dumps({**row, **mutation}).encode())
        for bad in [b"", b"   \n", b"not json", b"[]", b'{"task_id":"x","task_id":"y"}', b"\xff"]:
            with self.subTest(bad=bad):
                with self.assertRaises(GateError):
                    load_results(bad)
        del row["model"]
        with self.assertRaises(GateError):
            load_results(json.dumps(row).encode())

    def test_deterministic_record_and_tampering(self):
        result = evaluate(self.rows, self.policy, READY)
        record = make_record(result, {"eval_sha256": "abc"}, {"mode": "local"})
        self.assertEqual(record, make_record(result, {"eval_sha256": "abc"}, {"mode": "local"}))
        self.assertTrue(verify(record))
        modified = copy.deepcopy(record)
        modified["score"] = "1000"
        self.assertFalse(verify(modified))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            write_record(path, record)
            self.assertEqual(read_record(path), record)
            with self.assertRaises(FileExistsError):
                write_record(path, record)

    def test_cli_exit_codes_and_invalid_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            for source, expected in [("pass.jsonl", 0), ("block.jsonl", 1), ("missing.jsonl", 1)]:
                out = path / source
                code = main(["evaluate", "--results", str(ROOT / "examples" / source),
                             "--policy", str(ROOT / "policy.yml"), "--pr-body",
                             str(ROOT / "examples/pr-ready.md"), "--output", str(out)])
                self.assertEqual(code, expected)
                self.assertTrue(verify(read_record(out)))
                self.assertEqual(main(["verify", str(out)]), 0)


if __name__ == "__main__":
    unittest.main()

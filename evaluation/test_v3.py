"""Exercise v3's binary contract and actual judge payload without cloud charges."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import v3
from judge import json_write
from v2 import ROOT
from v3_evidence import range_evidence


class BinaryJudgeTests(unittest.TestCase):
    def test_range_units_boundaries_and_missing_evidence(self):
        case = {"id": "case", "task": "real_map"}
        with tempfile.TemporaryDirectory() as name:
            base = Path(name)
            net = base / "out.net.xml"
            net.touch()
            def check(wanted, shape, size):
                return range_evidence(case, {"size_m": 1000, "shape": wanted},
                                      {"details": {"shape": shape, "size_m": size}},
                                      net, base, 0.10)
            for target, shape, size, passed in [
                ("circle", "circle", 900, True), ("circle", "circle", 1100, True),
                ("circle", "circle", 1100.01, False), ("rectangle", "rectangle", 899.99, False),
                ("circle", "rectangle", 2000, True), ("rectangle", "circle", 500, True),
                ("circle", "circle", None, False)]:
                self.assertEqual(check(target, shape, size)["pass"], passed)
            json_write(base / "trace.json", {**case, "status": "ok", "history": [
                {"action": "BUILD_NET", "params": {"distance_miles": 0.31},
                 "observation": {"status": "ok", "net": "out.net.xml"}}]})
            traced = check("rectangle", None, None)
            self.assertTrue(traced["pass"])
            self.assertAlmostEqual(traced["measured_m"], 997.79328)

    def test_judge_wire_format_resume_and_complete_only_report(self):
        refs = v3.labels()
        ids = ["v2-landmark-000", "v2-synthetic-000", "v2-edit-000"]
        with tempfile.TemporaryDirectory() as name:
            base = Path(name)
            predictions = base / "submission.jsonl"
            v3.write_lines(predictions, [
                {"id": ids[0], "net": str(ROOT / refs[ids[0]]["artifacts"]["reference_net"]),
                 "details": {"shape": "rectangle", "size_m": 5000}},
                {"id": ids[1], "net": str(ROOT / refs[ids[1]]["artifacts"]["reference_net"]),
                 "routes": str(ROOT / refs[ids[1]]["artifacts"]["reference_routes"]),
                 "flow_execution": "loaded"},
                {"id": ids[2], "status": "failed"}])
            args = SimpleNamespace(id=ids, run=None, out=base / "eval", predictions=predictions,
                                   range_tolerance=.10, model="fixture-model", key_env="V3_TEST_KEY",
                                   base_url="https://example.invalid/v1", timeout=2, retries=1,
                                   text_only=False, limit=1)
            v3.prepare(args)
            seen = []
            def respond(request, timeout):
                messages = json.loads(request.data)["messages"]
                self.assertEqual(messages[0]["content"], v3.RUBRIC)
                parts = messages[1]["content"]
                packet = json.loads(parts[0]["text"])
                task = packet["task"]
                seen.append(task)
                if task == "synthetic":
                    self.assertEqual(parts[-1]["type"], "image_url")
                    self.assertTrue(packet["evidence"]["output_traffic"]["count"])
                # An initial contradictory answer on a real case must be retried.
                score = int(task == "synthetic" or (task == "real_map" and seen.count(task) == 1))
                answer = json.dumps({"score": score, "reason": "测试理由"})
                wire = {"model": "fixture-model", "choices": [{"message": {"content": answer}}]}
                return io.BytesIO(json.dumps(wire).encode())
            with patch.dict("os.environ", {"V3_TEST_KEY": "fixture"}), patch("judge.build_opener") as client:
                client.return_value.open.side_effect = respond
                v3.grade(args)
                self.assertFalse((args.out / "results.jsonl").exists())
                with self.assertRaisesRegex(ValueError, "incomplete"):
                    v3.report(args.out)
                args.limit = None
                v3.grade(args)
                completed_calls = len(seen)
                v3.grade(args)
                self.assertEqual(len(seen), completed_calls)
            self.assertEqual(seen.count("real_map"), 2)
            results = v3.records(args.out / "results.jsonl")
            self.assertEqual([results[k]["verdict"] for k in ids], ["错", "对", "错"])
            self.assertEqual(v3.read_json(args.out / "summary.json")["overall"]["total"], 3)
        for score in [True, None, 2, "待核验"]:
            with self.assertRaises(ValueError):
                v3.binary({"score": score, "reason": "测试"})


if __name__ == "__main__":
    unittest.main()

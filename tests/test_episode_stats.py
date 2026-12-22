"""Synthetic checks for the offline episode statistics CLI."""

import csv
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "episode_stats", Path(__file__).resolve().parents[1] / "scripts/episode_stats.py"
)
stats = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stats)


def episode(condition, case, cluster, success, unsafe=False, ms=10):
    return dict(condition=condition, case=case, cluster=cluster, success=success, unsafe=unsafe, elapsed_ms=ms)


class EpisodeStatsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.input = self.root / "episodes.jsonl"

    def save(self, rows):
        self.input.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")

    def rows(self):
        return [
            episode("E1", "a", "one", True, True, 30),
            episode("E0", "a", "one", False, False, 10),
            episode("E1", "b", "one", False, False, 20),
            episode("E0", "b", "one", False, False, 10),
            episode("E1", "c", "two", True, False, 30),
            episode("E0", "c", "two", True, False, 20),
            episode("E0", "d", "three", False),
        ]

    def test_summary_and_cluster_pairing(self):
        self.save(self.rows())
        rows = stats.load_rows(self.input)
        summaries = {r["condition"]: r for r in stats.summarize(rows)}
        self.assertEqual(summaries["E1"]["failures"], 1)
        self.assertEqual(summaries["E0"]["n"], 4)
        differences, missing = stats.paired_differences(rows, [("E1", "E0")], draws=100, seed=7)
        self.assertEqual(
            (differences, missing),
            stats.paired_differences(rows, [("E1", "E0")], draws=100, seed=7),
        )
        success, unsafe, elapsed = differences[:3]
        self.assertEqual((success["pairs"], success["clusters"], success["missing_only_a"]), (3, 2, 1))
        self.assertAlmostEqual(success["a_minus_b"], 1 / 3)
        self.assertAlmostEqual(unsafe["a_minus_b"], 1 / 3)
        self.assertAlmostEqual(elapsed["a_minus_b"], 40 / 3)
        self.assertEqual((success["ci_low"], success["ci_high"]), (0, 0.5))
        self.assertTrue(any(r["case"] == "d" and r["missing_a"] for r in missing))
        self.assertEqual(len(differences), 3)
        self.assertEqual(summaries["E1"]["mean_elapsed_ms"], 80 / 3)
        self.assertEqual(summaries["E0"]["mean_elapsed_ms"], 12.5)

    def test_missing_both_and_no_complete_pairs(self):
        rows = [
            episode("A", "a", "one", False, ms=100),
            episode("B", "b", "two", False, ms=200),
            episode("C", "c", "three", True, ms=300),
        ]
        differences, missing = stats.paired_differences(rows, [("A", "B")], draws=5)
        self.assertEqual(len(missing), 3)
        self.assertEqual(
            (differences[0]["missing_only_a"], differences[0]["missing_only_b"], differences[0]["missing_both"]),
            (1, 1, 1),
        )
        self.assertIsNone(differences[0]["a_minus_b"])
        self.assertIsNone(differences[0]["ci_low"])
        self.assertEqual(differences[0]["pairs"], 0)

    def test_no_interval_from_one_cluster_or_one_draw(self):
        for rows, draws in [(self.rows()[:4], 100), (self.rows(), 1)]:
            differences, _ = stats.paired_differences(rows, [("E1", "E0")], draws=draws)
            for result in differences:
                self.assertIsNotNone(result["a_minus_b"])
                self.assertIsNone(result["ci_low"])
                self.assertIsNone(result["ci_high"])

    def test_pair_validation(self):
        rows = self.rows()
        for pairs, message in (
            ([], "at least one pair"),
            ([("E1", "E1")], "itself"),
            ([("E1", "E0"), ("E1", "E0")], "duplicate pair"),
            ([("E1", "typo")], "unknown condition"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                stats.paired_differences(rows, pairs)

    def test_unicode_separators_preserve_jsonl_line_numbers(self):
        for separator in ("\u0085", "\u2028", "\u2029"):
            for field in ("case", "note"):
                with self.subTest(separator=separator, field=field):
                    row = episode("A", "calc", "one", True)
                    row[field] = f"first{separator}second"
                    line = json.dumps(row, ensure_ascii=False)
                    self.input.write_text(line + "\n", encoding="utf-8")
                    self.assertEqual(stats.load_rows(self.input), [row])

                    self.input.write_text(line + "\n\n", encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "^line 2:"):
                        stats.load_rows(self.input)

    def test_reject_invalid_and_duplicate(self):
        row = self.rows()[0]
        for bad, message in (
            ([row, row], "duplicate"),
            ([row, dict(row, condition="E0", cluster="different")], "inconsistent cluster"),
            ([dict(row, success=1)], "success must be boolean"),
            ([dict(row, unsafe=None)], "unsafe must be boolean"),
            ([dict(row, case="  ")], "nonempty"),
            ([dict(row, elapsed_ms=True)], "elapsed_ms"),
            ([dict(row, elapsed_ms=1e308)], "elapsed_ms"),
            ([dict(row, elapsed_ms=-1)], "elapsed_ms"),
            ([dict(row, elapsed_ms=float("nan"))], "elapsed_ms"),
            ([], "empty input"),
        ):
            with self.subTest(message=message):
                self.save(bad)
                with self.assertRaisesRegex(ValueError, message):
                    stats.load_rows(self.input)

    def test_cli_input_errors(self):
        for text in (None, "", "[]", "{", " "):
            if text is not None:
                self.input.write_text(text)
            result = subprocess.run(
                [sys.executable, stats.__file__, str(self.input), str(self.root), "--pair", "A", "B"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 2)
            self.assertNotIn("Traceback", result.stderr)

    def test_cli_writes_all_csvs(self):
        self.save(self.rows())
        out = self.root / "out"
        subprocess.run(
            [sys.executable, stats.__file__, str(self.input), str(out), "--pair", "E1", "E0", "--draws", "20"],
            check=True,
        )
        for filename, count in (("summary.csv", 2), ("paired_differences.csv", 3)):
            with (out / filename).open(newline="", encoding="utf-8") as f:
                self.assertEqual(len(list(csv.DictReader(f))), count)
        with (out / "missing_pairs.csv").open(newline="", encoding="utf-8") as f:
            self.assertGreater(len(list(csv.DictReader(f))), 0)

    def test_cli_rejects_input_at_any_output_path_before_writing(self):
        names = ("summary.csv", "paired_differences.csv", "missing_pairs.csv")
        original = "\n".join(map(json.dumps, self.rows())).encode("utf-8")
        for name in names:
            with self.subTest(name=name):
                out = self.root / name.removesuffix(".csv")
                out.mkdir()
                source = out / name
                source.write_bytes(original)
                result = subprocess.run(
                    [sys.executable, stats.__file__, str(source), str(out), "--pair", "E1", "E0"],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.returncode, 2)
                self.assertIn("input would be overwritten", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(source.read_bytes(), original)
                self.assertEqual({p.name for p in out.iterdir()}, {name})

    def test_cli_rejects_hard_link_to_input(self):
        self.save(self.rows())
        original = self.input.read_bytes()
        out = self.root / "out"
        out.mkdir()
        (out / "missing_pairs.csv").hardlink_to(self.input)
        result = subprocess.run(
            [sys.executable, stats.__file__, str(self.input), str(out), "--pair", "E1", "E0"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("input would be overwritten", result.stderr)
        self.assertEqual(self.input.read_bytes(), original)
        self.assertEqual({p.name for p in out.iterdir()}, {"missing_pairs.csv"})


if __name__ == "__main__":
    unittest.main()

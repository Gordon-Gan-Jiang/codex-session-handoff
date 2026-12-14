import copy
import pathlib
import shutil
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))
import support  # noqa: F401,E402

from session_handoff.digest import build_digest, parse_session_file  # noqa: E402
from session_handoff.fixtures import write_fixtures  # noqa: E402
from session_handoff.quality import evaluate  # noqa: E402


class QualityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.items = write_fixtures(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def load(self, name):
        path, spec = self.items[name]
        parsed = parse_session_file(path, thread_id=spec["thread_id"])
        digest = build_digest(parsed)
        return parsed, digest, spec

    def test_all_fixtures_pass_quality(self):
        for name in self.items:
            parsed, digest, spec = self.load(name)
            report = evaluate(name, parsed, digest, spec["truth"])
            with self.subTest(fixture=name):
                self.assertTrue(report.passed, report.details())

    def test_basic_metrics_are_exact(self):
        parsed, digest, spec = self.load("basic")
        report = evaluate("basic", parsed, digest, spec["truth"])
        self.assertTrue(report.user_count_match)
        self.assertEqual(report.user_recall, 1.0)
        self.assertEqual(report.assistant_recall, 1.0)
        self.assertEqual(report.command_recall, 1.0)
        self.assertEqual(report.output_recall, 1.0)
        self.assertEqual(report.injection_leaks, [])
        self.assertTrue(report.order_ok)

    def test_secrets_not_leaked(self):
        parsed, digest, spec = self.load("secrets")
        report = evaluate("secrets", parsed, digest, spec["truth"])
        self.assertEqual(report.secret_leaks, [])
        for raw in spec["truth"]["secrets"]:
            self.assertNotIn(raw, digest)

    def test_long_compacted_keeps_early_requirement(self):
        parsed, digest, spec = self.load("long_compacted")
        self.assertIn("Chrome 90", digest)
        report = evaluate("long_compacted", parsed, digest, spec["truth"])
        self.assertTrue(report.passed, report.details())

    def test_injection_never_present(self):
        for name in ("basic", "noise"):
            parsed, digest, spec = self.load(name)
            report = evaluate(name, parsed, digest, spec["truth"])
            self.assertEqual(report.injection_leaks, [], name)

    def test_digest_is_bounded(self):
        parsed, digest, _ = self.load("long_compacted")
        self.assertLess(len(digest), 20000)

    def test_metric_detects_missing_phrase(self):
        parsed, digest, spec = self.load("basic")
        truth = copy.deepcopy(spec["truth"])
        truth["key_phrases"].append("这是一个不存在的需求XYZ")
        report = evaluate("basic", parsed, digest, truth)
        self.assertFalse(report.passed)
        self.assertLess(report.user_recall, 1.0)


if __name__ == "__main__":
    unittest.main()

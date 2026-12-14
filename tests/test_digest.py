import json
import pathlib
import shutil
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))
import support  # noqa: E402

from session_handoff.digest import build_digest, parse_session_file, squeeze  # noqa: E402
from session_handoff.fixtures import call, cmd_result, msg, write_fixtures  # noqa: E402


class DigestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.items = write_fixtures(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _parse(self, name):
        path, spec = self.items[name]
        return parse_session_file(path, thread_id=spec["thread_id"]), spec

    def test_turn_context_supplies_model_and_effort(self):
        # Newer CLIs omit model/effort from session_meta and record them per
        # turn; the handoff must still carry them into the new thread.
        path = pathlib.Path(self.tmp) / "turnctx.jsonl"
        support.write_session(
            path,
            [
                {"type": "turn_context", "payload": {"model": "gpt-5.2-codex", "effort": "xhigh", "cwd": "/w"}},
                msg("user", "需求"),
                {"type": "turn_context", "payload": {"model": "gpt-5.2-codex", "effort": "high", "cwd": "/w"}},
            ],
            cwd="",
            thread_id="t-ctx",
            model="",
        )
        parsed = parse_session_file(path, thread_id="t-ctx")
        self.assertEqual(parsed.meta.get("model"), "gpt-5.2-codex")
        self.assertEqual(parsed.meta.get("reasoning_effort"), "high")  # last turn wins
        self.assertEqual(parsed.meta.get("cwd"), "/w")

    def test_injection_filtered(self):
        parsed, _ = self._parse("basic")
        self.assertEqual(len(parsed.user_messages), 2)
        for m in parsed.user_messages:
            self.assertNotIn("environment_context", m)

    def test_noise_filtered(self):
        parsed, _ = self._parse("noise")
        self.assertEqual(len(parsed.user_messages), 1)
        self.assertIn("登录页", parsed.user_messages[0])

    def test_key_phrases_in_digest(self):
        parsed, _ = self._parse("basic")
        digest = build_digest(parsed)
        for phrase in ("Talos", "Milvus", "MySQL", "混合检索"):
            self.assertIn(phrase, digest)

    def test_consecutive_command_dedupe(self):
        path = pathlib.Path(self.tmp) / "dedupe.jsonl"
        support.write_session(
            path,
            [
                msg("user", "run things"),
                call("echo a"),
                call("echo a"),
                call("echo b"),
                call("echo b"),
            ],
            thread_id="t-dedupe",
        )
        parsed = parse_session_file(path)
        self.assertEqual(parsed.raw_command_count, 4)
        self.assertEqual(parsed.deduped_commands(), ["echo a", "echo b"])

    def test_squeeze_truncates(self):
        self.assertEqual(squeeze("a  b   c", 100), "a b c")
        out = squeeze("x" * 50, 10)
        self.assertEqual(len(out), 10)
        self.assertTrue(out.endswith("..."))

    def test_secret_redaction_in_digest(self):
        parsed, _ = self._parse("secrets")
        digest = build_digest(parsed)
        for raw in ("sk-ABCDEFGHIJKLMNOPQRSTUV1234", "supersecretvalue123", "abcdefghijklmnop12345"):
            self.assertNotIn(raw, digest)
        self.assertIn("[REDACTED", digest)

    def test_max_commands_limits_lines(self):
        parsed, _ = self._parse("basic")
        digest = build_digest(parsed, max_commands=1)
        cmd_lines = [ln for ln in digest.splitlines() if ln.startswith("- `")]
        self.assertEqual(len(cmd_lines), 1)

    def test_malformed_line_skipped(self):
        path = pathlib.Path(self.tmp) / "bad.jsonl"
        meta = {"type": "session_meta", "payload": {"session_id": "x", "cwd": "/x"}}
        path.write_text(
            json.dumps(meta) + "\n" + "this is not json\n" + json.dumps(msg("user", "hello")) + "\n",
            encoding="utf-8",
        )
        parsed = parse_session_file(path)
        self.assertEqual(parsed.user_messages, ["hello"])

    def test_metadata(self):
        parsed, spec = self._parse("basic")
        self.assertEqual(parsed.thread_id, spec["thread_id"])
        self.assertTrue(parsed.meta["cwd"].endswith("basic"))

    def test_tail_requirement_is_preserved(self):
        # Regression: the old head-only truncation dropped a requirement that
        # the user appended after 900 characters of filler.
        path = pathlib.Path(self.tmp) / "tail.jsonl"
        support.write_session(
            path,
            [msg("user", ("填充" * 450) + "关键要求：必须支持离线模式。")],
            cwd=self.tmp,
            thread_id="t-tail",
        )
        parsed = parse_session_file(path)
        digest = build_digest(parsed, user_limit=800)
        self.assertIn("关键要求：必须支持离线模式", digest)

    def test_total_budget_is_enforced(self):
        path = pathlib.Path(self.tmp) / "huge.jsonl"
        events = [msg("user", "第 {} 条需求：{}".format(i, "细节" * 120)) for i in range(1000)]
        support.write_session(path, events, cwd=self.tmp, thread_id="t-huge")
        parsed = parse_session_file(path)
        digest = build_digest(parsed, max_chars=8000)
        self.assertLessEqual(len(digest), 8000)
        self.assertIn("第 0 条需求", digest)
        self.assertIn("第 999 条需求", digest)

    def test_command_output_and_exit_code_extracted(self):
        parsed, _ = self._parse("basic")
        digest = build_digest(parsed)
        self.assertTrue(parsed.command_results)
        self.assertIn("exit=0", digest)
        self.assertIn("57 passed", digest)

    def test_failed_command_result_extracted(self):
        path = pathlib.Path(self.tmp) / "failed.jsonl"
        support.write_session(
            path,
            [
                msg("user", "跑测试"),
                call("pytest -q"),
                cmd_result("pytest -q", "1 failed, 2 passed in 0.5s\n", 1, "failed"),
            ],
            cwd=self.tmp,
            thread_id="t-failed",
        )
        parsed = parse_session_file(path)
        digest = build_digest(parsed)
        self.assertIn("exit=1", digest)
        self.assertIn("1 failed", digest)

    def test_command_output_is_redacted(self):
        path = pathlib.Path(self.tmp) / "secret-output.jsonl"
        support.write_session(
            path,
            [
                msg("user", "跑命令"),
                call("env"),
                cmd_result("env", "OPENAI_API_KEY=abcdef1234567890\n", 0),
            ],
            cwd=self.tmp,
            thread_id="t-secret-output",
        )
        parsed = parse_session_file(path)
        digest = build_digest(parsed)
        self.assertNotIn("abcdef1234567890", digest)
        self.assertIn("OPENAI_API_KEY=[REDACTED]", digest)


if __name__ == "__main__":
    unittest.main()

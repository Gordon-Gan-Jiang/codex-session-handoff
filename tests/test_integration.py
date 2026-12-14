import io
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))
import support  # noqa: E402

from session_handoff.backends import ENV_CONTEXT, MockBackend  # noqa: E402
from session_handoff.cli import handoff_main  # noqa: E402
from session_handoff.fixtures import write_fixtures  # noqa: E402
from session_handoff.models import CreateThreadResult, ThreadInfo  # noqa: E402
from session_handoff.orchestrator import HandoffFlow  # noqa: E402
from session_handoff.summarizer import FixedSummarizer, RECOVERY_MARKER  # noqa: E402


class FakeExecBackend:
    """Stands in for AppServerBackend so the CLI path can be tested offline."""

    instances = []

    def __init__(self, *args, **kwargs):
        self.created = []
        self.sent = []
        self.messages = {}
        self.closed = False
        FakeExecBackend.instances.append(self)

    def create_thread(self, spec):
        self.created.append(spec)
        self.messages["exec-1"] = [ENV_CONTEXT, spec.prompt]
        return CreateThreadResult(
            thread_id="exec-1",
            prompt_delivered=True,
            cwd=spec.cwd,
            sandbox=spec.sandbox,
            approval_policy=spec.approval_policy,
            model=spec.model or "",
        )

    def user_messages(self, thread_id):
        return list(self.messages.get(thread_id, []))

    def first_user_message(self, thread_id):
        messages = self.user_messages(thread_id)
        return messages[0] if messages else ""

    def send_message(self, thread_id, text):
        self.sent.append((thread_id, text))

    def navigate(self, thread_id):
        return True

    def archive(self, thread_id):
        pass

    def list_threads(self):
        return []

    def close(self):
        self.closed = True


class IntegrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._old_home = os.environ.get("CODEX_HOME")
        os.environ["CODEX_HOME"] = self.tmp
        self.items = write_fixtures(self.tmp)

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop("CODEX_HOME", None)
        else:
            os.environ["CODEX_HOME"] = self._old_home
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _thread(self, name, **over):
        _, spec = self.items[name]
        meta = spec["meta"]
        base = dict(
            id=spec["thread_id"],
            cwd=meta["cwd"],
            project_id="proj-1",
            model=meta.get("model"),
            reasoning_effort="high",
            status="active",
        )
        base.update(over)
        return ThreadInfo(**base)

    def test_end_to_end_default_finder(self):
        thread = self._thread("basic")
        backend = MockBackend(threads=[thread])
        flow = HandoffFlow(
            backend,
            FixedSummarizer("SUMMARY-TEXT"),
            cwd=thread.cwd,
            git_runner=support.fake_git_runner(),
        )
        draft = flow.prepare()
        self.assertIn("Talos", draft.digest)

        self.assertFalse(flow.reply("看起来还行").ok)
        self.assertNotIn("create_thread", backend.names())
        self.assertFalse(flow.reply("改一下第二条").ok)
        self.assertNotIn("create_thread", backend.names())

        result = flow.reply("确认")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(backend.names().count("create_thread"), 1)
        spec = backend.created_specs[0]
        self.assertEqual(spec.project_id, "proj-1")
        self.assertEqual(spec.cwd, thread.cwd)
        self.assertIn("SUMMARY-TEXT", spec.prompt)

    def test_cli_collect(self):
        env = dict(os.environ)
        env["CODEX_HOME"] = self.tmp
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "collect_handoff.py"), "--thread-id", "thread-basic"],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Talos", proc.stdout)

    def test_cli_quality(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "eval_quality.py")],
            capture_output=True,
            text=True,
            env=dict(os.environ),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertIn("PASS", proc.stdout)

    def test_cli_execute_uses_code_gate_and_real_backend(self):
        FakeExecBackend.instances.clear()
        summary = pathlib.Path(self.tmp) / "summary.md"
        summary.write_text("用户确认的摘要正文", encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("session_handoff.cli.AppServerBackend", FakeExecBackend):
            with redirect_stdout(out), redirect_stderr(err):
                code = handoff_main(
                    [
                        "--thread-id", "thread-basic", "--execute", "--reply", "确认",
                        "--summary-file", str(summary),
                    ]
                )
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("已创建新会话", out.getvalue())
        backend = FakeExecBackend.instances[-1]
        self.assertEqual(len(backend.created), 1)
        self.assertEqual(backend.created[0].cwd, self.items["basic"][1]["meta"]["cwd"])
        self.assertIn("用户确认的摘要正文", backend.created[0].prompt)
        self.assertTrue(backend.closed)

    def test_cli_execute_passes_model_and_thinking(self):
        # Rollout meta often lacks model/effort in newer CLIs; the desktop list
        # is authoritative, so the executor must accept explicit overrides.
        FakeExecBackend.instances.clear()
        summary = pathlib.Path(self.tmp) / "summary-model.md"
        summary.write_text("摘要", encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("session_handoff.cli.AppServerBackend", FakeExecBackend):
            with redirect_stdout(out), redirect_stderr(err):
                code = handoff_main(
                    [
                        "--thread-id", "thread-basic", "--execute", "--reply", "确认",
                        "--summary-file", str(summary),
                        "--model", "gpt-5.2-codex", "--thinking", "xhigh",
                    ]
                )
        self.assertEqual(code, 0, err.getvalue())
        spec = FakeExecBackend.instances[-1].created[0]
        self.assertEqual(spec.model, "gpt-5.2-codex")
        self.assertEqual(spec.thinking, "xhigh")

    def test_cli_execute_negation_never_creates(self):
        FakeExecBackend.instances.clear()
        summary = pathlib.Path(self.tmp) / "summary-cancel.md"
        summary.write_text("摘要", encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("session_handoff.cli.AppServerBackend", FakeExecBackend):
            with redirect_stdout(out), redirect_stderr(err):
                code = handoff_main(
                    [
                        "--thread-id", "thread-basic", "--execute", "--reply", "先别创建",
                        "--summary-file", str(summary),
                    ]
                )
        self.assertEqual(code, 0)
        backend = FakeExecBackend.instances[-1]
        self.assertEqual(backend.created, [])
        self.assertIn("已取消", out.getvalue())

    def test_cli_execute_requires_reply(self):
        with self.assertRaises(SystemExit):
            handoff_main(["--thread-id", "thread-basic", "--execute"])

    def test_cli_execute_requires_summary_file(self):
        with self.assertRaises(SystemExit):
            handoff_main(["--thread-id", "thread-basic", "--execute", "--reply", "确认"])

    def test_cli_handoff_dryrun(self):
        env = dict(os.environ)
        env["CODEX_HOME"] = self.tmp
        proc = subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "handoff.py"),
                "--thread-id",
                "thread-basic",
                "--reply",
                "确认",
            ],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertIn("会话迁移摘要", proc.stdout)
        self.assertIn("dry-run", proc.stderr)


if __name__ == "__main__":
    unittest.main()

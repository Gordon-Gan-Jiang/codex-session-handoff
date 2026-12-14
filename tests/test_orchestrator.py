import pathlib
import shutil
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))
import support  # noqa: E402

from session_handoff.backends import MockBackend  # noqa: E402
from session_handoff.fixtures import msg, write_fixtures  # noqa: E402
from session_handoff.models import ThreadInfo  # noqa: E402
from session_handoff.orchestrator import FlowState, FlowStateError, HandoffFlow, NeedUserChoice  # noqa: E402
from session_handoff.summarizer import FixedSummarizer  # noqa: E402


class DelayedVisibilityBackend(MockBackend):
    """Hides the recovery prompt for the first few reads (simulates lag)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.reads = 0

    def user_messages(self, thread_id):
        self.reads += 1
        messages = super().user_messages(thread_id)
        if self.reads <= 2:
            return [m for m in messages if "你正在接手" not in m]
        return messages


class OrchestratorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.items = write_fixtures(self.tmp)
        self.path, self.spec = self.items["basic"]
        self.cwd = self.spec["meta"]["cwd"]
        self.thread = ThreadInfo(
            id=self.spec["thread_id"],
            cwd=self.cwd,
            project_id="proj-1",
            model="gpt-test",
            reasoning_effort="high",
            status="active",
        )

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_flow(self, threads=None, **backend_kwargs):
        if threads is None:
            threads = [self.thread]
        backend = MockBackend(threads=threads, **backend_kwargs)
        flow = HandoffFlow(
            backend,
            FixedSummarizer("SUMMARY-TEXT"),
            cwd=self.cwd,
            rollout_finder=lambda _tid, _cwd: self.path,
            git_runner=support.fake_git_runner(),
            verify_attempts=2,
            verify_delay=0,
        )
        return flow, backend

    def test_prepare_builds_draft(self):
        flow, backend = self.make_flow()
        draft = flow.prepare()
        self.assertIs(flow.state, FlowState.AWAITING_CONFIRM)
        self.assertIn("Talos", draft.digest)
        self.assertEqual(draft.summary, "SUMMARY-TEXT")
        self.assertTrue(draft.git.is_git)
        self.assertEqual(backend.names(), ["list_threads"])

    def test_no_create_before_confirm(self):
        flow, backend = self.make_flow()
        flow.prepare()
        self.assertNotIn("create_thread", backend.names())

    def test_ambiguous_reply_does_not_create(self):
        flow, backend = self.make_flow()
        flow.prepare()
        result = flow.reply("看起来还行")
        self.assertFalse(result.ok)
        self.assertIs(flow.state, FlowState.AWAITING_CONFIRM)
        self.assertNotIn("create_thread", backend.names())

    def test_modify_reply_does_not_create(self):
        flow, backend = self.make_flow()
        flow.prepare()
        result = flow.reply("再补充一句架构说明")
        self.assertFalse(result.ok)
        self.assertNotIn("create_thread", backend.names())

    def test_cancel_does_not_create(self):
        flow, backend = self.make_flow()
        flow.prepare()
        result = flow.reply("先不用了")
        self.assertTrue(result.ok)
        self.assertIs(flow.state, FlowState.CANCELLED)
        self.assertNotIn("create_thread", backend.names())

    def test_confirm_creates_once_with_correct_spec(self):
        flow, backend = self.make_flow()
        flow.prepare()
        result = flow.reply("确认")
        self.assertTrue(result.ok, result.message)
        self.assertIs(flow.state, FlowState.CREATED)
        self.assertEqual(backend.names().count("create_thread"), 1)
        spec = backend.created_specs[0]
        self.assertEqual(spec.project_id, "proj-1")
        self.assertEqual(spec.cwd, self.cwd)
        self.assertEqual(spec.model, "gpt-test")
        self.assertEqual(spec.thinking, "high")
        self.assertTrue(spec.title.startswith("接手："))
        self.assertIn("接手", spec.prompt)
        self.assertIn("SUMMARY-TEXT", spec.prompt)
        self.assertIn("navigate", backend.names())
        self.assertNotIn("archive", backend.names())

    def test_double_confirm_is_idempotent(self):
        flow, backend = self.make_flow()
        flow.prepare()
        flow.reply("确认")
        sent_after_first = len(backend.sent_messages)
        second = flow.reply("确认")
        self.assertFalse(second.ok)
        self.assertEqual(backend.names().count("create_thread"), 1)
        # No duplicate delivery on a repeated confirm.
        self.assertEqual(len(backend.sent_messages), sent_after_first)

    def test_archive_only_when_requested(self):
        flow, backend = self.make_flow()
        flow.prepare()
        flow.reply("确认", archive_old=True)
        self.assertEqual(backend.archived, [self.thread.id])

    def test_create_failure_keeps_summary_and_state(self):
        flow, backend = self.make_flow(create_error=RuntimeError("backend exploded"))
        flow.prepare()
        result = flow.reply("确认")
        self.assertFalse(result.ok)
        self.assertIs(flow.state, FlowState.FAILED)
        self.assertIn("backend exploded", result.message)
        self.assertIsNotNone(result.spec)
        self.assertNotIn("navigate", backend.names())

    def test_create_seeds_env_then_delivers_prompt_as_later_user_message(self):
        # Real Codex Desktop: create_thread only seeds title/preview, and the
        # first user turn is injected <environment_context>. The recovery prompt
        # arrives as a *later* user message, so checking only the first message
        # would falsely report failure after a successful resend.
        flow, backend = self.make_flow()  # deliver_on_create defaults to False
        flow.prepare()
        result = flow.reply("确认")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(backend.names().count("create_thread"), 1)
        self.assertEqual(len(backend.sent_messages), 1)
        tid, text = backend.sent_messages[0]
        self.assertEqual(tid, "new-thread-1")
        self.assertIn("你正在接手一个已经进行中的开发任务", text)
        self.assertIn("SUMMARY-TEXT", text)
        messages = backend.user_messages("new-thread-1")
        self.assertIn("environment_context", messages[0])
        self.assertIn("你正在接手一个已经进行中的开发任务", messages[-1])
        self.assertEqual(result.thread_id, "new-thread-1")

    def test_prompt_already_delivered_is_not_sent_again(self):
        # If a backend really turns prompt into the first user turn, do NOT dup.
        flow, backend = self.make_flow(deliver_on_create=True)
        flow.prepare()
        result = flow.reply("确认")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(backend.sent_messages), 0)
        self.assertNotIn("send_message", backend.names())

    def test_delivery_failure_fails_loudly_with_prompt_for_manual_paste(self):
        flow, backend = self.make_flow(send_error=RuntimeError("send boom"))
        flow.prepare()
        result = flow.reply("确认")
        self.assertFalse(result.ok)
        self.assertIs(flow.state, FlowState.FAILED)
        self.assertEqual(result.thread_id, "new-thread-1")  # thread exists, kept
        self.assertIn("SUMMARY-TEXT", result.message)  # prompt handed back to user
        self.assertNotIn("navigate", backend.names())

    def test_reply_after_failure_reports_same_failure_without_recreating(self):
        flow, backend = self.make_flow(send_error=RuntimeError("send boom"))
        flow.prepare()
        first = flow.reply("确认")
        self.assertFalse(first.ok)
        again = flow.reply("确认")
        self.assertFalse(again.ok)
        self.assertEqual(again.message, first.message)  # not "nothing to confirm"
        self.assertEqual(again.thread_id, "new-thread-1")
        self.assertEqual(backend.names().count("create_thread"), 1)
        # reset() is the explicit way to start over.
        flow.reset()
        self.assertIs(flow.state, FlowState.IDLE)

    def test_summary_is_redacted_before_it_enters_the_prompt(self):
        backend = MockBackend(threads=[self.thread])
        flow = HandoffFlow(
            backend,
            FixedSummarizer("token=supersecretvalue123"),
            cwd=self.cwd,
            rollout_finder=lambda _tid, _cwd: self.path,
            git_runner=support.fake_git_runner(),
            verify_attempts=2,
            verify_delay=0,
        )
        flow.prepare()
        result = flow.reply("确认")
        self.assertTrue(result.ok, result.message)
        self.assertNotIn("supersecretvalue123", result.spec.prompt)
        self.assertIn("[REDACTED]", result.spec.prompt)

    def test_repeated_prepare_after_create_is_rejected(self):
        flow, backend = self.make_flow()
        flow.prepare()
        flow.reply("确认")
        with self.assertRaises(FlowStateError):
            flow.prepare()
        self.assertEqual(backend.names().count("create_thread"), 1)

    def test_read_only_sandbox_fails_without_sending(self):
        flow, backend = self.make_flow(create_sandbox="read-only")
        flow.prepare()
        result = flow.reply("确认")
        self.assertFalse(result.ok)
        self.assertIs(flow.state, FlowState.FAILED)
        self.assertIn("sandbox", result.message)
        self.assertIn("SUMMARY-TEXT", result.message)
        self.assertNotIn("send_message", backend.names())

    def test_cwd_mismatch_fails(self):
        flow, backend = self.make_flow(create_cwd="/somewhere/else")
        flow.prepare()
        result = flow.reply("确认")
        self.assertFalse(result.ok)
        self.assertIn("工作目录不一致", result.message)
        self.assertNotIn("send_message", backend.names())

    def test_danger_full_access_is_writable(self):
        flow, backend = self.make_flow(create_sandbox="danger-full-access")
        flow.prepare()
        result = flow.reply("确认")
        self.assertTrue(result.ok, result.message)

    def test_title_is_capped_at_20_visible_chars(self):
        path = pathlib.Path(self.tmp) / "long-title.jsonl"
        support.write_session(
            path,
            [msg("user", "非常长的任务目标" * 20)],
            cwd=self.cwd,
            thread_id="t-long-title",
        )
        backend = MockBackend(threads=[self.thread])
        flow = HandoffFlow(
            backend,
            FixedSummarizer("S"),
            cwd=self.cwd,
            rollout_finder=lambda _tid, _cwd: path,
            git_runner=support.fake_git_runner(),
            verify_attempts=2,
            verify_delay=0,
        )
        flow.prepare()
        result = flow.reply("确认")
        self.assertTrue(result.ok, result.message)
        self.assertLessEqual(len(result.spec.title), 20)

    def test_delivery_retries_until_later_read_sees_prompt(self):
        backend = DelayedVisibilityBackend(threads=[self.thread])
        flow = HandoffFlow(
            backend,
            FixedSummarizer("SUMMARY-TEXT"),
            cwd=self.cwd,
            rollout_finder=lambda _tid, _cwd: self.path,
            git_runner=support.fake_git_runner(),
            verify_attempts=5,
            verify_delay=0,
        )
        flow.prepare()
        result = flow.reply("确认")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(backend.sent_messages), 1)

    def test_reply_before_prepare(self):
        flow, backend = self.make_flow()
        result = flow.reply("确认")
        self.assertFalse(result.ok)
        self.assertNotIn("create_thread", backend.names())

    def test_ambiguous_thread_raises_need_choice(self):
        other = ThreadInfo(id="other", cwd=self.cwd, status="active")
        flow, _ = self.make_flow(threads=[self.thread, other])
        with self.assertRaises(NeedUserChoice) as ctx:
            flow.prepare()
        self.assertEqual(len(ctx.exception.candidates), 2)

    def test_no_thread_raises_need_choice(self):
        flow, _ = self.make_flow(threads=[])
        with self.assertRaises(NeedUserChoice):
            flow.prepare()

    def test_missing_rollout_raises_need_choice(self):
        backend = MockBackend(threads=[self.thread])
        flow = HandoffFlow(
            backend,
            FixedSummarizer("S"),
            cwd=self.cwd,
            rollout_finder=lambda _t, _c: None,
            git_runner=support.fake_git_runner(),
        )
        with self.assertRaises(NeedUserChoice):
            flow.prepare()


if __name__ == "__main__":
    unittest.main()

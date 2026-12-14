import pathlib
import shutil
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))
import support  # noqa: E402

from session_handoff.fixtures import write_fixtures  # noqa: E402
from session_handoff.locate import (  # noqa: E402
    AmbiguousThread,
    ThreadNotFound,
    collect_git_state,
    find_rollout,
    select_current_thread,
    threads_from_list_payload,
)
from session_handoff.models import ThreadInfo  # noqa: E402


class LocateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.items = write_fixtures(self.tmp)
        self.search = [pathlib.Path(self.tmp) / "sessions"]

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_find_by_thread_id(self):
        path = find_rollout("thread-basic", search_dirs=self.search)
        self.assertIsNotNone(path)
        self.assertIn("thread-basic", path.name)

    def test_find_by_cwd(self):
        cwd = str(pathlib.Path(self.tmp) / "basic")
        path = find_rollout(None, cwd=cwd, search_dirs=self.search)
        self.assertIsNotNone(path)
        self.assertIn("thread-basic", path.name)

    def test_find_missing(self):
        self.assertIsNone(find_rollout("nope", search_dirs=self.search))

    def test_threads_from_payload(self):
        payload = {
            "threads": [
                {
                    "id": "a",
                    "cwd": "/x",
                    "projectId": "p1",
                    "model": "m1",
                    "reasoningEffort": "high",
                    "status": "active",
                },
                {"id": "b", "cwd": "/y"},
            ]
        }
        threads = threads_from_list_payload(payload)
        self.assertEqual(threads[0].project_id, "p1")
        self.assertEqual(threads[0].reasoning_effort, "high")
        self.assertEqual(threads[1].status, "active")

    def test_select_ok(self):
        t = ThreadInfo(id="a", cwd="/work", status="active")
        self.assertEqual(select_current_thread([t], "/work").id, "a")

    def test_select_accepts_app_server_statuses(self):
        # App Server thread/list reports notLoaded / idle; those are live.
        for status in ("notLoaded", "idle", "running"):
            with self.subTest(status=status):
                t = ThreadInfo(id="a", cwd="/work", status=status)
                self.assertEqual(select_current_thread([t], "/work").id, "a")

    def test_select_prefers_active_over_idle(self):
        threads = [
            ThreadInfo(id="idle", cwd="/work", status="idle", updated_at=9000),
            ThreadInfo(id="active", cwd="/work", status="active", updated_at=1000),
        ]
        self.assertEqual(select_current_thread(threads, "/work").id, "active")

    def test_select_ignores_dead_status(self):
        threads = [
            ThreadInfo(id="archived", cwd="/work", status="archived"),
            ThreadInfo(id="live", cwd="/work", status="notLoaded"),
        ]
        self.assertEqual(select_current_thread(threads, "/work").id, "live")

    def test_select_not_found(self):
        with self.assertRaises(ThreadNotFound):
            select_current_thread([ThreadInfo(id="a", cwd="/other")], "/work")

    def test_select_ambiguous(self):
        threads = [
            ThreadInfo(id="a", cwd="/work", status="active"),
            ThreadInfo(id="b", cwd="/work", status="active"),
        ]
        with self.assertRaises(AmbiguousThread):
            select_current_thread(threads, "/work")

    def test_select_prefers_clearly_newer_thread(self):
        threads = [
            ThreadInfo(id="old", cwd="/work", status="active", updated_at=1000, title="旧会话"),
            ThreadInfo(id="new", cwd="/work", status="active", updated_at=5000, title="新会话"),
        ]
        self.assertEqual(select_current_thread(threads, "/work").id, "new")

    def test_select_close_timestamps_is_ambiguous(self):
        threads = [
            ThreadInfo(id="a", cwd="/work", status="active", updated_at=1000, title="A"),
            ThreadInfo(id="b", cwd="/work", status="active", updated_at=1010, title="B"),
        ]
        with self.assertRaises(AmbiguousThread) as ctx:
            select_current_thread(threads, "/work")
        message = str(ctx.exception)
        self.assertIn("A", message)
        self.assertIn("B", message)
        self.assertIn("更新于", message)

    def test_threads_from_payload_handles_app_server_shape(self):
        payload = {
            "data": [
                {
                    "id": "a",
                    "cwd": "/work",
                    "name": "标题",
                    "status": {"type": "active"},
                    "updatedAt": 1234,
                    "preview": "preview text",
                }
            ]
        }
        threads = threads_from_list_payload(payload)
        self.assertEqual(threads[0].title, "标题")
        self.assertEqual(threads[0].status, "active")
        self.assertEqual(threads[0].updated_at, 1234.0)

    def test_select_accepts_file_uri_cwd(self):
        t = ThreadInfo(id="a", cwd="file:///work", status="active")
        self.assertEqual(select_current_thread([t], "/work").id, "a")

    def test_git_state_nongit(self):
        state = collect_git_state(
            "/tmp/x", run=support.fake_git_runner({"rev-parse --is-inside-work-tree": (128, "")})
        )
        self.assertFalse(state.is_git)

    def test_git_state(self):
        state = collect_git_state("/tmp/x", run=support.fake_git_runner())
        self.assertTrue(state.is_git)
        self.assertEqual(state.branch, "main")
        self.assertEqual(state.head, "abc1234")
        self.assertEqual(len(state.status_porcelain), 2)
        self.assertIn("a.py", state.diff_stat)
        self.assertIn("init commit", state.last_commit)


if __name__ == "__main__":
    unittest.main()

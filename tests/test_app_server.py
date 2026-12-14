import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))
import support  # noqa: F401,E402

from session_handoff.app_server import (  # noqa: E402
    AppServerBackend,
    AppServerError,
    _sandbox_label,
    _sandbox_policy,
    is_writable_sandbox,
)
from session_handoff.backends import ENV_CONTEXT  # noqa: E402
from session_handoff.models import CreateThreadSpec  # noqa: E402


class FakeRpc:
    def __init__(self, turn_error=None):
        self.requests = []
        self.threads = {}
        self.turn_error = turn_error

    def request(self, method, params=None):
        params = params or {}
        self.requests.append((method, params))
        if method == "thread/start":
            return {
                "thread": {"id": "new-thread"},
                "cwd": params.get("cwd"),
                "sandbox": {"type": "workspaceWrite"},
                "approvalPolicy": params.get("approvalPolicy"),
                "model": params.get("model") or "",
            }
        if method == "thread/name/set":
            return {}
        if method == "thread/read":
            tid = params["threadId"]
            turns = []
            for idx, message in enumerate(self.threads.get(tid, [])):
                turns.append(
                    {
                        "id": "turn-{}".format(idx),
                        "startedAt": idx,
                        "items": [
                            {
                                "type": "userMessage",
                                "id": "u-{}".format(idx),
                                "content": [{"type": "text", "text": message}],
                            }
                        ],
                    }
                )
            return {"thread": {"id": tid, "cwd": "/work", "turns": turns}}
        if method == "turn/start":
            if self.turn_error:
                raise AppServerError(self.turn_error)
            tid = params["threadId"]
            text = params["input"][0]["text"]
            self.threads.setdefault(tid, []).append(text)
            return {"turn": {"id": "turn-new"}}
        if method == "thread/resume":
            return {}
        if method == "thread/list":
            return {
                "data": [
                    {
                        "id": "a",
                        "cwd": "/work",
                        "name": "标题",
                        "status": {"type": "active"},
                        "updatedAt": 1234,
                    }
                ]
            }
        if method == "thread/archive":
            return {}
        raise AssertionError("unexpected method {}".format(method))

    def methods(self):
        return [m for m, _ in self.requests]


class AppServerBackendTest(unittest.TestCase):
    def spec(self):
        return CreateThreadSpec(
            project_id=None,
            cwd="/work",
            model="gpt-test",
            thinking="high",
            title="接手：测试",
            prompt="你正在接手一个已经进行中的开发任务。\n\nSUMMARY",
            sandbox="workspace-write",
            approval_policy="on-request",
        )

    def test_create_thread_delivers_prompt_as_user_turn(self):
        rpc = FakeRpc()
        backend = AppServerBackend(rpc=rpc)
        result = backend.create_thread(self.spec())
        self.assertEqual(result.thread_id, "new-thread")
        self.assertTrue(result.prompt_delivered)
        self.assertEqual(result.cwd, "/work")
        self.assertEqual(result.sandbox, "workspace-write")
        self.assertEqual(result.approval_policy, "on-request")
        self.assertIn("thread/start", rpc.methods())
        self.assertIn("thread/name/set", rpc.methods())
        self.assertIn("turn/start", rpc.methods())
        self.assertNotIn("send_message", rpc.methods())
        self.assertTrue(backend._has_recovery_prompt("new-thread"))

    def test_user_messages_reads_all_turns_not_just_first(self):
        rpc = FakeRpc()
        rpc.threads["new-thread"] = [
            ENV_CONTEXT,
            "你正在接手一个已经进行中的开发任务。\n\nSUMMARY",
        ]
        backend = AppServerBackend(rpc=rpc)
        messages = backend.user_messages("new-thread")
        self.assertEqual(len(messages), 2)
        self.assertIn("environment_context", messages[0])
        self.assertIn("你正在接手", messages[1])

    def test_send_message_resumes_and_starts_turn(self):
        rpc = FakeRpc()
        backend = AppServerBackend(rpc=rpc)
        backend.send_message("existing", "hello")
        self.assertIn("thread/resume", rpc.methods())
        self.assertIn("turn/start", rpc.methods())
        self.assertEqual(rpc.threads["existing"], ["hello"])

    def test_turn_start_failure_keeps_thread_and_reports_error(self):
        rpc = FakeRpc(turn_error="model unavailable")
        backend = AppServerBackend(rpc=rpc)
        result = backend.create_thread(self.spec())
        self.assertEqual(result.thread_id, "new-thread")
        self.assertFalse(result.prompt_delivered)
        self.assertIn("model unavailable", result.delivery_error)

    def test_list_threads_maps_app_server_shape(self):
        backend = AppServerBackend(rpc=FakeRpc())
        threads = backend.list_threads()
        self.assertEqual(threads[0].id, "a")
        self.assertEqual(threads[0].title, "标题")
        self.assertEqual(threads[0].status, "active")

    def test_writable_sandbox_helpers(self):
        self.assertTrue(is_writable_sandbox("workspace-write"))
        self.assertTrue(is_writable_sandbox("workspaceWrite"))
        self.assertTrue(is_writable_sandbox("danger-full-access"))
        self.assertFalse(is_writable_sandbox("read-only"))
        self.assertEqual(_sandbox_label({"type": "readOnly"}), "read-only")
        self.assertEqual(_sandbox_policy("danger-full-access", "/work"), {"type": "dangerFullAccess"})
        self.assertEqual(
            _sandbox_policy("workspace-write", "/work"),
            {"type": "workspaceWrite", "writableRoots": ["/work"], "networkAccess": False},
        )


if __name__ == "__main__":
    unittest.main()

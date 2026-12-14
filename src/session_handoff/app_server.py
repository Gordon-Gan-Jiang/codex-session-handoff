"""Real execution path: a tiny JSON-RPC client for Codex's local app-server.

Why this module exists
----------------------
``orchestrator.py`` used to be a test-only gate: the model could still call
``codex_app_create_thread`` directly, so the confirmation check was not a real
hard gate. This backend makes the gate real: ``scripts/handoff.py --execute``
classifies the user's reply in code and is the only component that calls
``thread/start`` / ``turn/start``.

Protocol
--------
Line-delimited JSON-RPC over stdio. We prefer ``codex app-server proxy`` so the
new thread belongs to the already-running desktop app; if no daemon is running
we fall back to a fresh ``codex app-server`` process.

Verified on 2026-12-14 (Codex CLI 0.142.5): a thread created by a **fresh**
``codex app-server`` process (no proxy daemon available) is fully persisted --
``thread/start`` + ``turn/start`` writes a rollout under ``~/.codex/sessions/``
and the thread -- with its ``thread/name/set`` title, cwd, model and summary --
shows up in the desktop sidebar (confirmed via ``codex_app_list_threads``).
The caveat is project membership: ``ThreadStartParams`` has no ``projectId``, so
we guarantee **same cwd + writable sandbox**, not "same project".
"""
from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Optional

from .backends import ENV_CONTEXT  # noqa: F401 - re-exported for docs/tests
from .digest import text_of
from .locate import threads_from_list_payload
from .models import CreateThreadResult, CreateThreadSpec, ThreadInfo
from .summarizer import RECOVERY_MARKER

_WRITABLE_SANDBOXES = {
    "workspace-write",
    "workspacewrite",
    "danger-full-access",
    "dangerfullaccess",
    "external-sandbox",
    "externalsandbox",
}


class AppServerError(RuntimeError):
    pass


def resolve_codex() -> str:
    configured = os.environ.get("CODEX_BIN", "").strip()
    if configured:
        path = Path(configured).expanduser()
        if path.is_file():
            return str(path)
        raise AppServerError("CODEX_BIN does not point to a Codex executable")
    found = shutil.which("codex")
    if found:
        return found
    for candidate in (
        "/opt/homebrew/bin/codex",
        "/usr/local/bin/codex",
        str(Path.home() / ".local/bin/codex"),
        "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex",
    ):
        if Path(candidate).is_file():
            return candidate
    raise AppServerError("codex CLI not found; set CODEX_BIN")


class RpcClient:
    """Minimal line-delimited JSON-RPC client with notification filtering."""

    def __init__(self, command: list[str], timeout: float = 60.0):
        self.command = list(command)
        self.timeout = float(timeout)
        self.process: Optional[subprocess.Popen] = None
        self._next_id = 1
        self._messages: "queue.Queue[object]" = queue.Queue()
        self._reader: Optional[threading.Thread] = None
        self._stderr_reader: Optional[threading.Thread] = None
        self._stderr_tail = ""

    def start(self) -> "RpcClient":
        if self.process is not None:
            return self
        try:
            self.process = subprocess.Popen(
                self.command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                start_new_session=True,
            )
        except OSError as exc:
            raise AppServerError("cannot start {}: {}".format(" ".join(self.command), exc)) from exc
        self._reader = threading.Thread(target=self._read_stdout, name="app-server-stdout", daemon=True)
        self._reader.start()
        self._stderr_reader = threading.Thread(
            target=self._read_stderr, name="app-server-stderr", daemon=True
        )
        self._stderr_reader.start()
        self.request(
            "initialize",
            {
                "clientInfo": {"name": "session-handoff", "version": "0.3.0"},
                "capabilities": {"experimentalApi": True},
            },
        )
        return self

    def _read_stdout(self) -> None:
        process = self.process
        if process is None or process.stdout is None:
            return
        for line in process.stdout:
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            self._messages.put(message)
        self._messages.put(AppServerError("app-server closed the connection"))

    def _read_stderr(self) -> None:
        process = self.process
        if process is None or process.stderr is None:
            return
        for line in process.stderr:
            self._stderr_tail = (self._stderr_tail + line)[-1200:]

    def _send(self, payload: dict) -> None:
        if self.process is None or self.process.stdin is None:
            raise AppServerError("app-server is not running")
        self.process.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    def request(self, method: str, params: Optional[dict] = None) -> dict:
        request_id = self._next_id
        self._next_id += 1
        self._send({"id": request_id, "method": method, "params": params or {}})
        deadline = time.monotonic() + self.timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AppServerError(
                    "app-server timed out on {}{}".format(
                        method, ": " + self._stderr_tail.strip() if self._stderr_tail.strip() else ""
                    )
                )
            try:
                message = self._messages.get(timeout=remaining)
            except queue.Empty as exc:
                raise AppServerError("app-server timed out on {}".format(method)) from exc
            if isinstance(message, Exception):
                raise message
            if not isinstance(message, dict):
                continue
            if message.get("id") != request_id:
                # Notification or response to another in-flight request.
                continue
            if message.get("error"):
                error = message["error"]
                detail = error.get("message") if isinstance(error, dict) else str(error)
                raise AppServerError("{}: {}".format(method, detail))
            result = message.get("result")
            return result if isinstance(result, dict) else {}

    def close(self) -> None:
        process = self.process
        self.process = None
        if process is None:
            return
        try:
            if process.stdin is not None:
                process.stdin.close()
        except Exception:
            pass
        try:
            process.terminate()
            process.wait(timeout=5)
        except Exception:
            try:
                process.kill()
            except Exception:
                pass


def _thread_id(result: dict) -> str:
    thread = result.get("thread") or {}
    return str(thread.get("id") or "")


def _sandbox_label(value) -> str:
    if isinstance(value, dict):
        raw = str(value.get("type") or "")
    else:
        raw = str(value or "")
    mapping = {
        "workspaceWrite": "workspace-write",
        "dangerFullAccess": "danger-full-access",
        "readOnly": "read-only",
        "externalSandbox": "external-sandbox",
    }
    return mapping.get(raw, raw.replace("_", "-").lower())


def _sandbox_policy(label: str, cwd: str) -> dict:
    normalized = _sandbox_label(label)
    if normalized == "danger-full-access":
        return {"type": "dangerFullAccess"}
    if normalized == "read-only":
        return {"type": "readOnly"}
    return {"type": "workspaceWrite", "writableRoots": [cwd], "networkAccess": False}


class AppServerBackend:
    """Backend backed by Codex's local app-server.

    ``transport`` is ``auto`` (proxy then spawn), ``proxy`` (the running desktop
    app-server) or ``spawn`` (a fresh app-server process).
    """

    def __init__(
        self,
        rpc: Optional[RpcClient] = None,
        *,
        sandbox: str = "workspace-write",
        approval_policy: str = "on-request",
        transport: str = "auto",
        timeout: float = 60.0,
        command: Optional[list[str]] = None,
    ):
        self._rpc = rpc
        self.sandbox = sandbox
        self.approval_policy = approval_policy
        self.transport = transport
        self.timeout = timeout
        self.command = command
        self.connected_command: list[str] = []

    def connect(self) -> "AppServerBackend":
        if self._rpc is not None:
            return self
        if self.command:
            commands = [list(self.command)]
        else:
            codex = resolve_codex()
            commands = []
            if self.transport in ("auto", "proxy"):
                commands.append([codex, "app-server", "proxy"])
            if self.transport in ("auto", "spawn"):
                commands.append([codex, "app-server"])
        errors: list[str] = []
        for command in commands:
            rpc = RpcClient(command, timeout=self.timeout)
            try:
                rpc.start()
            except Exception as exc:  # noqa: BLE001 - try the next transport
                errors.append("{}: {}".format(" ".join(command), exc))
                rpc.close()
                continue
            self._rpc = rpc
            self.connected_command = command
            return self
        raise AppServerError(
            "cannot connect to Codex app-server. Tried: {}. "
            "Start Codex Desktop (or run `codex app-server`), or use the manual "
            "copy mode.".format("; ".join(errors))
        )

    @property
    def rpc(self) -> RpcClient:
        self.connect()
        assert self._rpc is not None
        return self._rpc

    def close(self) -> None:
        if self._rpc is not None:
            self._rpc.close()
            self._rpc = None

    def list_threads(self) -> list[ThreadInfo]:
        result = self.rpc.request(
            "thread/list",
            {"limit": 50, "sortKey": "updated_at", "sortDirection": "desc"},
        )
        return threads_from_list_payload(result)

    def create_thread(self, spec: CreateThreadSpec) -> CreateThreadResult:
        sandbox = spec.sandbox or self.sandbox
        approval = spec.approval_policy or self.approval_policy
        params = {
            "cwd": spec.cwd,
            "sandbox": sandbox,
            "approvalPolicy": approval,
        }
        if spec.model:
            params["model"] = spec.model
        result = self.rpc.request("thread/start", params)
        thread_id = _thread_id(result)
        if not thread_id:
            raise AppServerError("thread/start did not return a thread id")

        if spec.title:
            try:
                self.rpc.request("thread/name/set", {"threadId": thread_id, "name": spec.title})
            except Exception:
                # Naming is cosmetic; never fail the handoff for it.
                pass

        delivered = False
        delivery_error = ""
        turn_params = {
            "threadId": thread_id,
            "input": [{"type": "text", "text": spec.prompt}],
            "cwd": spec.cwd,
            "sandboxPolicy": _sandbox_policy(sandbox, spec.cwd),
            "approvalPolicy": approval,
        }
        if spec.model:
            turn_params["model"] = spec.model
        if spec.thinking:
            turn_params["effort"] = spec.thinking
        try:
            self.rpc.request("turn/start", turn_params)
            # The user message should be persisted immediately, but allow a few
            # short retries so a busy daemon does not cause a false negative.
            for _ in range(10):
                if self._has_recovery_prompt(thread_id):
                    delivered = True
                    break
                time.sleep(0.2)
        except Exception as exc:  # noqa: BLE001 - the thread exists; report it
            delivery_error = str(exc)

        return CreateThreadResult(
            thread_id=thread_id,
            prompt_delivered=delivered,
            cwd=str(result.get("cwd") or ""),
            sandbox=_sandbox_label(result.get("sandbox")),
            approval_policy=str(result.get("approvalPolicy") or ""),
            model=str(result.get("model") or ""),
            delivery_error=delivery_error,
        )

    def _has_recovery_prompt(self, thread_id: str) -> bool:
        return any(RECOVERY_MARKER in message for message in self.user_messages(thread_id))

    def user_messages(self, thread_id: str) -> list[str]:
        result = self.rpc.request("thread/read", {"threadId": thread_id, "includeTurns": True})
        thread = result.get("thread") or {}
        turns = thread.get("turns") or []
        # app-server returns turns oldest-first; sorting by startedAt is a
        # cheap guard against a future ordering change.
        turns = sorted(
            turns,
            key=lambda turn: turn.get("startedAt") if isinstance(turn, dict) else 0,
        )
        messages: list[str] = []
        for turn in turns:
            if not isinstance(turn, dict):
                continue
            for item in turn.get("items") or []:
                if not isinstance(item, dict) or item.get("type") != "userMessage":
                    continue
                body = text_of(item.get("content"))
                if body:
                    messages.append(body)
        return messages

    def first_user_message(self, thread_id: str) -> str:
        messages = self.user_messages(thread_id)
        return messages[0] if messages else ""

    def send_message(self, thread_id: str, text: str) -> None:
        # Resume so a persisted thread is loaded before turn/start. If it is
        # already loaded this is harmless.
        try:
            self.rpc.request("thread/resume", {"threadId": thread_id})
        except AppServerError:
            pass
        self.rpc.request(
            "turn/start",
            {"threadId": thread_id, "input": [{"type": "text", "text": text}]},
        )

    def navigate(self, thread_id: str) -> bool:
        # app-server has no UI navigation RPC; the desktop sidebar will show the
        # new thread, but focusing it is a client concern.
        return False

    def archive(self, thread_id: str) -> None:
        self.rpc.request("thread/archive", {"threadId": thread_id})


def is_writable_sandbox(label: str) -> bool:
    return _sandbox_label(label) in _WRITABLE_SANDBOXES

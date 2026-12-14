"""Backends abstract thread operations so the flow is testable without Codex.

The real skill uses :class:`session_handoff.app_server.AppServerBackend`, which
talks to Codex's local app-server. Tests use :class:`MockBackend`; the demo CLI
uses :class:`DryRunBackend` which never creates a real thread.

Delivery contract (learned the hard way in a real run):
``create_thread(prompt=...)`` may seed the new thread's *title/preview* without
delivering ``prompt`` as a user turn. A real new thread normally contains an
injected ``<environment_context>`` user message first; the recovery prompt is a
*later* user message. Therefore callers must inspect **all** user messages, not
just the first one.
"""
from __future__ import annotations

import json
import sys
from typing import Optional, Protocol

from .models import CreateThreadResult, CreateThreadSpec, ThreadInfo

ENV_CONTEXT = "<environment_context>\n  <cwd>/tmp/new-thread</cwd>\n</environment_context>"


class Backend(Protocol):
    def list_threads(self) -> list[ThreadInfo]: ...
    def create_thread(self, spec: CreateThreadSpec) -> CreateThreadResult: ...
    def user_messages(self, thread_id: str) -> list[str]: ...
    def first_user_message(self, thread_id: str) -> str: ...
    def send_message(self, thread_id: str, text: str) -> None: ...
    def navigate(self, thread_id: str) -> bool: ...
    def archive(self, thread_id: str) -> None: ...


class MockBackend:
    """Recording backend for tests. Every interaction is captured in ``calls``.

    ``deliver_on_create`` models a backend whose create call *does* turn the
    prompt into a user turn. The default is False to match real Codex Desktop
    behaviour (preview only), and the first user message is an injected
    environment block, exactly like a real rollout.
    """

    def __init__(
        self,
        threads: Optional[list[ThreadInfo]] = None,
        create_error: Optional[Exception] = None,
        deliver_on_create: bool = False,
        send_error: Optional[Exception] = None,
        navigate_ok: bool = True,
        new_thread_id: str = "new-thread-1",
        create_cwd: Optional[str] = None,
        create_sandbox: Optional[str] = None,
        create_approval: Optional[str] = None,
    ):
        self._threads = list(threads or [])
        self._create_error = create_error
        self._deliver_on_create = deliver_on_create
        self._send_error = send_error
        self._navigate_ok = navigate_ok
        self._new_thread_id = new_thread_id
        self._create_cwd = create_cwd
        self._create_sandbox = create_sandbox
        self._create_approval = create_approval
        self.calls: list[tuple[str, object]] = []
        self.created_specs: list[CreateThreadSpec] = []
        self.sent_messages: list[tuple[str, str]] = []
        self.archived: list[str] = []
        self._user_messages: dict[str, list[str]] = {}

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]

    def list_threads(self) -> list[ThreadInfo]:
        self.calls.append(("list_threads", None))
        return list(self._threads)

    def create_thread(self, spec: CreateThreadSpec) -> CreateThreadResult:
        self.calls.append(("create_thread", spec))
        if self._create_error is not None:
            raise self._create_error
        self.created_specs.append(spec)
        if self._deliver_on_create:
            self._user_messages[self._new_thread_id] = [spec.prompt]
        else:
            # Real Codex Desktop: first turn is injected environment context;
            # the prompt is not delivered, so the flow must send it once.
            self._user_messages.setdefault(self._new_thread_id, [ENV_CONTEXT])
        return CreateThreadResult(
            thread_id=self._new_thread_id,
            prompt_delivered=self._deliver_on_create,
            cwd=spec.cwd if self._create_cwd is None else self._create_cwd,
            sandbox=spec.sandbox if self._create_sandbox is None else self._create_sandbox,
            approval_policy=(
                spec.approval_policy if self._create_approval is None else self._create_approval
            ),
            model=spec.model or "",
        )

    def user_messages(self, thread_id: str) -> list[str]:
        self.calls.append(("user_messages", thread_id))
        return list(self._user_messages.get(thread_id, []))

    def first_user_message(self, thread_id: str) -> str:
        self.calls.append(("first_user_message", thread_id))
        messages = self._user_messages.get(thread_id, [])
        return messages[0] if messages else ""

    def send_message(self, thread_id: str, text: str) -> None:
        self.calls.append(("send_message", (thread_id, text)))
        if self._send_error is not None:
            raise self._send_error
        self.sent_messages.append((thread_id, text))
        self._user_messages.setdefault(thread_id, [])
        self._user_messages[thread_id].append(text)

    def navigate(self, thread_id: str) -> bool:
        self.calls.append(("navigate", thread_id))
        return self._navigate_ok

    def archive(self, thread_id: str) -> None:
        self.calls.append(("archive", thread_id))
        self.archived.append(thread_id)


class DryRunBackend:
    """Never mutates anything; records the create spec and reports nothing created."""

    def __init__(self, stream=None):
        self.stream = stream or sys.stderr
        self.created_specs: list[CreateThreadSpec] = []
        self.archived: list[str] = []
        self._user_messages: dict[str, list[str]] = {}

    def list_threads(self) -> list[ThreadInfo]:
        return []

    def create_thread(self, spec: CreateThreadSpec) -> CreateThreadResult:
        self.created_specs.append(spec)
        payload = {
            "project_id": spec.project_id,
            "cwd": spec.cwd,
            "model": spec.model,
            "thinking": spec.thinking,
            "sandbox": spec.sandbox,
            "approval_policy": spec.approval_policy,
            "title": spec.title,
            "prompt_head": spec.prompt[:120],
        }
        print("[dry-run] would create thread with spec:", file=self.stream)
        print(json.dumps(payload, ensure_ascii=False, indent=2), file=self.stream)
        # Honest: dry-run does not deliver a first user turn either.
        self._user_messages["dryrun-thread"] = [ENV_CONTEXT]
        return CreateThreadResult(
            thread_id="dryrun-thread",
            prompt_delivered=False,
            cwd=spec.cwd,
            sandbox=spec.sandbox,
            approval_policy=spec.approval_policy,
            model=spec.model or "",
        )

    def user_messages(self, thread_id: str) -> list[str]:
        return list(self._user_messages.get(thread_id, []))

    def first_user_message(self, thread_id: str) -> str:
        messages = self._user_messages.get(thread_id, [])
        return messages[0] if messages else ""

    def send_message(self, thread_id: str, text: str) -> None:
        print("[dry-run] would send recovery prompt to {}".format(thread_id), file=self.stream)
        self._user_messages.setdefault(thread_id, []).append(text)

    def navigate(self, thread_id: str) -> bool:
        print("[dry-run] would navigate to {}".format(thread_id), file=self.stream)
        return False

    def archive(self, thread_id: str) -> None:
        self.archived.append(thread_id)
        print("[dry-run] would archive {}".format(thread_id), file=self.stream)

"""Confirm-gated handoff flow (steps A-F of the skill), encoded and testable."""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Optional

from .app_server import is_writable_sandbox
from .confirm import Confirmation, classify
from .digest import build_digest, parse_session_file, squeeze
from .locate import (
    AmbiguousThread,
    ThreadNotFound,
    ThreadSelectionError,
    _norm_path,
    collect_git_state,
    find_rollout,
    select_current_thread,
)
from .models import CreateThreadResult, CreateThreadSpec, HandoffDraft, ThreadInfo
from .redact import redact
from .summarizer import RECOVERY_MARKER, Summarizer, build_recovery_prompt


class FlowState(str, Enum):
    IDLE = "idle"
    AWAITING_CONFIRM = "awaiting_confirm"
    CANCELLED = "cancelled"
    CREATED = "created"
    FAILED = "failed"


class FlowStateError(RuntimeError):
    """Raised when an operation is not valid for the current flow state."""


@dataclass
class FlowResult:
    ok: bool
    state: FlowState
    message: str
    thread_id: str = ""
    spec: Optional[CreateThreadSpec] = None


class NeedUserChoice(Exception):
    def __init__(self, message: str, candidates: Optional[list[ThreadInfo]] = None):
        super().__init__(message)
        self.candidates = candidates or []


class HandoffFlow:
    def __init__(
        self,
        backend,
        summarizer: Summarizer,
        *,
        cwd: Optional[str] = None,
        thread_override: Optional[ThreadInfo] = None,
        rollout_finder: Optional[Callable] = None,
        git_runner: Optional[Callable] = None,
        digest_options: Optional[dict] = None,
        sandbox: str = "workspace-write",
        approval_policy: str = "on-request",
        verify_attempts: int = 5,
        verify_delay: float = 0.2,
        sleep: Optional[Callable[[float], None]] = None,
    ):
        self.backend = backend
        self.summarizer = summarizer
        self.cwd = cwd or os.getcwd()
        self.thread_override = thread_override
        self.rollout_finder = rollout_finder or find_rollout
        self.git_runner = git_runner
        self.digest_options = digest_options or {}
        self.sandbox = sandbox
        self.approval_policy = approval_policy
        self.verify_attempts = max(1, int(verify_attempts))
        self.verify_delay = float(verify_delay)
        self._sleep = sleep or time.sleep
        self.state = FlowState.IDLE
        self.draft: Optional[HandoffDraft] = None
        self._created_id = ""
        self._delivery_error = ""
        self._failure_message = ""

    def reset(self) -> None:
        """Start a deliberate new handoff round (only call after reporting)."""
        self.state = FlowState.IDLE
        self.draft = None
        self._created_id = ""
        self._delivery_error = ""
        self._failure_message = ""

    def prepare(self) -> HandoffDraft:
        # Guard against accidentally creating a second thread after a successful
        # handoff. A new round must be explicit.
        if self.state == FlowState.CREATED or self._created_id:
            raise FlowStateError(
                "本流程已经创建过新会话（{}）；如需再交接一轮，请先调用 reset() 并重新取得用户确认。".format(
                    self._created_id
                )
            )

        thread = self.thread_override
        if thread is None:
            threads = self.backend.list_threads()
            try:
                thread = select_current_thread(threads, self.cwd)
            except AmbiguousThread as exc:
                raise NeedUserChoice(str(exc), exc.candidates) from exc
            except ThreadNotFound as exc:
                raise NeedUserChoice(str(exc)) from exc
            except ThreadSelectionError as exc:  # pragma: no cover - defensive
                raise NeedUserChoice(str(exc)) from exc

        path = self.rollout_finder(thread.id, thread.cwd or self.cwd)
        if path is None:
            raise NeedUserChoice(
                "找不到线程 {} 的 rollout 文件；无法读取完整历史。".format(thread.id)
            )

        parsed = parse_session_file(path, thread_id=thread.id)
        git = collect_git_state(thread.cwd or self.cwd, run=self.git_runner)
        digest = redact(build_digest(parsed, **self.digest_options))
        summary = redact(self.summarizer.summarize(thread, parsed, git, digest))
        self.draft = HandoffDraft(thread=thread, parsed=parsed, git=git, digest=digest, summary=summary)
        self.state = FlowState.AWAITING_CONFIRM
        return self.draft

    def reply(self, text: str, archive_old: bool = False) -> FlowResult:
        if self.state == FlowState.CREATED:
            return FlowResult(
                ok=False,
                state=self.state,
                message="已经创建过新会话，本次不会重复创建。",
                thread_id=self._created_id,
            )
        if self.state == FlowState.FAILED and self._failure_message:
            # Re-reporting the failure beats a misleading "nothing to confirm":
            # the caller must paste the summary by hand or reset() explicitly.
            return FlowResult(
                ok=False,
                state=self.state,
                message=self._failure_message,
                thread_id=self._created_id,
            )
        if self.state != FlowState.AWAITING_CONFIRM or self.draft is None:
            return FlowResult(
                ok=False,
                state=self.state,
                message="当前没有待确认的交接摘要，请先 prepare。",
            )

        kind = classify(text)
        if kind is Confirmation.CANCEL:
            self.state = FlowState.CANCELLED
            return FlowResult(ok=True, state=self.state, message="已取消，未创建新会话。")

        if kind in (Confirmation.MODIFY, Confirmation.AMBIGUOUS):
            message = (
                "请说明要修改的内容。"
                if kind is Confirmation.MODIFY
                else "请明确回复「确认」或说明要修改的地方。"
            )
            return FlowResult(ok=False, state=self.state, message=message)

        result = self._create(archive_old)
        if not result.ok:
            self._failure_message = result.message
        return result

    def _title(self) -> str:
        assert self.draft is not None
        goal = self.draft.parsed.user_messages[0] if self.draft.parsed.user_messages else "继续任务"
        # "接手：" + 16 chars = at most 19 visible characters.
        return "接手：" + squeeze(goal, 16)

    def _create(self, archive_old: bool) -> FlowResult:
        assert self.draft is not None
        draft = self.draft
        spec = CreateThreadSpec(
            project_id=draft.thread.project_id,
            cwd=draft.thread.cwd or self.cwd,
            model=draft.thread.model,
            thinking=draft.thread.reasoning_effort,
            title=self._title(),
            prompt=build_recovery_prompt(draft.summary),
            sandbox=self.sandbox,
            approval_policy=self.approval_policy,
        )

        try:
            result = self.backend.create_thread(spec)
        except Exception as exc:  # noqa: BLE001 - surface any backend failure
            self.state = FlowState.FAILED
            return FlowResult(
                ok=False,
                state=self.state,
                message="创建新会话失败：{}".format(exc),
                spec=spec,
            )

        self._created_id = result.thread_id

        problems = self._verify_created(result, spec)
        if problems:
            self.state = FlowState.FAILED
            return FlowResult(
                ok=False,
                state=self.state,
                message=(
                    "新会话已创建（{}），但配置校验失败：{}\n"
                    "为避免在错误的目录/只读环境里继续执行，本次没有自动发送恢复摘要。"
                    "请手动检查该会话，或把下面的恢复消息粘贴到一条正确的新会话：\n\n{}"
                ).format(result.thread_id, "；".join(problems), spec.prompt),
                thread_id=result.thread_id,
                spec=spec,
            )

        delivered = result.prompt_delivered or self._prompt_present(result.thread_id)

        if not delivered:
            if not self._deliver(result.thread_id, spec):
                return self._fail_delivery(result.thread_id, spec, result)

        try:
            self.backend.navigate(result.thread_id)
        except Exception:  # noqa: BLE001 - navigation is best-effort
            pass

        if archive_old:
            try:
                self.backend.archive(draft.thread.id)
            except Exception:  # noqa: BLE001
                pass

        self.state = FlowState.CREATED
        return FlowResult(
            ok=True,
            state=self.state,
            message="已创建新会话，恢复摘要已送达。",
            thread_id=result.thread_id,
            spec=spec,
        )

    def _verify_created(self, result: CreateThreadResult, spec: CreateThreadSpec) -> list[str]:
        problems: list[str] = []
        if result.cwd and _norm_path(result.cwd) != _norm_path(spec.cwd):
            problems.append(
                "工作目录不一致：期望 {}，实际 {}".format(spec.cwd, result.cwd)
            )
        if result.sandbox and not is_writable_sandbox(result.sandbox):
            problems.append("sandbox 不是可写模式：{}".format(result.sandbox))
        if result.approval_policy and result.approval_policy not in (
            "untrusted",
            "on-failure",
            "on-request",
            "never",
        ):
            problems.append("approvalPolicy 未知：{}".format(result.approval_policy))
        return problems

    def _prompt_present(self, thread_id: str) -> bool:
        """True if ANY user message carries the recovery marker.

        A real new thread usually has ``<environment_context>`` as its first
        user message and the recovery prompt as a later user message, so
        checking only the first message produces a false "not delivered" after
        a successful resend.
        """
        for attempt in range(self.verify_attempts):
            try:
                messages = self.backend.user_messages(thread_id) or []
            except Exception:  # noqa: BLE001 - unknown inspection means "not present"
                messages = []
            if any(RECOVERY_MARKER in str(message) for message in messages):
                return True
            if attempt + 1 < self.verify_attempts:
                self._sleep(self.verify_delay)
        return False

    def _deliver(self, thread_id: str, spec: CreateThreadSpec) -> bool:
        """Send the recovery prompt exactly once; verify it landed."""
        try:
            self.backend.send_message(thread_id, spec.prompt)
        except Exception as exc:  # noqa: BLE001 - surfaced by caller
            self._delivery_error = str(exc)
            return False
        return self._prompt_present(thread_id)

    def _fail_delivery(
        self, thread_id: str, spec: CreateThreadSpec, result: CreateThreadResult
    ) -> FlowResult:
        self.state = FlowState.FAILED
        details = self._delivery_error or result.delivery_error
        suffix = "（错误：{}）".format(details) if details else ""
        return FlowResult(
            ok=False,
            state=self.state,
            message=(
                "新会话已创建（{}），但恢复摘要没有出现在它的任何用户消息里{}。"
                "请手动把下面的恢复消息粘贴到该会话：\n\n{}".format(thread_id, suffix, spec.prompt)
            ),
            thread_id=thread_id,
            spec=spec,
        )

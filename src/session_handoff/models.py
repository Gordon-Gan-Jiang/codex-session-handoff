from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass(frozen=True)
class ThreadInfo:
    id: str
    cwd: str
    project_id: Optional[str] = None
    model: Optional[str] = None
    reasoning_effort: Optional[str] = None
    status: str = "active"
    title: str = ""
    # Unix timestamp (seconds) when available. Used only to break ties between
    # several active threads in the same cwd.
    updated_at: Optional[float] = None
    unread: bool = False


@dataclass
class ParsedSession:
    thread_id: str
    meta: dict = field(default_factory=dict)
    user_messages: list[str] = field(default_factory=list)
    assistant_messages: list[str] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)
    command_results: list["CommandResult"] = field(default_factory=list)
    raw_command_count: int = 0

    def deduped_commands(self) -> list[str]:
        out: list[str] = []
        for cmd in self.commands:
            if out and out[-1] == cmd:
                continue
            out.append(cmd)
        return out


@dataclass
class CommandResult:
    """One executed shell command plus a bounded, redacted output excerpt.

    ``output_tail`` is deliberately short: the digest is a handoff substrate,
    not a log dump. ``summary_line`` holds the useful signal (test totals,
    PASS/FAIL, exit code) that the model should carry into the summary.
    """

    command: str
    exit_code: Optional[int] = None
    status: str = ""
    output_tail: str = ""
    summary_line: str = ""

    @property
    def succeeded(self) -> Optional[bool]:
        if self.exit_code is not None:
            return self.exit_code == 0
        if self.status:
            return self.status.lower() in ("completed", "success", "succeeded")
        return None


@dataclass
class GitState:
    is_git: bool = False
    cwd: str = ""
    branch: str = ""
    head: str = ""
    status_porcelain: list[str] = field(default_factory=list)
    diff_stat: str = ""
    last_commit: str = ""


@dataclass
class HandoffDraft:
    thread: ThreadInfo
    parsed: ParsedSession
    git: GitState
    digest: str
    summary: str


@dataclass
class CreateThreadSpec:
    project_id: Optional[str]
    cwd: str
    model: Optional[str]
    thinking: Optional[str]
    title: str
    prompt: str
    sandbox: str = "workspace-write"
    approval_policy: str = "on-request"


@dataclass
class CreateThreadResult:
    thread_id: str
    # True ONLY if the create call itself already delivered the recovery
    # prompt as a user turn. Codex Desktop's create_thread seeds the
    # title/preview from ``prompt`` but does NOT turn it into a user message,
    # so the honest default is False and the orchestrator must verify/redeliver
    # via send_message.
    prompt_delivered: bool = False
    # Echoed by the real backend so the flow can prove the new thread is in the
    # right directory and is actually writable. Empty means "unknown" (mock).
    cwd: str = ""
    sandbox: str = ""
    approval_policy: str = ""
    model: str = ""
    delivery_error: str = ""

from __future__ import annotations

import glob
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlparse

from .digest import iter_jsonl
from .models import GitState, ThreadInfo


def codex_home() -> Path:
    env = os.environ.get("CODEX_HOME")
    return Path(env).expanduser() if env else Path.home() / ".codex"


def default_search_dirs() -> list[Path]:
    home = codex_home()
    return [home / "sessions", home / "archived_sessions"]


def session_meta(path: Path) -> dict:
    for obj in iter_jsonl(path):
        if obj.get("type") == "session_meta":
            payload = obj.get("payload")
            return payload if isinstance(payload, dict) else {}
    return {}


def find_rollout(
    thread_id: Optional[str],
    cwd: Optional[str] = None,
    search_dirs: Optional[list[Path]] = None,
) -> Optional[Path]:
    dirs = search_dirs if search_dirs is not None else default_search_dirs()
    candidates: list[str] = []
    for base in dirs:
        base = Path(base)
        if not base.exists():
            continue
        pattern = "rollout-*-{}.jsonl".format(thread_id) if thread_id else "rollout-*.jsonl"
        candidates += glob.glob(str(base / "**" / pattern), recursive=True)

    if not candidates:
        return None

    if thread_id:
        return Path(max(candidates, key=os.path.getmtime))

    want = _norm_path(cwd) if cwd else None
    scored = []
    for raw in candidates:
        p = Path(raw)
        meta = session_meta(p)
        meta_cwd = meta.get("cwd")
        if want and meta_cwd and _norm_path(str(meta_cwd)) != want:
            continue
        scored.append((os.path.getmtime(raw), raw))
    if not scored:
        return None
    scored.sort(reverse=True)
    return Path(scored[0][1])


class ThreadSelectionError(Exception):
    pass


class ThreadNotFound(ThreadSelectionError):
    def __init__(self, cwd: str):
        super().__init__("当前工作目录下没有可交接的会话: {}".format(cwd))
        self.cwd = cwd


def _format_candidates(candidates: list[ThreadInfo]) -> str:
    lines = ["匹配到 {} 条 active 会话，无法确定当前线程。候选：".format(len(candidates))]
    for t in candidates:
        title = t.title or "(无标题)"
        when = ""
        if t.updated_at:
            try:
                when = time.strftime("%Y-%m-%d %H:%M", time.localtime(t.updated_at))
            except (OverflowError, OSError, ValueError):
                when = ""
        lines.append(
            "- {} | {} | {} | {}".format(
                title,
                t.id,
                "更新于 " + when if when else "更新时间未知",
                "未读" if t.unread else "已读",
            )
        )
    lines.append("请明确告诉我要交接哪一条（或先在侧栏切到目标会话再重试）。")
    return "\n".join(lines)


class AmbiguousThread(ThreadSelectionError):
    def __init__(self, candidates: list[ThreadInfo]):
        super().__init__(_format_candidates(candidates))
        self.candidates = candidates


def _norm_path(path: Optional[str]) -> str:
    raw = str(path or "")
    if raw.startswith("file://"):
        raw = urlparse(raw).path
    return os.path.realpath(os.path.abspath(os.path.expanduser(raw)))


def _as_epoch(value) -> Optional[float]:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    try:
        return float(text)
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _status_text(value) -> str:
    if isinstance(value, dict):
        return str(value.get("type") or "active")
    return str(value or "active")


# App Server's ``thread/list`` reports statuses like ``notLoaded`` / ``idle``
# for perfectly usable threads, so only these dead states are filtered out;
# every other status in the same cwd stays a candidate.
_DEAD_STATUS = frozenset({"archived", "closed", "deleted", "removed"})


def _is_live(thread: ThreadInfo) -> bool:
    return str(thread.status or "").strip().lower() not in _DEAD_STATUS


def select_current_thread(threads: list[ThreadInfo], cwd: str) -> ThreadInfo:
    want = _norm_path(cwd)
    same_cwd = [t for t in threads if t.cwd and _norm_path(t.cwd) == want and _is_live(t)]
    # Prefer threads the host calls ``active``; otherwise fall back to every live
    # thread in this cwd instead of raising a misleading "no thread" error.
    matches = [t for t in same_cwd if str(t.status).strip().lower() == "active"] or same_cwd
    if not matches:
        raise ThreadNotFound(cwd)
    if len(matches) == 1:
        return matches[0]

    timed = [t for t in matches if t.updated_at is not None]
    if len(timed) == len(matches) and len(timed) >= 2:
        ordered = sorted(
            timed,
            key=lambda t: (t.updated_at or 0.0, 1 if t.unread else 0),
            reverse=True,
        )
        first, second = ordered[0], ordered[1]
        # Only auto-pick when one thread is clearly more recent. Threads created
        # by a previous handoff are often seconds apart, so a close tie must be
        # surfaced to the user instead of guessing.
        if (first.updated_at or 0.0) - (second.updated_at or 0.0) >= 120:
            return first
    raise AmbiguousThread(matches)


def threads_from_list_payload(payload: dict) -> list[ThreadInfo]:
    out: list[ThreadInfo] = []
    raw_threads = payload.get("threads") or payload.get("data") or []
    for raw in raw_threads:
        if not isinstance(raw, dict):
            continue
        title = str(raw.get("title") or raw.get("name") or "")
        if not title:
            preview = str(raw.get("preview") or "").strip()
            if preview:
                title = preview.splitlines()[0][:60]
        out.append(
            ThreadInfo(
                id=str(raw.get("id") or ""),
                cwd=str(raw.get("cwd") or ""),
                project_id=raw.get("projectId") or raw.get("project_id"),
                model=raw.get("model"),
                reasoning_effort=raw.get("reasoningEffort") or raw.get("reasoning_effort"),
                status=_status_text(raw.get("status")),
                title=title,
                updated_at=_as_epoch(
                    raw.get("updatedAt") or raw.get("updated_at") or raw.get("recencyAt")
                ),
                unread=bool(raw.get("isUnread") or raw.get("unread") or False),
            )
        )
    return out


Runner = Callable[[list[str]], "tuple[int, str]"]


def _default_run(args: list[str]) -> "tuple[int, str]":
    try:
        proc = subprocess.run(args, capture_output=True, text=True)
    except OSError as exc:  # git missing
        return 127, str(exc)
    return proc.returncode, (proc.stdout if proc.returncode == 0 else proc.stderr)


def collect_git_state(cwd: str, run: Optional[Runner] = None) -> GitState:
    run = run or _default_run
    state = GitState(cwd=cwd)
    code, _ = run(["git", "-C", cwd, "rev-parse", "--is-inside-work-tree"])
    if code != 0:
        return state
    state.is_git = True
    _, branch = run(["git", "-C", cwd, "rev-parse", "--abbrev-ref", "HEAD"])
    state.branch = branch.strip()
    _, head = run(["git", "-C", cwd, "rev-parse", "--short", "HEAD"])
    state.head = head.strip()
    _, status = run(["git", "-C", cwd, "status", "--porcelain=v1"])
    state.status_porcelain = [ln for ln in status.splitlines() if ln.strip()]
    _, diff = run(["git", "-C", cwd, "diff", "--stat"])
    state.diff_stat = diff.strip()
    _, last = run(["git", "-C", cwd, "log", "-1", "--oneline"])
    state.last_commit = last.strip()
    return state

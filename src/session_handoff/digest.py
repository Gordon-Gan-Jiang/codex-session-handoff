from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

from .models import CommandResult, ParsedSession
from .redact import redact

# User-visible messages that are really injected scaffolding, not the human ask.
INJECTION_PREFIXES = (
    "<environment_context",
    "<app-context",
    "<codex_apps_client_time_context",
    "<user_instructions",
    "<system-reminder",
    "<turn_aborted",
    "<permissions instructions",
    "<skills_instructions",
)

_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_EXIT = re.compile(r"(?i)(?:process exited with code|exit code|exit status|exited with code)\s*[:=]?\s*(-?\d+)")
_TEST_LINE = re.compile(
    r"(?i)^("
    r"\d+\s+(?:passed|failed|errors?|skipped|xfailed|xpassed)\b"
    r"|Ran\s+\d+\s+tests?\b"
    r"|PASS(?:ED)?\b|FAIL(?:ED)?\b|OK\b"
    r"|\d+(?:\.\d+)?%\s*\)?$"
    r"|tests?\s+passed\b|no tests ran\b)"
)
_EXEC_TOOL_NAMES = ("exec_command", "shell", "container.exec", "exec", "command")


def iter_jsonl(path: Path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except Exception:
                    continue
    except OSError:
        return


def text_of(content) -> str:
    parts: list[str] = []
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict):
                piece = item.get("text") or item.get("input_text") or item.get("output_text")
                if piece:
                    parts.append(str(piece))
            elif isinstance(item, str):
                parts.append(item)
    elif isinstance(content, str):
        parts.append(content)
    return "\n".join(parts).strip()


def is_injection(text: str) -> bool:
    low = text.lstrip().lower()
    return any(low.startswith(prefix) for prefix in INJECTION_PREFIXES)


def squeeze(text: str, limit: int) -> str:
    """Flatten whitespace and truncate to *at most* ``limit`` characters."""
    flat = " ".join(str(text).split())
    if limit <= 0:
        return ""
    if len(flat) <= limit:
        return flat
    if limit <= 3:
        return flat[:limit]
    return flat[: limit - 3] + "..."


def head_tail(text: str, limit: int, marker: str = " … ") -> str:
    """Keep both the beginning and the end of a long message.

    The old implementation kept only the head, so a hard requirement that the
    user appended after 900 characters of filler was silently dropped. Keeping
    the tail preserves "last sentence = actual requirement" messages.
    """
    flat = " ".join(str(text).split())
    if limit <= 0:
        return ""
    if len(flat) <= limit:
        return flat
    if limit <= len(marker) + 4:
        return flat[:limit]
    head = (limit - len(marker)) * 3 // 5
    tail = limit - len(marker) - head
    return flat[:head] + marker + flat[-tail:]


def parse_call(payload: dict) -> str:
    name = str(payload.get("name") or "tool")
    raw_args = payload.get("arguments")
    args = {}
    if isinstance(raw_args, str):
        try:
            args = json.loads(raw_args)
        except Exception:
            args = {}
    elif isinstance(raw_args, dict):
        args = raw_args
    cmd = args.get("cmd") if isinstance(args, dict) else None
    if cmd:
        return str(cmd).strip()
    return "[{}]".format(name)


def _clean_output(output: str) -> str:
    return redact(_ANSI.sub("", str(output or ""))).strip()


def _extract_exit(output: str) -> Optional[int]:
    match = _EXIT.search(output)
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:
        return None


def _output_summary(output: str) -> str:
    lines = []
    for line in output.splitlines():
        text = line.strip()
        if not text:
            continue
        if _TEST_LINE.search(text):
            lines.append(text[:200])
        if len(lines) >= 3:
            break
    return " | ".join(lines)


def _output_tail(output: str, limit: int = 600, max_lines: int = 8) -> str:
    # Slice before splitting so a multi-megabyte tool output cannot dominate.
    raw = output[-4000:]
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    tail = lines[-max_lines:]
    text = " / ".join(tail)
    if len(text) > limit:
        text = "…" + text[-limit:]
    return text


def _record(output: str = "", exit_code: Optional[int] = None, status: str = "") -> tuple[str, str]:
    cleaned = _clean_output(output)
    if exit_code is None:
        exit_code = _extract_exit(cleaned)
    return _output_tail(cleaned), _output_summary(cleaned)


def _command_from_item(item: dict) -> str:
    cmd = item.get("command")
    parsed = item.get("parsed_cmd") or []
    if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
        inner = parsed[0].get("cmd")
        if inner:
            return redact(str(inner).strip())
    if isinstance(cmd, list):
        if len(cmd) >= 3 and str(cmd[0]).endswith(("sh", "zsh", "bash")):
            return redact(str(cmd[-1]).strip())
        return redact(" ".join(str(part) for part in cmd).strip())
    if cmd:
        return redact(str(cmd).strip())
    return ""


def _attach_output(records: list[CommandResult], output: str, name: str = "") -> None:
    if not output:
        return
    if not (name in _EXEC_TOOL_NAMES or "Process exited with code" in output or "Chunk ID" in output):
        return
    tail, summary = _record(output)
    exit_code = _extract_exit(_clean_output(output))
    target = None
    for rec in reversed(records):
        if rec.command.startswith("["):
            continue
        if not rec.output_tail and not rec.summary_line:
            target = rec
            break
    if target is None:
        target = CommandResult(command="")
        records.append(target)
    target.output_tail = tail
    target.summary_line = summary
    if target.exit_code is None:
        target.exit_code = exit_code


def _upsert_execution(
    records: list[CommandResult], command: str, output: str, exit_code: Optional[int], status: str
) -> None:
    if not command:
        return
    tail, summary = _record(output, exit_code=exit_code)
    for rec in reversed(records):
        if rec.command == command:
            rec.exit_code = exit_code if exit_code is not None else rec.exit_code
            rec.status = status or rec.status
            if output:
                rec.output_tail = tail
                rec.summary_line = summary
            return
    records.append(
        CommandResult(
            command=command,
            exit_code=exit_code,
            status=status,
            output_tail=tail,
            summary_line=summary,
        )
    )


def parse_session_file(path: Path, thread_id: str = "") -> ParsedSession:
    meta: dict = {}
    user_msgs: list[str] = []
    assistant_msgs: list[str] = []
    records: list[CommandResult] = []
    function_calls = 0
    execution_items = 0
    # Newer CLIs drop ``model`` / ``reasoning_effort`` from session_meta and
    # record them per turn in ``turn_context`` instead. Remember the last one so
    # the handoff can still carry the model/effort into the new thread.
    turn_meta: dict = {}

    for obj in iter_jsonl(path):
        kind = obj.get("type")
        payload = obj.get("payload") or {}
        if not isinstance(payload, dict):
            continue

        if kind == "session_meta":
            if not meta:
                meta = dict(payload)
            continue

        if kind == "turn_context":
            turn_meta = payload
            continue

        if kind == "response_item":
            ptype = payload.get("type")
            if ptype == "message":
                role = payload.get("role")
                body = redact(text_of(payload.get("content")))
                if not body:
                    continue
                if role == "user":
                    if is_injection(body):
                        continue
                    user_msgs.append(body)
                elif role == "assistant":
                    assistant_msgs.append(body)
            elif ptype == "function_call":
                function_calls += 1
                records.append(CommandResult(command=redact(parse_call(payload))))
            elif ptype == "function_call_output":
                _attach_output(records, str(payload.get("output") or ""), str(payload.get("name") or ""))
            continue

        if kind == "event_msg":
            etype = payload.get("type")
            if etype in ("exec_command_end", "command_end"):
                command = _command_from_item(payload)
                execution_items += 1
                _upsert_execution(
                    records,
                    command,
                    str(payload.get("aggregated_output") or payload.get("output") or ""),
                    payload.get("exit_code"),
                    str(payload.get("status") or ""),
                )
            elif etype == "item_completed":
                item = payload.get("item") or {}
                if not isinstance(item, dict):
                    continue
                itype = item.get("type")
                if itype == "CommandExecution":
                    command = _command_from_item(item)
                    execution_items += 1
                    _upsert_execution(
                        records,
                        command,
                        str(item.get("aggregated_output") or ""),
                        item.get("exit_code"),
                        str(item.get("status") or ""),
                    )
                elif itype == "FunctionCallOutput":
                    _attach_output(
                        records,
                        str(item.get("output") or ""),
                        str(item.get("name") or ""),
                    )

    # Drop placeholders that had no command text (e.g. a stray output item).
    records = [r for r in records if r.command]

    if turn_meta:
        if not meta.get("model") and turn_meta.get("model"):
            meta["model"] = turn_meta["model"]
        if not (meta.get("reasoning_effort") or meta.get("reasoningEffort")):
            effort = turn_meta.get("effort") or turn_meta.get("reasoning_effort")
            if effort:
                meta["reasoning_effort"] = effort
        if not meta.get("cwd") and turn_meta.get("cwd"):
            meta["cwd"] = turn_meta["cwd"]

    return ParsedSession(
        thread_id=thread_id or str(meta.get("session_id") or path.stem),
        meta=meta,
        user_messages=user_msgs,
        assistant_messages=assistant_msgs,
        commands=[r.command for r in records],
        command_results=records,
        raw_command_count=max(function_calls, execution_items),
    )


def _select_user_messages(messages: list[str], head: int, tail: int) -> list[str]:
    if len(messages) <= head + tail:
        return list(messages)
    omitted = len(messages) - head - tail
    return (
        list(messages[:head])
        + ["…（省略 {} 条较早的用户消息；完整 rollout 仍在磁盘上）…".format(omitted)]
        + list(messages[-tail:])
    )


def _command_block(records: list[CommandResult], limit: int, detail: int) -> list[str]:
    if limit > 0:
        records = records[-limit:]
    lines: list[str] = []
    for idx, rec in enumerate(records):
        line = "- `{}`".format(squeeze(rec.command, 300))
        if rec.exit_code is not None:
            line += " → exit={}".format(rec.exit_code)
        elif rec.status:
            line += " → {}".format(rec.status)
        if rec.summary_line:
            line += "; result: {}".format(squeeze(rec.summary_line, 240))
        if idx >= len(records) - detail and rec.output_tail:
            line += "\n  output tail: {}".format(squeeze(rec.output_tail, 600))
        lines.append(line)
    return lines


def _assemble(
    parsed: ParsedSession,
    *,
    user_limit: int,
    assistant_limit: int,
    max_commands: int,
    user_head: int,
    user_tail: int,
    assistant_tail: int,
    detail_commands: int,
) -> str:
    records = [r for r in parsed.command_results if r.command]
    if not records and parsed.commands:
        records = [CommandResult(command=cmd) for cmd in parsed.commands]
    if max_commands > 0:
        records = records[-max_commands:]

    meta = parsed.meta or {}
    lines: list[str] = []
    lines.append("# Session history digest (machine-generated; lossy excerpt)")
    lines.append("")
    lines.append("## Meta")
    lines.append("- thread_id: {}".format(parsed.thread_id))
    lines.append("- cwd: {}".format(meta.get("cwd") or "unknown"))
    lines.append(
        "- model: {} (provider: {})".format(
            meta.get("model") or "unknown", meta.get("model_provider") or "unknown"
        )
    )
    lines.append("- cli_version: {}".format(meta.get("cli_version") or "unknown"))
    lines.append("- history_mode: {}".format(meta.get("history_mode") or "unknown"))
    lines.append(
        "- counts: user_msgs={} assistant_msgs={} commands={} (shown {}) outputs_captured={}".format(
            len(parsed.user_messages),
            len(parsed.assistant_messages),
            parsed.raw_command_count,
            len(records),
            sum(1 for r in records if r.output_tail),
        )
    )
    lines.append("")

    lines.append("## User requests and instructions (chronological; head+tail excerpts)")
    selected = _select_user_messages(parsed.user_messages, user_head, user_tail)
    if not selected:
        lines.append("- (none)")
    for idx, msg in enumerate(selected, 1):
        lines.append("{}. {}".format(idx, head_tail(msg, user_limit)))
    lines.append("")

    tail = parsed.assistant_messages[-assistant_tail:] if assistant_tail > 0 else []
    lines.append("## Assistant conclusions / progress (chronological excerpts)")
    if not tail:
        lines.append("- (none)")
    for msg in tail:
        lines.append("- {}".format(head_tail(msg, assistant_limit)))
    lines.append("")

    lines.append("## Commands executed (chronological excerpts; outputs truncated and redacted)")
    if not records:
        lines.append("- (none)")
    lines.extend(_command_block(records, max_commands, detail_commands))
    lines.append("")

    return "\n".join(lines)


def _truncate_keep_ends(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    marker = "\n\n…（已按总预算截断；完整 rollout 仍在磁盘上）…\n\n"
    room = max(0, limit - len(marker))
    head = room * 3 // 5
    tail = room - head
    return text[:head] + marker + text[-tail:]


def build_digest(
    parsed: ParsedSession,
    *,
    user_limit: int = 800,
    assistant_limit: int = 600,
    max_commands: int = 150,
    max_chars: int = 24000,
) -> str:
    """Build a bounded excerpt of the *complete* rollout.

    The rollout is read in full, but the digest is intentionally lossy and
    capped at ``max_chars``. Tiers progressively shrink the lowest-value
    sections while preserving the first requirements and the most recent
    progress.
    """
    tiers = [
        dict(user_limit=user_limit, assistant_limit=assistant_limit, max_commands=max_commands,
             user_head=12, user_tail=24, assistant_tail=40, detail_commands=25),
        dict(user_limit=min(user_limit, 600), assistant_limit=min(assistant_limit, 450),
             max_commands=min(max_commands, 100), user_head=8, user_tail=20,
             assistant_tail=24, detail_commands=15),
        dict(user_limit=min(user_limit, 400), assistant_limit=min(assistant_limit, 300),
             max_commands=min(max_commands, 60), user_head=5, user_tail=12,
             assistant_tail=12, detail_commands=8),
        dict(user_limit=min(user_limit, 260), assistant_limit=min(assistant_limit, 200),
             max_commands=min(max_commands, 30), user_head=4, user_tail=8,
             assistant_tail=6, detail_commands=4),
    ]
    text = ""
    for tier in tiers:
        text = _assemble(parsed, **tier)
        if len(text) <= max_chars:
            return text
    return _truncate_keep_ends(text, max_chars)

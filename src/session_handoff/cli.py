from __future__ import annotations

import argparse
import json
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

from .app_server import AppServerBackend
from .backends import DryRunBackend
from .digest import build_digest, parse_session_file
from .fixtures import write_fixtures
from .locate import find_rollout
from .models import ThreadInfo
from .orchestrator import HandoffFlow
from .quality import evaluate
from .summarizer import FileSummarizer, TemplateSummarizer


def collect_main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="collect_handoff", description="Extract a Codex session digest.")
    ap.add_argument("--thread-id", default=None)
    ap.add_argument("--cwd", default=None)
    ap.add_argument("--user-limit", type=int, default=800)
    ap.add_argument("--assistant-limit", type=int, default=600)
    ap.add_argument("--max-commands", type=int, default=150)
    ap.add_argument("--max-chars", type=int, default=24000)
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)

    if not args.thread_id and not args.cwd:
        ap.error("provide --thread-id and/or --cwd")

    path = find_rollout(args.thread_id, args.cwd)
    if path is None:
        print(
            "No rollout file found. Check the thread id, or use "
            "codex_app_read_thread(includeTurns=true) to read history instead.",
            file=sys.stderr,
        )
        return 1

    parsed = parse_session_file(path, thread_id=args.thread_id or "")
    digest = build_digest(
        parsed,
        user_limit=args.user_limit,
        assistant_limit=args.assistant_limit,
        max_commands=args.max_commands,
        max_chars=args.max_chars,
    )
    if args.out:
        Path(args.out).write_text(digest, encoding="utf-8")
        print("written: {}".format(args.out), file=sys.stderr)
    else:
        sys.stdout.write(digest)
    return 0


def _thread_from_rollout(path: Path, thread_id: str, cwd: str) -> ThreadInfo:
    parsed = parse_session_file(path, thread_id=thread_id)
    meta = parsed.meta
    return ThreadInfo(
        id=thread_id or str(meta.get("session_id") or path.stem),
        cwd=str(meta.get("cwd") or cwd or ""),
        project_id=None,
        model=meta.get("model"),
        reasoning_effort=meta.get("reasoning_effort") or meta.get("reasoningEffort"),
        status="active",
        title=str(meta.get("title") or ""),
    )


def handoff_main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="handoff",
        description="Prepare a handoff summary and (optionally) create the new thread via app-server.",
    )
    ap.add_argument("--thread-id", default=None)
    ap.add_argument("--cwd", default=None)
    ap.add_argument("--reply", default=None, help="The user's reply, e.g. 确认")
    ap.add_argument("--archive-old", action="store_true")
    ap.add_argument("--summary-file", default=None)
    ap.add_argument(
        "--execute",
        action="store_true",
        help="Actually create the new thread through Codex app-server. Requires --reply.",
    )
    ap.add_argument("--sandbox", default="workspace-write", choices=["workspace-write", "danger-full-access"])
    ap.add_argument("--approval-policy", default="on-request", choices=["untrusted", "on-failure", "on-request", "never"])
    ap.add_argument("--transport", default="auto", choices=["auto", "proxy", "spawn"])
    ap.add_argument("--max-chars", type=int, default=24000)
    ap.add_argument(
        "--model",
        default=None,
        help="Model for the new thread (from codex_app_list_threads); overrides rollout meta.",
    )
    ap.add_argument(
        "--thinking",
        default=None,
        help="Reasoning effort for the new thread (e.g. high); overrides rollout meta.",
    )
    args = ap.parse_args(argv)

    if not args.thread_id and not args.cwd:
        ap.error("provide --thread-id and/or --cwd")
    if args.execute and args.reply is None:
        ap.error("--execute requires --reply so the confirmation gate runs in code")
    if args.execute and not args.summary_file:
        ap.error(
            "--execute requires --summary-file: the executor must send the exact "
            "summary the user confirmed"
        )

    path = find_rollout(args.thread_id, args.cwd)
    if path is None:
        print(
            "No rollout file found for thread {!r} (cwd={!r}). If this thread was "
            "just created, send one message in it so a rollout is written; "
            "otherwise read the history with codex_app_read_thread and hand the "
            "summary to the user to paste (degraded mode).".format(
                args.thread_id, args.cwd
            ),
            file=sys.stderr,
        )
        return 1

    parsed = parse_session_file(path, thread_id=args.thread_id or "")
    meta = parsed.meta
    thread = _thread_from_rollout(
        path,
        args.thread_id or str(meta.get("session_id") or path.stem),
        str(meta.get("cwd") or args.cwd or ""),
    )

    # The desktop thread list is authoritative for model/effort (rollout meta is
    # often missing them); explicit flags win, then rollout meta, then default.
    if args.model or args.thinking:
        thread = replace(
            thread,
            model=args.model or thread.model,
            reasoning_effort=args.thinking or thread.reasoning_effort,
        )

    summarizer = FileSummarizer(args.summary_file) if args.summary_file else TemplateSummarizer()
    backend = (
        AppServerBackend(
            sandbox=args.sandbox,
            approval_policy=args.approval_policy,
            transport=args.transport,
        )
        if args.execute
        else DryRunBackend()
    )
    flow = HandoffFlow(
        backend,
        summarizer,
        cwd=thread.cwd,
        thread_override=thread,
        rollout_finder=lambda _tid, _cwd: path,
        digest_options={"max_chars": args.max_chars},
        sandbox=args.sandbox,
        approval_policy=args.approval_policy,
    )

    try:
        draft = flow.prepare()
    except Exception as exc:  # noqa: BLE001 - report, do not create
        print("prepare failed: {}".format(exc), file=sys.stderr)
        if isinstance(backend, AppServerBackend):
            backend.close()
        return 2

    sys.stdout.write(draft.summary + "\n")

    if args.reply is None:
        print("\n---\n[awaiting confirmation] 回复「确认」才会创建新会话。", file=sys.stderr)
        if isinstance(backend, AppServerBackend):
            backend.close()
        return 0

    try:
        result = flow.reply(args.reply, archive_old=args.archive_old)
    finally:
        if isinstance(backend, AppServerBackend):
            backend.close()

    payload = {
        "ok": result.ok,
        "state": result.state.value,
        "message": result.message,
        "thread_id": result.thread_id,
        "spec": None
        if result.spec is None
        else {
            "project_id": result.spec.project_id,
            "cwd": result.spec.cwd,
            "model": result.spec.model,
            "thinking": result.spec.thinking,
            "sandbox": result.spec.sandbox,
            "approval_policy": result.spec.approval_policy,
            "title": result.spec.title,
        },
    }
    print("\n---\n" + json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if result.ok else 2


def quality_main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="eval_quality", description="Run extraction quality checks.")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)

    with tempfile.TemporaryDirectory() as tmp:
        items = write_fixtures(tmp)
        all_ok = True
        rows = []
        for name in sorted(items):
            path, spec = items[name]
            parsed = parse_session_file(path, thread_id=spec["thread_id"])
            digest = build_digest(parsed)
            report = evaluate(name, parsed, digest, spec["truth"])
            all_ok = all_ok and report.passed
            rows.append(report)
            if args.verbose:
                print(report.details())
            else:
                print(
                    "{:<16} passed={:<5} user_recall={:.2f} assistant_recall={:.2f} "
                    "command_recall={:.2f} output_recall={:.2f} inject_leak={} secret_leak={} order_ok={}".format(
                        report.name,
                        str(report.passed),
                        report.user_recall,
                        report.assistant_recall,
                        report.command_recall,
                        report.output_recall,
                        len(report.injection_leaks),
                        len(report.secret_leaks),
                        report.order_ok,
                    )
                )
        print("\nRESULT: {}".format("PASS" if all_ok else "FAIL"))
        return 0 if all_ok else 1

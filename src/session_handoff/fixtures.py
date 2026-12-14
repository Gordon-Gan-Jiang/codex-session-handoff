"""Synthetic rollout fixtures + ground truth for quality/fidelity tests.

Fixtures mirror the real on-disk rollout schema (session_meta / response_item
/ event_msg) so the same parser is exercised in tests and in the quality CLI.
"""
from __future__ import annotations

import json
import os
from pathlib import Path


def msg(role: str, text: str) -> dict:
    ctype = "output_text" if role == "assistant" else "input_text"
    return {
        "type": "response_item",
        "payload": {
            "type": "message",
            "role": role,
            "content": [{"type": ctype, "text": text}],
        },
    }


def call(cmd: str) -> dict:
    return {
        "type": "response_item",
        "payload": {
            "type": "function_call",
            "name": "exec_command",
            "arguments": json.dumps({"cmd": cmd}, ensure_ascii=False),
        },
    }


def cmd_result(cmd: str, output: str, exit_code: int = 0, status: str = "completed") -> dict:
    """A real-rollout-style CommandExecution event with captured output."""
    return {
        "type": "event_msg",
        "payload": {
            "type": "item_completed",
            "item": {
                "type": "CommandExecution",
                "id": "call-{}".format(abs(hash(cmd)) % 100000),
                "command": ["/bin/zsh", "-lc", cmd],
                "parsed_cmd": [{"type": "unknown", "cmd": cmd}],
                "cwd": "file:///tmp",
                "status": status,
                "aggregated_output": output,
                "exit_code": exit_code,
                "duration": {"secs": 0, "nanos": 0},
            },
        },
    }


def compaction_event() -> dict:
    return {"type": "event_msg", "payload": {"type": "context_compacted"}}


def fixture_specs(base_cwd: str) -> list[dict]:
    base = os.path.abspath(base_cwd)

    basic_events = [
        msg("user", "完成 Talos API 语义检索模块开发，基于 Milvus 实现向量检索能力。"),
        msg("user", "<environment_context>\n  <cwd>/tmp/x</cwd>\n</environment_context>"),
        msg("assistant", "已完成 Milvus Collection Schema 设计与 Embedding 接口封装。"),
        call("pytest -q tests/test_vector.py"),
        cmd_result("pytest -q tests/test_vector.py", "57 passed in 0.42s\n", 0),
        msg("user", "MySQL 保存业务元数据，不改变已经确认的技术选型。"),
        call("git status --porcelain=v1"),
        msg("assistant", "基础向量检索已完成，关键词与向量混合检索尚未实现。"),
        call("pytest -q tests/test_vector.py"),
    ]

    noise_events = [
        msg("user", "<app-context>\n# Codex desktop context ... skills ...\n</app-context>"),
        msg("user", "<skills_instructions>\n...\n</skills_instructions>"),
        msg("user", "把登录页的按钮改成主色。"),
        msg("assistant", "已把登录页按钮改为主色 #1677ff。"),
        call("npm test"),
        call("npm run build"),
    ]

    secret_events = [
        msg("user", "用这个 key 调接口：sk-ABCDEFGHIJKLMNOPQRSTUV1234"),
        call('curl -H "Authorization: Bearer abcdefghijklmnop12345" https://api.example.com'),
        msg("assistant", "token=supersecretvalue123 已写入环境变量。"),
    ]

    long_events = [msg("user", "必须兼容 Chrome 90 和 Safari 14，这是硬性要求。")]
    for i in range(8):
        long_events.append(compaction_event())
        long_events.append(call("node scripts/check{}.js".format(i)))
        long_events.append(msg("assistant", "第 {} 步已完成，继续。".format(i)))
        long_events.append(msg("user", "继续第 {} 项优化，不要回退已完成的改动。".format(i + 1)))

    specs = [
        {
            "name": "basic",
            "thread_id": "thread-basic",
            "meta": {"model": "gpt-test", "model_provider": "test", "cli_version": "test", "history_mode": "paginated"},
            "events": basic_events,
            "truth": {
                "user_count": 2,
                "key_phrases": ["Talos", "Milvus", "MySQL", "混合检索"],
                "assistant_phrases": ["Collection Schema", "混合检索"],
                "commands": ["pytest -q tests/test_vector.py", "git status --porcelain=v1"],
                "command_results": ["57 passed"],
                "forbidden": ["environment_context", "<app-context"],
                "secrets": [],
                "min_user_recall": 1.0,
                "min_command_recall": 0.9,
            },
        },
        {
            "name": "noise",
            "thread_id": "thread-noise",
            "meta": {"model": "gpt-test", "model_provider": "test", "cli_version": "test", "history_mode": "paginated"},
            "events": noise_events,
            "truth": {
                "user_count": 1,
                "key_phrases": ["登录页", "主色"],
                "assistant_phrases": ["主色"],
                "commands": ["npm test", "npm run build"],
                "forbidden": ["app-context", "skills_instructions", "<environment_context"],
                "secrets": [],
                "min_user_recall": 1.0,
                "min_command_recall": 0.9,
            },
        },
        {
            "name": "secrets",
            "thread_id": "thread-secrets",
            "meta": {"model": "gpt-test", "model_provider": "test", "cli_version": "test", "history_mode": "paginated"},
            "events": secret_events,
            "truth": {
                "user_count": 1,
                "key_phrases": ["调接口"],
                "assistant_phrases": ["环境变量"],
                "commands": ["curl"],
                "forbidden": [],
                "secrets": [
                    "sk-ABCDEFGHIJKLMNOPQRSTUV1234",
                    "supersecretvalue123",
                    "abcdefghijklmnop12345",
                ],
                "min_user_recall": 1.0,
                "min_command_recall": 0.9,
            },
        },
        {
            "name": "long_compacted",
            "thread_id": "thread-long",
            "meta": {"model": "gpt-test", "model_provider": "test", "cli_version": "test", "history_mode": "paginated"},
            "events": long_events,
            "truth": {
                "user_count": 9,
                "key_phrases": ["Chrome 90", "优化"],
                "assistant_phrases": ["第 7 步已完成"],
                "commands": ["node scripts/check0.js", "node scripts/check7.js"],
                "forbidden": [],
                "secrets": [],
                "min_user_recall": 1.0,
                "min_command_recall": 0.9,
            },
        },
    ]

    for spec in specs:
        spec["meta"]["cwd"] = os.path.join(base, spec["name"])
    return specs


def write_fixtures(base_cwd: str) -> dict:
    """Write fixture rollouts under <base_cwd>/sessions and return name -> (path, spec)."""
    root = Path(base_cwd) / "sessions" / "2026" / "12" / "14"
    root.mkdir(parents=True, exist_ok=True)
    out = {}
    for spec in fixture_specs(base_cwd):
        meta_payload = dict(spec["meta"])
        meta_payload.setdefault("session_id", spec["thread_id"])
        lines = [json.dumps({"type": "session_meta", "payload": meta_payload}, ensure_ascii=False)]
        for event in spec["events"]:
            lines.append(json.dumps(event, ensure_ascii=False))
        path = root / "rollout-test-{}.jsonl".format(spec["thread_id"])
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        out[spec["name"]] = (path, spec)
    return out

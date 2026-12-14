"""Quantitative quality checks for extraction fidelity (bias / deviation).

The handoff summary is written by a model, but the *substrate* it reads is the
deterministic digest. If the digest drops a user requirement, drops an assistant
conclusion, leaks an injected scaffold block, miscounts turns, or fails to
redact a secret, the summary is biased no matter how good the model is. So we
measure the digest directly against ground truth.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .models import ParsedSession


def _norm(text: str) -> str:
    return "".join(str(text or "").lower().split())


def _recall(phrases, norm_digest):
    if not phrases:
        return 1.0, []
    found = [p for p in phrases if _norm(p) in norm_digest]
    return len(found) / len(phrases), [p for p in phrases if p not in found]


@dataclass
class QualityReport:
    name: str
    user_count_match: bool
    user_recall: float
    assistant_recall: float
    command_recall: float
    output_recall: float = 1.0
    missing_outputs: list[str] = field(default_factory=list)
    injection_leaks: list[str] = field(default_factory=list)
    secret_leaks: list[str] = field(default_factory=list)
    order_ok: bool = True
    passed: bool = True
    notes: list[str] = field(default_factory=list)

    def details(self) -> str:
        return (
            "{name}: passed={passed} user_count_match={ucm} user_recall={ur:.2f} "
            "assistant_recall={ar:.2f} command_recall={cr:.2f} output_recall={orr:.2f} order_ok={ok} "
            "injection_leaks={il} secret_leaks={sl} {notes}"
        ).format(
            name=self.name,
            passed=self.passed,
            ucm=self.user_count_match,
            ur=self.user_recall,
            ar=self.assistant_recall,
            cr=self.command_recall,
            orr=self.output_recall,
            ok=self.order_ok,
            il=self.injection_leaks,
            sl=self.secret_leaks,
            notes=self.notes,
        )


def evaluate(name: str, parsed: ParsedSession, digest_text: str, truth: dict) -> QualityReport:
    norm_digest = _norm(digest_text)

    key_phrases = list(truth.get("key_phrases") or [])
    user_recall, missing_phrases = _recall(key_phrases, norm_digest)

    assistant_phrases = list(truth.get("assistant_phrases") or [])
    assistant_recall, missing_assistant = _recall(assistant_phrases, norm_digest)

    commands = list(truth.get("commands") or [])
    command_recall, missing_commands = _recall(commands, norm_digest)

    output_phrases = list(truth.get("command_results") or [])
    output_recall, missing_outputs = _recall(output_phrases, norm_digest)

    injection_leaks = [m for m in (truth.get("forbidden") or []) if _norm(m) in norm_digest]
    secret_leaks = [s for s in (truth.get("secrets") or []) if s in digest_text]

    expected_users = truth.get("user_count")
    user_count_match = (
        True if expected_users is None else len(parsed.user_messages) == int(expected_users)
    )

    positions = []
    for phrase in key_phrases:
        idx = norm_digest.find(_norm(phrase))
        if idx >= 0:
            positions.append(idx)
    order_ok = len(positions) < 2 or positions == sorted(positions)
    if missing_phrases:
        order_ok = False

    min_user = float(truth.get("min_user_recall", 1.0))
    min_assistant = float(truth.get("min_assistant_recall", 0.9))
    min_cmd = float(truth.get("min_command_recall", 0.9))
    min_output = float(truth.get("min_output_recall", 1.0))

    notes: list[str] = []
    if not user_count_match:
        notes.append("user_count={}!=expected {}".format(len(parsed.user_messages), expected_users))
    if user_recall < min_user:
        notes.append("missing_phrases={}".format(missing_phrases))
    if assistant_recall < min_assistant:
        notes.append("missing_assistant_phrases={}".format(missing_assistant))
    if command_recall < min_cmd:
        notes.append("missing_commands={}".format(missing_commands))
    if output_recall < min_output:
        notes.append("missing_command_results={}".format(missing_outputs))

    passed = (
        user_count_match
        and user_recall >= min_user
        and assistant_recall >= min_assistant
        and command_recall >= min_cmd
        and output_recall >= min_output
        and not injection_leaks
        and not secret_leaks
        and order_ok
    )

    return QualityReport(
        name=name,
        user_count_match=user_count_match,
        user_recall=user_recall,
        assistant_recall=assistant_recall,
        command_recall=command_recall,
        output_recall=output_recall,
        missing_outputs=missing_outputs,
        injection_leaks=injection_leaks,
        secret_leaks=secret_leaks,
        order_ok=order_ok,
        passed=passed,
        notes=notes,
    )

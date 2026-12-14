"""Best-effort secret redaction so handoff text never carries credentials.

This is intentionally conservative: it over-redacts rather than leaking. It
covers the formats that show up in real rollouts -- env assignments, JSON
key/value pairs, Authorization/Cookie headers, URL credentials, cloud/provider
tokens, JWTs and private keys.
"""
from __future__ import annotations

import re

_PATTERNS = [
    # Private key blocks (multiline).
    (
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
            re.S,
        ),
        "[REDACTED:private_key]",
    ),
    # Whole Cookie / Set-Cookie header lines, and inline cookie pairs.
    (re.compile(r"(?im)^[ \t]*(?:set-)?cookie[ \t]*:[ \t]*.*$"), "Cookie: [REDACTED]"),
    (re.compile(r"(?i)\b(?:set-)?cookie\s*:\s*[^\n]+"), "Cookie: [REDACTED]"),
    # Whole Authorization header lines (Bearer / Basic / Token / raw).
    (
        re.compile(r"(?im)^[ \t]*authorization[ \t]*:[ \t]*(?:bearer|basic|token)?[ \t]*\S.*$"),
        "Authorization: [REDACTED]",
    ),
    # URL credentials: https://user:password@host
    (re.compile(r"(?i)\b(https?://)([^/\s:@]+):([^/\s@]+)@"), r"\1[REDACTED]@"),
    # Well-known provider token formats.
    (re.compile(r"sk-[A-Za-z0-9_\-]{12,}"), "[REDACTED:openai_key]"),
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), "[REDACTED:aws_key]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "[REDACTED:github_token]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED:github_token]"),
    (re.compile(r"\bglpat-[A-Za-z0-9_\-]{16,}\b"), "[REDACTED:gitlab_token]"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b"), "[REDACTED:slack_token]"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}\b"), "[REDACTED:google_key]"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\b"), "[REDACTED:jwt]"),
    # Any leftover Basic/Bearer token in prose.
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{8,}"), "Bearer [REDACTED]"),
    (re.compile(r"(?i)\bbasic\s+[A-Za-z0-9+/=]{8,}"), "Basic [REDACTED]"),
    # Env-style assignments: OPENAI_API_KEY=..., DB_PASSWORD=..., export TOKEN=...
    (
        re.compile(
            r"(?im)^[ \t]*(?:export[ \t]+)?"
            r"([A-Za-z_][A-Za-z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL)[A-Za-z0-9_]*)"
            r"[ \t]*=[ \t]*[^\n]*$"
        ),
        r"\1=[REDACTED]",
    ),
    # JSON-style pairs: {"token": "..."} / {"api_key":"..."}
    (
        re.compile(
            r'(?i)("(?:token|password|passwd|secret|api[_-]?key|access[_-]?key|'
            r'client[_-]?secret|auth[_-]?token|secret[_-]?key)"\s*:\s*)"(?:[^"\\]|\\.)*"'
        ),
        r'\1"[REDACTED]"',
    ),
    # Quoted key/value assignments, including values with spaces.
    (
        re.compile(
            r'''(?i)\b(token|password|passwd|secret|api[_-]?key|access[_-]?key|'''
            r'''client[_-]?secret|auth[_-]?token|secret[_-]?key)\b\s*[:=]\s*(["'])(.*?)\2'''
        ),
        r"\1=[REDACTED]",
    ),
    # Env-like assignments anywhere on a line (e.g. FOO_API_KEY=... inside a command).
    (
        re.compile(
            r"(?i)\b([A-Za-z_][A-Za-z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL)[A-Za-z0-9_]*)"
            r"\s*[:=]\s*([^\s\"',;]{4,})"
        ),
        r"\1=[REDACTED]",
    ),
    # Unquoted key/value assignments.
    (
        re.compile(
            r"(?i)\b(token|password|passwd|secret|api[_-]?key|access[_-]?key|"
            r"client[_-]?secret|auth[_-]?token|secret[_-]?key)\b\s*[:=]\s*([^\s\"',;]{4,})"
        ),
        r"\1=[REDACTED]",
    ),
]


def redact(text: str) -> str:
    if not text:
        return text
    out = str(text)
    for pattern, repl in _PATTERNS:
        out = pattern.sub(repl, out)
    return out

"""Codex session handoff: deterministic extraction + confirm-gated flow.

The package is intentionally dependency-free (stdlib only) so it can run inside
a Codex plugin without a build step. The LLM-facing behavior lives in
``skills/session-handoff/SKILL.md``; this package holds the testable core.
"""
from .models import (  # noqa: F401
    ThreadInfo,
    ParsedSession,
    CommandResult,
    GitState,
    HandoffDraft,
    CreateThreadSpec,
    CreateThreadResult,
)

__version__ = "0.3.1"

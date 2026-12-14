from __future__ import annotations

from typing import Optional, Protocol

from .digest import squeeze
from .models import GitState, ParsedSession, ThreadInfo

RECOVERY_MARKER = "你正在接手一个已经进行中的开发任务"

RECOVERY_TEMPLATE_HEADER = """你正在接手一个已经进行中的开发任务。请根据下面的交接摘要继续工作。

执行前请：
1. 检查当前工作目录、Git 分支、HEAD 和工作区状态。
2. 对照摘要核实已有代码，不要重复实现已完成的内容。
3. 以实际代码和工作区状态为准；如果与摘要不一致，先说明差异。
4. 保留用户已确认的需求、约束和技术决策。
5. 不覆盖用户未提交的修改，不重复执行可能产生副作用的操作。
6. 从「下一步行动」的第一项继续推进。

以下是用户确认的交接摘要：
"""


def build_recovery_prompt(summary: str) -> str:
    return RECOVERY_TEMPLATE_HEADER + "\n" + str(summary).strip() + "\n"


class Summarizer(Protocol):
    def summarize(
        self, thread: ThreadInfo, parsed: ParsedSession, git: GitState, digest: str
    ) -> str: ...


class FixedSummarizer:
    """Deterministic summarizer used in tests."""

    def __init__(self, text: str = "SUMMARY"):
        self.text = text

    def summarize(self, thread, parsed, git, digest) -> str:
        return self.text


class FileSummarizer:
    """Use an externally produced (e.g. LLM) summary file."""

    def __init__(self, path: str):
        self.path = path

    def summarize(self, thread, parsed, git, digest) -> str:
        with open(self.path, "r", encoding="utf-8") as fh:
            return fh.read().strip()


class TemplateSummarizer:
    """Dependency-free fallback summary for CLI/dry-run.

    The LLM in the Skill produces a richer summary; this is a faithful, honest
    skeleton used when no model is in the loop (and for deterministic demos).
    """

    def summarize(self, thread: ThreadInfo, parsed: ParsedSession, git: GitState, digest: str) -> str:
        goal = squeeze(parsed.user_messages[0], 200) if parsed.user_messages else "（未知）"
        constraints = [squeeze(m, 160) for m in parsed.user_messages[:5]]
        progress = squeeze(parsed.assistant_messages[-1], 200) if parsed.assistant_messages else "（未知）"
        results = parsed.command_results[-5:] if parsed.command_results else []
        cmds = parsed.deduped_commands()[-5:]

        lines: list[str] = ["# 会话迁移摘要", ""]
        lines.append("## 1. 任务目标")
        lines.append(goal)
        lines.append("")
        lines.append("## 2. 原始需求与约束")
        if constraints:
            lines.extend("- {}".format(c) for c in constraints)
        else:
            lines.append("- （未知）")
        lines.append("")
        lines.append("## 3. 已完成工作")
        lines.append("- 最近进展：{}".format(progress))
        lines.append("")
        lines.append("## 4. 技术决策")
        lines.append("- （待确认；请以代码与历史为准）")
        lines.append("")
        lines.append("## 5. 代码与工作区状态")
        lines.append("- 工作目录：{}".format(git.cwd or thread.cwd))
        if git.is_git:
            lines.append("- Git：分支 {}，HEAD {}".format(git.branch or "?", git.head or "?"))
            if git.status_porcelain:
                lines.append("- 未提交变更：")
                lines.extend("  - {}".format(s) for s in git.status_porcelain[:20])
            else:
                lines.append("- 未提交变更：无")
        else:
            lines.append("- 非 Git 工作区")
        lines.append("")
        lines.append("## 6. 验证结果")
        if results:
            for rec in results:
                line = "- `{}`".format(squeeze(rec.command, 160))
                if rec.exit_code is not None:
                    line += " → exit={}".format(rec.exit_code)
                elif rec.status:
                    line += " → {}".format(rec.status)
                if rec.summary_line:
                    line += "；{}".format(squeeze(rec.summary_line, 160))
                lines.append(line)
                if rec.output_tail:
                    lines.append("  - 输出尾部：{}".format(squeeze(rec.output_tail, 200)))
        elif cmds:
            lines.extend("- `{}`".format(squeeze(c, 160)) for c in cmds)
        else:
            lines.append("- （未知）")
        lines.append("")
        lines.append("## 7. 当前状态")
        lines.append("- （自动摘要，请人工核对；详见历史摘录）")
        lines.append("")
        lines.append("## 8. 未解决问题")
        lines.append("- （待确认）")
        lines.append("")
        lines.append("## 9. 新会话下一步")
        lines.append("1. 检查工作目录与 Git 状态。")
        lines.append("2. 对照摘要核实已有代码，避免重复实现。")
        lines.append("3. 从最近未完成处继续推进。")
        lines.append("")
        return "\n".join(lines)

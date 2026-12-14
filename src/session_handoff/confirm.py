"""Confirmation classifier for the handoff gate.

The gate is the single most important safety property: a new thread must never
be created unless the user *explicitly* confirmed.

This classifier is deliberately conservative. Confirmation is an **exact**
whitelist match after light normalisation (case, whitespace, surrounding
punctuation). Substring matching is forbidden because it turns negations and
questions into confirmations: ``先别创建``, ``不可以``, ``not sure`` and
``I don't want to proceed`` all contain tokens that used to match ``创建`` /
``可以`` / ``sure`` / ``proceed``.
"""
from __future__ import annotations

import re
from enum import Enum


class Confirmation(str, Enum):
    CONFIRM = "confirm"
    MODIFY = "modify"
    CANCEL = "cancel"
    AMBIGUOUS = "ambiguous"


# Exact, normalised replies that mean "yes, create it".
_CONFIRM_EXACT = frozenset(
    {
        "确认",
        "確認",
        "確定",
        "确定",
        "确认吧",
        "確認吧",
        "可以",
        "開始",
        "开始",
        "开始吧",
        "開始吧",
        "继续",
        "繼續",
        "没问题",
        "沒問題",
        "开吧",
        "開吧",
        "执行",
        "執行",
        "创建",
        "創建",
        "建吧",
        "跑吧",
        "就这么办",
        "就這麼辦",
        "就这么定",
        "就這麼定",
        "确认创建",
        "確認創建",
        "确认创建吧",
        "確定創建",
        "创建吧",
        "創建吧",
        "确认执行",
        "確認執行",
        "执行吧",
        "確認了",
        "确认了",
        "可以创建",
        "可以創建",
        "可以开始",
        "可以開始",
        "开始创建",
        "開始創建",
        "就按这个来",
        "就按這個來",
        "就按这个办",
        "好的",
        "好的确认",
        "好的確認",
        "行",
        "嗯",
        "是的",
        "对",
        "中",
        "ok",
        "okay",
        "yes",
        "y",
        "go",
        "proceed",
        "sure",
        "confirm",
        "confirmed",
        "approve",
        "approved",
        "doit",
        "letsgo",
        "goahead",
        "okgo",
    }
)

# Tokens that, when present, indicate the user wants to stop.
_CANCEL_HINTS = (
    "取消",
    "不要",
    "不用",
    "先不用",
    "先不",
    "先别",
    "别创建",
    "別創建",
    "别建",
    "別建",
    "不可以",
    "不行",
    "算了",
    "停止",
    "终止",
    "终止",
    "中止",
    "取消吧",
    "cancel",
    "stop",
    "nope",
    "abort",
    "don't",
    "do not",
    "not want",
    "no thanks",
)

# Negation words. If one is present and the reply is not an exact confirmation,
# the reply is never treated as confirmation.
_NEGATION = ("不", "别", "別", "没", "沒", "未", "无", "無", "not", "n't", "never")

# Tokens that can appear inside a non-exact confirmation. Used only to detect
# "confirm + condition" replies, which are ambiguous.
_CONFIRM_TOKENS = (
    "确认",
    "確認",
    "確定",
    "确定",
    "可以",
    "开始",
    "開始",
    "继续",
    "繼續",
    "没问题",
    "沒問題",
    "开吧",
    "開吧",
    "执行",
    "執行",
    "创建",
    "創建",
    "建吧",
    "跑吧",
    "就这么办",
    "就這麼辦",
    "就这么定",
    "就這麼定",
    "好的",
    "ok",
    "okay",
    "yes",
    "go",
    "proceed",
    "sure",
    "confirm",
    "approve",
)

_CONDITION = (
    "但是",
    "但",
    "不过",
    "不過",
    "可是",
    "however",
    "but",
    "如果",
    "要是",
    "先",
    "稍等",
    "等等",
)

_MODIFY = (
    "改",
    "修改",
    "调整",
    "調整",
    "补充",
    "補充",
    "加上",
    "删掉",
    "刪掉",
    "删除",
    "刪除",
    "换成",
    "換成",
    "替换",
    "替換",
    "等等",
    "先看看",
    "再看看",
    "不太",
    "但是",
    "不过",
    "不過",
    "还行",
    "還行",
)

_STRIP = "。.!！,，、~～;；:：\"'“”‘’「」『』()（）[]【】 \t\r\n\u3000"


# Inner separators are dropped so that "确认，创建吧" matches the same exact
# entry as "确认创建吧". Keeping them would reject a very natural confirmation
# while still not letting negations through (negations are rejected first).
_INNER_JOIN = re.compile(r"[,，、]")


def _norm(text: str) -> str:
    s = str(text or "")
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = s.lower()
    s = re.sub(r"\s+", "", s)
    s = _INNER_JOIN.sub("", s)
    return s.strip(_STRIP)


def _is_question(raw: str) -> bool:
    s = str(raw or "").strip()
    if re.search(r"[?？]", s):
        return True
    n = _norm(s)
    if n.endswith(("吗", "嗎", "呢", "么", "麼")):
        return True
    return n.startswith(
        ("是否", "能不能", "可不可以", "要不要", "为什么", "為什麼", "怎么", "怎麼", "如何", "什么", "什麼")
    )


def classify(text: str) -> Confirmation:
    raw = str(text or "")
    t = _norm(raw)
    if not t:
        return Confirmation.AMBIGUOUS

    # Questions are never confirmation, even if they contain a whitelisted word.
    if _is_question(raw):
        return Confirmation.AMBIGUOUS

    # Explicit "no" wins over everything else.
    if any(hint in t for hint in _CANCEL_HINTS):
        return Confirmation.CANCEL

    # Exact confirmation whitelist. This is checked before generic negation so
    # positive idioms such as 没问题 stay valid.
    if t in _CONFIRM_EXACT:
        return Confirmation.CONFIRM

    if any(tok in t for tok in _NEGATION):
        return Confirmation.AMBIGUOUS

    has_confirm = any(tok in t for tok in _CONFIRM_TOKENS)
    has_modify = any(tok in t for tok in _MODIFY)
    has_condition = any(tok in t for tok in _CONDITION)

    # "确认，但是把第二条改一下" is a request to modify, not a confirmation.
    if has_confirm and (has_modify or has_condition):
        return Confirmation.AMBIGUOUS
    if has_modify:
        return Confirmation.MODIFY
    if has_confirm:
        # A confirmation-looking word buried inside a longer sentence is not
        # the exact, unconditional confirmation the gate requires.
        return Confirmation.AMBIGUOUS
    return Confirmation.AMBIGUOUS

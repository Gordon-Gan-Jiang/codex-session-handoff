import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))
import support  # noqa: F401,E402

from session_handoff.confirm import Confirmation, classify  # noqa: E402


class ConfirmTest(unittest.TestCase):
    def test_confirm(self):
        for text in ("确认", "可以", "继续", "开吧", "没问题", "ok", "yes", "就这么办", "开始吧"):
            self.assertIs(classify(text), Confirmation.CONFIRM, text)

    def test_cancel(self):
        for text in ("取消", "先不用", "算了", "不要了", "cancel", "stop"):
            self.assertIs(classify(text), Confirmation.CANCEL, text)

    def test_modify(self):
        for text in ("改一下", "再补充一句", "等等", "先看看", "换成英文"):
            self.assertIs(classify(text), Confirmation.MODIFY, text)

    def test_ambiguous(self):
        for text in ("", "随便", "再说", "看起来还行吗", "确认吗", "可以吗"):
            self.assertIs(classify(text), Confirmation.AMBIGUOUS, text)

    def test_confirm_with_change_is_ambiguous(self):
        self.assertIs(classify("确认，但是把第二条改一下"), Confirmation.AMBIGUOUS)

    def test_hey_looks_fine_is_not_confirm(self):
        self.assertIsNot(classify("看起来还行"), Confirmation.CONFIRM)

    def test_negations_are_never_confirm(self):
        cases = {
            "先别创建": Confirmation.CANCEL,
            "不可以": Confirmation.CANCEL,
            "不要创建": Confirmation.CANCEL,
            "not sure": Confirmation.AMBIGUOUS,
            "I don’t want to proceed": Confirmation.CANCEL,
            "I don't want to proceed": Confirmation.CANCEL,
            "token 好像不对": Confirmation.AMBIGUOUS,
            "good point": Confirmation.AMBIGUOUS,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertIs(classify(text), expected)

    def test_substring_confirmation_is_not_enough(self):
        for text in ("确认一下再说", "我觉得可以", "sounds good", "go ahead please"):
            with self.subTest(text=text):
                self.assertIsNot(classify(text), Confirmation.CONFIRM)

    def test_more_exact_confirmations(self):
        for text in ("确认。", "OK!", "「确认」", "开始吧", "yes", "proceed"):
            with self.subTest(text=text):
                self.assertIs(classify(text), Confirmation.CONFIRM)

    def test_common_confirm_phrases(self):
        # Natural replies that used to be bounced to AMBIGUOUS by the exact
        # whitelist (a real UX defect found while testing).
        for text in ("确认创建", "确认，创建吧", "创建吧", "可以创建", "ok go", "就按这个来"):
            with self.subTest(text=text):
                self.assertIs(classify(text), Confirmation.CONFIRM, text)

    def test_inner_comma_does_not_leak_negation_through(self):
        self.assertIs(classify("不要，创建"), Confirmation.CANCEL)
        self.assertIs(classify("别，创建了吧"), Confirmation.CANCEL)
        self.assertIs(classify("确认，但是改一下"), Confirmation.AMBIGUOUS)


if __name__ == "__main__":
    unittest.main()

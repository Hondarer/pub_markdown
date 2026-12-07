"""確認のマクロの文のタグを数える範囲 (直前のコメントの塊、文内、文末と同じ行) を検証する。"""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin_internal"))
from text_style_jp_engine import DiagnosticCollector
from text_style_jp_frontends import _find_cpp_test_comment_findings


def _wrap(body):
    """テスト本体の行を TEST の定義で囲む。"""
    return "TEST(Suite, Case)\n{\n" + body + "}\n"


class TagPlacementTest(unittest.TestCase):
    def findings(self, text):
        collector = DiagnosticCollector()
        _find_cpp_test_comment_findings(text, collector)
        return [(f.line, f.rule) for f in collector.findings
                if f.rule.startswith("test-comment-")]

    def test_preceding_comment_line_passes_for_each_macro(self):
        source = _wrap(
            "    // Pre-Assert\n"
            "    // [状態] - 既定動作を設定する。\n"
            "    ON_CALL(mock, Run()).WillByDefault(Return(0));\n"
            "    // [Pre-Assert確認_異常系] - Stop() が呼び出されないこと。\n"
            "    EXPECT_CALL(mock, Stop()).Times(0);\n"
            "    // [Pre-Assert確認_正常系] - before が 1 であること。\n"
            "    EXPECT_EQ(1, before);\n"
            "    // Act\n"
            "    run();\n"
            "    // Assert\n"
            "    // [状態確認] - state を確保できること。\n"
            "    ASSERT_NE(nullptr, state);\n"
            "    // [確認_正常系] - after が 2 であること。\n"
            "    EXPECT_EQ(2, after);\n"
        )
        self.assertEqual(self.findings(source), [])

    def test_multiline_preceding_block_passes(self):
        source = _wrap(
            "    // Pre-Assert\n"
            "    // [Pre-Assert確認_正常系] - Run() が 1 回呼び出されること。\n"
            "    // [Pre-Assert手順] - Run() から 0 を返す。\n"
            "    EXPECT_CALL(mock, Run()).WillOnce(Return(0));\n"
            "    // Assert\n"
            "    // 補足の説明。\n"
            "    // [確認_正常系] - value が 1 であること。\n"
            "    EXPECT_EQ(1, value);\n"
        )
        self.assertEqual(self.findings(source), [])

    def test_following_comment_line_only_is_reported_per_macro(self):
        source = _wrap(
            "    // Pre-Assert\n"
            "    ON_CALL(mock, Run()).WillByDefault(Return(0));\n"
            "    // [状態] - 既定動作を設定する。\n"
            "\n"
            "    EXPECT_CALL(mock, Stop()).Times(0);\n"
            "    // [Pre-Assert確認_異常系] - Stop() が呼び出されないこと。\n"
            "\n"
            "    // Assert\n"
            "    EXPECT_EQ(1, value);\n"
            "    // [確認_正常系] - value が 1 であること。\n"
        )
        self.assertEqual(self.findings(source), [
            (4, "test-comment-on-call-state"),
            (7, "test-comment-expect-call-check"),
            (11, "test-comment-assertion-check"),
        ])

    def test_step_on_following_line_after_trailing_check_is_reported(self):
        source = _wrap(
            "    // Pre-Assert\n"
            "    EXPECT_CALL(mock, Run())\n"
            "        .WillOnce(Return(0)); // [Pre-Assert確認_正常系] - Run() が 1 回呼び出されること。\n"
            "                              // [Pre-Assert手順] - Run() から 0 を返す。\n"
        )
        self.assertEqual(self.findings(source), [(4, "test-comment-expect-call-step")])

    def test_shared_comment_line_belongs_to_next_statement(self):
        source = _wrap(
            "    // Assert\n"
            "    EXPECT_EQ(1, first);\n"
            "    // [確認_正常系] - second が 2 であること。\n"
            "    EXPECT_EQ(2, second);\n"
        )
        self.assertEqual(self.findings(source), [(4, "test-comment-assertion-check")])

    def test_shared_comment_lines_after_expect_call_belong_to_next_statement(self):
        source = _wrap(
            "    // Pre-Assert\n"
            "    EXPECT_CALL(mock, Run()).WillOnce(Return(0));\n"
            "    // [Pre-Assert確認_正常系] - Run() が 1 回呼び出されること。\n"
            "    // [Pre-Assert手順] - Run() から 0 を返す。\n"
            "    ASSERT_EQ(0, start());\n"
        )
        self.assertEqual(self.findings(source), [
            (4, "test-comment-expect-call-check"),
            (4, "test-comment-expect-call-step"),
        ])

    def test_comment_separated_by_blank_code_or_phase_is_not_counted(self):
        source = _wrap(
            "    // [確認_正常系] - 空行の前のコメント。\n"
            "\n"
            "    EXPECT_EQ(1, first);\n"
            "    // [確認_正常系] - コードの行の前のコメント。\n"
            "    int value = 0;\n"
            "    EXPECT_EQ(2, second);\n"
            "    // [確認_正常系] - フェーズのコメントの前のコメント。\n"
            "    // Assert\n"
            "    EXPECT_EQ(3, third);\n"
            "    // [確認_正常系] - _N 付きのフェーズのコメントの前のコメント。\n"
            "    // Assert_2\n"
            "    EXPECT_EQ(4, fourth);\n"
        )
        self.assertEqual(self.findings(source), [
            (5, "test-comment-assertion-check"),
            (8, "test-comment-assertion-check"),
            (11, "test-comment-assertion-check"),
            (14, "test-comment-assertion-check"),
        ])

    def test_comment_before_body_start_is_not_counted(self):
        source = (
            "// [確認_正常系] - 検査の範囲の外のコメント。\n"
            "TEST(Suite, Case)\n"
            "{\n"
            "    EXPECT_EQ(1, first);\n"
            "}\n"
        )
        self.assertEqual(self.findings(source), [(4, "test-comment-assertion-check")])

    def test_macro_not_first_token_does_not_use_preceding_block(self):
        source = _wrap(
            "    // [確認_正常系] - first が 1 であること。\n"
            "    EXPECT_EQ(1, first); EXPECT_EQ(2, second);\n"
        )
        self.assertEqual(self.findings(source), [(4, "test-comment-assertion-check")])

    def test_chain_last_line_and_middle_line_tags_are_counted(self):
        source = _wrap(
            "    // Pre-Assert\n"
            "    EXPECT_CALL(mock, Run())\n"
            "        .WillOnce(Return(0)) // [Pre-Assert手順] - Run() から 0 を返す。\n"
            "        .RetiresOnSaturation(); // [Pre-Assert確認_正常系] - Run() が 1 回呼び出されること。\n"
            "    EXPECT_CALL(mock, Stop())\n"
            "        .Times(0); // [Pre-Assert確認_異常系] - Stop() が呼び出されないこと。\n"
            "    // Assert\n"
            "    EXPECT_EQ(1,\n"
            "              value); // [確認_正常系] - value が 1 であること。\n"
        )
        self.assertEqual(self.findings(source), [])

    def test_step_in_preceding_block_without_action_is_reported(self):
        source = _wrap(
            "    // Pre-Assert\n"
            "    // [Pre-Assert確認_正常系] - Run() が 1 回呼び出されること。\n"
            "    // [Pre-Assert手順] - Run() を待つ。\n"
            "    EXPECT_CALL(mock, Run()).Times(1);\n"
        )
        self.assertEqual(self.findings(source), [
            (6, "test-comment-expect-call-step-without-action"),
        ])

    def test_cleanup_expect_call_preceding_block_is_not_phase_finding(self):
        source = _wrap(
            "    // Cleanup\n"
            "    // [Pre-Assert確認_正常系] - Stop() が 1 回呼び出されること。\n"
            "    // [Pre-Assert手順] - Stop() から 0 を返す。\n"
            "    EXPECT_CALL(mock, Stop()).WillOnce(Return(0));\n"
            "    // [Pre-Assert確認_正常系] - Close() が 1 回呼び出されること。\n"
            "    EXPECT_CALL(mock, Close())\n"
            "        .Times(1); // [Pre-Assert確認_正常系] - Close() が呼び出されること。\n"
        )
        self.assertEqual(self.findings(source), [])

    def test_cleanup_tag_not_attached_to_expect_call_is_phase_finding(self):
        source = _wrap(
            "    // Cleanup\n"
            "    // [Pre-Assert確認_正常系] - 文に付かないコメント。\n"
            "\n"
            "    EXPECT_CALL(mock, Stop()).Times(1); // [Pre-Assert確認_正常系] - Stop() が呼び出されること。\n"
        )
        self.assertEqual(self.findings(source), [(4, "test-comment-pre-assert-phase")])

    def test_rules_apply_inside_subprocedure(self):
        source = (
            "// [サブ手順 名前=Helper.Check]\n"
            "void Check()\n"
            "{\n"
            "    // [確認_正常系] - value が 1 であること。\n"
            "    EXPECT_EQ(1, value);\n"
            "    EXPECT_EQ(2, other);\n"
            "    // [確認_正常系] - other が 2 であること。\n"
            "}\n"
            "// [サブ手順終了]\n"
        )
        self.assertEqual(self.findings(source), [(6, "test-comment-assertion-check")])


if __name__ == "__main__":
    unittest.main()

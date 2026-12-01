"""text_style_jp の辞書 (.text_style_jp/*.json) に、同じ分類の中の語の重複がないことを検証する。"""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DICTIONARY_DIR = ROOT / ".text_style_jp"
# Microsoft の原本 (JAPANESE.tbx) から tbx_to_dict.py が生成する辞書。生成物は修正しないため、
# no_space と add_space の両方にある語 (単独語と複合語を別に集めるために生じる) を検査しない。
# 読み込みでは、同じ辞書の中で add_space が no_space に勝つ。
GENERATED_DICTIONARIES = {"10_microsoft.json"}
sys.path.insert(0, str(ROOT / "bin_internal"))

from text_style_jp_engine import _loads_jsonc  # noqa: E402


def _duplicates(words):
    """語の並びから、2 回以上現れる語を、最初に重複した順に返す。"""
    seen = set()
    duplicated = []
    for word in words:
        if word in seen and word not in duplicated:
            duplicated.append(word)
        seen.add(word)
    return duplicated


def find_dictionary_duplicates(path):
    """辞書 1 つを読み、分類ごとの重複した語と、no_space と add_space の両方にある語を返す。

    戻り値は {分類: [語, ...]} の辞書です。分類は "no_space"、"add_space"、"replace" (from の語)、
    "no_space+add_space" (空白を除いた形が両方の分類にある語) です。重複がない分類は含めません。
    分類のキーがない辞書は、その分類を空として扱います。
    """
    data = _loads_jsonc(Path(path).read_text(encoding="utf-8"))
    no_space = list(data.get("no_space", []))
    add_space = list(data.get("add_space", []))
    replace_from = [entry["from"] for entry in data.get("replace", [])]

    result = {}
    for kind, words in (("no_space", no_space), ("add_space", add_space), ("replace", replace_from)):
        duplicated = _duplicates(words)
        if duplicated:
            result[kind] = duplicated

    add_space_compact = {word.replace(" ", "") for word in add_space}
    both = []
    for word in no_space:
        compact = word.replace(" ", "")
        if compact in add_space_compact and compact not in both:
            both.append(compact)
    if both:
        result["no_space+add_space"] = both
    return result


class DictionaryDuplicateTest(unittest.TestCase):
    def test_dictionaries_have_no_duplicates(self):
        paths = sorted(DICTIONARY_DIR.glob("*.json"))
        self.assertTrue(paths, f"辞書が見つかりません: {DICTIONARY_DIR}")
        for path in paths:
            with self.subTest(dictionary=path.name):
                duplicates = find_dictionary_duplicates(path)
                if path.name in GENERATED_DICTIONARIES:
                    duplicates.pop("no_space+add_space", None)
                self.assertEqual(duplicates, {})

    def test_detects_duplicates_in_temporary_dictionary(self):
        content = """{
  // 重複を含む辞書
  "no_space": ["サブフォルダー", "マッチング", "サブフォルダー", "パターン マッチング", "ヘルスチェック"],
  "add_space": ["ヘルス チェック", "エラー ケース", "エラー ケース"],
  "replace": [
    {"from": "レポジトリ", "to": "リポジトリ"},
    {"from": "レポジトリ", "to": "リポジトリ"}
  ]
}
"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "99_duplicated.json"
            path.write_text(content, encoding="utf-8")
            self.assertEqual(
                find_dictionary_duplicates(path),
                {
                    "no_space": ["サブフォルダー"],
                    "add_space": ["エラー ケース"],
                    "replace": ["レポジトリ"],
                    "no_space+add_space": ["ヘルスチェック"],
                },
            )

    def test_generated_dictionaries_exist(self):
        # 除外する生成物の名前が、実在する辞書を指していること。
        for name in GENERATED_DICTIONARIES:
            self.assertTrue((DICTIONARY_DIR / name).is_file(), name)

    def test_missing_categories_are_treated_as_empty(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "99_empty.json"
            path.write_text('{"_source": "test"}\n', encoding="utf-8")
            self.assertEqual(find_dictionary_duplicates(path), {})


if __name__ == "__main__":
    unittest.main()

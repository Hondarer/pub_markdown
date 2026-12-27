"""縦棒で列を区切らない 3 種類の表が、静的発行でも動的発行でも表にならないことを検証する。"""

import contextlib
import io
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

import markdown
from mkdocs.config import load_config

DOCSFW = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DOCSFW / "livedocs" / "bin"))
sys.path.insert(0, str(DOCSFW / "bin_internal"))

from stage_livedocs import convert_captions  # noqa: E402
from table_caption_position import prepare_for_pandoc  # noqa: E402
from vendor_assets import generate_mkdocs_yml  # noqa: E402

PANDOC = shutil.which("pandoc")
CORE_SCRIPT = DOCSFW / "bin_internal" / "pub_markdown_core.sh"

GRID_TABLE = """\
+----------+------+
| Distance | Time |
+==========+======+
| 12       | 34   |
+----------+------+
"""
DISABLED_TABLES = {
    "grid_tables": GRID_TABLE,
    "simple_tables": """\
  項目      値
  ------  ------
  A        1
  B        2
""",
    "simple_tables (見出しなし)": """\
------  ------
A        1
B        2
------  ------
""",
    "multiline_tables": """\
-------------------------------
 Name     Description
-------- ----------------------
 A        First line
          second line

 B        Another line
-------------------------------
""",
}
PIPE_TABLES = {
    "縦棒の表": "| 項目 | 値 |\n|---|---|\n| A | 1 |\n",
    "箇条書きの中の縦棒の表": "- 項目\n\n    | 項目 | 値 |\n    |---|---|\n    | A | 1 |\n",
}
NOT_TABLES = {
    "+ の箇条書き": ("+ 一つ目\n+ 二つ目\n", "<ul>"),
    "コード ブロックの中の図": ("```text\n+---+\n| A |\n+---+\n```\n", "<code"),
    "横線": ("前の段落\n\n---\n\n後の段落\n", "<hr"),
}


def input_formats():
    """pub_markdown_core.sh の入力形式を、数式の拡張が無効と有効の 2 通りで返す。"""
    source = CORE_SCRIPT.read_text(encoding="utf-8")
    found = re.findall(r'^pandocInputFormat="([^"]+)"$', source, re.M)
    if len(found) != 1:
        raise AssertionError("pandocInputFormat の定義は 1 か所だけにしてください: {}".format(found))
    math = re.search(r'^\s+mathExtension="([^"]+)"$', source, re.M).group(1)
    formats = [found[0].replace("${mathExtension}", value) for value in ("", math)]
    if any("$" in value for value in formats):
        raise AssertionError("展開できない変数があります: {}".format(formats))
    return formats


class PublishInputFormatTest(unittest.TestCase):
    def test_all_pandoc_calls_use_the_shared_format(self):
        source = CORE_SCRIPT.read_text(encoding="utf-8")
        calls = [line for line in source.splitlines() if re.match(r'\s*"\$PANDOC" ', line)]
        self.assertEqual(len(calls), 6)
        for call in calls:
            with self.subTest(call=call.strip()[:80]):
                self.assertEqual(re.findall(r'\s-f\s+(\S+)', call), ['"$pandocInputFormat"'])
        # 呼び出しの続きの行を含めて、入力形式を直接書いた指定が残っていないこと。
        self.assertEqual(len(re.findall(r'(?:-f|--from)[ =]"?\$pandocInputFormat', source)), 6)
        self.assertEqual(re.findall(r'(?:-f|--from)[ =]"?markdown\S*', source), [])


@unittest.skipUnless(PANDOC, "pandoc が必要です")
class PandocTableTest(unittest.TestCase):
    def html(self, text, input_format):
        return subprocess.run(
            [PANDOC, "-f", input_format, "-t", "html"],
            input=text, text=True, encoding="utf-8", capture_output=True, check=True,
        ).stdout

    def docx_table_count(self, text, input_format):
        with tempfile.TemporaryDirectory(prefix="docsfw-tables-") as temporary:
            output = Path(temporary) / "out.docx"
            subprocess.run(
                [PANDOC, "-f", input_format, "-t", "docx", "-o", str(output)],
                input=text, text=True, encoding="utf-8", capture_output=True, check=True,
            )
            with zipfile.ZipFile(output) as archive:
                return archive.read("word/document.xml").decode("utf-8").count("<w:tbl>")

    def test_tables_without_vertical_bars_are_not_tables(self):
        for input_format in input_formats():
            for name, text in DISABLED_TABLES.items():
                with self.subTest(name=name, input_format=input_format):
                    self.assertNotIn("<table", self.html(text, input_format))
                    self.assertEqual(self.docx_table_count(text, input_format), 0)

    def test_pipe_tables_remain_tables(self):
        for input_format in input_formats():
            for name, text in PIPE_TABLES.items():
                with self.subTest(name=name, input_format=input_format):
                    self.assertEqual(self.html(text, input_format).count("<table"), 1)
                    self.assertEqual(self.docx_table_count(text, input_format), 1)

    def test_similar_notations_keep_their_meaning(self):
        for input_format in input_formats():
            for name, (text, expected) in NOT_TABLES.items():
                with self.subTest(name=name, input_format=input_format):
                    output = self.html(text, input_format)
                    self.assertIn(expected, output)
                    self.assertNotIn("<table", output)


class LivedocsTableTest(unittest.TestCase):
    def html(self, text):
        with tempfile.TemporaryDirectory(prefix="docsfw-tables-") as temporary:
            root = Path(temporary)
            (root / "src").mkdir()
            generate_mkdocs_yml(str(root), False, site_name="表の検証")
            config_path = root / "mkdocs.yml"
            # ステージングと索引の hook、テーマは表の解釈に関係しないため読み込まない。
            content = config_path.read_text(encoding="utf-8").split("\nhooks:")[0]
            config_path.write_text(content, encoding="utf-8")
            with config_path.open("rb") as handle:
                config = load_config(handle, theme={"name": "mkdocs"}, plugins=[])
            return markdown.markdown(
                text,
                extensions=config["markdown_extensions"],
                extension_configs=config["mdx_configs"],
            )

    def test_tables_without_vertical_bars_are_not_tables(self):
        for name, text in DISABLED_TABLES.items():
            with self.subTest(name=name):
                self.assertNotIn("<table", self.html(text))

    def test_pipe_tables_remain_tables(self):
        for name, text in PIPE_TABLES.items():
            with self.subTest(name=name):
                self.assertEqual(self.html(text).count("<table"), 1)


class GridTableCaptionTest(unittest.TestCase):
    def test_both_publications_warn(self):
        text = "Table: 所要時間\n\n" + GRID_TABLE
        expected = "'Table:' 行の直後に表がありません"
        _output, warnings = prepare_for_pandoc(text)
        self.assertEqual(len(warnings), 1)
        self.assertIn(expected, warnings[0])
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            convert_captions(text)
        self.assertEqual(stderr.getvalue().count(expected), 1, stderr.getvalue())


if __name__ == "__main__":
    unittest.main()

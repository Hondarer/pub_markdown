#!/usr/bin/env python3
"""動的発行の == による強調が、静的発行 (Pandoc) と同じ範囲に付くことを検証する。"""

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

import markdown
from mkdocs.config import load_config

DOCSFW = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(DOCSFW / "livedocs" / "bin"))

from vendor_assets import generate_mkdocs_yml  # noqa: E402

PANDOC = shutil.which("pandoc")
CORE_SCRIPT = DOCSFW / "bin_internal" / "pub_markdown_core.sh"

# (Markdown, 強調される範囲の HTML)。範囲が複数あるときは、文書内の順に並べる。
CASES = (
    ("文==強調==。", ["強調"]),
    ("==「強調」==の後", ["「強調」"]),
    ("前==「強調」==後", ["「強調」"]),
    ("前==(強調)==後", ["(強調)"]),
    ("前==強調。==後", ["強調。"]),
    ("これは==`code`==です", ["<code>code</code>"]),
    ("これは==`code` の値==です", ["<code>code</code> の値"]),
    ("これは==[リンク](https://example.com/)==です", ['<a href="https://example.com/">リンク</a>']),
    ("これは==**太字**==です", ["<strong>太字</strong>"]),
    ("これは**==太字==**です", ["太字"]),
    ("==「一」==と==「二」==", ["「一」", "「二」"]),
    ("a == b と c == d", []),
    ("`a==b==c`", []),
)


def marked(html):
    """<mark> の中の HTML を、文書内の順に返す。"""
    return re.findall(r"<mark>(.*?)</mark>", html, re.DOTALL)


class MarkPunctuationTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="docsfw-mark-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def render_mkdocs(self, text):
        (self.root / "src").mkdir(exist_ok=True)
        generate_mkdocs_yml(str(self.root), False, site_name="強調の検証")
        config_path = self.root / "mkdocs.yml"
        # ステージングと索引の hook、テーマは Markdown の解釈に関係しないため読み込まない。
        content = config_path.read_text(encoding="utf-8").split("\nhooks:")[0]
        config_path.write_text(content, encoding="utf-8")
        with config_path.open("rb") as handle:
            config = load_config(handle, theme={"name": "mkdocs"}, plugins=[])
        return markdown.markdown(
            text,
            extensions=config["markdown_extensions"],
            extension_configs=config["mdx_configs"],
        )

    def render_pandoc(self, text):
        match = re.search(r'^pandocInputFormat="([^"$]+)', CORE_SCRIPT.read_text(encoding="utf-8"), re.M)
        self.assertIsNotNone(match, "pub_markdown_core.sh に pandocInputFormat がありません")
        return subprocess.run(
            [PANDOC, "-f", match.group(1), "-t", "html"],
            input=text, text=True, encoding="utf-8", capture_output=True, check=True,
        ).stdout

    @unittest.skipUnless(PANDOC, "pandoc が必要です")
    def test_same_range_as_pandoc(self):
        for text, expected in CASES:
            with self.subTest(text=text):
                self.assertEqual(marked(self.render_pandoc(text)), expected, "静的発行")
                self.assertEqual(marked(self.render_mkdocs(text)), expected, "動的発行")


if __name__ == "__main__":
    unittest.main()

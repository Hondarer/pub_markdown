#!/usr/bin/env python3
"""ブロック引用の中の図のキャプションを figure へ組み替えるフックの単体テスト。"""

import io
import os
import sys
import unittest
from contextlib import redirect_stderr
from types import SimpleNamespace

BIN_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "bin"))
sys.path.insert(0, BIN_DIR)

from livedocs_quote_figure_hook import convert_quote_figures, on_page_content  # noqa: E402


class ConvertQuoteFiguresTest(unittest.TestCase):
    @staticmethod
    def _convert_with_stderr(html):
        buffer = io.StringIO()
        with redirect_stderr(buffer):
            result = convert_quote_figures(html)
        return result, buffer.getvalue()

    def test_wraps_diagram_and_moves_label_to_figure_id(self):
        html = (
            "<blockquote>\n"
            '<div class="docsfw-mermaid">A--&gt;B</div>\n'
            '<p class="docsfw-caption docsfw-quote-figure-caption" id="fig:q">図<br /></p>\n'
            "</blockquote>"
        )
        self.assertEqual(
            convert_quote_figures(html),
            "<blockquote>\n"
            '<figure class="docsfw-figure docsfw-diagram-source-host" id="fig:q">\n'
            '<div class="docsfw-mermaid">A--&gt;B</div>\n'
            '<figcaption class="docsfw-caption">図</figcaption>\n'
            "</figure>\n"
            "</blockquote>",
        )

    def test_wraps_plantuml_without_label(self):
        html = (
            '<div class="docsfw-plantuml">@startuml\n@enduml</div>\n'
            '<p class="docsfw-caption docsfw-quote-figure-caption">一行目<br />\n二行目<br /></p>'
        )
        self.assertEqual(
            convert_quote_figures(html),
            '<figure class="docsfw-figure docsfw-diagram-source-host">\n'
            '<div class="docsfw-plantuml">@startuml\n@enduml</div>\n'
            '<figcaption class="docsfw-caption">一行目<br />\n二行目</figcaption>\n'
            "</figure>",
        )

    def test_wraps_image_and_fills_empty_alt(self):
        html = (
            '<p><img alt="代替" src="a.png" /></p>\n'
            '<p class="docsfw-caption docsfw-quote-figure-caption">画像</p>\n'
            '<p><img alt="" src="b.png" /></p>\n'
            '<p class="docsfw-caption docsfw-quote-figure-caption" id="fig:b">空の &amp; 代替</p>'
        )
        self.assertEqual(
            convert_quote_figures(html),
            '<figure class="docsfw-figure">\n'
            '<p><img alt="代替" src="a.png" /></p>\n'
            '<figcaption class="docsfw-caption">画像</figcaption>\n'
            "</figure>\n"
            '<figure class="docsfw-figure" id="fig:b">\n'
            '<p><img alt="空の &amp; 代替" src="b.png" /></p>\n'
            '<figcaption class="docsfw-caption">空の &amp; 代替</figcaption>\n'
            "</figure>",
        )

    def test_warns_and_keeps_paragraph_when_previous_is_not_figure(self):
        html = (
            "<p>本文</p>\n"
            '<p class="docsfw-caption docsfw-quote-figure-caption" id="fig:x">孤立<br /></p>'
        )
        result, stderr = self._convert_with_stderr(html)
        self.assertEqual(result, '<p>本文</p>\n<p class="docsfw-caption" id="fig:x">孤立<br /></p>')
        self.assertIn("直前に図または画像がありません", stderr)

    def test_hook_returns_html_unchanged_without_marker(self):
        html = '<p class="docsfw-caption">コード</p>'
        page = SimpleNamespace(file=SimpleNamespace(src_uri="a.md"))
        self.assertIs(on_page_content(html, page=page, config={}, files=None), html)


if __name__ == "__main__":
    unittest.main()

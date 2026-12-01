#!/usr/bin/env python3
"""mkdocs による動的発行で、ブロック引用の中の図のキャプションを ``figure`` へ組み替える。

引用の外の ``Figure:`` は、ステージング処理 (``stage_livedocs.py`` の
``convert_captions()``) が ``md_in_html`` の ``<figure>`` で図や画像を包みます。
Python-Markdown の ``md_in_html`` は、ブロック引用の中の生の HTML を処理しないため、
引用の中の ``Figure:`` は ``.docsfw-caption`` と印のクラス
``docsfw-quote-figure-caption`` を付けた段落としてステージングします。

このフックは ``on_page_content`` (Markdown を HTML にした直後) で、印のクラスの段落と
その直前の兄弟要素 (図の ``div`` または画像 1 個だけの段落) を、引用の外と同じ構造
(``<figure class="docsfw-figure ...">`` と ``<figcaption class="docsfw-caption">``) へ
組み替えます。段落の ``id`` (``{#fig:xxx}`` のラベル) は ``figure`` の ``id`` に移し、
印のクラスは出力から取り除きます。直前が図でも画像でもない場合は警告を出し、
``.docsfw-caption`` の段落のまま残します。

Pandoc による静的発行は、引用の中のブロックにも同じフィルターを適用するため、
このフックに相当する処理を持ちません。設計は docs/codeblock-caption.md を参照。
"""

from __future__ import annotations

import html as html_module
import re
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

QUOTE_FIGURE_CAPTION_CLASS = "docsfw-quote-figure-caption"

_MARKED_CAPTION_RE = re.compile(
    r"<p\b(?P<attrs>[^>]*\bclass=\"[^\"]*\b" + QUOTE_FIGURE_CAPTION_CLASS + r"\b[^\"]*\"[^>]*)>"
    r"(?P<body>.*?)</p>",
    re.DOTALL,
)
_CLASS_ATTR_RE = re.compile(r"\bclass=\"([^\"]*)\"")
_ID_ATTR_RE = re.compile(r"\bid=\"([^\"]*)\"")
# 図のフェンス (superfences の fence_div_format)。内容はエスケープ済みのため、< を含まない。
_DIAGRAM_DIV_RE = re.compile(r"<div class=\"docsfw-(?:plantuml|mermaid)\"[^>]*>[^<]*</div>$")
# 画像 1 個だけの段落。
_IMAGE_PARAGRAPH_RE = re.compile(r"<p>\s*(?P<img><img\b[^>]*>)\s*</p>$")
_EMPTY_ALT_RE = re.compile(r"\balt=\"\"")
_TRAILING_BREAK_RE = re.compile(r"\s*<br\s*/?>\s*$")
_TAG_RE = re.compile(r"<[^>]+>")


def _caption_attrs(attrs):
    """段落の属性から、印のクラスを除いたクラスの並びと id を返す。"""
    class_match = _CLASS_ATTR_RE.search(attrs)
    classes = [name for name in class_match.group(1).split() if name != QUOTE_FIGURE_CAPTION_CLASS]
    id_match = _ID_ATTR_RE.search(attrs)
    return classes, (id_match.group(1) if id_match else "")


def _figure_open_tag(label, diagram_source):
    """引用の外の ``convert_captions()`` と同じクラスの ``figure`` の開始タグを返す。"""
    classes = "docsfw-figure docsfw-diagram-source-host" if diagram_source else "docsfw-figure"
    if label:
        return '<figure class="{}" id="{}">'.format(classes, html_module.escape(label, quote=True))
    return '<figure class="{}">'.format(classes)


def convert_quote_figures(html, page_name=""):
    """印のクラスの段落と直前の図または画像を ``figure`` へ組み替えた HTML を返す。"""
    matches = list(_MARKED_CAPTION_RE.finditer(html))
    for match in reversed(matches):
        classes, label = _caption_attrs(match.group("attrs"))
        body = _TRAILING_BREAK_RE.sub("", match.group("body"))
        before = html[: match.start()]
        stripped = before.rstrip()
        diagram = _DIAGRAM_DIV_RE.search(stripped)
        image = None if diagram else _IMAGE_PARAGRAPH_RE.search(stripped)
        if diagram is None and image is None:
            sys.stderr.write(
                "[livedocs_quote_figure_hook] 警告: {}引用の中の 'Figure:' の直前に図または画像がありません。"
                "図のフェンスまたは画像 1 個だけの段落の直後に記述してください。\n".format(
                    "{} の".format(page_name) if page_name else ""
                )
            )
            attrs = ' class="{}"'.format(" ".join(classes))
            if label:
                attrs += ' id="{}"'.format(html_module.escape(label, quote=True))
            html = html[: match.start()] + "<p{}>{}</p>".format(attrs, match.group("body")) + html[match.end():]
            continue
        if diagram is not None:
            start = diagram.start()
            content = diagram.group(0)
        else:
            start = image.start()
            img = image.group("img")
            if _EMPTY_ALT_RE.search(img):
                # 引用の外と同じく、空の代替テキストをキャプションの文字列で補う。
                caption_text = html_module.escape(html_module.unescape(_TAG_RE.sub("", body)).strip(), quote=True)
                img = _EMPTY_ALT_RE.sub('alt="{}"'.format(caption_text), img, count=1)
            content = "<p>{}</p>".format(img)
        figure = "{}\n{}\n<figcaption class=\"docsfw-caption\">{}</figcaption>\n</figure>".format(
            _figure_open_tag(label, diagram is not None), content, body
        )
        html = html[:start] + figure + html[match.end():]
    return html


def on_page_content(html, page, config, files, **kwargs):
    """ブロック引用の中の図のキャプションを ``figure`` へ組み替える。"""
    if QUOTE_FIGURE_CAPTION_CLASS not in html:
        return html
    page_name = getattr(getattr(page, "file", None), "src_uri", "") or ""
    return convert_quote_figures(html, page_name)

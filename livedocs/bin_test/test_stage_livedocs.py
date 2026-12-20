#!/usr/bin/env python3
"""mkdocs による動的発行のステージング処理に関する単体テスト。"""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

BIN_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "bin"))
sys.path.insert(0, BIN_DIR)

from git_link import PublishFacts  # noqa: E402

from stage_livedocs import (  # noqa: E402
    Document,
    PathMapper,
    StageIndex,
    _norm_key,
    _repo_progress_label,
    build_front_matter,
    convert_captions,
    convert_implicit_figures,
    create_git_resolver,
    generate_nav_files,
    is_auto_set_author_enabled,
    is_auto_set_date_enabled,
    is_git_link_enabled,
    main,
    parse_merge_subfolder_docs,
    resolve_document_git_link,
    resolve_document_publish_info,
    rewrite_links,
    stage,
    stage_index,
    stage_single,
)


class BuildFrontMatterTest(unittest.TestCase):
    def _document(self, staged_rel="guide/index.md", body="# ガイド\n"):
        document = Document("/source/README.md", "guide/README.md")
        document.staged_rel = staged_rel
        document.body = body
        return document

    def test_index_uses_first_heading_when_title_is_missing(self):
        document = self._document()
        self.assertEqual(
            build_front_matter(document, "ja", True),
            '---\ntitle: "ガイド"\n---',
        )

    def test_index_keeps_explicit_title(self):
        document = self._document()
        document.front_matter = '---\ntitle: "明示タイトル"\n---'
        document.fields = {"title": "明示タイトル"}
        self.assertEqual(
            build_front_matter(document, "ja", True),
            document.front_matter,
        )

    def test_index_without_heading_keeps_title_unset(self):
        document = self._document(body="本文だけです。\n")
        self.assertEqual(build_front_matter(document, "ja", True), "")

    def test_non_index_uses_first_heading_as_title(self):
        document = self._document(staged_rel="guide/usage.md")
        self.assertEqual(
            build_front_matter(document, "ja", True),
            '---\ntitle: "ガイド"\n---',
        )

    def test_heading_after_html_comment_is_used_as_title(self):
        document = self._document(
            staged_rel="guide/usage.md",
            body="<!-- 自動生成\n# 対象外 -->\n\n# 公開 API\n\n## 概要\n",
        )
        self.assertEqual(
            build_front_matter(document, "ja", True),
            '---\ntitle: "公開 API"\n---',
        )

    def test_publish_info_is_added(self):
        document = self._document(staged_rel="guide/usage.md", body="本文\n")
        document.publish_author = "first, second et al."
        document.publish_date = "Sat, 06 Sep 2026 12:34:56 +0900 5927f1d"
        self.assertEqual(
            build_front_matter(document, "ja", True),
            '---\nauthor: "first, second et al."\n'
            'date: "Sat, 06 Sep 2026 12:34:56 +0900 5927f1d"\n---',
        )

    def test_publish_info_does_not_overwrite_the_source_front_matter(self):
        # set-meta.lua が文書側のメタデータを上書きしないことにそろえる。
        document = self._document(staged_rel="guide/usage.md", body="本文\n")
        document.front_matter = '---\nauthor: "明示著者"\n---'
        document.fields = {"author": "明示著者"}
        document.publish_author = "first"
        document.publish_date = "Sat, 06 Sep 2026 12:34:56 +0900 5927f1d"
        self.assertEqual(
            build_front_matter(document, "ja", True),
            '---\nauthor: "明示著者"\n'
            'date: "Sat, 06 Sep 2026 12:34:56 +0900 5927f1d"\n---',
        )

    def test_empty_publish_info_adds_nothing(self):
        document = self._document(staged_rel="guide/usage.md", body="本文\n")
        self.assertEqual(build_front_matter(document, "ja", True), "")

    def test_short_title_still_takes_priority(self):
        document = self._document()
        document.fields = {
            "short-title-ja-details": "短い名称",
            "short-title-en": "Short title",
        }
        self.assertEqual(
            build_front_matter(document, "ja", True),
            '---\ntitle: "短い名称"\n---',
        )
        self.assertEqual(
            build_front_matter(document, "en", False),
            '---\ntitle: "Short title"\n---',
        )


class GitLinkFrontMatterTest(unittest.TestCase):
    """``git-url`` / ``git-provider`` のフロント マター出力。"""

    def _document(self, staged_rel="guide/usage.md"):
        document = Document("/source/usage.md", "guide/usage.md")
        document.staged_rel = staged_rel
        document.body = "本文だけです。\n"
        return document

    def test_adds_git_url_and_provider(self):
        document = self._document()
        document.git_url = "https://github.com/owner/repo/blob/abc123/docs/usage.md"
        document.git_provider = "github"
        self.assertEqual(
            build_front_matter(document, "ja", True),
            '---\n'
            'git-url: "https://github.com/owner/repo/blob/abc123/docs/usage.md"\n'
            'git-provider: "github"\n'
            '---',
        )

    def test_appends_to_existing_front_matter(self):
        document = self._document()
        document.front_matter = '---\nsummary: "説明"\n---'
        document.fields = {"summary": "説明"}
        document.git_url = "https://github.com/owner/repo/blob/abc123/docs/usage.md"
        document.git_provider = "github"
        self.assertEqual(
            build_front_matter(document, "ja", True),
            '---\n'
            'summary: "説明"\n'
            'git-url: "https://github.com/owner/repo/blob/abc123/docs/usage.md"\n'
            'git-provider: "github"\n'
            '---',
        )

    def test_no_git_url_keeps_front_matter_unchanged(self):
        document = self._document()
        self.assertEqual(build_front_matter(document, "ja", True), "")


class GitLinkResolutionTest(unittest.TestCase):
    """``gitLinkEnable`` の判定と ``git-origin`` による解決対象の差し替え。"""

    class _FakeResolver:
        def __init__(self):
            self.targets = []

        def resolve(self, path):
            self.targets.append(path)
            return "https://example.test/blob/abc/x", "git"

    class _FakePublishResolver:
        """``resolve_publish_facts`` の呼び出し先を記録するだけの差し替え。"""

        def __init__(self):
            self.targets = []

        def resolve_publish_facts(self, path):
            self.targets.append(path)
            return PublishFacts(
                tracked=True, dirty=False, authors=["first"],
                committer_date="Sat, 06 Sep 2026 12:34:56 +0900", short_sha="5927f1d",
            )

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_git_link_enabled_defaults_to_true(self):
        self.assertTrue(is_git_link_enabled({}))
        self.assertTrue(is_git_link_enabled({"gitLinkEnable": "true"}))
        self.assertFalse(is_git_link_enabled({"gitLinkEnable": "false"}))

    def test_auto_set_flags_default_to_true(self):
        self.assertTrue(is_auto_set_author_enabled({}))
        self.assertFalse(is_auto_set_author_enabled({"autoSetAuthor": "false"}))
        self.assertTrue(is_auto_set_date_enabled({}))
        self.assertFalse(is_auto_set_date_enabled({"autoSetDate": "false"}))

    def test_resolver_is_created_while_any_feature_needs_git(self):
        config_path = os.path.join(self.workspace, "pub_markdown.config.yaml")
        self.assertIsNotNone(create_git_resolver({}, config_path))
        # 単一ページ リンクだけを止めても、発行者と発行日時のために resolver は要る。
        self.assertIsNotNone(
            create_git_resolver({"gitLinkEnable": "false"}, config_path)
        )
        self.assertIsNone(create_git_resolver({
            "gitLinkEnable": "false",
            "autoSetAuthor": "false",
            "autoSetDate": "false",
        }, config_path))

    def test_disabled_git_link_clears_git_fields(self):
        document = Document(os.path.join(self.workspace, "a.md"), "a.md")
        document.git_url = "https://example.test/stale"
        resolve_document_git_link(
            document, self.workspace, self._FakeResolver(), enabled=False
        )
        self.assertEqual(document.git_url, "")
        self.assertEqual(document.git_provider, "")

    def test_disabled_resolver_clears_git_fields(self):
        document = Document(os.path.join(self.workspace, "a.md"), "a.md")
        document.git_url = "https://example.test/stale"
        resolve_document_git_link(document, self.workspace, None)
        self.assertEqual(document.git_url, "")
        self.assertEqual(document.git_provider, "")

    def test_git_origin_replaces_the_resolution_target(self):
        origin = os.path.join(self.workspace, "prod", "include", "calc.h")
        os.makedirs(os.path.dirname(origin))
        with open(origin, "w", encoding="utf-8") as handle:
            handle.write("/* calc */\n")

        document = Document(os.path.join(self.workspace, "docs", "Files", "calc.h.md"),
                            "calc/Files/calc.h.md")
        for hint in ("prod/include/calc.h", "prod\\include\\calc.h"):
            with self.subTest(hint=hint):
                document.fields = {"git-origin": hint}
                resolver = self._FakeResolver()
                resolve_document_git_link(document, self.workspace, resolver)
                self.assertEqual(resolver.targets, [origin])

    def test_missing_git_origin_falls_back_to_the_document_itself(self):
        document = Document(os.path.join(self.workspace, "docs", "a.md"), "a.md")
        document.fields = {"git-origin": "prod/include/missing.h"}
        resolver = self._FakeResolver()
        resolve_document_git_link(document, self.workspace, resolver)
        self.assertEqual(resolver.targets, [document.real_path])

    def test_publish_info_ignores_git_origin(self):
        # 静的発行は get_file_author.sh / get_file_date.sh へ発行対象の md を
        # そのまま渡すため、git-origin による差し替えは行わない。
        origin = os.path.join(self.workspace, "prod", "include", "calc.h")
        os.makedirs(os.path.dirname(origin))
        with open(origin, "w", encoding="utf-8") as handle:
            handle.write("/* calc */\n")

        document = Document(os.path.join(self.workspace, "docs", "Files", "calc.h.md"),
                            "calc/Files/calc.h.md")
        document.fields = {"git-origin": "prod/include/calc.h"}
        resolver = self._FakePublishResolver()
        resolve_document_publish_info(document, resolver)
        self.assertEqual(resolver.targets, [document.real_path])

    def test_publish_info_is_cleared_without_resolver(self):
        document = Document(os.path.join(self.workspace, "a.md"), "a.md")
        document.publish_author = "stale"
        document.publish_date = "stale"
        resolve_document_publish_info(document, None)
        self.assertEqual(document.publish_author, "")
        self.assertEqual(document.publish_date, "")

    def test_disabled_flags_clear_each_side(self):
        document = Document(os.path.join(self.workspace, "a.md"), "a.md")
        resolver = self._FakePublishResolver()
        resolve_document_publish_info(document, resolver, auto_author=False)
        self.assertEqual(document.publish_author, "")
        self.assertTrue(document.publish_date)

        resolve_document_publish_info(document, resolver, auto_date=False)
        self.assertTrue(document.publish_author)
        self.assertEqual(document.publish_date, "")


ROOT_NAV_YAML = """use_index_title: true
sort:
  by: filename
  direction: asc
  type: alphabetical
  ignore_case: true
  sections: mixed
"""


class GenerateNavFilesTest(unittest.TestCase):
    def test_root_enables_index_titles_without_publocal(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = os.path.join(tmp, "source")
            output = os.path.join(tmp, "output")
            os.makedirs(source)

            generated = generate_nav_files(output, source, [], ["guide"])

            self.assertEqual(generated, 2)
            with open(os.path.join(output, ".nav.yml"), encoding="utf-8") as handle:
                self.assertEqual(handle.read(), ROOT_NAV_YAML)

    def test_directory_names_preserved_and_index_title_restored(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = os.path.join(tmp, "source")
            output = os.path.join(tmp, "output")
            os.makedirs(source)
            names = ["cmd", "include", "libsrc", "MixedCase", "my-dir", "my_dir", "a'b"]
            if os.name != "nt":
                names.append('a"b')
            generate_nav_files(output, source, [], names)
            for name in names:
                with open(os.path.join(output, name, ".nav.yml"), encoding="utf-8") as handle:
                    self.assertEqual(json.loads(handle.read().split(": ", 1)[1]), name)
            with open(os.path.join(output, "cmd", "index.md"), "w", encoding="utf-8") as handle:
                handle.write('---\ntitle: "Commands"\n---\n')
            generate_nav_files(output, source, [], names)
            with open(os.path.join(output, "cmd", ".nav.yml"), encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "use_index_title: true\n")
            self.assertEqual(generate_nav_files(output, source, [], names), 0)

    def test_intermediate_directory_configs_survive_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            container = SimpleNamespace(main_mdroot=tmp, subfolders=[], kept=[], assets=[])
            with patch("stage_livedocs.write_documents", return_value=(0, {"src/cmd/tool/page.md"})):
                stage_index(container, tmp, quiet=True)
            for name in ("src", "src/cmd", "src/cmd/tool"):
                with open(os.path.join(tmp, name, ".nav.yml"), encoding="utf-8") as handle:
                    self.assertEqual(json.loads(handle.read().split(": ", 1)[1]), name.split("/")[-1])

    def test_single_index_update_refreshes_directory_title(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = os.path.join(tmp, "source.md")
            output = os.path.join(tmp, "output")
            with open(source, "w", encoding="utf-8") as handle:
                handle.write("# Commands\n")
            document = Document(source, "cmd/index.md")
            document.staged_rel = "cmd/index.md"
            container = SimpleNamespace(
                by_real_path={_norm_key(source): document},
                lang="ja", details=True, workspace=tmp, git_resolver=None,
                git_link_enabled=True, auto_set_author=True, auto_set_date=True,
                main_mdroot=tmp, subfolders=[],
            )
            generate_nav_files(output, tmp, [], ["cmd"])
            with patch("stage_livedocs.resolve_document_git_link"), patch(
                "stage_livedocs._render_document", return_value='---\ntitle: "Commands"\n---\n'
            ):
                result = stage_single(container, output, source)
            self.assertTrue(result.updated)
            with open(os.path.join(output, "cmd", ".nav.yml"), encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "use_index_title: true\n")

    def test_root_combines_index_titles_with_publocal_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = os.path.join(tmp, "source")
            output = os.path.join(tmp, "output")
            os.makedirs(source)
            with open(os.path.join(source, "publocal.yaml"), "w", encoding="utf-8") as handle:
                handle.write("order:\n  - README.md\n  - guide\n")

            generate_nav_files(output, source, [], [""])

            with open(os.path.join(output, ".nav.yml"), encoding="utf-8") as handle:
                self.assertEqual(
                    handle.read(),
                    ROOT_NAV_YAML + "nav:\n  - index.md\n  - guide\n  - ...\n",
                )


class StageIndexMergeRootsTest(unittest.TestCase):
    def test_merge_roots_matches_subfolder_aliases(self):
        subfolders = [
            ("general", "/workspace/app/general/docs"),
            ("cplat", "/workspace/app/cplat/docs"),
        ]
        container = StageIndex(
            workspace="/workspace",
            config_path="/workspace/.vscode/pub_markdown.config.yaml",
            main_mdroot="/workspace/docs",
            subfolders=subfolders,
            mapper=None,
            kept=[],
            assets=[],
            index=None,
            real_to_staged={},
            by_real_path={},
            lang="ja",
            details=True,
            variant="ja",
        )
        self.assertEqual(container.merge_roots, frozenset({"general", "cplat"}))

    def test_merge_roots_is_empty_without_subfolders(self):
        container = StageIndex(
            workspace="/workspace",
            config_path="/workspace/.vscode/pub_markdown.config.yaml",
            main_mdroot="/workspace/docs",
            subfolders=[],
            mapper=None,
            kept=[],
            assets=[],
            index=None,
            real_to_staged={},
            by_real_path={},
            lang="ja",
            details=True,
            variant="ja",
        )
        self.assertEqual(container.merge_roots, frozenset())


class RewriteLinksTest(unittest.TestCase):
    def _document(self, body):
        document = Document(
            "/workspace/docs/guide/source.md",
            "guide/source.md",
        )
        document.body = body
        return document

    def test_rewrites_link_to_logical_tree_target(self):
        document = self._document("[入口](../README.md)\n")
        mapper = PathMapper("/workspace/docs", [])
        real_to_staged = {
            os.path.normcase(os.path.normpath("/workspace/docs/README.md")): "index.md",
        }

        self.assertEqual(
            rewrite_links(document.body, document, mapper, real_to_staged),
            "[入口](../index.md)\n",
        )

    def test_rewrites_angle_bracket_and_space_links_like_pandoc(self):
        document = self._document(
            "[山括弧](<../README.md>)\n"
            "[空白](../out side.md)\n"
            "[山括弧と空白](<../out side.md> \"タイトル\")\n"
            "[エンコード](../out%20side.md#section)\n"
        )
        mapper = PathMapper("/workspace/docs", [])
        real_to_staged = {
            os.path.normcase(os.path.normpath("/workspace/docs/README.md")): "index.md",
            os.path.normcase(os.path.normpath("/workspace/docs/out side.md")): "other/out side.md",
        }

        self.assertEqual(
            rewrite_links(document.body, document, mapper, real_to_staged),
            "[山括弧](../index.md)\n"
            "[空白](<../other/out side.md>)\n"
            "[山括弧と空白](<../other/out side.md> \"タイトル\")\n"
            "[エンコード](<../other/out side.md#section>)\n",
        )

    def test_renders_unresolved_space_reference_with_pandoc_encoding(self):
        document = self._document(
            "[空白](missing file.md)\n"
            "[山括弧](<missing file.md>)\n"
        )
        mapper = PathMapper("/workspace/docs", [])

        self.assertEqual(
            rewrite_links(document.body, document, mapper, {}),
            "空白 (`missing%20file.md`)\n"
            "山括弧 (`missing%20file.md`)\n",
        )

    def test_renders_unresolved_relative_reference_without_link(self):
        document = self._document(
            "[README](../../../README.md)\n"
            "[ヘッダー](../prod/include/)\n"
            "[サンプル](file_copy_sample.c)\n"
        )
        mapper = PathMapper("/workspace/docs", [])

        self.assertEqual(
            rewrite_links(document.body, document, mapper, {}),
            "README (`../../../README.md`)\n"
            "ヘッダー (`../prod/include/`)\n"
            "サンプル (`file_copy_sample.c`)\n",
        )

    def test_keeps_non_relative_and_image_links(self):
        document = self._document(
            "[外部](https://example.com/docs)\n"
            "[見出し](#section)\n"
            "[Doxygen](../../../doxygen/example/index.html)\n"
            "![画像](missing.png)\n"
            "```md\n"
            "[コード](../outside.md)\n"
            "```\n"
        )
        mapper = PathMapper("/workspace/docs", [])

        self.assertEqual(
            rewrite_links(document.body, document, mapper, {}),
            document.body,
        )


class ConvertCaptionsTest(unittest.TestCase):
    @staticmethod
    def _convert_with_stderr(source):
        buffer = io.StringIO()
        with redirect_stderr(buffer):
            result = convert_captions(source)
        return result, buffer.getvalue()

    def test_wraps_diagram_fence_and_caption_into_figure(self):
        source = (
            "```mermaid\n"
            "sequenceDiagram\n"
            "```\n"
            "\n"
            "Figure: Mermaid のキャプション\n"
        )
        self.assertEqual(
            convert_captions(source),
            '<figure class="docsfw-figure docsfw-diagram-source-host" markdown="1">\n'
            "\n"
            "```mermaid\n"
            "sequenceDiagram\n"
            "```\n"
            "\n"
            '<figcaption class="docsfw-caption" markdown="span">'
            "Mermaid のキャプション</figcaption>\n"
            "\n"
            "</figure>\n",
        )

    def test_moves_label_to_figure_id(self):
        source = (
            "```plantuml\n"
            "@startuml\n"
            "@enduml\n"
            "```\n"
            "\n"
            "Figure: ラベル付き {#fig:sample}\n"
        )
        result = convert_captions(source)
        self.assertIn(
            '<figure class="docsfw-figure docsfw-diagram-source-host" id="fig:sample" markdown="1">',
            result,
        )
        self.assertIn(
            '<figcaption class="docsfw-caption" markdown="span">ラベル付き</figcaption>',
            result,
        )

    def test_keeps_multiline_caption_in_figcaption(self):
        source = (
            "```mermaid\n"
            "sequenceDiagram\n"
            "```\n"
            "\n"
            "Figure: 1 行目\n"
            "2 行目\n"
        )
        self.assertIn(
            '<figcaption class="docsfw-caption" markdown="span">1 行目\n'
            "2 行目</figcaption>",
            convert_captions(source),
        )

    def test_keeps_paragraph_caption_for_source_code_and_table(self):
        source = (
            "```c\n"
            "int main(void);\n"
            "```\n"
            "\n"
            "CodeBlock: ソースのキャプション\n"
            "\n"
            "Table: 表のキャプション\n"
            "\n"
            "| 項目 |\n"
            "|---|\n"
            "| A |\n"
        )
        self.assertEqual(
            convert_captions(source),
            "```c\n"
            "int main(void);\n"
            "```\n"
            "\n"
            "ソースのキャプション\n"
            "{: .docsfw-caption }\n"
            "\n"
            "表のキャプション\n"
            "{: .docsfw-caption .docsfw-table-caption }\n"
            "\n"
            "| 項目 |\n"
            "|---|\n"
            "| A |\n",
        )

    def test_converts_table_caption_before_table_in_place(self):
        source = (
            "Table: 表のキャプション\n"
            "\n"
            "| 項目 | 値 |\n"
            "|---|---|\n"
            "| A | B |\n"
        )
        self.assertEqual(
            convert_captions(source),
            "表のキャプション\n"
            "{: .docsfw-caption .docsfw-table-caption }\n"
            "\n"
            "| 項目 | 値 |\n"
            "|---|---|\n"
            "| A | B |\n",
        )

    def test_keeps_table_caption_after_table_as_paragraph_with_warning(self):
        source = (
            "| 項目 | 値 |\n"
            "|---|---|\n"
            "| A | B |\n"
            "\n"
            "Table: 後置きのキャプション\n"
        )
        result, stderr = self._convert_with_stderr(source)
        self.assertEqual(result, source)
        self.assertIn(
            "[stage_livedocs] 警告: 'Table:' 行の直後に表がありません。"
            "表のキャプションは、空行を挟んで表の直前に記述してください。",
            stderr,
        )

    def test_assigns_each_caption_to_the_following_table_when_tables_are_consecutive(self):
        source = (
            "Table: 1 つ目\n"
            "\n"
            "| 項目 |\n"
            "|---|\n"
            "| A |\n"
            "\n"
            "Table: 2 つ目 {#tbl:second}\n"
            "\n"
            "| 項目 |\n"
            "|---|\n"
            "| B |\n"
        )
        result, stderr = self._convert_with_stderr(source)
        self.assertEqual(
            result,
            "1 つ目\n"
            "{: .docsfw-caption .docsfw-table-caption }\n"
            "\n"
            "| 項目 |\n"
            "|---|\n"
            "| A |\n"
            "\n"
            "2 つ目\n"
            "{: #tbl:second .docsfw-caption .docsfw-table-caption }\n"
            "\n"
            "| 項目 |\n"
            "|---|\n"
            "| B |\n",
        )
        self.assertEqual(stderr, "")

    def test_keeps_table_caption_without_blank_line_as_paragraph_with_warning(self):
        source = (
            "Table: 空行なし\n"
            "| 項目 |\n"
            "|---|\n"
            "| A |\n"
        )
        result, stderr = self._convert_with_stderr(source)
        self.assertNotIn(".docsfw-table-caption", result)
        self.assertNotIn(".docsfw-caption", result)
        self.assertIn("'Table:' 行の直後に表がありません", stderr)

    def test_converts_indented_table_caption_with_the_same_indent(self):
        source = (
            "- 東地区\n"
            "\n"
            "    Table: 東地区の件数\n"
            "\n"
            "    | 項目 | 件数 |\n"
            "    |---|---|\n"
            "    | 完了 | 12 |\n"
        )
        self.assertEqual(
            convert_captions(source),
            "- 東地区\n"
            "\n"
            "    東地区の件数\n"
            "    {: .docsfw-caption .docsfw-table-caption }\n"
            "\n"
            "    | 項目 | 件数 |\n"
            "    |---|---|\n"
            "    | 完了 | 12 |\n",
        )

    def test_converts_nested_table_caption_with_eight_space_indent(self):
        source = (
            "- 親\n"
            "    - 子\n"
            "\n"
            "        Table: ビルドの確認結果\n"
            "\n"
            "        | 確認 | 結果 |\n"
            "        |---|---|\n"
            "        | コンパイル | 成功 |\n"
        )
        self.assertEqual(
            convert_captions(source),
            "- 親\n"
            "    - 子\n"
            "\n"
            "        ビルドの確認結果\n"
            "        {: .docsfw-caption .docsfw-table-caption }\n"
            "\n"
            "        | 確認 | 結果 |\n"
            "        |---|---|\n"
            "        | コンパイル | 成功 |\n",
        )

    def test_converts_labeled_indented_table_caption(self):
        source = (
            "    Table: ラベル付き {#tbl:sample}\n"
            "\n"
            "    | 項目 |\n"
            "    |---|\n"
            "    | A |\n"
        )
        self.assertEqual(
            convert_captions(source),
            "    ラベル付き\n"
            "    {: #tbl:sample .docsfw-caption .docsfw-table-caption }\n"
            "\n"
            "    | 項目 |\n"
            "    |---|\n"
            "    | A |\n",
        )

    def test_dedents_multiline_indented_table_caption(self):
        source = (
            "    Table: 1 行目\n"
            "    2 行目\n"
            "        3 行目\n"
            "\n"
            "    | 項目 |\n"
            "    |---|\n"
            "    | A |\n"
        )
        self.assertEqual(
            convert_captions(source),
            "    1 行目\n"
            "    2 行目\n"
            "        3 行目\n"
            "    {: .docsfw-caption .docsfw-table-caption }\n"
            "\n"
            "    | 項目 |\n"
            "    |---|\n"
            "    | A |\n",
        )

    def test_converts_indented_caption_for_table_without_outer_pipes(self):
        source = "    Table: 表のキャプション\n\n    項目 | 値\n    ---|---\n    A | B\n"
        self.assertEqual(
            convert_captions(source),
            "    表のキャプション\n"
            "    {: .docsfw-caption .docsfw-table-caption }\n"
            "\n"
            "    項目 | 値\n"
            "    ---|---\n"
            "    A | B\n",
        )

    def test_treats_tab_and_four_spaces_as_the_same_indent(self):
        source = (
            "\tTable: 同じ幅\n"
            "\n"
            "    | 項目 |\n"
            "    |---|\n"
            "    | A |\n"
        )
        result, stderr = self._convert_with_stderr(source)
        self.assertTrue(result.startswith(
            "\t同じ幅\n"
            "\t{: .docsfw-caption .docsfw-table-caption }\n"
            "\n"
            "    | 項目 |\n"
        ))
        self.assertEqual(stderr, "")

    def test_keeps_table_caption_when_indent_differs_from_table(self):
        source = (
            "Table: 表のキャプション\n"
            "\n"
            "    | 項目 | 値 |\n"
            "    |---|---|\n"
            "    | A | B |\n"
        )
        result, stderr = self._convert_with_stderr(source)
        self.assertEqual(result, source)
        self.assertIn("'Table:' 行の直後に表がありません", stderr)

    def test_keeps_deeper_table_caption_as_paragraph_with_warning(self):
        source = (
            "        Table: 深いキャプション\n"
            "\n"
            "    | 項目 |\n"
            "    |---|\n"
            "    | A |\n"
        )
        result, stderr = self._convert_with_stderr(source)
        self.assertEqual(result, source)
        self.assertIn("'Table:' 行の直後に表がありません", stderr)

    def test_keeps_indented_codeblock_caption_as_text(self):
        source = (
            "    ```mermaid\n"
            "    sequenceDiagram\n"
            "    ```\n"
            "\n"
            "    CodeBlock: 図のキャプション\n"
        )
        self.assertEqual(convert_captions(source), source)

    def test_indented_table_caption_stays_inside_list_item_for_markdown(self):
        import markdown
        from html.parser import HTMLParser

        source = (
            "- 東地区\n"
            "\n"
            "    Table: 東地区の件数\n"
            "\n"
            "    | 項目 | 件数 |\n"
            "    |---|---|\n"
            "    | 完了 | 12 |\n"
            "\n"
            "    件数は 2026-03 時点の値です。\n"
            "\n"
            "- 出荷前の確認\n"
            "    - ビルド\n"
            "\n"
            "        Table: ビルドの確認結果\n"
            "\n"
            "        | 確認 | 結果 |\n"
            "        |---|---|\n"
            "        | コンパイル | 成功 |\n"
        )
        html = markdown.markdown(
            convert_captions(source),
            extensions=[
                "tables",
                "attr_list",
                "md_in_html",
                "nl2br",
                "admonition",
                "pymdownx.superfences",
                "pymdownx.tasklist",
                "pymdownx.mark",
            ],
        )

        class Collector(HTMLParser):
            def __init__(self):
                super().__init__()
                self.stack = []
                self.events = []
                self.note_depths = []

            def handle_starttag(self, tag, attrs):
                self.stack.append(tag)
                classes = dict(attrs).get("class", "").split()
                depth = (self.stack.count("ul"), self.stack.count("li"))
                if tag == "p" and "docsfw-table-caption" in classes:
                    self.events.append(("caption", depth))
                elif tag == "table":
                    self.events.append(("table", depth))

            def handle_endtag(self, tag):
                for index in range(len(self.stack) - 1, -1, -1):
                    if self.stack[index] == tag:
                        del self.stack[index:]
                        break

            def handle_data(self, data):
                if "2026-03" in data:
                    self.note_depths.append(
                        (self.stack.count("ul"), self.stack.count("li"))
                    )

        collector = Collector()
        collector.feed(html)
        self.assertEqual(
            collector.events,
            [
                ("caption", (1, 1)),
                ("table", (1, 1)),
                ("caption", (2, 2)),
                ("table", (2, 2)),
            ],
        )
        self.assertEqual(collector.note_depths, [(1, 1)])

    def test_converts_table_caption_inside_blockquote_keeping_prefix(self):
        source = (
            "> Table: 引用の中の表\n"
            ">\n"
            "> | a |\n"
            "> |---|\n"
            "> | 1 |\n"
        )
        self.assertEqual(
            convert_captions(source),
            "> 引用の中の表\n"
            "> {: .docsfw-caption .docsfw-table-caption }\n"
            ">\n"
            "> | a |\n"
            "> |---|\n"
            "> | 1 |\n",
        )

    def test_converts_multiline_labeled_table_caption_inside_blockquote(self):
        source = (
            "> [!NOTE]\n"
            ">\n"
            "> Table: 一行目\n"
            "> 二行目 {#tbl:q}\n"
            ">\n"
            "> | a |\n"
            "> |---|\n"
        )
        self.assertEqual(
            convert_captions(source),
            "> [!NOTE]\n"
            ">\n"
            "> 一行目\n"
            "> 二行目\n"
            "> {: #tbl:q .docsfw-caption .docsfw-table-caption }\n"
            ">\n"
            "> | a |\n"
            "> |---|\n",
        )

    def test_warns_when_blockquote_table_caption_has_no_following_table(self):
        source = "> Table: 孤立\n>\n> 本文\n"
        result, stderr = self._convert_with_stderr(source)
        self.assertEqual(result, source)
        self.assertIn("'Table:' 行の直後に表がありません", stderr)

    def test_keeps_blockquote_caption_when_table_depth_differs(self):
        source = (
            "> Table: 深さが違う\n"
            ">\n"
            "> > | a |\n"
            "> > |---|\n"
        )
        result, stderr = self._convert_with_stderr(source)
        self.assertEqual(result, source)
        self.assertIn("'Table:' 行の直後に表がありません", stderr)

    def test_keeps_blockquote_caption_with_lazy_continuation_line(self):
        source = (
            "> Table: 遅延継続\n"
            "続きの行\n"
            ">\n"
            "> | a |\n"
            "> |---|\n"
        )
        result, _stderr = self._convert_with_stderr(source)
        self.assertEqual(result, source)

    def test_keeps_table_after_alert_marker_without_blank_line(self):
        source = (
            "> [!NOTE]\n"
            "> Table: 空行なし\n"
            ">\n"
            "> | a |\n"
            "> |---|\n"
        )
        self.assertEqual(convert_captions(source), source)

    def test_skips_fences_inside_blockquote(self):
        body = (
            "> ```plantuml\n"
            "> @startuml\n"
            "> caption 内部\n"
            "> Table: 図の中\n"
            ">\n"
            "> | a |\n"
            "> |---|\n"
            "> @enduml\n"
            "> ```\n"
            ">\n"
        )
        self.assertEqual(
            convert_captions(body + "> Figure: 引用の中の図\n"),
            body + "> 引用の中の図\n> {: .docsfw-caption .docsfw-quote-figure-caption }\n",
        )

    def test_keeps_codeblock_and_figure_captions_without_block_inside_blockquote(self):
        source = "> CodeBlock: 引用の中\n>\n> Figure: 引用の中\n"
        result, stderr = self._convert_with_stderr(source)
        self.assertEqual(result, source)
        self.assertEqual(stderr, "")

    def test_converts_codeblock_caption_inside_blockquote(self):
        body = "> ```c\n> int x;\n> ```\n>\n"
        self.assertEqual(
            convert_captions(body + "> CodeBlock: 引用の中のコード {#lst:q}\n"),
            body + "> 引用の中のコード\n> {: #lst:q .docsfw-caption }\n",
        )

    def test_converts_figure_caption_after_mermaid_inside_blockquote(self):
        body = "> ```mermaid\n> A-->B\n> ```\n>\n"
        self.assertEqual(
            convert_captions(body + "> Figure: 引用の中の図 {#fig:q}\n"),
            body + "> 引用の中の図\n> {: #fig:q .docsfw-caption .docsfw-quote-figure-caption }\n",
        )

    def test_converts_figure_caption_after_image_inside_blockquote(self):
        body = "> ![代替](a.png)\n>\n"
        self.assertEqual(
            convert_captions(body + "> Figure: 引用の中の画像\n> 2 行目\n"),
            body + "> 引用の中の画像\n> 2 行目\n> {: .docsfw-caption .docsfw-quote-figure-caption }\n",
        )

    def test_converts_figure_caption_inside_nested_blockquote_and_alert(self):
        nested = "> > ```plantuml\n> > @startuml\n> > @enduml\n> > ```\n> >\n"
        alert = "> [!NOTE]\n>\n> ```mermaid\n> A-->B\n> ```\n>\n"
        self.assertEqual(
            convert_captions(nested + "> > Figure: 深さ 2\n"),
            nested + "> > 深さ 2\n> > {: .docsfw-caption .docsfw-quote-figure-caption }\n",
        )
        self.assertEqual(
            convert_captions(alert + "> Figure: 注記の図\n"),
            alert + "> 注記の図\n> {: .docsfw-caption .docsfw-quote-figure-caption }\n",
        )

    def test_keeps_blockquote_caption_when_block_depth_differs(self):
        source = "> > ```c\n> > x\n> > ```\n>\n> CodeBlock: 深さが違う\n"
        result, stderr = self._convert_with_stderr(source)
        self.assertEqual(result, source)
        self.assertEqual(stderr, "")

    def test_warns_when_blockquote_caption_kind_does_not_match(self):
        diagram = "> ```mermaid\n> A-->B\n> ```\n>\n> CodeBlock: 図に CodeBlock\n"
        result, stderr = self._convert_with_stderr(diagram)
        self.assertEqual(result, diagram)
        self.assertIn("図のコード ブロックに対して 'CodeBlock:' が使われています", stderr)
        code = "> ```c\n> x\n> ```\n>\n> Figure: コードに Figure\n"
        result, stderr = self._convert_with_stderr(code)
        self.assertEqual(result, code)
        self.assertIn("図以外のコード ブロックに対して 'Figure:' が使われています", stderr)

    def test_blockquote_figure_and_codeblock_render_like_outside(self):
        """引用の中のキャプションが、フックを通した後に引用の外と同じ構造になること。"""
        import markdown
        from pymdownx import superfences

        from livedocs_quote_figure_hook import convert_quote_figures

        extension_configs = {
            "pymdownx.superfences": {
                "custom_fences": [
                    {"name": "plantuml", "class": "docsfw-plantuml", "format": superfences.fence_div_format},
                    {"name": "mermaid", "class": "docsfw-mermaid", "format": superfences.fence_div_format},
                ]
            }
        }

        def render(source):
            html = markdown.markdown(
                convert_captions(source),
                extensions=["tables", "attr_list", "md_in_html", "nl2br", "github-callouts", "pymdownx.superfences"],
                extension_configs=extension_configs,
            )
            return convert_quote_figures(html)

        outside = (
            "```mermaid\nA-->B\n```\n\nFigure: 図 {#fig:m}\n\n"
            "![代替](a.png)\n\nFigure: 画像\n\n"
            "```c\nint x;\n```\n\nCodeBlock: コード {#lst:c}\n"
        )
        quoted = "\n".join(("> " + line).rstrip() if line else ">" for line in outside.rstrip("\n").split("\n")) + "\n"
        expected = "<blockquote>\n" + render(outside) + "\n</blockquote>"
        self.assertEqual(render(quoted), expected)
        self.assertIn(
            '<figure class="docsfw-figure docsfw-diagram-source-host" id="fig:m">\n'
            '<div class="docsfw-mermaid">A--&gt;B</div>\n'
            '<figcaption class="docsfw-caption">図</figcaption>\n</figure>',
            expected,
        )
        self.assertNotIn("docsfw-quote-figure-caption", expected)

    def test_blockquote_and_alert_table_captions_render_before_their_tables(self):
        import markdown
        from html.parser import HTMLParser

        table = "> | a |\n> |---|\n> | 1 |\n"
        source = (
            "> [!NOTE]\n"
            ">\n"
            "> Table: 注記の表 {#tbl:note}\n"
            ">\n"
            + table
            + "\n"
            "> Table: 引用の表\n"
            ">\n"
            + table
        )
        html = markdown.markdown(
            convert_captions(source),
            extensions=["tables", "attr_list", "github-callouts"],
        )

        class Collector(HTMLParser):
            def __init__(self):
                super().__init__()
                self.events = []

            def handle_starttag(self, tag, attrs):
                classes = dict(attrs).get("class", "").split()
                if tag == "p" and "docsfw-table-caption" in classes:
                    self.events.append("caption")
                elif tag == "table":
                    self.events.append("table")

        collector = Collector()
        collector.feed(html)
        self.assertEqual(collector.events, ["caption", "table", "caption", "table"])
        self.assertIn('id="tbl:note"', html)
        self.assertIn('<div class="admonition note">', html)
        self.assertIn("<blockquote>", html)

    def test_converts_labeled_table_caption_with_id_and_classes(self):
        source = (
            "Table: ラベル付き {#tbl:sample}\n"
            "\n"
            "| 項目 |\n"
            "|---|\n"
            "| A |\n"
        )
        result = convert_captions(source)
        self.assertTrue(result.startswith(
            "ラベル付き\n"
            "{: #tbl:sample .docsfw-caption .docsfw-table-caption }\n"
            "\n"
            "| 項目 |\n"
        ))

    def test_converts_caption_for_table_without_outer_pipes(self):
        source = "Table: 表のキャプション\n\n項目 | 値\n---|---\nA | B\n"
        self.assertTrue(convert_captions(source).startswith(
            "表のキャプション\n"
            "{: .docsfw-caption .docsfw-table-caption }\n"
            "\n"
            "項目 | 値\n"
        ))

    def test_keeps_table_caption_without_following_table_as_paragraph_with_warning(self):
        source = "通常の段落。\n\nTable: 表ではないキャプション\n"
        result, stderr = self._convert_with_stderr(source)
        self.assertEqual(result, source)
        self.assertIn("'Table:' 行の直後に表がありません", stderr)

    def test_keeps_codeblock_caption_below_table(self):
        source = "| 項目 |\n|---|\n| A |\n\nCodeBlock: コードのキャプション\n"
        self.assertEqual(
            convert_captions(source),
            "| 項目 |\n|---|\n| A |\n\n"
            "コードのキャプション\n{: .docsfw-caption }\n",
        )

    def test_keeps_diagram_without_caption(self):
        source = (
            "```mermaid\n"
            "sequenceDiagram\n"
            "```\n"
            "\n"
            "つぎの段落。\n"
        )
        self.assertEqual(convert_captions(source), source)

    def test_wraps_plantuml_internal_caption_before_mkdocs_rendering(self):
        source = (
            "```plantuml\n"
            "@startuml テスト\n"
            "caption 図の見出し\n"
            "Alice -> Bob\n"
            "@enduml\n"
            "```\n"
            "\n"
            "つぎの段落。\n"
        )
        result = convert_captions(source)
        self.assertIn(
            '<figure class="docsfw-figure docsfw-diagram-source-host" markdown="1">',
            result,
        )
        self.assertIn(
            '<figcaption class="docsfw-caption" markdown="span">図の見出し</figcaption>',
            result,
        )
        self.assertEqual(result.count("<figure"), 1)

    def test_wraps_plantuml_internal_caption_before_following_table_caption(self):
        source = (
            "```plantuml\n"
            "@startuml\n"
            "caption 図の見出し\n"
            "Alice -> Bob\n"
            "@enduml\n"
            "```\n"
            "\n"
            "Table: 表の見出し\n"
            "\n"
            "| 項目 | 値 |\n"
            "|---|---|\n"
            "| A | B |\n"
        )
        result = convert_captions(source)
        self.assertIn(
            '<figcaption class="docsfw-caption" markdown="span">図の見出し</figcaption>',
            result,
        )
        self.assertIn("表の見出し\n{: .docsfw-caption .docsfw-table-caption }", result)
        self.assertLess(result.index("</figure>"), result.index("表の見出し"))

    def test_external_caption_takes_priority_over_plantuml_internal_caption(self):
        source = (
            "```plantuml\n"
            "@startuml\n"
            "caption 内部の見出し\n"
            "@enduml\n"
            "```\n"
            "\n"
            "Figure: 外部の見出し\n"
        )
        result = convert_captions(source)
        self.assertIn(
            '<figcaption class="docsfw-caption" markdown="span">外部の見出し</figcaption>',
            result,
        )
        self.assertNotIn(">内部の見出し</figcaption>", result)
        self.assertEqual(result.count("<figure"), 1)

    def test_wraps_consecutive_plantuml_internal_captions(self):
        source = (
            "```plantuml\n"
            "@startuml\n"
            "caption 1 個目\n"
            "@enduml\n"
            "```\n"
            "\n"
            "```plantuml\n"
            "@startmindmap\n"
            "caption 2 個目\n"
            "@endmindmap\n"
            "```\n"
        )
        result = convert_captions(source)
        self.assertEqual(result.count("<figure"), 2)
        self.assertIn(">1 個目</figcaption>", result)
        self.assertIn(">2 個目</figcaption>", result)

    def test_ignores_caption_separated_from_diagram_by_text(self):
        source = (
            "```mermaid\n"
            "sequenceDiagram\n"
            "```\n"
            "\n"
            "あいだの段落。\n"
            "\n"
            "CodeBlock: キャプション\n"
        )
        result = convert_captions(source)
        self.assertNotIn("<figure", result)
        self.assertIn("{: .docsfw-caption }", result)

    def test_wraps_diagram_fence_with_figure_prefix(self):
        source = (
            "```mermaid\n"
            "sequenceDiagram\n"
            "```\n"
            "\n"
            "Figure: Mermaid の図 {#fig:flow}\n"
        )
        stderr = io.StringIO()
        with patch("sys.stderr", stderr):
            result = convert_captions(source)
        self.assertEqual(stderr.getvalue(), "")
        self.assertIn(
            '<figure class="docsfw-figure docsfw-diagram-source-host" id="fig:flow" markdown="1">',
            result,
        )
        self.assertIn(
            '<figcaption class="docsfw-caption" markdown="span">Mermaid の図</figcaption>',
            result,
        )

    def test_wraps_image_with_figure_caption_and_avoids_double_figure(self):
        source = (
            "![構成図の概要](images/arch.png)\n"
            "\n"
            "Figure: システム構成 {#fig:arch}\n"
        )
        stderr = io.StringIO()
        with patch("sys.stderr", stderr):
            staged = convert_implicit_figures(convert_captions(source))
        self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(staged.count("<figure"), 1)
        self.assertIn('<figure class="docsfw-figure" id="fig:arch" markdown="1">', staged)
        self.assertIn("![構成図の概要](images/arch.png)", staged)
        self.assertIn(
            '<figcaption class="docsfw-caption" markdown="span">システム構成</figcaption>',
            staged,
        )

    def test_fills_empty_image_alt_from_figure_caption(self):
        source = "![](images/empty.png)\n\nFigure: 空代替の図 {#fig:empty}\n"
        staged = convert_implicit_figures(convert_captions(source))
        self.assertEqual(staged.count("<figure"), 1)
        self.assertIn("![空代替の図](images/empty.png)", staged)

    def test_image_label_conflict_warns_and_prefers_figure_line(self):
        source = "![代替](x.png){#fig:a}\n\nFigure: 題名 {#fig:b}\n"
        stderr = io.StringIO()
        with patch("sys.stderr", stderr):
            result = convert_captions(source)
        self.assertIn("競合しています", stderr.getvalue())
        self.assertIn('id="fig:b"', result)
        self.assertNotIn("fig:a", result)

    def test_image_with_codeblock_line_remains_normal_paragraph(self):
        source = "![代替](x.png)\n\nCodeBlock: 通常段落\n"
        stderr = io.StringIO()
        with patch("sys.stderr", stderr):
            result = convert_captions(source)
        self.assertEqual(stderr.getvalue(), "")
        self.assertNotIn("<figure", result)
        self.assertIn("通常段落\n{: .docsfw-caption }", result)

    def test_normal_codeblock_with_figure_warns_and_remains_normal_paragraph(self):
        source = "```c\nint x = 0;\n```\n\nFigure: C コード {#lst:c}\n"
        stderr = io.StringIO()
        with patch("sys.stderr", stderr):
            result = convert_captions(source)
        self.assertIn("図以外のコード ブロックに対して 'Figure:' が使われています", stderr.getvalue())
        self.assertNotIn("ラベル接頭辞", stderr.getvalue())
        self.assertNotIn("<figure", result)
        self.assertNotIn(".docsfw-caption", result)
        self.assertIn("Figure: C コード {#lst:c}\n", result)

    def test_diagram_fence_with_codeblock_warns_and_remains_normal_paragraph(self):
        source = (
            "```plantuml\n"
            "@startuml\n"
            "caption 内部の見出し\n"
            "@enduml\n"
            "```\n"
            "\n"
            "CodeBlock: 無効なキャプション {#fig:x}\n"
        )
        stderr = io.StringIO()
        with patch("sys.stderr", stderr):
            result = convert_captions(source)
        self.assertIn("図のコード ブロックに対して 'CodeBlock:' が使われています", stderr.getvalue())
        self.assertNotIn("ラベル接頭辞", stderr.getvalue())
        self.assertIn('<figcaption class="docsfw-caption" markdown="span">内部の見出し</figcaption>', result)
        self.assertIn("CodeBlock: 無効なキャプション {#fig:x}\n", result)

    def test_diagram_fence_with_lst_label_warns_and_applies(self):
        source = "```mermaid\nsequenceDiagram\n```\n\nFigure: 配列図 {#lst:wrong}\n"
        stderr = io.StringIO()
        with patch("sys.stderr", stderr):
            result = convert_captions(source)
        self.assertIn("'Figure:' 行に図以外のラベル接頭辞 '{#lst:wrong}' が指定されています", stderr.getvalue())
        self.assertIn('id="lst:wrong"', result)


class ConvertImplicitFiguresTest(unittest.TestCase):
    def test_converts_lone_image_paragraph(self):
        self.assertEqual(
            convert_implicit_figures("![draw.io のテスト](images/x.drawio.svg)\n"),
            '<figure class="docsfw-figure" markdown="1">\n'
            "\n"
            "![draw.io のテスト](images/x.drawio.svg)\n"
            "\n"
            '<figcaption class="docsfw-caption" markdown="span">'
            "draw.io のテスト</figcaption>\n"
            "\n"
            "</figure>\n",
        )

    def test_moves_label_to_figure_and_keeps_other_attributes(self):
        result = convert_implicit_figures("![幅つき](images/y.svg){#fig:a width=50%}\n")
        self.assertIn('<figure class="docsfw-figure" id="fig:a" markdown="1">', result)
        self.assertIn("![幅つき](images/y.svg){width=50%}", result)

    def test_keeps_image_without_alternative_text(self):
        source = "![](images/x.svg)\n"
        self.assertEqual(convert_implicit_figures(source), source)

    def test_keeps_image_followed_by_text(self):
        source = "![図](images/x.svg)\nつづきの本文。\n"
        self.assertEqual(convert_implicit_figures(source), source)

    def test_keeps_image_inside_fence(self):
        source = (
            "```md\n"
            "![コード例](images/x.svg)\n"
            "```\n"
        )
        self.assertEqual(convert_implicit_figures(source), source)


class StageProgressTest(unittest.TestCase):
    """フル ステージングの進捗行。``quiet`` では出さない。"""

    def _workspace(self, page="# Page\n"):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        workspace = tmp.name
        docs = os.path.join(workspace, "docs")
        os.makedirs(docs)
        with open(os.path.join(docs, "page.md"), "w", encoding="utf-8") as handle:
            handle.write(page)
        with open(os.path.join(docs, "skip.md"), "w", encoding="utf-8") as handle:
            handle.write("---\npub_markdown.skip: true\n---\n# Skip\n")
        vscode = os.path.join(workspace, ".vscode")
        os.makedirs(vscode)
        with open(os.path.join(vscode, "pub_markdown.config.yaml"), "w", encoding="utf-8") as handle:
            handle.write(
                "mdRoot: docs\n"
                "gitLinkEnable: false\n"
                "autoSetAuthor: false\n"
                "autoSetDate: false\n"
            )
        out_dir = os.path.join(workspace, "pages", "livedocs", "src")
        os.makedirs(out_dir)
        config_path = os.path.join(vscode, "pub_markdown.config.yaml")
        return workspace, out_dir, config_path

    def test_quiet_prints_nothing(self):
        workspace, out_dir, config_path = self._workspace()
        captured = io.StringIO()
        with redirect_stdout(captured):
            stage(workspace, out_dir, config_path, quiet=True)
        self.assertEqual(captured.getvalue(), "")

    def test_quiet_cli_suppresses_periodic_progress(self):
        workspace, out_dir, config_path = self._workspace()
        captured = io.StringIO()
        with redirect_stdout(captured):
            result = main(["--workspaceFolder", workspace, "--out", out_dir,
                           "--configFile", config_path, "--quiet"])
        self.assertEqual(result, 0)
        self.assertEqual(captured.getvalue(), "")

    def test_cli_progress_uses_english_counts_without_file_names(self):
        workspace, out_dir, config_path = self._workspace()
        captured = io.StringIO()
        with redirect_stdout(captured):
            result = main(["--workspaceFolder", workspace, "--out", out_dir,
                           "--configFile", config_path])
        self.assertEqual(result, 0)
        lines = captured.getvalue()
        self.assertIn("Indexing source documents [ja] 2/2 documents", lines)
        self.assertIn("Indexing source documents [ja-details] 2/2 documents", lines)
        self.assertIn("Writing staged documents [ja] 1/1 documents", lines)
        self.assertIn("Writing navigation configuration 1/1 folders", lines)
        self.assertNotIn("page.md", lines)
        self.assertNotIn("skip.md", lines)
        self.assertNotRegex(lines, "[ぁ-んァ-ン一-龥]")

    def test_progress_lines_before_completion(self):
        workspace, out_dir, config_path = self._workspace()
        captured = io.StringIO()
        with redirect_stdout(captured):
            stage(workspace, out_dir, config_path, quiet=False)
        lines = [line for line in captured.getvalue().splitlines()
                 if not line.startswith("Warning:")]
        self.assertEqual(lines[0], "staging: variants ja, ja-details")
        self.assertEqual(lines[1], "staging: collected 2 documents, 0 assets")
        self.assertEqual(lines[2], "staging: writing")
        self.assertTrue(
            lines[3].startswith("staged: variant ja, 1 documents, 0 assets,")
        )
        self.assertEqual(lines[4], "staging: writing")
        self.assertTrue(
            lines[5].startswith("staged: variant ja-details, 1 documents, 0 assets,")
        )
        self.assertEqual(len(lines), 6)

    def test_writes_both_detail_levels_and_drops_other_languages(self):
        workspace, out_dir, config_path = self._workspace(
            "# Page\n\n共通\n\n<!--details:-->\n詳細だけ\n<!--:details-->\n"
        )
        os.makedirs(os.path.join(out_dir, "en"))
        with open(os.path.join(out_dir, "en", "old.md"), "w", encoding="utf-8") as handle:
            handle.write("old\n")
        with open(os.path.join(out_dir, "stray.md"), "w", encoding="utf-8") as handle:
            handle.write("stray\n")
        assets = os.path.join(out_dir, "assets")
        os.makedirs(assets)
        with open(os.path.join(assets, "keep.txt"), "w", encoding="utf-8") as handle:
            handle.write("keep\n")

        stage(workspace, out_dir, config_path, quiet=True)

        details = os.path.join(out_dir, "ja-details", "page.md")
        overview = os.path.join(out_dir, "ja", "page.md")
        with open(details, encoding="utf-8") as handle:
            details_text = handle.read()
        with open(overview, encoding="utf-8") as handle:
            overview_text = handle.read()
        self.assertIn("共通", details_text)
        self.assertIn("詳細だけ", details_text)
        self.assertIn("共通", overview_text)
        self.assertNotIn("詳細だけ", overview_text)
        self.assertFalse(os.path.exists(os.path.join(out_dir, "en")))
        self.assertFalse(os.path.exists(os.path.join(out_dir, "stray.md")))
        self.assertTrue(os.path.isfile(os.path.join(assets, "keep.txt")))
        with open(os.path.join(out_dir, ".nav.yml"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "nav:\n  - ja\n  - ja-details\n")

    def test_repo_progress_label_uses_workspace_relative_path(self):
        workspace = os.path.join("repo", "root")
        self.assertEqual(_repo_progress_label(workspace, workspace), ".")
        self.assertEqual(
            _repo_progress_label(workspace, os.path.join(workspace, "framework", "docsfw")),
            "framework/docsfw",
        )


class ParseMergeSubfolderDocsTest(unittest.TestCase):
    def test_expands_wildcard_in_byte_order_and_keeps_explicit_entries(self):
        with tempfile.TemporaryDirectory(prefix="livedocs merge ") as temp:
            root = os.path.realpath(temp)
            for rel in (
                "app/zeta/docs",
                "app/calc.net/docs",
                "app/calc/docs",
                "app/alpha",  # docs/ がない app
                "app/.hidden/docs",
                "extra/custom-docs",
            ):
                os.makedirs(os.path.join(root, rel))

            entries = parse_merge_subfolder_docs("*=app/*/docs custom=extra/custom-docs", root)
            normalized = [(alias, os.path.realpath(path)) for alias, path in entries]
            self.assertEqual(
                normalized,
                [
                    ("calc", os.path.join(root, "app", "calc", "docs")),
                    ("calc.net", os.path.join(root, "app", "calc.net", "docs")),
                    ("zeta", os.path.join(root, "app", "zeta", "docs")),
                    ("custom", os.path.join(root, "extra", "custom-docs")),
                ],
            )

    def test_skips_invalid_wildcard_entries(self):
        with tempfile.TemporaryDirectory(prefix="livedocs merge invalid ") as temp:
            root = os.path.realpath(temp)
            os.makedirs(os.path.join(root, "app", "calc", "docs"))
            captured = io.StringIO()
            with redirect_stdout(captured):
                entries = parse_merge_subfolder_docs("foo*=app/*/docs *=app/*/*/docs *=app/a*b/docs", root)
            self.assertEqual(entries, [])
            self.assertIn("Warning:", captured.getvalue())


if __name__ == "__main__":
    unittest.main()

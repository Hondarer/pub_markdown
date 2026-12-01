#!/usr/bin/env python3
"""MkDocs による動的発行の設定生成に関する単体テスト。"""

import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

BIN_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "bin"))
sys.path.insert(0, BIN_DIR)

from vendor_assets import (  # noqa: E402
    DOCSFW_DIR,
    FAVICON_ICONS,
    HEADER_ICONS,
    MKDOCS_DIR,
    STYLES_HTML_DIR,
    generate_mkdocs_yml,
    node_child_env,
    resolve_hooks_dir,
    resolve_site_name,
    ROOT_FAVICON_NAME,
    vendor_favicon_icons,
    vendor_header_icons,
    vendor_root_favicon,
    vendor_theme,
    vendor_own_assets,
)
from stage_livedocs import VENDORED_FILES  # noqa: E402


class NodeChildEnvTest(unittest.TestCase):
    """静的発行と同じく、採用したグローバル パッケージだけを固定すること。"""

    PRELOAD = os.path.join(DOCSFW_DIR, "bin_internal", "docsfw-prefer-global-modules.js")

    def test_keeps_env_when_no_global_package(self):
        env = node_child_env({"globalPackages": {}}, base_env={"NODE_OPTIONS": "--no-warnings"})
        self.assertNotIn("DOCSFW_NODE_GLOBAL_PACKAGES", env)
        self.assertEqual(env["NODE_OPTIONS"], "--no-warnings")

    def test_pins_adopted_packages(self):
        resolved = {"globalPackages": {"sharp": "/opt/devbin/node_modules/sharp"}}
        env = node_child_env(resolved, base_env={})
        self.assertEqual(
            json.loads(env["DOCSFW_NODE_GLOBAL_PACKAGES"]),
            resolved["globalPackages"],
        )
        self.assertEqual(env["NODE_OPTIONS"], '--require "{}"'.format(self.PRELOAD.replace("\\", "/")))

    def test_appends_to_existing_node_options(self):
        resolved = {"globalPackages": {"minimist": "/opt/devbin/node_modules/minimist"}}
        env = node_child_env(resolved, base_env={"NODE_OPTIONS": "--no-warnings"})
        self.assertEqual(
            env["NODE_OPTIONS"],
            '--no-warnings --require "{}"'.format(self.PRELOAD.replace("\\", "/")),
        )

    def test_node_loads_preload_from_path_with_spaces(self):
        env = node_child_env({"globalPackages": {"unused": "/unused"}}, base_env=os.environ)
        result = subprocess.run(
            ["node", "-e", 'process.stdout.write("preload loaded")'], env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(result.stdout, "preload loaded")


class ResolveSiteNameTest(unittest.TestCase):
    def _workspace(self, root, config_body=None):
        """``<root>/sample-workspace`` を作り、必要なら設定ファイルを置く。"""
        workspace = os.path.join(root, "sample-workspace")
        config_path = os.path.join(workspace, ".vscode", "pub_markdown.config.yaml")
        os.makedirs(os.path.dirname(config_path))
        if config_body is not None:
            with open(config_path, "w", encoding="utf-8") as handle:
                handle.write(config_body)
        return workspace, config_path

    def test_uses_site_name_from_config(self):
        with tempfile.TemporaryDirectory() as root:
            workspace, config_path = self._workspace(
                root, "mdRoot: docs\nsiteName: my-workspace\n"
            )
            self.assertEqual(resolve_site_name(workspace, config_path), "my-workspace")

    def test_falls_back_to_workspace_folder_name(self):
        with tempfile.TemporaryDirectory() as root:
            workspace, config_path = self._workspace(root, "mdRoot: docs\n")
            self.assertEqual(
                resolve_site_name(workspace, config_path), "sample-workspace"
            )

    def test_falls_back_when_config_is_missing(self):
        with tempfile.TemporaryDirectory() as root:
            workspace, config_path = self._workspace(root)
            self.assertEqual(
                resolve_site_name(workspace, config_path), "sample-workspace"
            )

    def test_falls_back_when_site_name_is_empty(self):
        with tempfile.TemporaryDirectory() as root:
            workspace, config_path = self._workspace(root, "siteName:\n")
            self.assertEqual(
                resolve_site_name(workspace, config_path), "sample-workspace"
            )

    def test_ignores_trailing_slash_on_workspace(self):
        with tempfile.TemporaryDirectory() as root:
            workspace, config_path = self._workspace(root, "mdRoot: docs\n")
            self.assertEqual(
                resolve_site_name(workspace + os.sep, config_path),
                "sample-workspace",
            )


class HooksDirTest(unittest.TestCase):
    """``hooks:`` のパスが docsfw の実際の配置から求まることを確認する。"""

    HOOK_NAMES = (
        "livedocs_progress_hook.py",
        "livedocs_doxygen_hook.py",
        "livedocs_versioned_hook.py",
        "livedocs_autostage_hook.py",
        "livedocs_abstract_hook.py",
        "livedocs_heading_numbering_hook.py",
        "livedocs_heading_indent_hook.py",
        "livedocs_quote_figure_hook.py",
        "livedocs_search_hook.py",
    )

    def _hooks_in(self, livedocs_dir):
        """生成した ``mkdocs.yml`` の ``hooks:`` に並ぶパスを返す。"""
        generate_mkdocs_yml(livedocs_dir, False)
        with open(os.path.join(livedocs_dir, "mkdocs.yml"), "r", encoding="utf-8") as handle:
            lines = handle.read().split("\n")
        start = lines.index("hooks:")
        return [line.strip().lstrip("- ") for line in lines[start + 1:] if line.startswith("  - ")]

    def test_points_at_the_real_bin_directory(self):
        with tempfile.TemporaryDirectory() as root:
            livedocs_dir = os.path.join(root, "pages", "livedocs")
            os.makedirs(livedocs_dir)
            hooks_ref = resolve_hooks_dir(livedocs_dir)
            self.assertEqual(
                os.path.normpath(os.path.join(livedocs_dir, hooks_ref)),
                os.path.join(MKDOCS_DIR, "bin"),
            )

    def test_uses_forward_slashes(self):
        with tempfile.TemporaryDirectory() as root:
            livedocs_dir = os.path.join(root, "pages", "livedocs")
            os.makedirs(livedocs_dir)
            self.assertNotIn("\\", resolve_hooks_dir(livedocs_dir))

    def test_generated_hooks_exist_for_the_default_layout(self):
        with tempfile.TemporaryDirectory() as root:
            livedocs_dir = os.path.join(root, "pages", "livedocs")
            os.makedirs(livedocs_dir)
            hooks = self._hooks_in(livedocs_dir)
            self.assertEqual(len(hooks), len(self.HOOK_NAMES))
            for hook, name in zip(hooks, self.HOOK_NAMES):
                self.assertTrue(hook.endswith(name), hook)
                self.assertTrue(os.path.isfile(os.path.join(livedocs_dir, hook)), hook)

    def test_generated_hooks_exist_for_a_relocated_livedocs_dir(self):
        """``--livedocsDir`` が既定の 2 階層下でなくても実ファイルを指す。"""
        with tempfile.TemporaryDirectory() as root:
            livedocs_dir = os.path.join(root, "elsewhere")
            os.makedirs(livedocs_dir)
            for hook in self._hooks_in(livedocs_dir):
                self.assertTrue(os.path.isfile(os.path.join(livedocs_dir, hook)), hook)


class HeaderIconsTest(unittest.TestCase):
    """ヘッダーの単一ページ リンクで使うアイコンの配置。"""

    def test_all_icons_exist_in_docsfw_styles(self):
        for name in HEADER_ICONS:
            self.assertTrue(
                os.path.isfile(os.path.join(STYLES_HTML_DIR, name)),
                "{} が styles/html にありません".format(name),
            )

    def test_copies_every_icon(self):
        with tempfile.TemporaryDirectory() as root:
            assets_dir = os.path.join(root, "assets")
            self.assertEqual(vendor_header_icons(assets_dir), len(HEADER_ICONS))
            for name in HEADER_ICONS:
                self.assertTrue(os.path.isfile(os.path.join(assets_dir, name)), name)
            # 2 回目は内容が同じため何もコピーしない。
            self.assertEqual(vendor_header_icons(assets_dir), 0)

    def test_icons_are_kept_by_the_staging_cleanup(self):
        """``remove_stale`` が消さないように ``VENDORED_FILES`` にあること。"""
        for name in HEADER_ICONS:
            self.assertIn("assets/{}".format(name), VENDORED_FILES)


class FaviconIconsTest(unittest.TestCase):
    """動的発行で使う favicon の配置。"""

    def test_all_favicons_exist_in_docsfw_styles(self):
        for name in FAVICON_ICONS:
            self.assertTrue(
                os.path.isfile(os.path.join(STYLES_HTML_DIR, name)),
                "{} が styles/html にありません".format(name),
            )

    def test_copies_registers_and_keeps_every_favicon(self):
        with tempfile.TemporaryDirectory() as root:
            assets_dir = os.path.join(root, "assets")
            self.assertEqual(vendor_favicon_icons(assets_dir), len(FAVICON_ICONS))
            self.assertEqual(vendor_favicon_icons(assets_dir), 0)

            generate_mkdocs_yml(root, False)
            with open(os.path.join(root, "mkdocs.yml"), encoding="utf-8") as handle:
                config = handle.read()

            for name in FAVICON_ICONS:
                self.assertTrue(os.path.isfile(os.path.join(assets_dir, name)), name)
                self.assertIn("favicon: assets/{}".format(name), config)
                self.assertIn("assets/{}".format(name), VENDORED_FILES)

    def test_builds_root_favicon_from_the_mkdocs_svg(self):
        """``/favicon.ico`` が SVG と同じ絵になり、再実行では書き換えない。"""
        with tempfile.TemporaryDirectory() as root:
            src_dir = os.path.join(root, "src")
            resolved = json.loads(subprocess.check_output(
                ["node", os.path.join(DOCSFW_DIR, "bin_internal", "resolve-node-components.js")],
                encoding="utf-8",
            ))
            env = node_child_env(resolved)
            self.assertEqual(vendor_root_favicon(src_dir, env=env), 1)
            self.assertEqual(vendor_root_favicon(src_dir, env=env), 0)
            ico_path = os.path.join(src_dir, ROOT_FAVICON_NAME)
            self.assertTrue(os.path.isfile(ico_path))
            with open(ico_path, "rb") as handle:
                images = _ico_pngs(handle.read())
            self.assertEqual([size for size, _png in images], [16, 32, 48])
            width, height, rows = _png_rgba(images[-1][1])
            self.assertEqual((width, height), (48, 48))
            self.assertEqual(_pixel(rows, 0, 0)[3], 0)
            top = _pixel(rows, 24, 1)
            bottom = _pixel(rows, 24, 46)
            self.assertGreater(top[3], 200)
            self.assertLess(max(top[:3]), 80)
            self.assertGreater(bottom[3], 200)
            self.assertGreater(min(bottom[:3]), 70)
            self.assertGreater(sum(bottom[:3]), sum(top[:3]))
            white = 0
            for row in rows:
                for index in range(0, len(row), 4):
                    red, green, blue, alpha = row[index:index + 4]
                    if red > 240 and green > 240 and blue > 240 and alpha > 200:
                        white += 1
            self.assertGreater(white, 50)

    def test_root_favicon_is_kept_by_the_staging_cleanup(self):
        self.assertIn(ROOT_FAVICON_NAME, VENDORED_FILES)


def _paeth(left, up, upper_left):
    estimate = left + up - upper_left
    if abs(estimate - left) <= abs(estimate - up) and abs(estimate - left) <= abs(estimate - upper_left):
        return left
    if abs(estimate - up) <= abs(estimate - upper_left):
        return up
    return upper_left


def _ico_pngs(data):
    """ICO に入っている PNG を ``(一辺, png_bytes)`` で返す。"""
    reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    if reserved != 0 or kind != 1 or count < 1:
        raise AssertionError("ICO のヘッダーが不正です")
    images = []
    for index in range(count):
        width, _height, _colors, _reserved, _planes, _bits, size, offset = struct.unpack_from(
            "<BBBBHHII", data, 6 + 16 * index
        )
        side = 256 if width == 0 else width
        png = data[offset:offset + size]
        if not png.startswith(b"\x89PNG\r\n\x1a\n"):
            raise AssertionError("{} px の画像が PNG ではありません".format(side))
        images.append((side, png))
    return images


def _png_rgba(data):
    """8 bit RGBA の PNG を ``(width, height, rows)`` にする。"""
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise AssertionError("PNG ではありません")
    position = 8
    width = height = color_type = None
    idat = []
    while position + 8 <= len(data):
        length = struct.unpack(">I", data[position:position + 4])[0]
        chunk_type = data[position + 4:position + 8]
        chunk = data[position + 8:position + 8 + length]
        position += 12 + length
        if chunk_type == b"IHDR":
            width, height, bit_depth, color_type = struct.unpack(">IIBB", chunk[:10])
            if bit_depth != 8 or color_type != 6:
                raise AssertionError("RGBA 8 bit 以外の PNG です")
        elif chunk_type == b"IDAT":
            idat.append(chunk)
        elif chunk_type == b"IEND":
            break
    raw = zlib.decompress(b"".join(idat))
    channels = 4
    stride = width * channels
    rows = []
    cursor = 0
    previous = bytearray(stride)
    for _y in range(height):
        filter_type = raw[cursor]
        cursor += 1
        row = bytearray(raw[cursor:cursor + stride])
        cursor += stride
        for index in range(stride):
            left = row[index - channels] if index >= channels else 0
            up = previous[index]
            upper_left = previous[index - channels] if index >= channels else 0
            if filter_type == 0:
                predictor = 0
            elif filter_type == 1:
                predictor = left
            elif filter_type == 2:
                predictor = up
            elif filter_type == 3:
                predictor = (left + up) // 2
            elif filter_type == 4:
                predictor = _paeth(left, up, upper_left)
            else:
                raise AssertionError("未対応の PNG フィルタです: {}".format(filter_type))
            row[index] = (row[index] + predictor) & 255
        previous = row
        rows.append(bytes(row))
    return width, height, rows


def _pixel(rows, x, y):
    row = rows[y]
    index = x * 4
    return tuple(row[index:index + 4])


class VendorThemeTest(unittest.TestCase):
    """テーマ上書きのコピーと、正本から消えた上書きの掃除。"""

    def test_copies_the_override_partials(self):
        with tempfile.TemporaryDirectory() as root:
            livedocs_dir = os.path.join(root, "pages", "livedocs")
            vendor_theme(livedocs_dir)
            for name in ("header.html", "docsfw-header-links.html",
                         "docsfw-header-meta.html"):
                self.assertTrue(
                    os.path.isfile(os.path.join(livedocs_dir, "theme", "partials", name)),
                    name,
                )

    def test_removes_overrides_that_are_gone_from_the_source(self):
        with tempfile.TemporaryDirectory() as root:
            livedocs_dir = os.path.join(root, "pages", "livedocs")
            partials = os.path.join(livedocs_dir, "theme", "partials")
            os.makedirs(partials)
            stale = os.path.join(partials, "actions.html")
            with open(stale, "w", encoding="utf-8") as handle:
                handle.write("{# 過去の上書き #}\n")

            vendor_theme(livedocs_dir)
            self.assertFalse(os.path.exists(stale))
            self.assertTrue(os.path.isfile(os.path.join(partials, "header.html")))

    def test_header_meta_css_is_copied_registered_and_preserved(self):
        with tempfile.TemporaryDirectory() as root:
            assets = os.path.join(root, "assets")
            vendor_own_assets(assets)
            generate_mkdocs_yml(root, False)
            with open(os.path.join(root, "mkdocs.yml"), encoding="utf-8") as handle:
                config = handle.read()
            name = "docsfw-header-meta.css"
            self.assertTrue(os.path.isfile(os.path.join(assets, name)))
            self.assertIn("assets/" + name, config)
            self.assertIn("assets/" + name, VENDORED_FILES)

    def test_collapsible_assets_are_copied_registered_and_preserved(self):
        with tempfile.TemporaryDirectory() as root:
            assets = os.path.join(root, 'assets')
            vendor_own_assets(assets)
            generate_mkdocs_yml(root, False)
            with open(os.path.join(root, 'mkdocs.yml'), encoding='utf-8') as handle:
                config = handle.read()
            for extension in ('js', 'css'):
                name = 'docsfw-collapsible-list.' + extension
                self.assertTrue(os.path.isfile(os.path.join(assets, name)))
                self.assertIn('assets/' + name, config)
                self.assertIn('assets/' + name, VENDORED_FILES)

    def test_code_expander_assets_are_copied_registered_and_preserved(self):
        with tempfile.TemporaryDirectory() as root:
            assets = os.path.join(root, "assets")
            vendor_own_assets(assets)
            generate_mkdocs_yml(root, False)
            with open(os.path.join(root, "mkdocs.yml"), encoding="utf-8") as handle:
                config = handle.read()
            for extension in ("js", "css"):
                name = "docsfw-code-expander." + extension
                self.assertTrue(os.path.isfile(os.path.join(assets, name)))
                self.assertIn("assets/" + name, config)
                self.assertIn("assets/" + name, VENDORED_FILES)

    def test_shared_diagram_assets_are_registered_and_preserved(self):
        with tempfile.TemporaryDirectory() as root:
            assets = os.path.join(root, 'assets')
            vendor_own_assets(assets)
            generate_mkdocs_yml(root, False)
            with open(os.path.join(root, 'mkdocs.yml'), encoding='utf-8') as handle:
                config = handle.read()
            for name in ('docsfw-diagrams.js', 'docsfw-diagrams.css', 'docsfw-svg-download.js'):
                shared = os.path.join(STYLES_HTML_DIR, '..', 'browser', name)
                with open(shared, 'rb') as source, open(os.path.join(assets, name), 'rb') as copied:
                    self.assertEqual(source.read(), copied.read())
                self.assertIn('assets/' + name, config)
                self.assertIn('assets/' + name, VENDORED_FILES)
            self.assertIn('assets/docsfw-libraries.js', config)
            self.assertIn('assets/docsfw-libraries.js', VENDORED_FILES)
            self.assertTrue(os.path.isfile(os.path.join(assets, 'docsfw-libraries.js')))
            self.assertNotIn('  - assets/docsfw-plantuml-loader.js', config)
            self.assertNotIn('  - assets/docsfw-mermaid-frame.html', config)
            self.assertNotIn('  - assets/docsfw-plantuml-frame.html', config)
            self.assertNotIn('  - assets/mermaid/mermaid.min.js', config)
            self.assertNotIn('  - https://cdn.jsdelivr.net/npm/mathjax', config)
            self.assertIn('assets/docsfw-mermaid-frame.html', VENDORED_FILES)
            self.assertIn('assets/docsfw-plantuml-frame.html', VENDORED_FILES)
            self.assertNotIn('assets/docsfw-plantuml-loader.js', VENDORED_FILES)


if __name__ == "__main__":
    unittest.main()

"""目次 (\\toc) のフォルダー名が、ページを処理する順によらず発行先での名前になることを検証する。"""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

# Windows の subprocess は System32 を PATH より先に探すため、名前だけで起動すると
# WSL の bash.exe を選ぶことがある。PATH 上の bash (Git Bash など) を明示して使う。
# see: https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-createprocessw
BASH = shutil.which("bash") or "bash"

BIN_INTERNAL = Path(__file__).resolve().parents[1] / "bin_internal"
SCRIPTS = ("extract-short-title.sh", "pub-markdown-skip.sh", "pandoc-filters/insert-toc.sh")
CACHE_DEFINITION = b'CACHE_FILE="/tmp/insert-toc-cache.tsv"'


class InsertTocFolderNameTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="docsfw-toc-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.write("docs/README.md", "トップ")
        self.write("app/calc/docs/README.md", "計算")
        self.write("app/calc/docs/guide.md", "手引き")
        self.write("app/calc/docs/detail/README.md", "詳細")
        self.script = self.copy_scripts()

    def write(self, relative, title):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# {}\n".format(title), encoding="utf-8")

    def copy_scripts(self):
        """キャッシュ ファイルを一時ディレクトリに置く写しを作り、ほかの発行と干渉させない。"""
        for name in SCRIPTS:
            destination = self.root / "bin_internal" / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            content = (BIN_INTERNAL / name).read_bytes()
            if name.endswith("insert-toc.sh"):
                self.assertEqual(content.count(CACHE_DEFINITION), 1)
                cache = 'CACHE_FILE="{}"'.format((self.root / "toc-cache.tsv").as_posix())
                content = content.replace(CACHE_DEFINITION, cache.encode("utf-8"))
            destination.write_bytes(content)
        return self.root / "bin_internal" / SCRIPTS[-1]

    def toc(self, page, exclude_basedir):
        """page に書いた \\toc depth=-1 の展開結果から、フォルダーの行だけを返す。"""
        environment = dict(
            os.environ,
            PUB_MARKDOWN_MAIN_MDROOT=(self.root / "docs").as_posix(),
            MERGE_SUBFOLDER_DOCS="calc=app/calc/docs",
            SUBFOLDER_DOCS_PATHS="calc|app/calc/docs|" + (self.root / "app/calc/docs").as_posix(),
            DOCUMENT_DETAILS="false",
        )
        environment.pop("PUB_MARKDOWN_TOC_OUTPUT_CACHE_DIR", None)
        result = subprocess.run(
            [BASH, self.script.as_posix(), "-1", (self.root / page).as_posix(), "ja", "", "", exclude_basedir],
            env=environment, capture_output=True, encoding="utf-8", timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return [line.split(" <br/>")[0].strip() for line in result.stdout.splitlines() if "📁" in line]

    def render(self, page):
        if page == "top":
            self.assertEqual(self.toc("docs/README.md", "true"), [
                "- 📁 [calc](calc/index.md)",
                "- 📁 [detail](calc/detail/index.md)",
            ])
        else:
            self.assertEqual(self.toc("app/calc/docs/README.md", "false"), [
                "- 📁 [calc](index.md)",
                "- 📁 [detail](detail/index.md)",
            ])

    def test_top_page_first(self):
        self.render("top")
        self.render("calc")

    def test_calc_page_first(self):
        self.render("calc")
        self.render("top")


if __name__ == "__main__":
    unittest.main()

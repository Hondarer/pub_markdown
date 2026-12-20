#!/usr/bin/env python3
"""Pandoc 経路 (pub_markdown_core.sh) の mergeSubfolderDocs 展開規則を検証する。"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "livedocs/bin"))
from stage_livedocs import parse_merge_subfolder_docs

# Windows の subprocess は System32 を PATH より先に探すため、名前だけで起動すると
# WSL の bash.exe を選ぶことがある。PATH 上の bash (Git Bash など) を明示して使う。
# see: https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-createprocessw
BASH = shutil.which("bash") or "bash"

DOCSFW = Path(__file__).resolve().parents[1]
CORE_SCRIPT = DOCSFW / "bin_internal/pub_markdown_core.sh"


def extract_shell_helpers() -> str:
    """pub_markdown_core.sh からサブフォルダー解析関数群をそのまま切り出す。"""
    source = CORE_SCRIPT.read_text(encoding="utf-8")
    start = source.index("# mergeSubfolderDocs の path 部分で使用する環境変数を展開する関数")
    end = source.index("# 実パスを仮想パス (mdRoot 基準) に変換する関数")
    return source[start:end]


class MergeSubfolderDocsTest(unittest.TestCase):
    def _build_fixture(self, root: Path) -> str:
        # 名前順とは異なる順でディレクトリを作成する。
        for rel in (
            "app/zeta/docs",
            "app/calc.net/docs",
            "app/calc/docs",
            "app/alpha",  # docs/ がない app
            "app/.hidden/docs",
            "extra/custom-docs",
        ):
            (root / rel).mkdir(parents=True)
        return "*=app/*/docs custom=extra/custom-docs"

    def _run_pandoc_parse(self, workspace: Path, spec: str) -> list[tuple[str, str]]:
        helpers = extract_shell_helpers()
        driver = (
            "set -euo pipefail\n"
            f'workspaceFolder="{workspace.as_posix()}"\n'
            'mdRoot="docs"\n'
            f"{helpers}\n"
            "declare -a subfolder_paths=()\n"
            "declare -a subfolder_mdroot_paths=()\n"
            f'set_subfolder_paths "{spec}"\n'
            "detect_subfolder_docs\n"
            'for entry in "${subfolder_mdroot_paths[@]}"; do\n'
            '    printf "%s\\n" "$entry"\n'
            "done\n"
        )
        result = subprocess.run(
            [BASH, "-c", driver],
            text=True,
            encoding="utf-8",
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        parsed = []
        for line in result.stdout.splitlines():
            if "|" not in line:
                continue
            alias, _rel, abs_path = line.split("|", 2)
            parsed.append((alias, Path(abs_path).resolve().as_posix()))
        return parsed

    def test_pandoc_and_mkdocs_expand_identically(self) -> None:
        with tempfile.TemporaryDirectory(prefix="docsfw merge ") as temp:
            root = Path(temp).resolve()
            spec = self._build_fixture(root)

            pandoc_entries = self._run_pandoc_parse(root, spec)
            mkdocs_entries = [
                (alias, Path(abs_path).resolve().as_posix())
                for alias, abs_path in parse_merge_subfolder_docs(spec, str(root))
            ]

            expected = [
                ("calc", (root / "app/calc/docs").as_posix()),
                ("calc.net", (root / "app/calc.net/docs").as_posix()),
                ("zeta", (root / "app/zeta/docs").as_posix()),
                ("custom", (root / "extra/custom-docs").as_posix()),
            ]
            self.assertEqual(pandoc_entries, expected)
            self.assertEqual(mkdocs_entries, expected)


if __name__ == "__main__":
    unittest.main()

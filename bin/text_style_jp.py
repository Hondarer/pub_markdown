#!/usr/bin/env python3
"""Japanese text styling CLI for Markdown and source comments."""

import contextlib
import io
import os
import sys
import tempfile
from typing import List, Optional, Sequence, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bin_internal"))

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

import text_style_jp_engine
from text_style_jp_engine import (
    DiagnosticCollector,
    Finding,
    _drop_inverse_replace_pairs,
    _loads_jsonc,
    _record_step_changes,
    record_unattributed_line_changes,
    apply_ms_style,
    style_prose,
    style_text,
    validate_text,
)
from text_style_jp_frontends import (
    apply_table_caption_position,
    detect_mode_from_path,
    style_by_mode,
    style_markdown,
    style_source_comments,
)


def _reset_dictionaries_for_test() -> None:
    text_style_jp_engine._dict_loaded = False
    text_style_jp_engine._no_space_words.clear()
    text_style_jp_engine._replace_pairs.clear()
    text_style_jp_engine._add_space_pairs.clear()
    text_style_jp_engine._replace_sources.clear()
    text_style_jp_engine._add_space_sources.clear()
    text_style_jp_engine._no_space_set.clear()


def run_tests() -> bool:
    engine_test_cases: List[Tuple[str, str]] = [
        ("ＮＯＴＥ", "NOTE"),
        ("１２３ＡＢＣ", "123ABC"),
        ("ｶﾀｶﾅ", "カタカナ"),
        ("ｶﾞｷﾞｸﾞ", "ガギグ"),
        ("第3章", "第 3 章"),
        ("Windows10を起動", "Windows10 を起動"),
        ("ABCあいう", "ABC あいう"),
        ("ボタンをクリックして 、閉じます 。", "ボタンをクリックして、閉じます。"),
        ("フォント :", "フォント:"),
        ("送信者 1 : 受信者 1", "送信者 1 : 受信者 1"),
        ("path, ...", "path, ..."),
        ("文末 .", "文末."),
        ("警告 !", "警告!"),
        ("変数 ?= 値", "変数 ?= 値"),
        ("戻り値 == 0", "戻り値 == 0"),
        ("戻り値 != 0", "戻り値 != 0"),
        ("列 A ( タイトル )", "列 A (タイトル)"),
        ("[ 新規 ] をクリック", "[新規] をクリック"),
        # 対を成さない、または連続する ASCII の角括弧と波括弧は記号そのものとして扱う
        ("ESC [ 1 ~ を分類する。", "ESC [ 1 ~ を分類する。"),
        ("({{ と }} が 1 文字の波括弧になる)", "({{ と }} が 1 文字の波括弧になる)"),
        ("対を成さない } を含む書式と、{ で終わる書式。", "対を成さない } を含む書式と、{ で終わる書式。"),
        # 語頭の ! は否定演算子であり、前後の空白を調整しない
        ("これは !(A && B) の形。", "これは !(A && B) の形。"),
        ("すごい !", "すごい!"),
        # 続けて書かれたコロンはスコープ解決演算子として扱う
        ("STL が :: 修飾で呼ぶ。", "STL が :: 修飾で呼ぶ。"),
        # インライン コード同士をつなぐハイフンの前後に空白を入れない
        ("範囲 `0`-`124` の外。", "範囲 `0`-`124` の外。"),
        ("「 test 」と入力", "「test」と入力"),
        ("45 °", "45°"),
        ("50 %", "50%"),
        ("10 mm", "10mm"),
        ("ビルド ・ テスト", "ビルド・テスト"),
        ("保存しますか?Excelを使用", "保存しますか? Excel を使用"),
        # fullwidth-bang: 全角 `？！` → 半角
        ("本当ですか？", "本当ですか?"),
        ("すごい！", "すごい!"),
        # fullwidth-bang + space-after-punctuation: 半角化後に日本語が続く場合はスペース挿入
        ("できますか？はい", "できますか? はい"),
        ("できますか?はい", "できますか? はい"),
        ("すごい！本当", "すごい! 本当"),
        ("保存しますか？Excel", "保存しますか? Excel"),
        # space-after-punctuation: 開き括弧の前にもスペースを挿入する
        ("コメント内容行か？（* で始まる行）", "コメント内容行か? (* で始まる行)"),
        ("すごい！(本当)", "すごい! (本当)"),
        # space-after-punctuation: 全角句読点・閉じ括弧が続く場合はスペースなし
        ("質問？」と言った", "質問?」と言った"),
        ("えっ？。そうか", "えっ?。そうか"),
        ("10/13(ページ)", "10/13 (ページ)"),
        ("hoge()", "hoge()"),
        ("hoge(fuga)", "hoge(fuga)"),
        ("hoge(説明)", "hoge (説明)"),
        ("hoge(key:value)", "hoge (key:value)"),
        ("hoge(説明:値)", "hoge (説明:値)"),
        ("hoge (説明)", "hoge (説明)"),
        ("GNU Make(スキルガイド)", "GNU Make (スキルガイド)"),
        ("Markdown(GFM)仕様", "Markdown (GFM) 仕様"),
        # 前後を空白で挟んだ ? ! . は記号そのものを指すため、前のスペースを保持する
        ("- ! で始まる否定パターン", "- ! で始まる否定パターン"),
        ("番号付きリスト (数字 + . + 空白)", "番号付きリスト (数字 + . + 空白)"),
        ("該当するか ? を確認する", "該当するか ? を確認する"),
        # 直後が ASCII の識別子で始まるコロンはトークンの一部を指すため、前のスペースを保持する
        ("行全体が :key--> の形式", "行全体が :key--> の形式"),
        ("見出しは :caption を使う", "見出しは :caption を使う"),
    ]

    markdown_test_cases: List[Tuple[str, str]] = [
        ("```\nA\u00A0B\n```", "```\nA B\n```"),
        ("詳しくは https://example.com/日本語abc を参照", "詳しくは https://example.com/日本語abc を参照"),
        ("https://example.com/abc日本語終端", "https://example.com/abc日本語終端"),
        ("[テキスト](https://example.com/日本語パス)", "[テキスト](https://example.com/日本語パス)"),
        ("参照先 https://example.com/doc。次の章", "参照先 https://example.com/doc。次の章"),
        # リンク先は整形せず、リンク テキストとタイトルは整形する
        ("x [a](#注入-pre-assert手順) y", "x [a](#注入-pre-assert手順) y"),
        ("[b](./foo-bar手順.md)", "[b](./foo-bar手順.md)"),
        ("[r]: ./foo-bar手順.md", "[r]: ./foo-bar手順.md"),
        ("![構成図](images/構成abc図.png)", "![構成図](images/構成abc図.png)"),
        ("[第3章](<./第3章 概要.md>)", "[第 3 章](<./第3章 概要.md>)"),
        ('[手順](./foo-bar手順.md "第3章")', '[手順](./foo-bar手順.md "第 3 章")'),
        # URL の保護がリンク先の ) を越えて後続の文字列を取り込まない
        ("[公式](https://example.com/)から取得", "[公式](https://example.com/) から取得"),
        ("[a](https://example.com/a)、[第2版](https://example.com/b)", "[a](https://example.com/a)、[第 2 版](https://example.com/b)"),
        ("ビルド・テスト", "ビルド・テスト"),
        ("ブル", "ブルー"),
        ("(ブル)", "(ブルー)"),
        ("ブル。", "ブルー。"),
        ("サーバ", "サーバー"),
        ("サーバー", "サーバー"),
        ("カテゴリー", "カテゴリ"),
        ("カテゴリ", "カテゴリ"),
        ("カテゴリー一覧", "カテゴリ一覧"),
        ("メモリーを確保", "メモリを確保"),
        ("プロパティーを取得", "プロパティを取得"),
        ("ライブラリーの依存", "ライブラリの依存"),
        ("サブ モジュール", "サブモジュール"),
        ("ワークス ペース", "ワークスペース"),
        ("サブ ディレクトリ", "サブディレクトリ"),
        ("クロス プラットフォーム", "クロスプラットフォーム"),
        ("パラグラフライティング", "パラグラフ ライティング"),
        ("パラグラ フライティング", "パラグラフ ライティング"),
        ("パラ グラフライ ティング", "パラグラフ ライティング"),
        ("パラグラフ ライティング", "パラグラフ ライティング"),
        # replace の見出し語は no_space 保護から外れるため、分割後も表記が統一される
        ("チャンネルポインタ", "チャネル ポインター"),
        ("カスタムマッチャ", "カスタム マッチャー"),
        # replace の見出し語でない no_space 語は従来どおり保護される
        ("マルチチャンネル", "マルチチャンネル"),
        # スペース挿入誤記の連結は replace の見出し語側で復元される
        ("チャン ネル", "チャネル"),
        ("`カテゴリー` を使う", "`カテゴリー` を使う"),
        ("https://example.com/カテゴリー", "https://example.com/カテゴリー"),
        ("トラブル", "トラブル"),
        ("ケーブル", "ケーブル"),
        ("テーブル", "テーブル"),
        ("トラブルシューティング", "トラブルシューティング"),
        ("トラブルシューティングツール", "トラブルシューティング ツール"),
        ("トラブルシューティングパフォーマンスカウンタ", "トラブルシューティング パフォーマンス カウンター"),
        ("トラブルシューティングパフォーマンスカウンター", "トラブルシューティング パフォーマンス カウンター"),
        ("トラブルシューター", "トラブル シューター"),
        ("インライン", "インライン"),
        ("インラインコード", "インライン コード"),
        ("メールサーバ", "メール サーバー"),
        ("メールサーバー", "メール サーバー"),
        ("ファイルサーバ", "ファイル サーバー"),
        ("リソースプロバイダ", "リソース プロバイダー"),
        ("ソースコードコメント", "ソース コード コメント"),
        ("スライドショ", "スライド ショー"),
        ("メールフロ", "メール フロー"),
        ("データフロ", "データフロー"),
        ("ファイルディスクリプタ", "ファイル記述子"),
        ("ファイルディスクリプター", "ファイル記述子"),
        ("フィルタ", "フィルター"),
        ("フィルタリング", "フィルタリング"),
        ("モニタ", "モニター"),
        ("モニタリング", "モニタリング"),
        ("Pre-Assert手順", "Pre-Assert手順"),
        ("Pre-Assert確認", "Pre-Assert確認"),
        ("Pre-Assert確認_正常系", "Pre-Assert確認_正常系"),
        ("Pre-Assert確認_異常系", "Pre-Assert確認_異常系"),
        ("[Pre-Assert手順]", "[Pre-Assert手順]"),
        ("[Pre-Assert確認]", "[Pre-Assert確認]"),
        ("[Pre-Assert確認_正常系]", "[Pre-Assert確認_正常系]"),
        ("[Pre-Assert確認_異常系]", "[Pre-Assert確認_異常系]"),
        ("行1\n行2", "行 1  \n行 2"),
        ("行1   \n行2", "行 1  \n行 2"),
        ("行1\t \n行2", "行 1  \n行 2"),
        ("行1  \n", "行 1\n"),
        ("行1  \n\n行2", "行 1\n\n行 2"),
        ("出力フィルタを使用する", "出力フィルターを使用する"),
        ("**LTO (`-flto`, Release ビルド)**:", "**LTO (`-flto`, Release ビルド)**:"),
        ("`cmd`, `arg`", "`cmd`, `arg`"),
        ("単語, 単語", "単語, 単語"),
        ("先頭の ./ は中間一致を防くために明示したほうがベターです。", "先頭の ./ は中間一致を防くために明示したほうがベターです。"),
        ("全角コロン：サンプル", "全角コロン: サンプル"),
        (
            "旧コードの「戻り値 != 0」なら失敗です。",
            "旧コードの「戻り値 != 0」なら失敗です。",
        ),
        (
            "旧コードの「戻り値 == 0」なら成功です。",
            "旧コードの「戻り値 == 0」なら成功です。",
        ),
        # fullwidth-bang: コード ブロック内は変換しない
        ("```\n？！\n```", "```\n？！\n```"),
        ("## @brief { brief description }", "## @brief { brief description }"),
        (
            "## @param[<dir>] <parameter-name> { parameter description }",
            "## @param[<dir>] <parameter-name> { parameter description }",
        ),
        ("## @f[ ~ @f], @f$ ~ @f$", "## @f[ ~ @f], @f$ ~ @f$"),
        (
            "## @exception <exception-object> { exception description }",
            "## @exception <exception-object> { exception description }",
        ),
        ("## @tparam <template-parameter-name> { description }", "## @tparam <template-parameter-name> { description }"),
        ("## @par [(paragraph title)] { paragraph }", "## @par [(paragraph title)] { paragraph }"),
        ("- item\n  detail", "- item  \n  detail"),
        ("- item  \n  detail", "- item  \n  detail"),
        ("- item\n  - child", "- item\n    - child"),
        ("説明文\n- item", "説明文\n\n- item"),
        ("説明文:\n- item", "説明文:\n\n- item"),
        ("説明文\n\n- item", "説明文\n\n- item"),
        ("### 非侵襲的\n- テスト対象の C コードを一切変更する必要がない", "### 非侵襲的\n\n- テスト対象の C コードを一切変更する必要がない"),
        ("1. item\n   detail", "1. item  \n   detail"),
        ("1. item  \n   detail", "1. item  \n   detail"),
        ("1. item\n   1. child", "1. item\n    1. child"),
        # list-indent: 2 スペース子 → 4 スペースへ
        ("- a\n  - b", "- a\n    - b"),
        # list-indent: 多段ネスト (2 → 4、4 → 8)
        ("- a\n  - b\n    - c", "- a\n    - b\n        - c"),
        # list-indent: 順序付きと記号の混在
        ("1. a\n   - b", "1. a\n    - b"),
        # list-indent: 継続テキスト行も delta で追従 (trailing-space は後段パスが付与)
        ("- a\n  - b\n    cont", "- a\n    - b  \n      cont"),
        # list-indent: 継続テキスト行はマーカー後の本文開始位置まで字下げする
        ("- a\n  1. b\n    cont", "- a\n    1. b  \n       cont"),
        # list-indent: 配下フェンス コード ブロックも delta で追従
        # _insert_blank_around_fences がフェンス直前に空行を挿入する
        ("- a\n  - b\n    ```c\n    x\n    ```", "- a\n    - b\n\n      ```c\n      x\n      ```"),
        # list-indent: すでに 4 スペースのネストは変更しない
        ("- a\n    - b", "- a\n    - b"),
        # list-indent: トップレベル (depth-0) の字下げは変更しない
        (" * - item", " - - item"),
        # list-indent: 同階層の連続リスト (ネストなし) は変更しない
        ("- a\n- b\n- c", "- a\n- b\n- c"),
        # unordered-list-marker: 記号リストは - に統一する
        ("* item", "- item"),
        ("+ item", "- item"),
        ("    * nested", "    - nested"),
        ("+ [] task", "- [ ] task"),
        ("1. item", "1. item"),
        ("```\n* item\n+ item\n```", "```\n* item\n+ item\n```"),
        ("- [] task", "- [ ] task"),
        ("- [ ] task", "- [ ] task"),
        ("- [x] task", "- [x] task"),
        ("1. [] task", "1. [ ] task"),
        ("1. [ ] task", "1. [ ] task"),
        ("1. [X] task", "1. [X] task"),
        ("`init`・`clone`・`commit`・`log`", "`init`・`clone`・`commit`・`log`"),
        ("`init` ・`clone` ・`commit` ・`log`", "`init`・`clone`・`commit`・`log`"),
        (
            "1:1 (ユニキャスト) 通信では送信者 1 : 受信者 1 の構成となります。",
            "1:1 (ユニキャスト) 通信では送信者 1 : 受信者 1 の構成となります。",
        ),
        (
            "世代管理は `path`, `path.1`, `path.2`, ... の形式です。",
            "世代管理は `path`, `path.1`, `path.2`, ... の形式です。",
        ),
        (
            "- [GNU Make(スキルガイド)](../04-build-system/gnu-make.md)",
            "- [GNU Make (スキル ガイド)](../04-build-system/gnu-make.md)",
        ),
        (
            "- [GNU Make(スキル ガイド)](../04-build-system/gnu-make.md)",
            "- [GNU Make (スキル ガイド)](../04-build-system/gnu-make.md)",
        ),
        (
            "資料 [共有用_資料名_バージョン.pptx](url)",
            "資料 [共有用_資料名_バージョン.pptx](url)",
        ),
        (
            "- [GitHub Flavored Markdown(GFM)仕様]",
            "- [GitHub Flavored Markdown (GFM) 仕様]",
        ),
        (
            "- [第 2 章 Git の基本](https://git-scm.com/book/ja/v2/Git-の基本-Git-リポジトリの取得) - `init`・`clone`・`commit`・`log`",
            "- [第 2 章 Git の基本](https://git-scm.com/book/ja/v2/Git-の基本-Git-リポジトリの取得) - `init`・`clone`・`commit`・`log`",
        ),
        ("> 引用\n> 続き", "> 引用\n> 続き"),
        ("> 引用  \n> 続き", "> 引用  \n> 続き"),
        ("> [!NOTE]\n> 補足情報です。", "> [!NOTE]\n> 補足情報です。"),
        (
            "> 補足：同梱 `dot.exe` は PlantUML 用です。",
            "> 補足: 同梱 `dot.exe` は PlantUML 用です。",
        ),
        (
            "> [!TIP]\n> 通常はプロジェクトルートで `make with-cov` を行います。",
            "> [!TIP]\n> 通常はプロジェクト ルートで `make with-cov` を行います。",
        ),
        (
            "> [!IMPORTANT]\n> 本フレームワークでは `cov-build` が必要な場合に、`make` 内部で自動的に `cov-build` を経由します。\n> `make` コマンドそのものには `cov-build` は不要です。",
            "> [!IMPORTANT]\n> 本フレームワークでは `cov-build` が必要な場合に、`make` 内部で自動的に `cov-build` を経由します。\n> `make` コマンドそのものには `cov-build` は不要です。",
        ),
        ("> [!WARNING]\n> 注意が必要です。", "> [!WARNING]\n> 注意が必要です。"),
        ("> [!CAUTION]\n> 危険な操作です。", "> [!CAUTION]\n> 危険な操作です。"),
        ("> [!TODO]\n> 未対応タイプです。", "> [!TODO]\n> 未対応タイプです。"),
        ("> ```c\n> int left;  int right;\n> ```", "> ```c\n> int left;  int right;\n> ```"),
        ("> ~~~text\n> left  right\n> ~~~", "> ~~~text\n> left  right\n> ~~~"),
        ("> > ```c\n> > int left;  int right;\n> > ```", "> > ```c\n> > int left;  int right;\n> > ```"),
        ("> ```c\n> // 第3章\n> ```", "> ```c\n> // 第 3 章\n> ```"),
        ("> ```text\n> left  right\n> ```\n本文  続き", "> ```text\n> left  right\n> ```\n本文 続き"),
        ("```\ncode  \n```\n本文", "```\ncode  \n```\n\n本文"),
        ("**変更前:**\n```python\ncode\n```", "**変更前:**\n\n```python\ncode\n```"),
        ("**変更前 (makefile):**\n```makefile\ncode\n```", "**変更前 (makefile):**\n\n```makefile\ncode\n```"),
        ("**変更前:**\n\n```python\ncode\n```", "**変更前:**\n\n```python\ncode\n```"),
        ("**変更前**:\n```makefile\ncode\n```", "**変更前**:\n\n```makefile\ncode\n```"),
        ("1. **変更前:**\n```python\ncode\n```", "1. **変更前:**\n\n```python\ncode\n```"),
        ("  **変更前:**\n```python\ncode\n```", "  **変更前:**\n\n```python\ncode\n```"),
        ("`(タイトル)`", "`(タイトル)`"),
        ("` ```text `", "` ```text `"),
        ("`<cplat/base/shared_lib_lifecycle.h>` :", "`<cplat/base/shared_lib_lifecycle.h>` :"),
        (" *  - `<cplat/base/shared_lib_lifecycle.h>` :", " - - `<cplat/base/shared_lib_lifecycle.h>` :"),
        ("`1`=あり", "`1`=あり"),
        ("`0`=なし", "`0`=なし"),
        ("`FLAG`==1", "`FLAG`==1"),
        ("`value`!=0", "`value`!=0"),
        ("`x`<=10", "`x`<=10"),
        ("`y`>=1", "`y`>=1"),
        ("`1` =あり", "`1` =あり"),
        ("`ref`/`out`", "`ref`/`out`"),
        ("`ref` / `out`", "`ref` / `out`"),
        ("`ref` /`out`", "`ref` / `out`"),
        ("`ref`/ `out`", "`ref` / `out`"),
        (
            "| `headings` | 3 | `<h1>`〜`<h3>` のテキスト |",
            "| `headings` | 3 | `<h1>`〜`<h3>` のテキスト |",
        ),
        (
            "| `headings` | 3 | `<h1>` 〜`<h3>` のテキスト |",
            "| `headings` | 3 | `<h1>` 〜 `<h3>` のテキスト |",
        ),
        (
            "| `headings` | 3 | `<h1>`〜 `<h3>` のテキスト |",
            "| `headings` | 3 | `<h1>` 〜 `<h3>` のテキスト |",
        ),
        (
            "| `headings` | 3 | `<h1>` 〜 `<h3>` のテキスト |",
            "| `headings` | 3 | `<h1>` 〜 `<h3>` のテキスト |",
        ),
        (
            "2. Windows の **既知パスの走査** (旧来互換):`c:\\*\\graphviz*\\bin\\dot.exe`",
            "2. Windows の **既知パスの走査** (旧来互換): `c:\\*\\graphviz*\\bin\\dot.exe`",
        ),
        (
            "表の前に、`Table:` を記載して表のキャプションを指定する。",
            "表の前に、`Table:` を記載して表のキャプションを指定する。",
        ),
        (
            "この時点で $(CFLAGS) が展開される。",
            "この時点で $(CFLAGS) が展開される。",
        ),
        (
            "重い関数や $(shell date) の結果を使う。",
            "重い関数や $(shell date) の結果を使う。",
        ),
        ("`sscanf` / `vsscanf`: `0`", "`sscanf` / `vsscanf`: `0`"),
        ("`sscanf` / `vsscanf`:`0`", "`sscanf` / `vsscanf`: `0`"),
        ("`void`: `Return()`", "`void`: `Return()`"),
        ("`void` : `Return()`", "`void` : `Return()`"),
        (
            "Linux Kernel は**Sphinx**をドキュメンテーションの中核として採用し、reStructuredText 形式で`make htmldocs` または`make pdfdocs` によって生成する。",
            "Linux Kernel は **Sphinx** をドキュメンテーションの中核として採用し、reStructuredText 形式で `make htmldocs` または `make pdfdocs` によって生成する。",
        ),
        ("`makechild.mk`(親階層から継承)", "`makechild.mk` (親階層から継承)"),
        ("`foo`(bar)", "`foo` (bar)"),
        ("`foo`()", "`foo` ()"),
        ("`foo` (already)", "`foo` (already)"),
        ("foo()", "foo()"),
        ("`foo()`", "`foo()`"),
        (
            "利用側に `onLoad()` / `onUnload()` の実装を要求します。",
            "利用側に `onLoad()` / `onUnload()` の実装を要求します。",
        ),
        ("- item1\n- item2", "- item1\n- item2"),
        ("* item1\n* item2", "- item1\n- item2"),
        ("1. item1\n2. item2", "1. item1\n2. item2"),
        ("- item\n\n本文", "- item\n\n本文"),
        ("| A | B |\n| C | D |", "| A | B |\n| C | D |"),
        ("| :--: | :-- | --: |", "| :--: | :-- | --: |"),
        ("| 第3章 |", "| 第 3 章 |"),
        ("|---|---|\n| C | D |", "|---|---|\n| C | D |"),
        (
            "Table: Markdown grid tables による表\n"
            "\n"
            "+-----+-----------+\n"
            "|     | L2 and L3 |\n"
            "| L1  +-----+-----+\n"
            "|     | L2  | L3  |\n"
            "+=====+=====+=====+\n"
            "|     | BBB | CCC |\n"
            "| AAA +-----+-----+\n"
            "|     |   DDDDD   |\n"
            "+-----+-----+-----+\n"
            "|           | FFF |\n"
            "|   EEEEE   +-----+\n"
            "|           | GGG |\n"
            "+-----------+-----+",
            "Table: Markdown grid tables による表\n"
            "\n"
            "+-----+-----------+\n"
            "|     | L2 and L3 |\n"
            "| L1  +-----+-----+\n"
            "|     | L2  | L3  |\n"
            "+=====+=====+=====+\n"
            "|     | BBB | CCC |\n"
            "| AAA +-----+-----+\n"
            "|     |   DDDDD   |\n"
            "+-----+-----+-----+\n"
            "|           | FFF |\n"
            "|   EEEEE   +-----+\n"
            "|           | GGG |\n"
            "+-----------+-----+",
        ),
        ("1. first\n   continuation\n2. second", "1. first  \n   continuation\n2. second"),
        ("- item\n  detail\n- next", "- item  \n  detail\n- next"),
        ("paragraph\n# heading", "paragraph\n# heading"),
        # 見出し直後に非空行が続く場合は空行を挿入し、末尾スペースを付けない
        ("## タイトル\n本文", "## タイトル\n\n本文"),
        ("## タイトル\n\n本文", "## タイトル\n\n本文"),
        ("# A\n## B", "# A\n\n## B"),
        ("```\n## h\n本文\n```", "```\n## h\n本文\n```"),
        ("## 1. 段落の説明", "## 段落の説明"),
        ("## 1 段落の説明", "## 段落の説明"),
        ("## 1.2 段落の説明", "## 段落の説明"),
        ("## 1.2. 段落の説明", "## 段落の説明"),
        ("## (1) 段落の説明", "## 段落の説明"),
        ("### 2回以上の制限", "### 2 回以上の制限"),
        ("### 2 回以上の制限", "### 2 回以上の制限"),
        ("#### 1 階層下まで指定", "#### 1 階層下まで指定"),
        ("#### 2 階層下まで指定", "#### 2 階層下まで指定"),
        ("# 1. タイトル", "# タイトル"),
        ("# (1) タイトル", "# タイトル"),
        ("###### 1.2.3. タイトル", "###### タイトル"),
        ("###### (1.2.3) タイトル", "###### タイトル"),
        ("1. 段落の説明", "1. 段落の説明"),
        ("```\n## 1. コード\n```", "```\n## 1. コード\n```"),
        ("---\nname: foo\n---\n## 1. タイトル", "---\nname: foo\n---\n## タイトル"),
        ("   cont1\n   cont2", "   cont1  \n   cont2"),
        ("変更に", "変更に"),
        ("更に詳しく", "さらに詳しく"),
        ("また更に", "またさらに"),
        ("変更に加えて更に", "変更に加えてさらに"),
        ("ライフサイクル", "ライフサイクル"),
        ("ライフ サイクル", "ライフサイクル"),
        ("# AIフレンドリー", "# AI フレンドリー"),
        ("- AIフレンドリー", "- AI フレンドリー"),
        ("AI フレンド リー", "AI フレンドリー"),
        ("**強調**（補足）", "**強調** (補足)"),
        ("**強調**(補足)", "**強調** (補足)"),
        ("これは**動作設定**を与える。", "これは **動作設定** を与える。"),
        (
            "`ON_CALL(mock, メソッド(引数マッチャ))...` は、具体的な **期待** (Expect) ではなく、「もし呼ばれたらこう振る舞う」という**動作設定**を与える。",
            "`ON_CALL(mock, メソッド(引数マッチャ))...` は、具体的な **期待** (Expect) ではなく、「もし呼ばれたらこう振る舞う」という **動作設定** を与える。",
        ),
        ("**固定エージェント**（物理マシン・固定 VM）を対象に", "**固定エージェント** (物理マシン・固定 VM) を対象に"),
        ("LD_PRELOAD に追加するライブラリの絶対パス **(Linux のみ)**", "LD_PRELOAD に追加するライブラリの絶対パス **(Linux のみ)**"),
        ("**リンク補完の配置先：**\n`/INCLUDE` pragma は `mock_cplat.h` ヘッダーに記述します。", "**リンク補完の配置先:**\n\n`/INCLUDE` pragma は `mock_cplat.h` ヘッダーに記述します。"),
        ("**全角コロン：**\n本文", "**全角コロン:**\n\n本文"),
        ("○(RECEIVER → SENDER)", "○ (RECEIVER → SENDER)"),
        ("○(双方向)", "○ (双方向)"),
        ("✅(複数 path からの重複排除)", "✅ (複数 path からの重複排除)"),
        (
            "「(a)+(b) を排除しつつ数千ロックを扱う」を 1 対 1 の OS プリミティブ割り当てで実現すると、",
            "「(a)+(b) を排除しつつ数千ロックを扱う」を 1 対 1 の OS プリミティブ割り当てで実現すると、",
        ),
        ("a+(b) を計算する", "a+(b) を計算する"),
        ("O(1)", "O(1)"),
        ("O(log n)", "O(log n)"),
        ("O(V+E)", "O(V+E)"),
        ("リオーダーバッファ", "リオーダー バッファー"),
        ("リオーダーバッファー", "リオーダー バッファー"),
        ("リオーダバッファ", "リオーダー バッファー"),
        ("リオーダバッファー", "リオーダー バッファー"),
        ("リオーダーバッファタイムアウト", "リオーダー バッファー タイムアウト"),
        ("リオーダーバッファータイムアウト", "リオーダー バッファー タイムアウト"),
        ("リオーダバッファタイムアウト", "リオーダー バッファー タイムアウト"),
        ("リオーダバッファータイムアウト", "リオーダー バッファー タイムアウト"),
        ("シグナルハンドラ", "シグナル ハンドラー"),
        ("シグナル ハンドラ", "シグナル ハンドラー"),
        ("フィルタファイル", "フィルター ファイル"),
        ("フィルタ ファイル", "フィルター ファイル"),
        ("フィルターファイル", "フィルター ファイル"),
        ("フィルタルール", "フィルター ルール"),
        ("フィルタ ルール", "フィルター ルール"),
        ("フィルタールール", "フィルター ルール"),
        ("フィルタ・セッション", "フィルター・セッション"),
        ("フィル タ・セッション", "フィルター・セッション"),
        ("接続元アドレス フィルタ", "接続元アドレス フィルター"),
        ("接続元アドレス フィル タ", "接続元アドレス フィルター"),
        ("セキュリティー", "セキュリティ"),
        ("セキュリティー設定", "セキュリティ設定"),
        ("文書のセキュリティー チェック", "文書のセキュリティ チェック"),
        ("送信元ポート フィル タ", "送信元ポート フィルター"),
        ("Lua フィル タ", "Lua フィルター"),
        ('# makefile の変数代入 "= と :=" の違い', '# makefile の変数代入 "= と :=" の違い'),
        ("## +=（追記）の挙動", "## += (追記) の挙動"),
        ("## ?=（条件付き代入）", "## ?= (条件付き代入)"),
        ("##?=(条件付き代入)", "## ?= (条件付き代入)"),
        ("- **トランスポート**: UDP/IPv4（unicast / multicast / broadcast / unicast_bidir）または TCP/IPv4（tcp / tcp_bidir）", "- **トランスポート**: UDP/IPv4 (unicast / multicast / broadcast / unicast_bidir) または TCP/IPv4 (tcp / tcp_bidir)"),
        ("**bold**(ascii)", "**bold**(ascii)"),
        ("ジョブ（スクリプト記述）サンプル", "ジョブ (スクリプト記述) サンプル"),
        ("フリースタイル ジョブ（スクリプト記述）サンプル", "フリースタイル ジョブ (スクリプト記述) サンプル"),
        # YAML frontmatter
        ("---\nname: foo\n---\n本文", "---\nname: foo\n---\n本文"),
        ("---\ndescription: |\n  line1\n  line2\n---", "---\ndescription: |\n  line1\n  line2\n---"),
        ("---\ntitle: 第3章\n---\n# heading", "---\ntitle: 第 3 章\n---\n# heading"),
        ("---\nname: foo\n---\n行1\n行2", "---\nname: foo\n---\n行 1  \n行 2"),
        (
            "<!--ja:-->\n# トップレベルの index\n<!--:ja-->\n<!--en:\n# index of top level\n:en-->",
            "<!--ja:-->\n# トップレベルの index\n<!--:ja-->\n<!--en:\n# index of top level\n:en-->",
        ),
        (
            "<!--\n## C4\n\n```{.mermaid caption=\"C4 のサンプル\"}\nC4Context\n    title C4 Context のサンプル\n    Person(user, \"利用者\")\n    System(pub, \"pub_markdown\", \"Markdown を発行する\")\n    Rel(user, pub, \"Markdown を発行\")\n```\n\n-->",
            "<!--\n## C4\n\n```{.mermaid caption=\"C4 のサンプル\"}\nC4Context\n    title C4 Context のサンプル\n    Person(user, \"利用者\")\n    System(pub, \"pub_markdown\", \"Markdown を発行する\")\n    Rel(user, pub, \"Markdown を発行\")\n```\n\n-->",
        ),
        # 見出し行のインライン コード除去
        ("## `cplat_tracer_create`", "## cplat_tracer_create"),
        ("### `#ifdef` / `#ifndef`", "### #ifdef / #ifndef"),
        ("# VS Code と `c_cpp_properties.json` の手順", "# VS Code と c_cpp_properties.json の手順"),
        ("#### `.vscode/.env.linux` / `.vscode/.env.windows`", "#### .vscode/.env.linux / .vscode/.env.windows"),
        ("## ``double`` backtick", "## double backtick"),
        ("通常文の `inline code` はそのまま", "通常文の `inline code` はそのまま"),
        ("```\n## `コードブロック内` はそのまま\n```", "```\n## `コードブロック内` はそのまま\n```"),
        ("例:\n```makefile\nLIBS += mock_calcbase mock_libc\n```", "例:\n\n```makefile\nLIBS += mock_calcbase mock_libc\n```"),
        (
            "例:\n```makefile\nLIBS += mock_calcbase mock_libc\n```\n補足",
            "例:\n\n```makefile\nLIBS += mock_calcbase mock_libc\n```\n\n補足",
        ),
        ("```makefile\nLIBS += mock_calcbase mock_libc\n```\n補足", "```makefile\nLIBS += mock_calcbase mock_libc\n```\n\n補足"),
        ("例:\n\n```makefile\nLIBS += mock_calcbase mock_libc\n```", "例:\n\n```makefile\nLIBS += mock_calcbase mock_libc\n```"),
        # コード ブロック内コメントのスタイリング
        ("```c\n// 第3章の例\nint x = 0;\n```", "```c\n// 第 3 章の例\nint x = 0;\n```"),
        ("```c\n/** @brief 第3章の例。 */\nint x;\n```", "```c\n/** @brief 第 3 章の例。 */\nint x;\n```"),
        ("```python\nx = 1  # 第3章\n```", "```python\nx = 1  # 第 3 章\n```"),
        ("```makefile\nLIBS += a # 第3章\n```", "```makefile\nLIBS += a # 第 3 章\n```"),
        ("```bash\necho test # 第3章\n```", "```bash\necho test # 第 3 章\n```"),
        ("```{.c}\n// 第3章\n```", "```{.c}\n// 第 3 章\n```"),
        # フェンス内では語彙の置換と分割を行わず、記号と空白の正規化だけを行う
        (
            "```c\n// メモリベースのサブフォルダーファイルと第3章\n```",
            "```c\n// メモリベースのサブフォルダーファイルと第 3 章\n```",
        ),
        # フェンス内でも no_space 語は全半角境界スペースの挿入から保護する
        (
            "```cpp\n// [Pre-Assert確認_正常系] - 呼び出されること。\n```",
            "```cpp\n// [Pre-Assert確認_正常系] - 呼び出されること。\n```",
        ),
        # HTML ブロックの行末に明示的改行 (半角スペース 2 つ) を付けない
        (
            "<ul>\n    <li><a href=\"x\">依存関係レポート</a></li>\n</ul>",
            "<ul>\n    <li><a href=\"x\">依存関係レポート</a></li>\n</ul>",
        ),
        ("本文のメモリベース", "本文のメモリ ベース"),
        # 語頭に ! を持つトークンは感嘆符として扱わない
        ("!include {filename} パターンをチェックする", "!include {filename} パターンをチェックする"),
        ("※ !dunder! 変換より先に実行する", "※ !dunder! 変換より先に実行する"),
        ("!linebreak! を改行に変換する", "!linebreak! を改行に変換する"),
        # カタカナ複合語: no_space 語が長い語の一部として拾われて誤分割しないこと
        ("スタイリング", "スタイリング"),
        ("クオート", "クオート"),
        ("リストアップ", "リストアップ"),
        ("アンマップ", "アンマップ"),
        ("サブアイテム", "サブアイテム"),
        ("ゼロコスト", "ゼロコスト"),
        ("再センタリングする", "再センタリングする"),
        # add_space 語を長いカタカナ語の先頭に当てて残りを孤立させない
        ("イベント フィルタリング", "イベント フィルタリング"),
        ("イベントフィルタリング", "イベント フィルタリング"),
        ("イベントフィルタ", "イベント フィルター"),
        ("メモリベース", "メモリ ベース"),
        ("フィールドフィルタ", "フィールド フィルター"),
        # 先頭に残る 2 文字の辞書外カタカナは語の一部とみなして分割しない
        ("パーミッション", "パーミッション"),
        ("シーシャープ", "シーシャープ"),
        ("プリプロセス", "プリプロセス"),
        ("プリプロセッシング", "プリプロセッシング"),
        # 末尾に残る 2 文字は独立した語とみなして分割する
        ("ソートキー", "ソート キー"),
        ("トップレベルキー", "トップレベル キー"),
        # 語の途中で分断された既存表記も、replace の見出し語へ再結合してから置換する
        ("エラーハンドリング", "エラー処理"),
        ("エラーハンド リング", "エラー処理"),
        ("エラー ハンド リング", "エラー処理"),
        # カタカナ列の一部だけが分断されている場合は、その部分列だけを結合する
        ("テキスト スタイ リング", "テキスト スタイリング"),
        ("テキスト スタイ リング ガイド", "テキスト スタイリング ガイド"),
        # 英語で 2 語の health check は、Microsoft の表記規則に準じて半角スペースで区切る
        ("ヘルスチェック", "ヘルス チェック"),
        ("ヘルスチェックスレッド", "ヘルス チェック スレッド"),
        # 英語で 1 語の lifetime は、隣接する辞書語の境界で分割しない
        ("ライフタイム満了", "ライフタイム満了"),
        ("ライフ タイム", "ライフタイム"),
        # 正しい複合語分割は維持する
        ("テストログ", "テスト ログ"),
        ("ファイルパス", "ファイル パス"),
        ("インラインコード", "インライン コード"),
        ("サブフォルダーファイル", "サブフォルダー ファイル"),
        ("トラブルシューティングパフォーマンス", "トラブルシューティング パフォーマンス"),
        # 非対応言語は不変
        ("```json\n// 第3章\n```", "```json\n// 第3章\n```"),
        # 言語なしは不変
        ("```\n// 第3章\n```", "```\n// 第3章\n```"),
        # コード本体・文字列リテラルは不変、コメントのみ整形
        ('```c\nconst char *s = "第3章"; // 第3章\n```', '```c\nconst char *s = "第3章"; // 第 3 章\n```'),
        (
            "```makefile\n# TEST_SRCS := $(WORKSPACE_DIR)/app/calc/prod/libsrc/calcbase/add.c  # NG\n```",
            "```makefile\n# TEST_SRCS := $(WORKSPACE_DIR)/app/calc/prod/libsrc/calcbase/add.c  # NG\n```",
        ),
        (
            "```c\n/**\n * @brief  関数の説明です。  ← 字下げレベルが一致していない\n */\n```",
            "```c\n/**\n * @brief  関数の説明です。  ← 字下げレベルが一致していない\n */\n```",
        ),
        (
            "```c\n#else /* !MACRO */\n#endif /* !COMPILER_GCC && !COMPILER_MSVC */\n```",
            "```c\n#else /* !MACRO */\n#endif /* !COMPILER_GCC && !COMPILER_MSVC */\n```",
        ),
        (
            "```c\n#else /* !COMPILER_GCC && !COMPILER_MSVC */\n```",
            "```c\n#else /* !COMPILER_GCC && !COMPILER_MSVC */\n```",
        ),
        (
            "```c\n#else /* ! MACRO */\n#endif /* ! COMPILER_GCC && ! COMPILER_MSVC */\n```",
            "```c\n#else /* !MACRO */\n#endif /* !COMPILER_GCC && !COMPILER_MSVC */\n```",
        ),
        (
            "```c\n#else /* ! COMPILER_GCC && ! COMPILER_MSVC */\n```",
            "```c\n#else /* !COMPILER_GCC && !COMPILER_MSVC */\n```",
        ),
    ]

    source_test_cases: List[Tuple[str, str, str]] = [
        # python: 三重引用符の本文はコメントではないため無変換
        (
            "python",
            'HEADER = b"""/* header */\n#if !defined(X) && !defined(Y)\n#define Z\n"""\n# 第3章の説明\n',
            'HEADER = b"""/* header */\n#if !defined(X) && !defined(Y)\n#define Z\n"""\n# 第 3 章の説明\n',
        ),
        # shell: ヒアドキュメント本文はコメントではないため無変換
        (
            "shell",
            "cat <<'EOT'\n  a { color: #333; text-decoration: none; }\n  # 第3章\nEOT\necho done # 第3章\n",
            "cat <<'EOT'\n  a { color: #333; text-decoration: none; }\n  # 第3章\nEOT\necho done # 第 3 章\n",
        ),
        # shell: <<- はタブ字下げされた終端ワードを許容する
        (
            "shell",
            "cat <<-EOT\n\t# 第3章\n\tEOT\n# 第3章\n",
            "cat <<-EOT\n\t# 第3章\n\tEOT\n# 第 3 章\n",
        ),
        # 語頭に ! を持つトークンはコメント内でも保護する
        (
            "shell",
            "# !dunder! を __ に変換し、!include を展開する\n",
            "# !dunder! を __ に変換し、!include を展開する\n",
        ),
        # 記号列 (否定文字クラス、Markdown リンク、XML タグ) の空白を変更しない
        (
            "python",
            "# [^ ] で括弧前がすでにスペースの場合はスキップする\n",
            "# [^ ] で括弧前がすでにスペースの場合はスキップする\n",
        ),
        (
            "python",
            "# Markdown リンク URL ](url) 内の __ を復元する\n",
            "# Markdown リンク URL ](url) 内の __ を復元する\n",
        ),
        (
            "python",
            "# ...<fldChar separate/></w:r>(\\s*)<w:r>... を検出する\n",
            "# ...<fldChar separate/></w:r>(\\s*)<w:r>... を検出する\n",
        ),
        # 引用符で囲まれた literal は、括弧前スペースも全半角境界スペースも挿入しない
        (
            "cpp",
            "x; // [状態] - パターン \"^(.+)=(.+)$\" をコンパイルしておく。\n",
            "x; // [状態] - パターン \"^(.+)=(.+)$\" をコンパイルしておく。\n",
        ),
        (
            "cpp",
            "x; // [手順] - \"[[:digit:]]+\" で \"あ123い\" を検索する。\n",
            "x; // [手順] - \"[[:digit:]]+\" で \"あ123い\" を検索する。\n",
        ),
        # 引用符の外は従来どおり整形する
        (
            "cpp",
            "x; // 設定を \"有効\" にする。第3章\n",
            "x; // 設定を \"有効\" にする。第 3 章\n",
        ),
        (
            "c",
            "const char *label = \"A\u00A0B\"; // 第3章の説明\n",
            "const char *label = \"A B\"; // 第 3 章の説明\n",
        ),
        (
            "c",
            "/** @brief 第3章の説明。 */\nint main(void);\n",
            "/** @brief 第 3 章の説明。 */\nint main(void);\n",
        ),
        (
            "c",
            "/**\n *  @param[in]      a 第3章の入力。\n *  @code{.c}\n *  printf(\"第3章\\n\");\n *  @endcode\n */\n",
            "/**\n *  @param[in]      a 第 3 章の入力。\n *  @code{.c}\n *  printf(\"第3章\\n\");\n *  @endcode\n */\n",
        ),
        (
            "c",
            "int value = 0; // 第3章の値\n",
            "int value = 0; // 第 3 章の値\n",
        ),
        (
            "c",
            "/** `(タイトル)` */\n",
            "/** `(タイトル)` */\n",
        ),
        (
            "c",
            "/** `<cplat/base/shared_lib_lifecycle.h>` : */\n",
            "/** `<cplat/base/shared_lib_lifecycle.h>` : */\n",
        ),
        (
            "c",
            "#else  /* !(__GLIBC__ && _GNU_SOURCE) */\n",
            "#else  /* !(__GLIBC__ && _GNU_SOURCE) */\n",
        ),
        (
            "c",
            " *  - @ref cplat_hashtable_delete_rec :\n",
            " *  - @ref cplat_hashtable_delete_rec :\n",
        ),
        (
            "c",
            "// [手順] - ESC [ 1 ~ を分類する。\n",
            "// [手順] - ESC [ 1 ~ を分類する。\n",
        ),
        (
            "c",
            "/** @retval          0以外 第3章の失敗。 */\n",
            "/** @retval          0以外 第 3 章の失敗。 */\n",
        ),
        (
            "c",
            "/** @retval          CALC_SUCCESS以外 第3章の失敗。 */\n",
            "/** @retval          CALC_SUCCESS以外 第 3 章の失敗。 */\n",
        ),
        (
            "c",
            "/** @param[in]      value 第3章の入力。 */\n",
            "/** @param[in]      value 第 3 章の入力。 */\n",
        ),
        (
            "c",
            "/** @section        section1 第3章。 */\n",
            "/** @section        section1 第 3 章。 */\n",
        ),
        (
            "c",
            "/** @defgroup       GROUP1 第3章。 */\n",
            "/** @defgroup       GROUP1 第 3 章。 */\n",
        ),
        (
            "c",
            "/** @copydoc processData(const char*, int) */\n",
            "/** @copydoc processData(const char*, int) */\n",
        ),
        (
            "c",
            "/** ファイル ディスクリプタを確認する。 */\n",
            "/** ファイル記述子を確認する。 */\n",
        ),
        (
            "c",
            "/** ファイル ディスクリプターを確認する。 */\n",
            "/** ファイル記述子を確認する。 */\n",
        ),
        (
            "c",
            "/** if (result != 0) { fprintf(stderr, \"Error\"); } */\n",
            "/** if (result != 0) { fprintf(stderr, \"Error\"); } */\n",
        ),
        (
            "c",
            "/** @warning ptr != nullptr と O(n²) とメモリサイズを確認する。 */\n",
            "/** @warning ptr != nullptr と O(n²) とメモリ サイズを確認する。 */\n",
        ),
        (
            "c",
            "/** @return @ref CPLAT_SYNC_OK 、@ref CPLAT_SYNC_TIMEOUT 、@ref CPLAT_SYNC_SYSTEM_ERROR のいずれか。 */\n",
            "/** @return @ref CPLAT_SYNC_OK 、@ref CPLAT_SYNC_TIMEOUT 、@ref CPLAT_SYNC_SYSTEM_ERROR のいずれか。 */\n",
        ),
        (
            "c",
            "/** @return @ref CPLAT_SYNC_OK、@ref CPLAT_SYNC_TIMEOUT、@ref CPLAT_SYNC_SYSTEM_ERROR のいずれか。 */\n",
            "/** @return @ref CPLAT_SYNC_OK 、@ref CPLAT_SYNC_TIMEOUT 、@ref CPLAT_SYNC_SYSTEM_ERROR のいずれか。 */\n",
        ),
        (
            "c",
            "/**\n *                  @ref CPLAT_SYNC_INVALID_ARGUMENT、\n */\n",
            "/**\n *                  @ref CPLAT_SYNC_INVALID_ARGUMENT 、\n */\n",
        ),
        # @p/@c/@a/@b/@e/@em は @ref と同様に空白区切りの 1 語を引数に取るため、
        # 直後に空白なしで日本語句読点が続くと Doxygen が句読点まで引数に取り込んでしまう。
        (
            "c",
            "/** @return 成功時は @p buf、EOF またはエラー時は NULL を返します。 */\n",
            "/** @return 成功時は @p buf 、EOF またはエラー時は NULL を返します。 */\n",
        ),
        (
            "c",
            "/** @param[in] whence 基準位置 (@c SEEK_SET、@c SEEK_CUR、@c SEEK_END のいずれか)。 */\n",
            "/** @param[in] whence 基準位置 (@c SEEK_SET 、@c SEEK_CUR 、@c SEEK_END のいずれか)。 */\n",
        ),
        (
            "c",
            "/** これは @a value。詳細です。 */\n",
            "/** これは @a value 。詳細です。 */\n",
        ),
        (
            "c",
            "/** これは @p value 。詳細です。 */\n",
            "/** これは @p value 。詳細です。 */\n",
        ),
        (
            "c",
            "/**\n * @brief  関数の説明です。  ← 字下げレベルが一致していない\n */\n",
            "/**\n * @brief  関数の説明です。  ← 字下げレベルが一致していない\n */\n",
        ),
        (
            "make",
            "# ターゲット定義パターン: ^ターゲット名[空白]*:\n",
            "# ターゲット定義パターン: ^ターゲット名[空白]*:\n",
        ),
        (
            "make",
            "# TEST_SRCS := $(WORKSPACE_DIR)/app/calc/prod/libsrc/calcbase/add.c  # NG\n",
            "# TEST_SRCS := $(WORKSPACE_DIR)/app/calc/prod/libsrc/calcbase/add.c  # NG\n",
        ),
        (
            "make",
            "# Regenerate .gitignore (avoid commit diffs)\n",
            "# Regenerate .gitignore (avoid commit diffs)\n",
        ),
        (
            "c",
            "// [Pre-Assert確認_正常系] - 旧 .1 が .2 へ順送りされること。\n",
            "// [Pre-Assert確認_正常系] - 旧 .1 が .2 へ順送りされること。\n",
        ),
        (
            "c",
            "/* 出力は [CK(2B)][raw DEFLATE] の形式になるため、 */\n",
            "/* 出力は [CK(2B)][raw DEFLATE] の形式になるため、 */\n",
        ),
        (
            "c",
            "/** #else /* !MACRO */ */\n",
            "/** #else /* !MACRO */ */\n",
        ),
        (
            "c",
            "/** #else /* !COMPILER_GCC && !COMPILER_MSVC */ */\n",
            "/** #else /* !COMPILER_GCC && !COMPILER_MSVC */ */\n",
        ),
        (
            "c",
            "/** #endif /* ! COMPILER_GCC && ! COMPILER_MSVC */ */\n",
            "/** #endif /* !COMPILER_GCC && !COMPILER_MSVC */ */\n",
        ),
        (
            "csharp",
            "    /// <summary>\n    /// 第3章の説明と <see cref=\"CalcResult\"/> の参照。\n    /// </summary>\n",
            "    /// <summary>\n    /// 第 3 章の説明と <see cref=\"CalcResult\"/> の参照。\n    /// </summary>\n",
        ),
        (
            "csharp",
            "    /// <code>\n    /// Console.WriteLine(\"第3章\");\n    /// </code>\n",
            "    /// <code>\n    /// Console.WriteLine(\"第3章\");\n    /// </code>\n",
        ),
        (
            "python",
            "value = 1  # 第3章の説明\n",
            "value = 1  # 第 3 章の説明\n",
        ),
        (
            "shell",
            "echo test # 第3章の説明\n",
            "echo test # 第 3 章の説明\n",
        ),
        (
            "make",
            "\t@echo test # 第3章の説明\n",
            "\t@echo test # 第 3 章の説明\n",
        ),
        (
            "python",
            "#!/usr/bin/env python3\n# 第3章の説明\n",
            "#!/usr/bin/env python3\n# 第 3 章の説明\n",
        ),
    ]

    mode_style_test_cases: List[Tuple[str, str, str]] = [
        ("markdown", "```\nA\u00A0B\n```", "```\nA B\n```\n"),
        ("markdown", "行1\n\n\n行2", "行 1\n\n行 2\n"),
        ("markdown", "```\nline1\n\n\nline2\n```", "```\nline1\n\nline2\n```\n"),
        ("python", "value = 1\n\n\n# 第3章", "value = 1\n\n\n# 第 3 章"),
        ("text", "line1\u00A0line2", "line1 line2\n"),
        ("text", "line1\n \t \n\nline2", "line1\n\nline2\n"),
        ("text", "line1", "line1\n"),
        ("text", "", ""),
    ]

    mode_test_cases: List[Tuple[str, str]] = [
        ("README.md", "markdown"),
        ("sample.c", "c"),
        ("sample.hpp", "cpp"),
        ("sample.cs", "csharp"),
        ("sample.py", "python"),
        ("sample.sh", "shell"),
        ("Makefile", "make"),
        ("sample.txt", "text"),
    ]

    print("日本語テキスト スタイリング 変換テスト")
    print("=" * 60)

    all_passed = True

    for original, expected in engine_test_cases:
        result = style_prose(original)
        passed = result == expected
        status = "✓" if passed else "✗"
        print(f"\n{status} engine 入力: {original!r}")
        print(f"  期待: {expected!r}")
        print(f"  結果: {result!r}")
        if not passed:
            all_passed = False

    jsonc_text = r'''
    {
      // 行コメントを許容する
      "no_space": [
        "JSONC辞書テスト", // 末尾コメントを許容する
      ],
      "replace": [
        {
          "from": "https://example.com/a//b",
          "to": "/* string literal */",
        },
      ],
    }
    '''
    try:
        data = _loads_jsonc(jsonc_text)
        passed = (
            data["no_space"] == ["JSONC辞書テスト"]
            and data["replace"][0]["from"] == "https://example.com/a//b"
            and data["replace"][0]["to"] == "/* string literal */"
        )
    except Exception:
        passed = False
    status = "✓" if passed else "✗"
    print(f"\n{status} dictionary JSONC parse")
    if not passed:
        all_passed = False

    # _drop_inverse_replace_pairs: 逆方向ペアは低優先 (basename が小さい) 側を除去する
    rm = {"セキュリティ": "セキュリティー", "セキュリティー": "セキュリティ"}
    rs = {
        "セキュリティ": "/x/10_microsoft.json",
        "セキュリティー": "/x/90_local-katakana.json",
    }
    _drop_inverse_replace_pairs(rm, rs)
    passed = (
        rm == {"セキュリティー": "セキュリティ"}
        and "セキュリティ" not in rs
        and rs == {"セキュリティー": "/x/90_local-katakana.json"}
    )
    status = "✓" if passed else "✗"
    print(f"\n{status} _drop_inverse_replace_pairs 逆方向ペア除去: {rm}")
    if not passed:
        all_passed = False

    # _drop_inverse_replace_pairs: 逆方向ペアでない通常エントリは保持する
    rm = {"サーバ": "サーバー", "フィルタ": "フィルター"}
    rs = {"サーバ": "/x/10_microsoft.json", "フィルタ": "/x/10_microsoft.json"}
    _drop_inverse_replace_pairs(rm, rs)
    passed = rm == {"サーバ": "サーバー", "フィルタ": "フィルター"}
    status = "✓" if passed else "✗"
    print(f"\n{status} _drop_inverse_replace_pairs 通常エントリ保持: {rm}")
    if not passed:
        all_passed = False

    original_cwd = os.getcwd()
    try:
        with tempfile.TemporaryDirectory() as tmp_dir:
            dict_dir = os.path.join(tmp_dir, ".text_style_jp")
            os.mkdir(dict_dir)
            dict_path = os.path.join(dict_dir, "99_jsonc-test.json")
            with open(dict_path, "w", encoding="utf-8") as handle:
                handle.write(jsonc_text)
            try:
                os.chdir(tmp_dir)
                result = style_markdown("JSONC辞書テスト")
            finally:
                os.chdir(original_cwd)
        passed = result == "JSONC辞書テスト"
    except Exception:
        passed = False
        result = ""
    finally:
        os.chdir(original_cwd)
    status = "✓" if passed else "✗"
    print("\n{} dictionary JSONC load 入力: {!r}".format(status, "JSONC辞書テスト"))
    print("  期待: {!r}".format("JSONC辞書テスト"))
    print(f"  結果: {result!r}")
    if not passed:
        all_passed = False

    _reset_dictionaries_for_test()
    add_space_json = '''
    {
      "replace": [
        {
          "from": "フィルタ",
          "to": "フィルター"
        }
      ],
      "add_space": [
        "Lua フィルター",
        "App ID"
      ]
    }
    '''
    original_cwd = os.getcwd()
    try:
        with tempfile.TemporaryDirectory() as tmp_dir:
            dict_dir = os.path.join(tmp_dir, ".text_style_jp")
            os.mkdir(dict_dir)
            dict_path = os.path.join(dict_dir, "99_add-space-test.json")
            with open(dict_path, "w", encoding="utf-8") as handle:
                handle.write(add_space_json)
            try:
                os.chdir(tmp_dir)
                result = style_markdown("Lua フィル タ と AppID と MyAppID")
            finally:
                os.chdir(original_cwd)
        passed = result == "Lua フィルター と App ID と MyAppID"
    except Exception:
        passed = False
        result = ""
    finally:
        os.chdir(original_cwd)
        _reset_dictionaries_for_test()
    status = "✓" if passed else "✗"
    print("\n{} dictionary add_space string load".format(status))
    print("  期待: {!r}".format("Lua フィルター と App ID と MyAppID"))
    print(f"  結果: {result!r}")
    if not passed:
        all_passed = False

    old_add_space_json = '''
    {
      "add_space": [
        {
          "from": "旧形式",
          "to": "旧 形式"
        }
      ]
    }
    '''
    original_cwd = os.getcwd()
    try:
        with tempfile.TemporaryDirectory() as tmp_dir:
            dict_dir = os.path.join(tmp_dir, ".text_style_jp")
            os.mkdir(dict_dir)
            dict_path = os.path.join(dict_dir, "99_old-add-space-test.json")
            with open(dict_path, "w", encoding="utf-8") as handle:
                handle.write(old_add_space_json)
            try:
                os.chdir(tmp_dir)
                style_markdown("旧形式")
                passed = False
            except ValueError:
                passed = True
            finally:
                os.chdir(original_cwd)
    except Exception:
        passed = False
    finally:
        os.chdir(original_cwd)
        _reset_dictionaries_for_test()
    status = "✓" if passed else "✗"
    print("\n{} dictionary add_space old format error".format(status))
    if not passed:
        all_passed = False

    for original, expected in markdown_test_cases:
        result = style_markdown(original)
        passed = result == expected
        status = "✓" if passed else "✗"
        print(f"\n{status} markdown 入力: {original!r}")
        print(f"  期待: {expected!r}")
        print(f"  結果: {result!r}")
        if not passed:
            all_passed = False

    for language, original, expected in source_test_cases:
        result = style_source_comments(original, language)
        passed = result == expected
        status = "✓" if passed else "✗"
        print(f"\n{status} {language} 入力: {original!r}")
        print(f"  期待: {expected!r}")
        print(f"  結果: {result!r}")
        if not passed:
            all_passed = False

    for mode, original, expected in mode_style_test_cases:
        result = style_by_mode(original, mode)
        passed = result == expected
        status = "✓" if passed else "✗"
        print(f"\n{status} mode style {mode} 入力: {original!r}")
        print(f"  期待: {expected!r}")
        print(f"  結果: {result!r}")
        if not passed:
            all_passed = False

    for path, expected in mode_test_cases:
        result = detect_mode_from_path(path)
        passed = result == expected
        status = "✓" if passed else "✗"
        print(f"\n{status} mode 入力: {path!r}")
        print(f"  期待: {expected!r}")
        print(f"  結果: {result!r}")
        if not passed:
            all_passed = False

    # --- dry-run / DiagnosticCollector テスト ---

    # 規則名を記録しない変更も、dry-run で行単位に報告する
    c = DiagnosticCollector()
    record_unattributed_line_changes("a\nb  \nc", "a\nb\nc", c)
    passed = [(f.line, f.rule) for f in c.findings] == [(2, "unattributed-change")]
    status = "✓" if passed else "✗"
    print(f"\n{status} dry-run 規則に帰属しない変更の報告: {[(f.line, f.rule) for f in c.findings]}")
    if not passed:
        all_passed = False

    # 隣接する no_space 語の境界へのスペース挿入も dry-run で検出する
    c = DiagnosticCollector()
    c.set_line(1)
    styled = style_text("ヘルスチェックを行う。", collector=c)
    passed = styled == "ヘルス チェックを行う。" and any(
        f.rule == "dict-no-space-boundary" and f.column == 4 and f.corrected == " "
        for f in c.findings
    )
    status = "✓" if passed else "✗"
    print(f"\n{status} dry-run no_space 語境界のスペース挿入: {[(f.rule, f.column) for f in c.findings]}")
    if not passed:
        all_passed = False

    # _record_step_changes: 変更なし → Finding なし
    c = DiagnosticCollector()
    c.set_line(1)
    _record_step_changes("abc", "abc", "test-rule", c)
    passed = len(c.findings) == 0
    status = "✓" if passed else "✗"
    print(f"\n{status} _record_step_changes 変更なし")
    if not passed:
        all_passed = False

    # _record_step_changes: 変更あり → Finding が 1 件以上、line/rule が正しい
    c = DiagnosticCollector()
    c.set_line(2)
    _record_step_changes("第3章", "第 3 章", "test-rule", c)
    passed = (
        len(c.findings) >= 1
        and all(f.line == 2 for f in c.findings)
        and all(f.rule == "test-rule" for f in c.findings)
    )
    status = "✓" if passed else "✗"
    fragments = [(f.original, f.corrected) for f in c.findings]
    print(f"\n{status} _record_step_changes 変更あり: {fragments}")
    if not passed:
        all_passed = False

    # dry-run の桁: 入力ファイルの行の文字位置 (1 始まり、コード ポイント単位)
    column_cases = [
        ("markdown", "## 1. 見出しtext", "fullwidth-halfwidth-space", [(1, 10)]),
        ("markdown", "本文は サーバ と https://example.com/a を参照text です", "dict-replace", [(1, 5)]),
        ("markdown", "本文は サーバ と https://example.com/a を参照text です", "fullwidth-halfwidth-space", [(1, 36)]),
        ("markdown", "https://example.com/x を ( c ) と書く text日本", "fullwidth-halfwidth-space", [(1, 39)]),
        ("markdown", "`code` と注釈text です", "fullwidth-halfwidth-space", [(1, 11)]),
        ("markdown", "- 親\n   - 子の項目text です", "list-indent", [(2, 1)]),
        ("markdown", "- 親\n   - 子の項目text です", "fullwidth-halfwidth-space", [(2, 10)]),
        ("markdown", "```python\nx = 1  # 注釈note です\n```", "fullwidth-halfwidth-space", [(2, 12)]),
        ("cpp", "/**\n *  @brief  日本語text と ( x ) です\n */", "fullwidth-halfwidth-space", [(2, 16)]),
        ("cpp", "int f(void); // 注釈note と ( y )", "fullwidth-halfwidth-space", [(1, 19)]),
        ("cpp", 'int a; // "日本語ABC" と注釈note です', "fullwidth-halfwidth-space", [(1, 23)]),
        ("csharp", "int x; /// 注釈note です", "fullwidth-halfwidth-space", [(1, 14)]),
        ("python", "x = 1  # 注釈note です", "fullwidth-halfwidth-space", [(1, 12)]),
        ("shell", "echo a  # 注釈note です", "fullwidth-halfwidth-space", [(1, 13)]),
    ]
    for mode, source, rule, expected in column_cases:
        c = DiagnosticCollector()
        style_by_mode(source, mode, collector=c)
        actual = [(f.line, f.column) for f in c.findings if f.rule == rule]
        passed = actual == expected
        status = "✓" if passed else "✗"
        print(f"\n{status} dry-run の桁 ({mode}, {rule}): {source!r} → {actual}")
        if not passed:
            all_passed = False
            print(f"  期待値: {expected}")
            print(f"  Finding: {[(f.line, f.column, f.original, f.corrected, f.rule) for f in c.findings]}")

    # dry-run の桁: 複数の規則が同じ行に適用されても、桁が元の行の対象の位置を指す
    position_cases = [
        ("markdown", "本文は サーバ と https://example.com/a を ( 参照 ) text日本 と`code`注釈ABC 。"),
        ("markdown", "> ## 2. 見出しの `code` とテキストtext ( a ) と ＡＢＣ を参照 。"),
        ("markdown", "- [ ] 項目のサーバ と https://example.com/x ( 補足 ) text日本語 と**強調**です"),
        ("cpp", "/**\n * @param[in] value 値のサーバ と ( x ) とtext日本 。\n */\nint g; // サーバ と \"引用ABC\" ( z ) と注釈note 。"),
        ("csharp", "    /// <summary>サーバ と <c>code</c> の注釈text日本 ( a ) 。</summary>"),
        ("python", "value = 1  # サーバ と ( b ) とtext日本 と注釈ABC 。"),
    ]
    for mode, source in position_cases:
        c = DiagnosticCollector()
        style_by_mode(source, mode, collector=c)
        source_lines = source.split("\n")
        mismatches = []
        for f in c.findings:
            line_text = source_lines[f.line - 1]
            if f.original:
                if line_text[f.column - 1:f.column - 1 + len(f.original)] != f.original:
                    mismatches.append((f.line, f.column, f.original, f.rule))
            elif not 1 <= f.column <= len(line_text) + 1:
                mismatches.append((f.line, f.column, f.original, f.rule))
        passed = bool(c.findings) and not mismatches
        status = "✓" if passed else "✗"
        print(f"\n{status} dry-run の桁と元の行の対応 ({mode}): {len(c.findings)} 件")
        if not passed:
            all_passed = False
            print(f"  不一致: {mismatches}")

    # _record_step_changes: NUL を含む断片は除外される
    c = DiagnosticCollector()
    c.set_line(1)
    _record_step_changes("abc\x00def", "abc\x00xyz\x00", "test-rule", c)
    # NUL を含む断片が Finding に含まれないことを確認
    passed = all("\x00" not in f.original and "\x00" not in f.corrected for f in c.findings)
    status = "✓" if passed else "✗"
    print(f"\n{status} _record_step_changes NUL プレースホルダー除外: {[(f.original, f.corrected) for f in c.findings]}")
    if not passed:
        all_passed = False

    # style_prose: ルール属性テスト (fullwidth-alnum)
    c = DiagnosticCollector()
    c.set_line(5)
    result = style_prose("ＡＢＣＤ", collector=c)
    passed = (
        result == "ABCD"
        and len(c.findings) >= 1
        and any(f.rule == "fullwidth-alnum" for f in c.findings)
        and all(f.line == 5 for f in c.findings)
    )
    status = "✓" if passed else "✗"
    rules_found = [f.rule for f in c.findings]
    print(f"\n{status} style_prose fullwidth-alnum: rules={rules_found}")
    if not passed:
        all_passed = False

    # style_prose: ルール属性テスト (fullwidth-bang)
    c = DiagnosticCollector()
    c.set_line(3)
    result = style_prose("本当ですか？すごい！", collector=c)
    passed = (
        result == "本当ですか? すごい!"
        and any(f.rule == "fullwidth-bang" for f in c.findings)
        and all(f.line == 3 for f in c.findings)
    )
    status = "✓" if passed else "✗"
    rules_found = [f.rule for f in c.findings]
    print(f"\n{status} style_prose fullwidth-bang: rules={rules_found}")
    if not passed:
        all_passed = False

    # style_prose: != の直前スペースを保持し、句読点の指摘として報告しない
    c = DiagnosticCollector()
    c.set_line(1)
    result = style_prose("戻り値 != 0", collector=c)
    space_before_punctuation_findings = [
        f for f in c.findings if f.rule == "space-before-punctuation"
    ]
    passed = result == "戻り値 != 0" and not space_before_punctuation_findings
    status = "✓" if passed else "✗"
    print(
        f"\n{status} style_prose != 演算子除外: "
        f"findings={space_before_punctuation_findings}"
    )
    if not passed:
        all_passed = False

    # style_prose: ルール属性テスト (fullwidth-halfwidth-space)
    c = DiagnosticCollector()
    c.set_line(1)
    result = style_prose("第3章", collector=c)
    passed = (
        result == "第 3 章"
        and any(f.rule == "fullwidth-halfwidth-space" for f in c.findings)
    )
    status = "✓" if passed else "✗"
    rules_found = [f.rule for f in c.findings]
    print(f"\n{status} style_prose fullwidth-halfwidth-space: rules={rules_found}")
    if not passed:
        all_passed = False

    # style_markdown: 行番号テスト
    c = DiagnosticCollector()
    result = style_markdown("line1\n第3章\nline3", collector=c)
    passed = (
        any(f.line == 2 and f.rule == "fullwidth-halfwidth-space" for f in c.findings)
    )
    status = "✓" if passed else "✗"
    line2_findings = [(f.line, f.rule) for f in c.findings if f.rule == "fullwidth-halfwidth-space"]
    print(f"\n{status} style_markdown 行番号追跡: {line2_findings}")
    if not passed:
        all_passed = False

    # style_markdown: heading-number ルール
    c = DiagnosticCollector()
    c.set_line(1)
    result = style_markdown("## 1. タイトル", collector=c)
    passed = (
        result == "## タイトル"
        and any(f.rule == "heading-number" for f in c.findings)
    )
    status = "✓" if passed else "✗"
    print(f"\n{status} style_markdown heading-number: {[(f.rule, f.original, f.corrected) for f in c.findings if f.rule == 'heading-number']}")
    if not passed:
        all_passed = False

    # style_markdown: heading-number ルール (日付形式は保持)
    heading_date_cases = [
        ("# 260611 内容", "# 260611 内容"),
        ("# 20260611 内容", "# 20260611 内容"),
        ("# 260231 内容", "# 内容"),
        ("# 20260229 内容", "# 内容"),
        ("# 20240229 内容", "# 20240229 内容"),
        ("# 260611. 内容", "# 内容"),
    ]
    heading_date_results = []
    for source, expected in heading_date_cases:
        c = DiagnosticCollector()
        c.set_line(1)
        result = style_markdown(source, collector=c)
        heading_date_results.append((source, result))
    passed = all(result == expected for (_, expected), (_, result) in zip(heading_date_cases, heading_date_results))
    status = "✓" if passed else "✗"
    print(f"\n{status} style_markdown heading-number 日付除外: {heading_date_results}")
    if not passed:
        all_passed = False

    # style_markdown: box-drawing 検出テスト (インライン コード外は警告)
    c = DiagnosticCollector()
    style_markdown("# 見出し\n罫線文字: ─\n本文", collector=c)
    bd_findings = [f for f in c.findings if f.rule == "box-drawing"]
    passed = (
        len(bd_findings) >= 1
        and any(f.line == 2 and f.original == "─" and f.corrected == "─" for f in bd_findings)
    )
    status = "✓" if passed else "✗"
    print(f"\n{status} style_markdown box-drawing 検出: {[(f.line, f.column, f.original) for f in bd_findings]}")
    if not passed:
        all_passed = False

    # style_markdown: box-drawing インライン コード内は除外
    c = DiagnosticCollector()
    style_markdown("# 見出し\n罫線文字: `─`\n本文", collector=c)
    bd_findings = [f for f in c.findings if f.rule == "box-drawing"]
    passed = len(bd_findings) == 0
    status = "✓" if passed else "✗"
    print(f"\n{status} style_markdown box-drawing インラインコード除外: {[(f.line, f.column, f.original) for f in bd_findings]}")
    if not passed:
        all_passed = False

    # style_markdown: box-drawing ブロック クォート内は警告対象
    c = DiagnosticCollector()
    style_markdown("> ─", collector=c)
    bd_findings = [f for f in c.findings if f.rule == "box-drawing"]
    passed = any(f.original == "─" for f in bd_findings)
    status = "✓" if passed else "✗"
    print(f"\n{status} style_markdown box-drawing ブロッククォート検出: {[(f.line, f.column, f.original) for f in bd_findings]}")
    if not passed:
        all_passed = False

    # style_markdown: box-drawing 矢印は検出しない (罫線文字以外は対象外)
    c = DiagnosticCollector()
    style_markdown("矢印: →", collector=c)
    bd_findings = [f for f in c.findings if f.rule == "box-drawing"]
    passed = len(bd_findings) == 0
    status = "✓" if passed else "✗"
    print(f"\n{status} style_markdown box-drawing 矢印は対象外: {[(f.line, f.column, f.original) for f in bd_findings]}")
    if not passed:
        all_passed = False

    # style_markdown: コード ブロック内コメントの行番号オフセット検証
    c = DiagnosticCollector()
    result = style_markdown("```c\n// 第3章\n```", collector=c)
    cb_findings = [f for f in c.findings if f.rule == "fullwidth-halfwidth-space"]
    passed = (
        result == "```c\n// 第 3 章\n```"
        and any(f.line == 2 for f in cb_findings)
    )
    status = "✓" if passed else "✗"
    print(f"\n{status} style_markdown コードブロック内コメント行番号オフセット: {[(f.line, f.rule) for f in cb_findings]}")
    if not passed:
        all_passed = False

    # style_markdown: blockquote 内コードの桁揃えを normalize-spaces の対象外にする
    c = DiagnosticCollector()
    result = style_markdown("> ```c\n> int left;  int right; // 第3章\n> ```", collector=c)
    passed = (
        result == "> ```c\n> int left;  int right; // 第 3 章\n> ```"
        and not any(f.rule == "normalize-spaces" for f in c.findings)
    )
    status = "✓" if passed else "✗"
    print(f"\n{status} style_markdown blockquote 内コードの桁揃え保護: {[(f.line, f.rule) for f in c.findings]}")
    if not passed:
        all_passed = False

    # style_markdown: list-indent ルールが dry-run で検出されること
    c = DiagnosticCollector()
    result = style_markdown("- 親\n  - 子", collector=c)
    li_findings = [f for f in c.findings if f.rule == "list-indent"]
    passed = (
        result == "- 親\n    - 子"
        and len(li_findings) >= 1
        and any(f.line == 2 for f in li_findings)
    )
    status = "✓" if passed else "✗"
    print(f"\n{status} style_markdown list-indent 検出: {[(f.line, f.rule, f.original, f.corrected) for f in li_findings]}")
    if not passed:
        all_passed = False

    # style_markdown: unordered-list-marker ルールが dry-run で検出されること
    c = DiagnosticCollector()
    result = style_markdown("* 親\n  + 子", collector=c)
    ulm_findings = [f for f in c.findings if f.rule == "unordered-list-marker"]
    passed = (
        result == "- 親\n    - 子"
        and len(ulm_findings) == 2
        and any(f.line == 1 for f in ulm_findings)
        and any(f.line == 2 for f in ulm_findings)
    )
    status = "✓" if passed else "✗"
    print(f"\n{status} style_markdown unordered-list-marker 検出: {[(f.line, f.rule, f.original, f.corrected) for f in ulm_findings]}")
    if not passed:
        all_passed = False

    # style_markdown: markup-span-spacing が dict-replace の変換を二重計上しないこと
    c = DiagnosticCollector()
    result = style_markdown("セキュリティーを統一する", collector=c)
    msp_findings = [f for f in c.findings if f.rule == "markup-span-spacing"]
    passed = (
        result == "セキュリティを統一する"
        and all(not (f.original == "ー" and f.corrected == "") for f in msp_findings)
    )
    status = "✓" if passed else "✗"
    print(f"\n{status} style_markdown markup-span-spacing 二重計上なし: {[(f.original, f.corrected) for f in msp_findings]}")
    if not passed:
        all_passed = False

    # style_markdown: markup-span-spacing が正当な強調前後スペース挿入を記録すること
    c = DiagnosticCollector()
    result = style_markdown("これは**動作設定**を与える", collector=c)
    msp_findings = [f for f in c.findings if f.rule == "markup-span-spacing"]
    passed = (
        result == "これは **動作設定** を与える"
        and len(msp_findings) >= 1
    )
    status = "✓" if passed else "✗"
    print(f"\n{status} style_markdown markup-span-spacing 正当発火: {[(f.line, f.original, f.corrected) for f in msp_findings]}")
    if not passed:
        all_passed = False

    # style_markdown: list-indent でトップレベル項目が変更されないこと
    c = DiagnosticCollector()
    result = style_markdown("- a\n- b", collector=c)
    li_findings = [f for f in c.findings if f.rule == "list-indent"]
    passed = (
        result == "- a\n- b"
        and len(li_findings) == 0
    )
    status = "✓" if passed else "✗"
    print(f"\n{status} style_markdown list-indent トップレベル変更なし: findings={li_findings}")
    if not passed:
        all_passed = False

    # style_by_mode: NBSP 検出と text モード置換
    c = DiagnosticCollector()
    result = style_by_mode("A\u00A0B", "text", collector=c)
    nbsp_findings = [f for f in c.findings if f.rule == "nbsp-space"]
    passed = (
        result == "A B\n"
        and any(f.line == 1 and f.column == 2 and f.original == "\u00A0" and f.corrected == " " for f in nbsp_findings)
    )
    status = "✓" if passed else "✗"
    print(f"\n{status} style_by_mode NBSP 検出: {[(f.line, f.column, f.rule) for f in nbsp_findings]}")
    if not passed:
        all_passed = False

    # cpp dry-run: テスト コメント不足をマクロ位置へ報告する
    source = (
        "TEST_F(sampleTest, missing_comments)\n"
        "{\n"
        "    ON_CALL(mock, Run()).WillByDefault(Return(0));\n"
        "    EXPECT_CALL(mock, Run()).WillOnce(Return(1));\n"
        "    EXPECT_EQ(1, result);\n"
        "}\n"
    )
    c = DiagnosticCollector()
    result = style_by_mode(source, "cpp", collector=c)
    test_comment_findings = [
        f for f in c.findings if f.rule.startswith("test-comment-")
    ]
    passed = (
        result == source
        and [f.rule for f in test_comment_findings] == [
            "test-comment-on-call-state",
            "test-comment-expect-call-check",
            "test-comment-expect-call-step",
            "test-comment-assertion-check",
        ]
        and [(f.line, f.column) for f in test_comment_findings]
        == [(3, 5), (4, 5), (4, 5), (5, 5)]
    )
    status = "✓" if passed else "✗"
    print(
        f"\n{status} cpp dry-run テストコメント不足検出: "
        f"{[(f.line, f.column, f.rule) for f in test_comment_findings]}"
    )
    if not passed:
        all_passed = False

    # cpp dry-run: 同一行と直前のコメントにある正規タグを受理する
    source = (
        "TEST(sampleTest, valid_comments)\n"
        "{\n"
        "    // Pre-Assert\n"
        "    // [状態] - default\n"
        "    ON_CALL(mock, Run()).WillByDefault(Return(0));\n"
        "    // [Pre-Assert確認_正常系] - called\n"
        "    // [Pre-Assert手順] - return 1\n"
        "    EXPECT_CALL(mock, Run())\n"
        "        .WillOnce(Return(1));\n"
        "    // [Pre-Assert確認_異常系] - not called\n"
        "    EXPECT_CALL(mock, Stop()).Times(0);\n"
        "    ASSERT_NE(nullptr, state); // [状態確認] - allocated\n"
        "    EXPECT_EQ(1, before); // [Pre-Assert確認_正常系] - before\n"
        "    EXPECT_EQ(2, after); // [確認_正常系] - after\n"
        "}\n"
    )
    c = DiagnosticCollector()
    style_by_mode(source, "cpp", collector=c)
    test_comment_findings = [
        f for f in c.findings if f.rule.startswith("test-comment-")
    ]
    passed = not test_comment_findings
    status = "✓" if passed else "✗"
    print(
        f"\n{status} cpp dry-run テストコメント正規タグ受理: "
        f"{[(f.line, f.rule) for f in test_comment_findings]}"
    )
    if not passed:
        all_passed = False

    # cpp dry-run: WillRepeatedly は手順コメントを必要とし、Times は必要としない
    source = (
        "TEST_P(sampleTest, action_comments)\n"
        "{\n"
        "    // Pre-Assert\n"
        "    // [Pre-Assert確認_正常系] - called\n"
        "    EXPECT_CALL(mock, Run()).WillRepeatedly(Return(1));\n"
        "    EXPECT_CALL(mock, Stop()).Times(0); // [Pre-Assert確認_正常系] - not called\n"
        "}\n"
    )
    c = DiagnosticCollector()
    style_by_mode(source, "cpp", collector=c)
    test_comment_findings = [
        f for f in c.findings if f.rule.startswith("test-comment-")
    ]
    passed = [f.rule for f in test_comment_findings] == [
        "test-comment-expect-call-step"
    ]
    status = "✓" if passed else "✗"
    print(
        f"\n{status} cpp dry-run EXPECT_CALL 動作コメント判定: "
        f"{[(f.line, f.rule) for f in test_comment_findings]}"
    )
    if not passed:
        all_passed = False

    # cpp dry-run: 動作を注入しない EXPECT_CALL は、手順コメントと DoDefault() だけの指定を指摘する
    source = (
        "TEST(sampleTest, default_action_comments)\n"
        "{\n"
        "    // Pre-Assert\n"
        "    EXPECT_CALL(mock, A()).Times(1); // [Pre-Assert確認_正常系] - a\n"
        "    // [Pre-Assert確認_正常系] - b\n"
        "    // [Pre-Assert手順] - b\n"
        "    EXPECT_CALL(mock, B()).Times(1);\n"
        "    // [Pre-Assert確認_正常系] - c\n"
        "    // [Pre-Assert手順] - c\n"
        "    EXPECT_CALL(mock, C()).WillOnce(Return(0));\n"
        "    EXPECT_CALL(mock, D()).WillOnce(Return(0)); // [Pre-Assert確認_正常系] - d\n"
        "    EXPECT_CALL(mock, E()).WillOnce(DoDefault()); // [Pre-Assert確認_正常系] - e\n"
        "    // [Pre-Assert確認_正常系] - f\n"
        "    // [Pre-Assert手順] - f\n"
        "    EXPECT_CALL(mock, F())\n"
        "        .WillOnce(::testing::DoDefault())\n"
        "        .WillRepeatedly(testing::DoDefault());\n"
        "    // [Pre-Assert確認_異常系] - g\n"
        "    // [Pre-Assert手順] - g\n"
        "    EXPECT_CALL(mock, G())\n"
        "        .WillOnce(Return(-1))\n"
        "        .WillRepeatedly(DoDefault());\n"
        "}\n"
    )
    c = DiagnosticCollector()
    style_by_mode(source, "cpp", collector=c)
    test_comment_findings = [
        (f.line, f.rule) for f in c.findings if f.rule.startswith("test-comment-")
    ]
    passed = test_comment_findings == [
        (7, "test-comment-expect-call-step-without-action"),
        (11, "test-comment-expect-call-step"),
        (12, "test-comment-expect-call-default-action"),
        (15, "test-comment-expect-call-default-action"),
    ]
    status = "✓" if passed else "✗"
    print(f"\n{status} cpp dry-run 動作を注入しない EXPECT_CALL 判定: {test_comment_findings}")
    if not passed:
        all_passed = False

    # cpp dry-run: 直後、空行の前、コードの行の前、フェーズ境界の前、旧タグを関連コメントとみなさない
    source = (
        "TYPED_TEST(sampleTest, association_boundaries)\n"
        "{\n"
        "    // [確認_正常系] - preceding\n"
        "    EXPECT_EQ(1, first);\n"
        "    EXPECT_EQ(2, second);\n"
        "    // [確認_正常系] - following\n"
        "\n"
        "    // [確認_正常系] - before blank\n"
        "\n"
        "    EXPECT_EQ(3, third);\n"
        "    // [確認_正常系] - before code\n"
        "    int value = 0;\n"
        "    EXPECT_EQ(4, fourth);\n"
        "    // [確認_正常系] - before phase\n"
        "    // Assert\n"
        "    EXPECT_EQ(5, fifth);\n"
        "    // [確認] - legacy\n"
        "    EXPECT_EQ(6, sixth);\n"
        "    EXPECT_EQ(7, seventh); // [Pre-Assert確認] - legacy\n"
        "}\n"
    )
    c = DiagnosticCollector()
    style_by_mode(source, "cpp", collector=c)
    test_comment_findings = [
        f for f in c.findings if f.rule == "test-comment-assertion-check"
    ]
    passed = [f.line for f in test_comment_findings] == [5, 10, 13, 16, 18, 19]
    status = "✓" if passed else "✗"
    print(
        f"\n{status} cpp dry-run テストコメント関連範囲: "
        f"{[(f.line, f.rule) for f in test_comment_findings]}"
    )
    if not passed:
        all_passed = False

    # cpp dry-run: 同じ行の次の文にあるコメントを前の文へ流用しない
    source = (
        "TYPED_TEST_P(sampleTest, adjacent_statements)\n"
        "{\n"
        "    EXPECT_EQ(1, first); EXPECT_EQ(2, second); // [確認_正常系] - second\n"
        "}\n"
    )
    c = DiagnosticCollector()
    style_by_mode(source, "cpp", collector=c)
    test_comment_findings = [
        f for f in c.findings if f.rule == "test-comment-assertion-check"
    ]
    passed = (
        len(test_comment_findings) == 1
        and test_comment_findings[0].line == 3
        and test_comment_findings[0].column == 5
    )
    status = "✓" if passed else "✗"
    print(
        f"\n{status} cpp dry-run 同一行の文境界: "
        f"{[(f.line, f.column, f.rule) for f in test_comment_findings]}"
    )
    if not passed:
        all_passed = False

    # cpp dry-run: 外側の文に入れ子になったアサーションは個別診断しない
    source = (
        "TEST(sampleTest, nested_assertion)\n"
        "{\n"
        "    // Pre-Assert\n"
        "    // [Pre-Assert確認_正常系] - receives 1\n"
        "    // [Pre-Assert手順] - check value\n"
        "    EXPECT_CALL(mock, Run(_))\n"
        "        .WillOnce([](int value) { EXPECT_EQ(1, value); });\n"
        "}\n"
    )
    c = DiagnosticCollector()
    style_by_mode(source, "cpp", collector=c)
    test_comment_findings = [
        f for f in c.findings if f.rule.startswith("test-comment-")
    ]
    passed = not test_comment_findings
    status = "✓" if passed else "✗"
    print(
        f"\n{status} cpp dry-run 入れ子アサーション除外: "
        f"{[(f.line, f.rule) for f in test_comment_findings]}"
    )
    if not passed:
        all_passed = False

    # cpp dry-run: テスト本体外、コメント、文字列、raw string は検査しない
    source = (
        "void SetUp() { ON_CALL(mock, Run()).WillByDefault(Return(0)); }\n"
        "// TEST(sampleTest, comment) { EXPECT_EQ(1, value); }\n"
        "const char *normal = \"TEST(sampleTest, string) { EXPECT_EQ(1, value); }\";\n"
        "const char *raw = R\"tag(TEST(sampleTest, raw) { EXPECT_EQ(1, value); })tag\";\n"
    )
    c = DiagnosticCollector()
    style_by_mode(source, "cpp", collector=c)
    test_comment_findings = [
        f for f in c.findings if f.rule.startswith("test-comment-")
    ]
    passed = not test_comment_findings
    status = "✓" if passed else "✗"
    print(
        f"\n{status} cpp dry-run テスト本体外と literal 除外: "
        f"{[(f.line, f.rule) for f in test_comment_findings]}"
    )
    if not passed:
        all_passed = False

    # Markdown コード フェンスと c モードはテスト コメント検査の対象外
    source = "TEST(sampleTest, missing) { EXPECT_EQ(1, value); }"
    c_cpp_fence = DiagnosticCollector()
    style_markdown(f"```cpp\n{source}\n```", collector=c_cpp_fence)
    c_mode = DiagnosticCollector()
    style_by_mode(source, "c", collector=c_mode)
    passed = not any(
        f.rule.startswith("test-comment-")
        for f in c_cpp_fence.findings + c_mode.findings
    )
    status = "✓" if passed else "✗"
    print(f"\n{status} cpp dry-run Markdown フェンスと c モード除外")
    if not passed:
        all_passed = False

    # C/C++ コメントの引用符保護と他モードの互換性。
    quote_cases = [
        ('cpp', '// "value={ 123 }"', '// "value={ 123 }"'),
        ('c', '// "日本語ABC"', '// "日本語ABC"'),
        ('cpp', r'// "a\"{ 123 }"', r'// "a\"{ 123 }"'),
        ('cpp', "// '`' と '`'", "// '`' と '`'"),
        ('c', r"// '\n' '\'' 'x'", r"// '\n' '\'' 'x'"),
        ('cpp', '// "! MACRO"', '// "! MACRO"'),
        ('cpp', '// [手順] - 対を成さない "}" だけの書式を展開する。',
         '// [手順] - 対を成さない "}" だけの書式を展開する。'),
        ('cpp', '// [確認_正常系] - 16 進の \'`\' に対する cplat_regex_match() の戻り値が 0 であること。',
         '// [確認_正常系] - 16 進の \'`\' に対する cplat_regex_match() の戻り値が 0 であること。'),
        ('cpp', '// "value={ 123 }" と `other`', '// "value={ 123 }" と `other`'),
        ('cpp', '/* "日本語ABC" */', '/* "日本語ABC" */'),
        ('c', '/** "日本語ABC" */', '/** "日本語ABC" */'),
        ('cpp', '//! "日本語ABC"', '//! "日本語ABC"'),
        ('cpp', '/// "日本語ABC"', '/// "日本語ABC"'),
        ('cpp', "// don't 日本語ABC", "// don't 日本語 ABC"),
        ('cpp', '// "unpaired 日本語ABC', '// "unpaired 日本語 ABC'),
        ('cpp', '// "日本語ABC" 日本語ABC', '// "日本語ABC" 日本語 ABC'),
        ('markdown', '"日本語ABC"', '"日本語 ABC"'),
        ('python', '# "日本語ABC"', '# "日本語ABC"'),
        ('csharp', '// "日本語ABC"', '// "日本語ABC"'),
    ]
    for mode, original, expected in quote_cases:
        c = DiagnosticCollector()
        result = style_by_mode(original + "\n", mode, collector=c)
        passed = result == expected + "\n" and (original != expected or not c.findings)
        print(f"{'✓' if passed else '✗'} 引用符保護 {mode}: {original!r} -> {result!r}")
        if not passed:
            all_passed = False

    # 新規規則は既存の不足コメント診断と独立して確認する。
    phase_cases = [
        ('Act', 'EXPECT_EQ(1, n);', 'act-expect', 1),
        ('Act_2', 'EXPECT_TRUE(n);', 'act-expect', 1),
        ('Assert', 'EXPECT_EQ(1, n);', 'act-expect', 0),
        ('Act', 'EXPECT_CALL(mock, Run());', 'act-expect', 0),
        ('Act', 'ASSERT_TRUE(n);', 'act-expect', 0),
        ('Assert_3', 'run(); // [手順] - run', 'assert-step', 1),
        ('Act', 'run(); // [手順] - run', 'assert-step', 0),
        ('Arrange', '// [Pre-Assert確認_正常系] - check', 'pre-assert-phase', 1),
        ('Assert', '// [Pre-Assert手順] - run', 'pre-assert-phase', 1),
        ('Pre-Assert_2', '// [Pre-Assert手順] - run', 'pre-assert-phase', 0),
        ('Cleanup', 'EXPECT_CALL(mock, Run()).Times(1); // [Pre-Assert確認_正常系] - called', 'pre-assert-phase', 0),
        ('Cleanup', 'run(); // [Pre-Assert手順] - run', 'pre-assert-phase', 1),
        ('Arrange', 'ON_CALL(mock, Run()).WillByDefault([] {\nEXPECT_TRUE(ok); // [Pre-Assert確認_正常系] - ok\n});', 'pre-assert-phase', 0),
        ('Arrange', 'EXPECT_CALL(mock, Run()).WillOnce([] {\nEXPECT_TRUE(ok); // [Pre-Assert確認_正常系] - ok\n}); // [Pre-Assert手順] - setup', 'pre-assert-phase', 1),
        ('Assert', '// [状態確認] - n が 1 であること。(成功したことの確認)', 'state-check-expectation', 1),
        ('Assert', '// [確認_正常系] - n が 1 であること。(成功したことの確認)', 'state-check-expectation', 0),
        ('Arrange', '// [状態確認] - n が 1 であること。', 'state-check-expectation', 0),
        ('Assert', '// [確認_正常系] - "`n`" と等しく、\'`\' であること。', 'backtick', 0),
        ('Assert', '// 普通の `comment`', 'backtick', 0),
        ('Act', 'run_task(); // [手順] - run_task を呼び出す。', 'function-paren', 1),
        ('Act', 'run_task(); // [手順] - run_task() を呼び出す。', 'function-paren', 0),
        ('Act', 'run_task(); // [手順] - "run_task" と \'r\' を指定して run_task() を呼び出す。', 'function-paren', 0),
        ('Act', 'mmap(); // [手順] - mmap.dat を開いて mmap() を呼び出す。', 'function-paren', 0),
        ('Act', 'run_task(); // [手順] - obj.run_task と ns::run_task を読む。', 'function-paren', 0),
        ('Act', 'int count = count_items(); // [手順] - count を数える。', 'function-paren', 0),
        ('Act', 'RUN_ALL(); // [手順] - RUN_ALL を実行する。', 'function-paren', 0),
        ('Act', 'ab(); // [手順] - ab を実行する。', 'function-paren', 0),
        ('Act', 'run_task(); // 通常のコメントの run_task は対象外', 'function-paren', 0),
        ('Assert', 'EXPECT_EQ(0, run_task()); // [確認_正常系] - run_task の戻り値が 0 であること。', 'function-paren', 1),
    ]
    for tag in ['状態', '状態確認', '手順', 'Pre-Assert手順', 'Pre-Assert確認_正常系', '確認_異常系']:
        phase_cases.append(('Assert', f'// [{tag}] - `name`', 'backtick', 2))
    for phase, statement, suffix, count in phase_cases:
        original = f"TEST_F(sampleTest, phase_rules) {{\n// {phase}\n{statement}\n}}\n"
        c = DiagnosticCollector()
        style_by_mode(original, "cpp", collector=c)
        findings = [f for f in c.findings if f.rule == 'test-comment-' + suffix]
        passed = len(findings) == count and all(f.original == f.corrected for f in findings)
        print(f"{'✓' if passed else '✗'} フェーズ診断 {phase} {suffix}: {len(findings)} / {count}")
        if not passed:
            all_passed = False

    # サブ手順と本体外は新規規則の対象外。
    original = ('// [サブ手順 名前=helper]\nvoid helper() {\n'
                '// Assert\n// [手順] - `run`\n// [Pre-Assert手順] - run\n'
                '}\n// [サブ手順終了]\n')
    c = DiagnosticCollector()
    style_by_mode(original, "cpp", collector=c)
    passed = not c.findings
    print(f"{'✓' if passed else '✗'} 新規規則のサブ手順除外")
    if not passed:
        all_passed = False

    # _format_findings_stylish: 出力フォーマット テスト
    c = DiagnosticCollector()
    c.set_line(3)
    c.add(5, "第3章", "第 3 章", "fullwidth-halfwidth-space", "", "全角/半角境界スペース")
    output = _format_findings_stylish("test.md", c.findings)
    passed = (
        "test.md" in output
        and "3:5" in output
        and '"第3章"' in output
        and '"第 3 章"' in output
        and "fullwidth-halfwidth-space" in output
        and "1 problem found" in output
    )
    status = "✓" if passed else "✗"
    print(f"\n{status} _format_findings_stylish 出力フォーマット")
    if not passed:
        all_passed = False
        print(f"  出力:\n{output}")

    # _format_findings_stylish: 辞書出典あり
    c = DiagnosticCollector()
    c.set_line(1)
    c.add(1, "サーバ", "サーバー", "dict-replace", "/path/to/10_microsoft.json", "辞書 replace")
    output = _format_findings_stylish("test.md", c.findings)
    passed = "10_microsoft.json" in output
    status = "✓" if passed else "✗"
    print(f"\n{status} _format_findings_stylish 辞書出典表示")
    if not passed:
        all_passed = False

    # _format_findings_stylish: NBSP は可視化して表示
    c = DiagnosticCollector()
    c.set_line(1)
    c.add(2, "\u00A0", " ", "nbsp-space", "", "NBSP を半角スペースに変換")
    output = _format_findings_stylish("test.md", c.findings)
    passed = '"\\u00A0"' in output and '" "' in output and "nbsp-space" in output
    status = "✓" if passed else "✗"
    print(f"\n{status} _format_findings_stylish NBSP 表示")
    if not passed:
        all_passed = False

    # CLI dry-run: テスト コメント不足を表示して失敗し、--check では対象外にする
    source = (
        "TEST(sampleTest, missing_comment)\n"
        "{\n"
        "    EXPECT_EQ(1, result);\n"
        "}\n"
    )
    try:
        with tempfile.TemporaryDirectory() as tmp_dir:
            input_path = os.path.join(tmp_dir, "sample.cc")
            with open(input_path, "w", encoding="utf-8") as handle:
                handle.write(source)
            dry_run_stdout = io.StringIO()
            with contextlib.redirect_stdout(dry_run_stdout):
                dry_run_exit_code = main(
                    [input_path, "--mode", "cpp", "--dry-run"]
                )
            check_stdout = io.StringIO()
            check_stderr = io.StringIO()
            with contextlib.redirect_stdout(check_stdout):
                with contextlib.redirect_stderr(check_stderr):
                    check_exit_code = main(
                        [input_path, "--mode", "cpp", "--check"]
                    )
            with open(input_path, "r", encoding="utf-8") as handle:
                unchanged = handle.read()
        dry_run_output = dry_run_stdout.getvalue()
        passed = (
            dry_run_exit_code == 1
            and "test-comment-assertion-check" in dry_run_output
            and "3:5" in dry_run_output
            and check_exit_code == 0
            and check_stdout.getvalue() == ""
            and check_stderr.getvalue() == ""
            and unchanged == source
        )
    except Exception:
        passed = False
        dry_run_output = ""
        check_exit_code = -1
        unchanged = ""
    status = "✓" if passed else "✗"
    print(f"\n{status} CLI dry-run テストコメント診断")
    if not passed:
        all_passed = False
        print(f"  dry-run 出力: {dry_run_output!r}")
        print(f"  check 終了コード: {check_exit_code}")
        print(f"  更新後: {unchanged!r}")

    # 新規の 6 診断があっても --in-place はソースを変更しない。
    source = (
        "TEST(sampleTest, diagnostic_only) {\n"
        "// Act\n"
        "EXPECT_TRUE(ok); // [確認_正常系] - ok\n"
        "// Assert\n"
        "run(); // [手順] - run\n"
        "// [Pre-Assert手順] - run\n"
        "// [状態] - `name`\n"
        "// [状態確認] - ok であること。(成功したことの確認)\n"
        "}\n"
    )
    with tempfile.TemporaryDirectory() as tmp_dir:
        input_path = os.path.join(tmp_dir, "diagnostic.cc")
        with open(input_path, "w", encoding="utf-8") as handle:
            handle.write(source)
        with contextlib.redirect_stdout(io.StringIO()):
            exit_code = main([input_path, "--mode", "cpp", "--in-place"])
        with open(input_path, "r", encoding="utf-8") as handle:
            unchanged = handle.read()
    c = DiagnosticCollector()
    style_by_mode(source, "cpp", collector=c)
    passed = exit_code == 0 and unchanged == source and {
        f.rule for f in c.findings
    } == {
        'test-comment-act-expect', 'test-comment-assert-step',
        'test-comment-pre-assert-phase', 'test-comment-backtick',
        'test-comment-state-check-expectation', 'test-comment-function-paren',
    }
    print(f"{'✓' if passed else '✗'} CLI in-place 新規診断は自動修正しない")
    if not passed:
        all_passed = False

    # CLI in-place: 着手時メッセージを先に出力する
    original_cwd = os.getcwd()
    try:
        with tempfile.TemporaryDirectory() as tmp_dir:
            input_path = os.path.join(tmp_dir, "sample.md")
            with open(input_path, "w", encoding="utf-8") as handle:
                handle.write("ファイルディスクリプタ")
            stdout_buffer = io.StringIO()
            try:
                os.chdir(tmp_dir)
                with contextlib.redirect_stdout(stdout_buffer):
                    exit_code = main([input_path, "--mode", "markdown", "--in-place"])
            finally:
                os.chdir(original_cwd)
            with open(input_path, "r", encoding="utf-8") as handle:
                updated = handle.read()
        output = stdout_buffer.getvalue()
        passed = (
            exit_code == 0
            and f"Processing: {input_path}" in output
            and f"Modified: {input_path}" in output
            and output.index(f"Processing: {input_path}") < output.index(f"Modified: {input_path}")
            and updated == "ファイル記述子\n"
        )
    except Exception:
        passed = False
        output = ""
        updated = ""
    finally:
        os.chdir(original_cwd)
    status = "✓" if passed else "✗"
    print(f"\n{status} CLI in-place progress output")
    if not passed:
        all_passed = False
        print(f"  出力: {output!r}")
        print(f"  更新後: {updated!r}")

    # CLI in-place / --output: 元の改行コード (LF / CRLF) を保持する
    with tempfile.TemporaryDirectory() as tmp_dir:
        lf_path = os.path.join(tmp_dir, "lf.md")
        crlf_path = os.path.join(tmp_dir, "crlf.md")
        out_lf_path = os.path.join(tmp_dir, "out_lf.md")
        with open(lf_path, "w", encoding="utf-8", newline="") as handle:
            handle.write("# 見出し\n\n日本語ABC。\n")
        with open(crlf_path, "w", encoding="utf-8", newline="") as handle:
            handle.write("# 見出し\r\n\r\n日本語ABC。\r\n")
        with contextlib.redirect_stdout(io.StringIO()):
            lf_exit = main([lf_path, "--mode", "markdown", "--in-place"])
            crlf_exit = main([crlf_path, "--mode", "markdown", "--in-place"])
            out_exit = main([lf_path, "--mode", "markdown", "--output", out_lf_path])
        with open(lf_path, "r", encoding="utf-8", newline="") as handle:
            lf_updated = handle.read()
        with open(crlf_path, "r", encoding="utf-8", newline="") as handle:
            crlf_updated = handle.read()
        with open(out_lf_path, "r", encoding="utf-8", newline="") as handle:
            out_lf_written = handle.read()
    passed = (
        lf_exit == 0
        and crlf_exit == 0
        and out_exit == 0
        and lf_updated == "# 見出し\n\n日本語 ABC。\n"
        and crlf_updated == "# 見出し\r\n\r\n日本語 ABC。\r\n"
        and out_lf_written == "# 見出し\n\n日本語 ABC。\n"
    )
    status = "✓" if passed else "✗"
    print(f"\n{status} CLI in-place / output preserves line endings")
    if not passed:
        all_passed = False
        print(f"  LF 更新後: {lf_updated!r}")
        print(f"  CRLF 更新後: {crlf_updated!r}")
        print(f"  --output LF: {out_lf_written!r}")

    print("\n" + "=" * 60)
    print("すべてのテストに合格しました" if all_passed else "一部のテストに失敗しました")
    return all_passed


def _format_findings_stylish(filepath: str, findings: List[Finding]) -> str:
    """textlint 風のフォーマットで Finding 一覧を文字列に変換する。"""
    def _display_fragment(fragment: str) -> str:
        return (
            fragment
            .replace("\\", "\\\\")
            .replace("\u00A0", "\\u00A0")
            .replace("\t", "\\t")
            .replace("\r", "\\r")
            .replace("\n", "\\n")
        )

    lines = [filepath]
    for f in sorted(findings, key=lambda f: (f.line, f.column)):
        source_info = f" ({os.path.basename(f.source)})" if f.source else ""
        lines.append(
            f'  {f.line}:{f.column}\t"{_display_fragment(f.original)}" → "{_display_fragment(f.corrected)}"\t{f.rule}{source_info}'
        )
    lines.append("")
    count = len(findings)
    lines.append(f"  {count} problem{'s' if count != 1 else ''} found")
    return "\n".join(lines) + "\n"


def _build_parser(prog: str, description: str, allow_mode_option: bool):
    import argparse

    parser = argparse.ArgumentParser(prog=prog, description=description)
    parser.add_argument("input", nargs="?", help="入力ファイル (省略時は標準入力)")
    parser.add_argument("-o", "--output", help="出力ファイル (省略時は標準出力)")
    parser.add_argument("--test", action="store_true", help="テストを実行")
    parser.add_argument("--check", action="store_true", help="変更が必要かチェックのみ (変更が必要な場合は終了コード 1)")
    parser.add_argument("--dry-run", action="store_true", help="変更を適用せず、検出された変更をルール名付きで表示する")
    parser.add_argument("-i", "--in-place", action="store_true", help="入力ファイルを直接上書きする")
    parser.add_argument(
        "--migrate-table-caption",
        action="store_true",
        help=(
            "表の直後の Table: 段落を、すべて直前の表のキャプションとして表の前へ移す。"
            "後置きだけで書かれた文書の移行専用で、ほかの整形は行わない。"
            "前置きで書かれた文書には使わない"
        ),
    )
    if allow_mode_option:
        parser.add_argument(
            "--mode",
            default="auto",
            choices=["auto", "markdown", "c", "cpp", "csharp", "python", "shell", "make", "text"],
            help="入力の構文モード。auto の場合はファイル名から推定する",
        )
    return parser


def _resolve_mode(input_path: Optional[str], requested_mode: str, default_mode: str) -> str:
    if requested_mode != "auto":
        return requested_mode
    if default_mode != "auto":
        return default_mode
    if not input_path:
        raise ValueError("--mode auto を標準入力に対して使用する場合は mode を明示してください")
    return detect_mode_from_path(input_path)


def _detect_line_ending(text: str) -> str:
    """テキスト内の主要な改行コード ("\\r\\n", "\\n", "\\r") を判定する。"""
    crlf_count = text.count("\r\n")
    lf_count = text.count("\n") - crlf_count
    cr_count = text.count("\r") - crlf_count
    if crlf_count == 0 and lf_count == 0 and cr_count == 0:
        return "\n"
    if lf_count >= crlf_count and lf_count >= cr_count:
        return "\n"
    if crlf_count >= cr_count:
        return "\r\n"
    return "\r"


def main(
    argv: Optional[Sequence[str]] = None,
    default_mode: str = "auto",
    prog: str = "text_style_jp",
    description: str = "日本語テキスト スタイリングコマンド",
    allow_mode_option: bool = True,
) -> int:
    import sys

    parser = _build_parser(prog, description, allow_mode_option)
    args = parser.parse_args(argv)

    if args.test:
        return 0 if run_tests() else 1

    if args.in_place and not args.input:
        parser.error("--in-place を使用する場合は入力ファイルを指定してください")

    if args.in_place:
        print(f"Processing: {args.input}", flush=True)

    if args.input:
        with open(args.input, "r", encoding="utf-8", newline="") as handle:
            raw_text = handle.read()
        line_ending = _detect_line_ending(raw_text)
        text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    else:
        raw_text = sys.stdin.read()
        line_ending = "\n"
        text = raw_text.replace("\r\n", "\n").replace("\r", "\n")

    requested_mode = getattr(args, "mode", "auto")
    mode = _resolve_mode(args.input, requested_mode, default_mode)

    if args.migrate_table_caption:
        # 移行ではキャプションの移動だけを行い、ほかの整形規則は適用しない。
        def transform(source, collector=None):
            return apply_table_caption_position(source, mode, collector=collector, migrate=True)
    else:
        def transform(source, collector=None):
            return style_by_mode(source, mode, collector=collector)

    if args.dry_run:
        collector = DiagnosticCollector()
        styled = transform(text, collector=collector)
        record_unattributed_line_changes(text, styled, collector)
        if collector.findings:
            sys.stdout.write(_format_findings_stylish(args.input or "(stdin)", collector.findings))
            return 1
        return 0

    styled = transform(text)

    if args.check:
        if text != styled:
            print(f"スタイリングが必要です: {args.input or '(stdin)'}", file=sys.stderr)
            return 1
        return 0

    if args.in_place:
        if text != styled:
            with open(args.input, "w", encoding="utf-8", newline=line_ending) as handle:
                handle.write(styled)
            print(f"Modified: {args.input}")
        else:
            print(f"No changes: {args.input}")
        return 0

    if args.output:
        with open(args.output, "w", encoding="utf-8", newline=line_ending) as handle:
            handle.write(styled)
        return 0

    sys.stdout.write(styled)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

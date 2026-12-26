# 発行処理の保守と検証

## Windows の文字コード

日本語出力が文字化けする場合や `UnicodeEncodeError` が発生する場合は、使用しているコンソールと Python の出力エンコーディングを確認します。  
Windows コンソールでコード ページを変更する必要がある場合は `chcp 65001` を使用します。  
Python の UTF-8 モードは `python -X utf8` で指定できます。  
日本語出力を持つスクリプトでは、既存の `sys.stdout.reconfigure(encoding="utf-8")` と stderr の設定に合わせます。

`python bin/text_style_jp.py --test` は一時ディレクトリへ書き込みます。  
書き込みが拒否された場合は、実行環境で許可された一時ディレクトリを `TMPDIR`、`TEMP`、`TMP` に指定できるか確認します。  
権限の拡大は実行環境の規則に従い、サンドボックス外実行を一律の前提にしません。

## HTML テンプレートと CSS

`styles/html/html-template.html` は Pandoc テンプレートです。  
インライン JavaScript の literal `$` は `$$` にエスケープします。  
正規表現の末尾アンカーも対象です。  
追加後は局所発行で表示とログを確認し、`Error compiling template` がないことを確認します。

テンプレートなどの変更が入力 Markdown のタイムスタンプ判定へ反映されない場合は、対象の生成出力を特定して再生成します。  
削除や退避の前に、絶対パスが対象ワークスペースの生成先であることを確認します。  
全ページの再生成は全体への影響を確認する必要がある場合に限定します。  
発行コマンドの作業ディレクトリは docsfw ルート、`--workspaceFolder` は発行するワークスペースの絶対パスです。

```bash
bash bin/pub_markdown.sh --workspaceFolder=/path/to/workspace --details=both --docxOutput=true
```

DOCX のオプションは `--docxOutput=` です。  
`--docx=` は使用しません。

## 静的発行と動的発行

静的発行の規則を変更する場合は、`livedocs/` のステージングにも同じ規則が必要か確認します。  
検証対象は変更した形式と影響する経路から選択し、すでに得た同じ結果を繰り返し生成しません。

## Pandoc の版を上げる場合

数式の指定は `bin_internal/pandoc-defaults/` の defaults ファイルで行います。  
CLI の `--mathjax` は Pandoc 3.11 以降で非推奨であり、変換のたびに警告が出るため使用しません。  
置き換え先の `--math-method` と defaults キー `math-method` は Pandoc 3.9 が解釈できないため、どの版も解釈できる `html-math-method` を使います。

MathJax の URL は `bin_internal/pandoc-defaults/math-mathjax.yaml` で MathJax 3 に固定します。  
URL を省略すると、読み込む MathJax が Pandoc 3.9 では 3、Pandoc 3.11 以降では 4 になり、動的発行 (`livedocs/mkdocs.yml.in`) と版がずれます。

数式方法の既定は、Pandoc 3.11 以降では `mathml` です。  
`mathLatexEnable: false` のときも `bin_internal/pandoc-defaults/math-plain.yaml` で `plain` を明示し、Pandoc 3.9 と同じ出力を保ちます。

pandoc-crossref は Pandoc の版に合わせた実行ファイルが必要です。  
版が異なると `pandoc-crossref was compiled with pandoc ...` の警告が出ます。  
内部のデータ形式の版 (pandoc-types) も異なる場合は、`Incompatible API versions` のエラーで変換が失敗します。  
Pandoc 3.15 に対しては pandoc-crossref 0.3.27 を使用します。

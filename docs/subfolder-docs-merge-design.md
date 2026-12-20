# 追加ドキュメント サブフォルダー機能

## 概要

`pub_markdown_core.sh` によるドキュメント発行処理において、指定したドキュメント ルートを、メインの `mdRoot` (既定値: `docs`) 配下にマージします。

### 背景

補助ディレクトリや外部フレームワークを含むプロジェクトでは、各領域 (`doxyfw`, `testfw`, `makefw`, `.claude/skills` 等) ごとに独自のドキュメント ルートを持つ場合があります。  
これらを統合的に発行するために、各ドキュメント ルートをメイン プロジェクトの `docs` 配下にあるかのように扱います。

## 設定

### 設定ファイル

`pub_markdown.config.yaml` で追加ドキュメント サブフォルダーを指定します。

```yaml
# 追加ドキュメントサブフォルダー機能
# alias=path 形式で追加ドキュメントサブフォルダーをスペース区切りで指定
# 空または未指定の場合は機能無効、値には $VAR または ${VAR} 形式の環境変数を使用可能
mergeSubfolderDocs: doxyfw=framework/doxyfw/docs makefw=framework/makefw/docs testfw=framework/testfw/docs docsfw=${DOCSFW_HOME}/docs skills=.claude/skills
```

### 設定値

Table: mergeSubfolderDocs の設定値に応じた動作

| 設定値 | 動作 |
|--------|------|
| 空または未指定 | 機能無効 |
| `alias=path` | 表示名と実パスを分離して使用 |
| `*=prefix/*/suffix` | 実在するディレクトリをバイト順 (C ロケールの順) に展開し、`*` のディレクトリ名を別名として使用 |

`path` はワークスペース ルートからの相対パス、またはワークスペース配下を指す絶対パスで指定し、マージ対象ディレクトリそのものを指します。  
`path` には `$DOCSFW_HOME/docs` や `${DOCSFW_HOME}/docs` のように、Shell 形式の環境変数を使用できます。未定義の環境変数を参照した場合はエラーです。  
`path` が存在しない、またはディレクトリではない場合は warning を出力してその項目だけを対象外にし、残りの項目で処理を継続します。  
`alias` 省略記法はサポートしません。

### ワイルドカード (*) による展開

別名に `*` を 1 個、パスに独立したパス要素として `*` を 1 個指定すると (例: `*=app/*/docs`)、`alias=path` の個別指定と併用できます。  
`*` の展開規則は、Pandoc による静的発行 (`bin_internal/pub_markdown_core.sh`) と MkDocs による動的発行 (`livedocs/bin/stage_livedocs.py` の `parse_merge_subfolder_docs`) で共通です。

- `*` の親ディレクトリ直下にある、先頭が `.` でない実在ディレクトリだけを候補とし、展開結果のディレクトリが実在する場合だけ対象に含めます。
- 展開したディレクトリ名をそのまま別名とします (例: `app/calc.net/docs` は `calc.net=app/calc.net/docs` と同じ扱いです)。
- 展開順はロケールに依存するシェルのグロブの順ではなく、UTF-8 バイト順 (C ロケールの順) とします。このため `calc` は `calc.net` より前になります。
- 親ディレクトリが存在しない場合は warning を出力して対象外にします。
- `*` を別名またはパスの一部にだけ含めたり、複数個指定したりした不正な記法は、静的発行ではエラー終了、動的発行では warning を出力して対象外にします。

## パス変換ルール

### 基本ルール

Table: サブフォルダー統合における実パスと仮想パスの変換規則

| 種類 | 実パス | 仮想パス |
|------|--------|----------|
| 追加ドキュメント サブフォルダー配下のドキュメント | `{configuredPath}/{path}` | `{mdRoot}/{alias}/{path}` |
| メイン ドキュメント | `{mdRoot}/{path}` | `{mdRoot}/{path}` |

### パス変換の具体例

Table: makefw および testfw ドキュメントのパス変換具体例

| ステップ | makefw の例 | testfw の例 |
|----------|-------------|-------------|
| 実パス | `framework/makefw/docs/make-local.md` | `framework/testfw/docs/how-to-mock.md` |
| 仮想パス | `docs/makefw/make-local.md` | `docs/testfw/how-to-mock.md` |
| mdRoot からの相対 | `makefw/make-local.md` | `testfw/how-to-mock.md` |
| HTML 出力 | `docs/ja/html/makefw/make-local.html` | `docs/ja/html/testfw/how-to-mock.html` |

alias を使用する例:

Table: エイリアスを使用したパス変換の具体例

| ステップ | docsfw の例 |
|----------|-------------|
| 設定値 | `docsfw=framework/docsfw/docs` |
| 実パス | `framework/docsfw/docs/pipeline.md` |
| 仮想パス | `docs/docsfw/pipeline.md` |
| HTML 出力 | `docs/ja/html/docsfw/pipeline.html` |

## relativeFile パラメーター

### 受け入れ可能なパス形式

`mergeSubfolderDocs` が指定されている場合、`relativeFile` に次のパス形式を受け入れます。

Table: relativeFile パラメーターで指定可能なパス形式と動作

| パス形式 | 例 | 動作 |
|----------|-----|------|
| メイン mdRoot パス | `docs/build-design.md` | 従来どおり処理 |
| 実パス (主) | `framework/makefw/docs/make-local.md` / `framework/docsfw/docs/pipeline.md` / `.claude/skills/create-mock/SKILL.md` | 実パスを内部で仮想パスに変換して処理 |
| 仮想パス (拡張) | `docs/makefw/make-local.md` | 仮想パスを実パスに変換して処理 |

### ディレクトリ指定時の動作

Table: ディレクトリ指定時のパスと処理対象

| 指定パス | 処理対象 |
|----------|----------|
| `docs` | メイン mdRoot + 指定ドキュメント ルート |
| `docs/makefw` | makefw のドキュメント ルート配下のみ |
| `framework/makefw/docs` | makefw のドキュメント ルート配下のみ (実パス指定) |
| `docs/docsfw` | `framework/docsfw/docs` 配下のみ |
| `framework/docsfw/docs` | `framework/docsfw/docs` 配下のみ (実パス指定) |
| `docs/skills` | `.claude/skills` 配下のみ |
| `.claude/skills` | `.claude/skills` 配下のみ (実パス指定) |

## 目次生成

`\toc` コマンドによる目次生成時、指定ドキュメント ルートの内容も含まれます。  
追加ドキュメント サブフォルダー全体を結合するのは、メイン `mdRoot` 自体を起点とする目次だけです。  
追加ドキュメント サブフォルダー配下のファイルから生成する目次は、その仮想サブツリーだけを起点にします。

目次リンクの生成例:

```markdown
- 📁 [makefw](makefw/index.md)
  - 📄 [make-local.md](makefw/make-local.md)
  - 📄 [template-auto-selection.md](makefw/template-auto-selection.md)
```

## ネストしたドキュメント ルート

ネストしたドキュメント ルートも処理可能です。

```yaml
# 例: testfw/gtest も対象にする場合
mergeSubfolderDocs: doxyfw=framework/doxyfw/docs makefw=framework/makefw/docs testfw=framework/testfw/docs testfw/gtest=framework/testfw/gtest/docs docsfw=framework/docsfw/docs
```

この場合のパス変換:

Table: ネストしたドキュメント ルートにおけるパス変換と出力例

| 実パス | 仮想パス | HTML 出力 |
|--------|----------|-----------|
| `framework/testfw/gtest/docs/MANUAL_BUILD.md` | `docs/testfw/gtest/MANUAL_BUILD.md` | `docs/ja/html/testfw/gtest/MANUAL_BUILD.html` |

## 相対リンクの読み替え

追加ドキュメント サブフォルダー配下の文書に含まれる相対リンクは、実パスで解決したあと、発行時の仮想パス間の相対リンクへ読み替えます。  
この処理は、メイン `mdRoot` と追加ドキュメント サブフォルダーの間、追加ドキュメント サブフォルダー同士の間でも適用されます。

例:

Table: ドキュメント統合に伴う相対リンク読み替え例

| 元文書の実パス | 元リンク | 仮想配置でのリンク |
|---|---|---|
| `.agents/skills/README.md` | `../../app/example/docs/skill-sync.md` | `../example/skill-sync.md` |

外部 URL とアンカーのみのリンクは、この処理による読み替え対象外です。  
公開対象外ファイルへの相対リンクは、対象ファイルを追加せず、表示文字列と元のリンク先を残した非リンクの参照へ変換します。  
共通するリンク解決の規則は [リンク解決の規則](link-resolution.md) を参照してください。

## 制約事項

1. **エントリ形式**: `mergeSubfolderDocs` は `alias=path` 形式と、`alias` および独立したパス要素の双方に 1 個の `*` を使うワイルドカード形式 (`*=app/*/docs` など) だけを受け付けます。旧形式や alias 省略記法はエラーです。
2. **親ディレクトリ指定の禁止**: 指定した `path` の直下に `mdRoot` ディレクトリが存在する場合は、旧形式とみなしてエラーにします。`framework/makefw` ではなく `framework/makefw/docs` を指定してください。
3. **サブディレクトリ名の衝突**: メイン `mdRoot` 配下に同名のディレクトリが存在する場合は、メイン側を優先します。
4. **欠損パスの扱い**: 存在しない `path` は warning を出力して対象外にし、パス変換と目次生成には実在して検出された項目だけを使用します。

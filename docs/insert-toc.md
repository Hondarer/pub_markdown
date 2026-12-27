# Pandoc 目次挿入 Lua フィルター (insert-toc.lua)

## 概要

この Lua フィルターは、指定された Markdown ファイルが存在する階層配下の Markdown ファイルから、自動的に目次リストを生成し、対象ファイルに挿入します。

### 出力形式

生成される目次は次の形式で出力されます:

- **ファイル**: `📄 [ファイル名](パス) <br/>     説明文`
- **ディレクトリ** (index.md あり): `📁 [ディレクトリ名](パス) <br/>     説明文`
- **ディレクトリ** (index.md なし): `📁 ディレクトリ名`
- **ネストした項目**: 1 階層あたり半角スペース 4 個で字下げします。

ファイル名/ディレクトリ名がリンク テキストとして表示され、Markdown ファイル内の最初の見出し (`# タイトル`) が説明文として表示されます。

ディレクトリ名は、発行先での名前です。  
たとえば、`app/calc/docs` を `mergeSubfolderDocs` で `calc` として取り込む場合は、どのページの目次でも `calc` と表示します。  
`app/calc/docs` の文書に、自身のディレクトリも載せる目次 (`exclude-basedir=false`) を記述した場合も同じです。

## 目次挿入の書式

### 基本書式

Pandoc Lua フィルターの慣例に従い、`\toc` コマンドを使用します。

```markdown
\toc
```

### パラメーター付き書式

```markdown
\toc depth=1 exclude="temp.md" exclude="draft/*" exclude-basedir=true
```

### 書式の特徴

- `\newpage`, `\pagebreak` 等の既存 Pandoc コマンドと一貫性を持ちます。
- インライン記述で設定が完結します。
- 同一文書内で異なる設定の目次を複数配置可能です。

## パラメーター仕様

### 階層数指定 (depth)

```text
現在のディレクトリ/
+-- index.md           # 階層0 (自身、目次挿入対象)
+-- file1.md           # 階層0 (現在のディレクトリ)
+-- subfolder1/        # 階層1 (1階層下)
|  +-- file2.md       # 階層1
|  +-- subsubfolder/  # 階層2 (2階層下)
|      +-- file3.md   # 階層2
+-- subfolder2/        # 階層1 (1階層下)
    +-- file4.md       # 階層1
```

指定方法を次に示します。

- `depth=0`: 現在のディレクトリのみ (既定)
- `depth=1`: 現在のディレクトリ + 1 階層下まで
- `depth=2`: 現在のディレクトリ + 2 階層下まで
- `depth=-1`: 制限なし (全階層を掘り下げ)

### 除外パターン (exclude)

指定方法を次に示します。

```markdown
\toc exclude="temp.md"                    # 単一ファイル除外
\toc exclude="draft/*"                    # パターン除外
\toc exclude="temp.md" exclude="draft/*"  # 複数除外
```

除外パターン例を次に示します。

- `"README.md"`: 特定ファイル
- `"draft/*"`: ディレクトリ配下全て
- `"*.tmp"`: 拡張子による除外
- `"temp.md"`: 特定ファイル名

YAML front matter に `pub_markdown.skip: true` を定義した Markdown は `\toc` の目次生成対象から常に除外されます。

### 簡潔タイトルの指定 (short-title)

`\toc` 一覧に表示するタイトルを、ドキュメント本文の `#` 見出しとは別に設定できます。HTML ナビゲーション ツリーにも同じタイトルが使われます。

YAML front matter に `short-title` 系フィールドを記述します。

```yaml
---
short-title: "CalcException.cs"
---
```

言語別・詳細別のバリアントを持ちます (`<lang>` は `ja` / `en`)。

Table: short-title フィールド名と適用条件一覧

| フィールド名 | 適用条件 |
|---|---|
| `short-title` | 常に適用 (ベース) |
| `short-title-<lang>` | 指定言語のビルド時 |
| `short-title-details` | details=true のビルド時 |
| `short-title-<lang>-details` | 指定言語 かつ details=true のビルド時 |

採用優先順位 (details=true、lang=ja の場合):  
`short-title-ja-details` > `short-title-ja` > `short-title-details` > `short-title`

details=false の場合: `short-title-ja` > `short-title`

`short-title` 系フィールドが指定されていない場合は、従来どおり `#` 見出し由来のタイトルを使用します。

なお、ブラウザーのタブ `<title>`、検索インデックス、本文 H1 は `short-title` の影響を受けません。

### 起点ディレクトリ指定 (basedir)

目次生成の起点となるディレクトリを指定します。指定しない場合は、`\toc` コマンドが記述されているファイルの存在するディレクトリが起点となります。

指定方法を次に示します。

```markdown
\toc basedir="docs"           # 現在のディレクトリからの相対パス
\toc basedir="docs/api"       # サブディレクトリを指定
\toc basedir="../other"       # 親ディレクトリからの相対パス
```

#### パス指定の基準

- **相対パス**: `\toc` コマンドが記述されているファイルの存在するディレクトリからの相対パス
- **絶対パス**: サポートされません (相対パスのみ)

#### 使用例

プロジェクト ルートの `index.md` から、`docs/` サブディレクトリ配下の目次を生成する場合:

```text
project/
+-- index.md          # \toc basedir="docs" を記述
+-- README.md
+-- docs/
    +-- guide.md
    +-- api/
        +-- reference.md
```

`index.md` 内で次のように記述:

```markdown
# ドキュメント一覧

\toc basedir="docs" depth=-1
```

生成される目次:

```markdown
- 📄 [guide.md](docs/guide.md) <br/>     ガイド
- 📁 [api](docs/api/index.md) <br/>     API
    - 📄 [reference.md](docs/api/reference.md) <br/>     リファレンス
```

**注意**: 生成されるリンクは、`\toc` コマンドが記述されているファイルからの相対パスになります。

### 基準ディレクトリ除外 (exclude-basedir)

目次生成時に、基準ディレクトリ自体を目次から除外し、直下のファイル/ディレクトリを第一階層として表示します。

指定方法を次に示します。

```markdown
\toc depth=-1 exclude-basedir=true
```

#### 使用例

`docs/README.md` で次のように記述した場合:

```markdown
## 関連ドキュメント

\toc depth=-1 exclude="doxybook2/*" exclude-basedir=true
```

**exclude-basedir=false (既定)**:

```markdown
- 📁 [docs](index.md) <br/>     Document of c-modernization-kit
    - 📄 [about-modern-development.md](about-modern-development.md) <br/>     レガシー C コードにモダン手法を適用する全体像
    - 📄 [build-design.md](build-design.md) <br/>     クロス プラットフォーム ビルド システムの実装
```

**exclude-basedir=true**:

```markdown
- 📄 [about-modern-development.md](about-modern-development.md) <br/>     レガシー C コードにモダン手法を適用する全体像
- 📄 [build-design.md](build-design.md) <br/>     クロス プラットフォーム ビルド システムの実装
```

#### 用途

- プロジェクト ルートのドキュメントで、自身のディレクトリ名を表示せずに直下のファイルを列挙したい場合
- 目次の階層を 1 つ浅くして、よりフラットな構造で表示したい場合

### 初期展開階層 (open-level)

Pandoc HTML と MkDocs では、`open-level` で目次の初期展開階層を指定できます。  
省略時と `0` はすべて折りたたみ、正整数は指定階層まで展開、負整数はすべて展開します。  
詳細と履歴復元の規則は [展開可能リスト](collapsible-list.md) を参照してください。

### 既定値

Lua フィルター内で定義される既定値は次のとおりです。

```lua
local defaults = {
    depth = 0,                  -- 現在のディレクトリのみ
    exclude = {},               -- 除外なし
    basedir = "",               -- 起点ディレクトリ指定なし（現在のディレクトリ）
    ["exclude-basedir"] = false -- 基準ディレクトリを除外しない
}
```

## 使用例

### 基本的な使用例

#### 最小構成

```markdown
\toc
```

実行結果 (現在のディレクトリのみ)。

```markdown
- 📄 [chapter1.md](chapter1.md) <br/>     Chapter 1: イントロダクション
- 📄 [chapter2.md](chapter2.md) <br/>     Chapter 2: 基本操作
```

**出力形式**:

- ファイル/ディレクトリ名をリンク テキストとして表示
- `<br/>     ` (5 つの `&nbsp;`) の後に Markdown ファイル内の見出し (説明文) を表示

#### 1 階層下まで指定

```markdown
\toc depth=1
```

実行結果。

ディレクトリ索引として扱える Markdown が存在する場合は、階層名に `index.md` へのリンクが生成されます。そうでない場合は、階層名はリンクなし項目となります。

**ファイル優先順位**:

- `index.md` > `README.md` > `SKILL.md`
- 大文字小文字は正規化 (`INDEX.md` → `index.md` として処理)

**並び順**:

- 同じ階層のファイルとディレクトリは混在させ、名前の大文字小文字を無視したアルファベット順で表示
- 多段階層では、各階層ごとに同じ規則で並べ、親ディレクトリ配下の項目を親の直後に表示

**階層名の表示ロジック**:

1. ディレクトリ索引が存在する場合:
    - ディレクトリ名をリンク テキストとして表示
    - 採用された Markdown 内の最初の `# タイトル` を説明文として表示
    - タイトルがない場合 → 説明文は表示されません。
2. ディレクトリ索引が存在しない場合:
    - ディレクトリ名のみ表示されます (リンクなし、説明文なし)。

```markdown
# プロジェクト概要

- 📄 [build-design.md](build-design.md) <br/>     ビルド設計
- 📄 [intro.md](intro.md) <br/>     イントロダクション
- 📁 reference
    - 📄 [api.md](reference/api.md) <br/>     API リファレンス
- 📁 [skill-guide](skill-guide/index.md) <br/>     スキル ガイド
    - 📄 [overview.md](skill-guide/overview.md) <br/>     概要
- 📄 [source-style-guideline.md](source-style-guideline.md) <br/>     ソース スタイル
- 📁 [tutorial](tutorial/index.md) <br/>     チュートリアル
    - 📄 [advanced.md](tutorial/advanced.md) <br/>     応用
    - 📄 [basics.md](tutorial/basics.md) <br/>     基本操作

## 詳細
```

### 複数の目次の例

```markdown
## 現在のディレクトリ
\toc depth=0

## 全体構造
\toc depth=-1

## チュートリアルのみ
\toc depth=1 exclude="reference/*" exclude="intro.md"

## docs ディレクトリ配下のすべて
\toc basedir="docs" depth=-1

## API リファレンス（別ディレクトリ指定 + 除外）
\toc basedir="docs/api" depth=-1 exclude="internal/*"

## 関連ドキュメント（基準ディレクトリを除外）
\toc depth=-1 exclude="doxybook2/*" exclude-basedir=true
```

## コマンド実行例

### 基本実行

```bash
pandoc -L index-filter.lua index.md -o output.html
```

### デバッグ実行

```bash
pandoc -L index-filter.lua --verbose index.md -o output.html
```

## キャッシュ ストレージ仕様

### 概要

`insert-toc.sh` は性能向上のため、ファイル情報と Markdown タイトルをキャッシュ ファイルに保存します。  
キャッシュは `pub_markdown_core.sh` が処理の冒頭で削除するため、 `pub_markdown_core.sh` の実行単位をまたいで共有されません。  
同一実行内の別プロセス (`insert-toc.sh` の複数起動) 間の共有だけを目的としています。

### キャッシュ ファイル

- **ファイル パス**: `/tmp/insert-toc-cache.tsv`
- **フォーマット**: TSV (タブ区切り) 形式
- **文字エンコーディング**: UTF-8

### データ構造

各行は次の 5 つのフィールドをタブで区切った構造です。

```text
絶対パス	ファイル名	種別	ベースタイトル	言語別タイトル
```

#### フィールド定義

1. **絶対パス**: ファイルまたはディレクトリの絶対パス
2. **ファイル名**: パスの最後の要素 (ファイル名またはディレクトリ名)
3. **種別**: `file` または `directory`
4. **ベース タイトル**: ファイル名 (拡張子除く) またはディレクトリ名
5. **言語別タイトル**: `言語コード:タイトル` の形式、複数言語は `|` で区切り

#### キャッシュ例

```text
/home/user/docs/intro.md	intro.md	file	intro	ja:イントロダクション
/home/user/docs/tutorial	tutorial	directory	tutorial
/home/user/docs/tutorial/basics.md	basics.md	file	basics	ja:基本操作
/home/user/docs/tutorial/index.md	index.md	file	index	ja:チュートリアル
```

### キャッシュ管理

- **寿命**: `pub_markdown_core.sh` が処理の冒頭で `rm -f /tmp/insert-toc-cache.tsv` を行うため、実行ごとに再生成されます。
- **更新**: 同一実行内では、一度作成されたエントリは無効化されず、言語別タイトルの追加のみ実行されます。
- **スコープ**: パラメーターに依存しない汎用的なキャッシュ
- **形式変更**: 実行間の互換性を保つ必要がないため、TSV の列追加などの形式変更は既存キャッシュとの互換を考慮せずに行うことができます。

### Markdown タイトル抽出

- **対象**: Markdown ファイル (`.md`, `.markdown`) のみ
- **抽出ルール**: 最初にヒットしたレベル 1 見出し (`# タイトル`) を採用
- **言語**: 現在は `ja` (日本語) 固定

### ディレクトリ タイトル解決

ディレクトリのタイトルは次の優先順位で解決されます。

1. `index.md` > `README.md` > `SKILL.md` の順で検索
2. 大文字小文字を正規化 (`INDEX.md` → `index.md`)
3. 見つかった場合、そのファイルの言語別タイトルを使用
4. 見つからない場合、ディレクトリ名を使用

## TODO

- 言語を意識したタイトルの抽出は現段階で未サポートです。

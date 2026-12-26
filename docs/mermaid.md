# Pandoc Mermaid Lua フィルター (mermaid.lua)

## 概要

この Lua フィルターは、Pandoc 文書内の Mermaid コード ブロックを出力形式ごとに処理するためのフィルターです。

- HTML / self-contained HTML では Mermaid 記法を `<pre class="mermaid">` として出力し、ブラウザー側の mermaid.js に描画を委譲します。
- docx など HTML 以外では、従来どおり mermaid-cli (mmdc) で SVG 画像に変換し、必要に応じて PNG へ変換して文書に埋め込みます。
- SVG 出力では生成結果を補正し、文書へ安定して埋め込めるようにします。

## 基本的な動作フロー

### コード ブロックの検出と処理

```lua
CodeBlock = function(el)
    -- コード種別判定
    if (el.classes[1] or "") ~= "mermaid" then
        return el
    end
```

- コード ブロックのクラス属性を解析
- mermaid 以外のコード ブロックはそのまま通過
- HTML では事前レンダリングせず、Mermaid ソースをブラウザー描画用 HTML として出力

### キャプション処理

```lua
-- キャプションは codeblock-caption-line.lua が "CodeBlock:" 行から
-- caption 属性へ設定する
local caption = el.attributes["caption"]
if caption then
    el.attributes["caption"] = nil
end

-- pandoc-crossref による採番用のラベル
local identifier = el.identifier
```

- キャプションはコード ブロックの直後の `CodeBlock:` 行で指定します。記法は [コード ブロックのキャプション](codeblock-caption.md) を参照してください。  
- `codeblock-caption-line.lua` が `caption` 属性と identifier へ正規化するため、本フィルターは属性だけを参照します。  
- identifier は生成する Figure に設定し、pandoc-crossref の採番に使用します。  
- キャプションがある場合、HTML 出力でも Figure として出力するため、pandoc-crossref の採番対象になります。

### クロスプラットフォーム対応

#### Windows 環境での文字エンコーディング処理

```lua
function utf8_to_active_cp(text)
    local os_name = os.getenv("OS")
    if not os_name or not string.match(os_name:lower(), "windows") then
        return text  -- Linux環境ではそのまま
    end

    -- PowerShellを使用してUTF-8からアクティブコードページに変換
    local temp_file = create_temp_file()
    -- ... PowerShell経由でのエンコーディング変換処理
end
```

- Windows 環境でのファイル パス文字化け対策
- PowerShell を使用して UTF-8 文字列をシステムのアクティブ コード ページに変換

#### 実行コマンドの選択

```lua
local MMDC_CMD
if package.config:sub(1,1) == '\\' then -- Windows
    MMDC_CMD = os.getenv("DOCSFW_MMDC") or (root_dir .. "\\node_modules\\.bin\\mmdc.cmd")
else -- Unix-like systems
    MMDC_CMD = root_dir .. "/mmdc-wrapper.sh"
end
```

Linux の `mmdc-wrapper.sh` は `DOCSFW_MMDC` が指す `mmdc` を呼び出します。

### ファイル生成処理

HTML 以外の出力形式では、従来どおり Mermaid 図をファイルとして生成します。

```lua
local image_filename = string.format("mermaid_%s.svg", utils.sha1(el.text))
local mmd_filename = string.format("mermaid_%s.mmd", utils.sha1(el.text))
```

- SHA1 ハッシュを使用してユニークなファイル名を生成
- 同じ内容の Mermaid コードは同じファイル名になり、重複処理を回避

### HTML 出力

HTML 出力では `.mmd` / `.svg` / `.png` は生成しません。発行処理が `mermaid.min.js` を自己完結した `docsfw-mermaid-frame.html` へ埋め、そのパスを Pandoc の `mermaid-js` メタデータとして渡します。

通常 HTML と `file://` は、描画開始後にそのフレーム HTML を iframe で読みます。self-contained HTML は `--embed-resources --standalone` に加え `docsfw-embed-frames` を渡し、同じフレーム文書を実行されないブロックへ埋め込んでから `srcdoc` で使います。親ページは `mermaid.min.js` をスクリプトとして評価しません。

### Mermaid-CLI 実行

```lua
os.execute(string.format("cd %s && \"%s\" -i %s -o %s -t %s -b transparent | grep -v -E \"Generating|deprecated|Store is a function\"", 
    _resource_dir, _root_dir .. MMDC_CMD, _mmd_filename, _image_filename, MERMAID_THEME))
```

- 一時的な `.mmd` ファイルを作成
- mmdc (mermaid-cli) を実行して SVG を生成
- 配色に `redux-color` を指定 (`-t`)
- 背景を透明に設定 (`-b transparent`)
- 不要な出力メッセージをフィルタリング

### 配色と見た目

Word 用の図は、明るい画面の図と同じ配色で描きます。

Table: Mermaid の配色の指定箇所

| 出力 | 配色 | 指定箇所 |
|---|---|---|
| 画面 (ライト テーマ) | `redux-color` | `bin_internal/build-browser-assets.js` |
| 画面 (ダーク テーマ) | `redux-dark-color` | `bin_internal/build-browser-assets.js` |
| Word | `redux-color` | `bin_internal/pandoc-filters/mermaid.lua` の `MERMAID_THEME` |

`mermaid.lua` は `-t` で配色を渡します。`mmdc` と `mmdc-reuse.js` のどちらで描いても、同じ配色になります。

配色を変える場合は、両方のファイルを揃えて変更します。画面側の指定は、静的発行と動的発行の両方に適用されます。

線と箱の見た目 (`look`) と配置の方式 (`layout`) は指定せず、Mermaid の既定に任せます。既定は図の種類によって異なります。

Table: Mermaid 12 の既定の見た目と配置

| 図の種類 | `look` | `layout` |
|---|---|---|
| flowchart、class、state、ER、requirement、usecase、agentflow | `neo` | ELK |
| swimlane | `neo` | swimlane 専用の配置 |
| sequence、venn | `neo` | 図の種類に固有の配置 |
| mindmap | `classic` | cose-bilkent |
| その他 | `classic` | 図の種類に固有の配置 |

図のソースの frontmatter に `config` を書くと、その図だけ `theme`、`look`、`layout` を変更できます。

ELK は `mermaid` のパッケージに含まれており、別のパッケージの登録は不要です。

既定の一覧は [Mermaid 12 の Theme Configuration](https://github.com/mermaid-js/mermaid/blob/mermaid%4012.4.1/docs/config/theming.md) と [Layouts](https://github.com/mermaid-js/mermaid/blob/mermaid%4012.4.1/docs/config/layouts.md) を参照してください。

### 並列発行時の資産共有

`pub_markdown_core.sh` は Markdown ファイル単位で発行処理を並列実行します。

Mermaid の `.mmd`、`.svg`、`.png` は Mermaid 本文の SHA-1 と出力ディレクトリから決まる資産を共有します。

同じ出力ディレクトリへ Mermaid 資産を生成する DOCX 対象の Markdown は、スケジューラーが同時に実行しません。

異なる出力ディレクトリの Markdown は、従来どおり並列実行します。

HTML だけを生成する場合は Mermaid をブラウザー側で描画するため、この待機処理の対象になりません。

## SVG 補正 (パッチ) 処理の詳細

### 問題の背景

Mermaid-CLI で生成される SVG には次の問題があります。

1. **サイズ指定が不適切**: `width="100%"` で出力される
2. **スタイル属性の問題**: `max-width` が設定されているが、固定サイズが必要な場面で問題となります。

### 補正処理の実装

`width="100%"` による予期しないスケーリングを防止します。

#### ViewBox からサイズ情報を抽出

```lua
local viewBox = svg_content:match('viewBox="([^"]+)"')
if viewBox then
    local _, _, w, h = viewBox:match("([%-%d%.]+) ([%-%d%.]+) ([%d%.]+) ([%d%.]+)")
    width = w
    height = h
end
```

**処理内容:**

- SVG の `viewBox` 属性から実際の描画領域サイズを取得
- `viewBox="-50 -10 485 259"` の場合、幅 485px、高さ 259px を抽出

#### スタイル属性の書き換え

```lua
patched_svg = patched_svg:gsub('(<svg[^>]-)style="([^"]*)"', function(svg_tag, style)
    -- max-width を削除
    style = style:gsub("max%-width:[^;]*;? ?", "")
    -- width / height を削除
    style = style:gsub("width:[^;]*;?", "")
    style = style:gsub("height:[^;]*;?", "")
    -- 末尾に width / height 追加
    return string.format('%sstyle="width:%spx; height:%spx; %s"', svg_tag, width, height, style)
end, 1)
```

**処理内容:**

- ルート SVG 要素の `style` 属性のみを対象 (`end, 1` で最初の要素のみ)
- `max-width`、既存の `width`、`height` プロパティを削除
- ViewBox から取得した固定サイズを設定

#### SVG 属性の書き換え

```lua
patched_svg = patched_svg
    :gsub('(<svg[^>]*)%swidth="[^"]*"', '%1', 1)
    :gsub('(<svg[^>]*)%sheight="[^"]*"', '%1', 1)
    :gsub('(<svg)', '%1 width="' .. width .. 'px" height="' .. height .. 'px"', 1)
```

**処理内容:**

- 既存の `width`、`height` 属性を削除
- ViewBox から取得したサイズで新しい `width`、`height` 属性を追加

### 補正前後の比較

**補正前:**

```xml
<svg aria-roledescription="sequence" role="graphics-document document" 
     viewBox="-50 -10 485 259" 
     style="max-width: 485px; background-color: transparent;" 
     xmlns:xlink="http://www.w3.org/1999/xlink" 
     xmlns="http://www.w3.org/2000/svg" 
     width="100%" 
     id="my-svg">
```

**補正後:**

```xml
<svg width="485px" height="259px" 
     aria-roledescription="sequence" role="graphics-document document" 
     viewBox="-50 -10 485 259" 
     style="width:485px; height:259px; background-color: transparent;" 
     xmlns:xlink="http://www.w3.org/1999/xlink" 
     xmlns="http://www.w3.org/2000/svg" 
     id="my-svg">
```

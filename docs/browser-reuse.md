# 共有ブラウザー インスタンスについて

## 概要

pub_markdown のビルド プロセスでは、SVG→PNG 変換 (rsvg-convert.js) や Mermaid 図のレンダリング (mmdc) において Puppeteer 経由で Chromium ブラウザーを使用します。共有ブラウザー インスタンス機構により、ビルド全体で 1 つのブラウザーを使い回すことで起動コストを削減しています。

## 背景と課題

### ブラウザー起動コストの問題

Puppeteer による Chromium 起動には約 1〜2 秒を要します。ビルド対象に多数の SVG 画像や Mermaid 図が含まれる場合、次の累積コストが発生します。

1. **rsvg-convert.js**: Pandoc が DOCX 生成時に SVG→PNG 変換のたびにブラウザーを起動・停止
2. **mmdc (mermaid-cli)**: Mermaid 図のレンダリングのたびにブラウザーを起動・停止

例えば SVG 画像 10 個と Mermaid 図 5 個を含むドキュメントの場合、ブラウザーの起動だけで 15〜30 秒のオーバーヘッドが発生してしまいます。

## アーキテクチャー

### ファイル構成

```text
browser-server.js       # 共有ブラウザー サーバー (新規)
mmdc-reuse.js           # 共有ブラウザー対応 Mermaid レンダラー (新規)
rsvg-convert.js         # SVG→PNG 変換 (共有ブラウザー対応に改修)
mmdc-wrapper.sh         # Mermaid CLI ラッパー (共有ブラウザー対応に改修)
pub_markdown_core.sh    # メイン ビルド スクリプト (ライフサイクル管理を追加)
```

### 処理フロー

```mermaid
flowchart TD
    START([開始]) --> P1["pub_markdown_core.sh 開始"]

    subgraph SUB1["ブラウザー サーバー起動"]
        direction TB
        S1["browser-server.js をバックグラウンドで起動"]
        S2["Chromium ブラウザーを起動"]
        S3["WebSocket エンドポイントをファイルに書き出し"]
        S4["PUB_MARKDOWN_BROWSER_WS_FILE 環境変数をエクスポート"]
        S1 --> S2 --> S3 --> S4
    end

    subgraph SUB2["ビルド処理"]
        direction LR
        B1["Pandoc による変換処理"]
        NOTE["各フィルターが共有ブラウザーに接続:<br>・rsvg-convert.js → puppeteer.connect()<br>・mmdc-reuse.js → puppeteer.connect()<br>接続失敗時は puppeteer.launch() にフォールバック"]
        B1 -.- NOTE
    end

    subgraph SUB3["ブラウザー サーバー停止"]
        direction TB
        T1["browser-server.js に SIGTERM 送信"]
        T2["ブラウザーを閉じて WS エンドポイントファイルを削除"]
        T1 --> T2
    end

    P1 --> SUB1
    SUB1 --> SUB2
    SUB2 --> SUB3
    SUB3 --> P2["pub_markdown_core.sh 終了"]
    P2 --> STOP([終了])
```

Figure: 共有ブラウザーの処理フロー

### コンポーネント間の接続

```mermaid
flowchart TD
    core["pub_markdown_core.sh"]

    subgraph SERVER_SIDE["共有ブラウザー サーバー"]
        direction LR
        server["browser-server.js"]
        wsfile["WS エンドポイント<br>ファイル"]
        chrome@{ shape: cloud, label: "Chromium" }
        server -->|"ws://... を書き出し"| wsfile
        server -->|"puppeteer.launch()"| chrome
    end

    subgraph FILTERS["Pandoc フィルタ (クライアント)"]
        direction LR
        rsvg["rsvg-convert.js"]
        mmdc["mmdc-reuse.js"]
    end

    core -->|"バックグラウンド起動<br>(node browser-server.js &)"| server
    core -->|"Pandoc フィルタ経由"| rsvg
    core -->|"Pandoc フィルタ経由"| mmdc

    rsvg -.->|"エンドポイント読み取り"| wsfile
    mmdc -.->|"エンドポイント読み取り"| wsfile

    rsvg ==>|"puppeteer.connect()<br>(ページ単位で操作)"| chrome
    mmdc ==>|"puppeteer.connect()<br>(ページ単位で操作)"| chrome
```

Figure: コンポーネント間の接続

## 技術仕様

### 環境変数

Table: ブラウザー再利用制御の環境変数一覧

| 変数名 | 説明 |
|---|---|
| `PUB_MARKDOWN_BROWSER_WS_FILE` | WebSocket エンドポイントが書かれたファイルのパス |

### WebSocket エンドポイント ファイル

- パス: `/tmp/pub_markdown_browser_ws_<PID>` (PID は pub_markdown_core.sh のプロセス ID)
- 内容: `ws://127.0.0.1:<PORT>/devtools/browser/<UUID>` 形式の WebSocket URL
- ライフサイクル: ビルド開始時に作成、ビルド終了時 (正常・異常とも) に削除

### browser-server.js

共有ブラウザーの起動と管理を行うサーバー スクリプトです。

```javascript
puppeteer.launch(buildLaunchOptions())
```

- Linux/WSL では `chrome-wrapper.sh` を `executablePath` として直接指定します
- Windows ネイティブ Node.js では `chrome-wrapper.sh` を使わず、Puppeteer の起動設定に従います
- SIGTERM/SIGINT でブラウザーを閉じ、エンドポイント ファイルを削除して終了します
- ブラウザー プロセスが予期せず終了した場合もエンドポイント ファイルを削除します

### rsvg-convert.js の共有ブラウザー対応

接続ロジック:

1. `PUB_MARKDOWN_BROWSER_WS_FILE` 環境変数を確認
2. ファイルが存在すれば WebSocket エンドポイントを読み取り、`puppeteer.connect()` で接続
3. 接続失敗時は `puppeteer.launch()` にフォールバック

リソース管理:

- **共有ブラウザー使用時**: `page.close()` でページのみ閉じ、`browser.disconnect()` で切断
- **専用ブラウザー使用時**: `browser.close()` でブラウザーごと閉じる

並列変換時のレイアウト待機:

- 共有ブラウザーでは複数ページが同時に開かれ、一部ページが背面 (`document.hidden`) になります。
- viewport 再設定後のレイアウト待機は、`page.bringToFront()` で前面を奪い合わず、同期リフローと 200ms 上限付き `requestAnimationFrame` (`document.hidden` 時はタイマーへ即時フォールバック) で完了させます。

### mmdc-reuse.js

`@mermaid-js/mermaid-cli` の `mmdc` コマンドの代替として動作する Mermaid レンダラーです。

対応オプション:

- `-i <input.mmd>`: 入力ファイル (Mermaid ダイアグラム コード)
- `-o <output.svg>`: 出力ファイル (SVG)
- `-t redux-color`: 配色 (既定値: redux-color)
- `-b transparent`: 背景色 (既定値: white)

Mermaid ライブラリの検出:

次の優先順位でブラウザー バンドル (`mermaid.min.js`) を探索します。

1. `require.resolve('mermaid/package.json')` 経由
2. `require.resolve('@mermaid-js/mermaid-cli/package.json')` 経由のネスト検索
3. `node_modules/mermaid/dist/mermaid.min.js` (スクリプト ディレクトリ起点)
4. `node_modules/@mermaid-js/mermaid-cli/node_modules/mermaid/dist/mermaid.min.js`

レンダリング処理:

1. 共有ブラウザーに接続 (またはフォールバックで新規起動)
2. 新規ページを作成し、Mermaid ライブラリを `addScriptTag()` で読み込み
3. `mermaid.render()` でダイアグラムを SVG にレンダリング
4. SVG を出力ファイルに書き込み
5. ページを閉じて切断

### mmdc-wrapper.sh の分岐ロジック

```bash
if PUB_MARKDOWN_BROWSER_WS_FILE が存在する
    → mmdc-reuse.js を使用 (共有ブラウザー経由)
else
    → mmdc を使用 (chrome-wrapper.sh 経由)
```

### pub_markdown_core.sh のライフサイクル管理

DOCX 用 Mermaid 資産の競合回避は、[`mermaid.lua`](mermaid.md) の規則に従って発行スケジューラーが管理します。

同じ出力ディレクトリの Mermaid 文書だけを直列化し、共有ブラウザー自体の接続や、異なる出力ディレクトリの発行処理は並列性を維持します。

起動シーケンス:

1. 対象ファイルを収集し、共有ブラウザーが必要か判定
2. 必要な場合のみ `PUB_MARKDOWN_BROWSER_WS_FILE` 環境変数を設定
3. `browser-server.js` をバックグラウンドで起動
4. エンドポイント ファイルが非空になるまで約 1 秒間隔でポーリング待機
5. 起動プロセスの終了または待機タイムアウト時はフォールバック モードに切り替え

起動判定:

- `PUB_MARKDOWN_BROWSER_REUSE=auto` (既定): `docxOutput=true` かつ対象 Markdown に Mermaid または `.svg` 参照がある場合のみ起動
- `PUB_MARKDOWN_BROWSER_REUSE=always`: 対象ファイルの内容に関係なく起動
- `PUB_MARKDOWN_BROWSER_REUSE=off`: 共有ブラウザーを起動しません。

起動待機:

- 既定値は 120 秒
- `PUB_MARKDOWN_BROWSER_START_TIMEOUT_SEC` で秒数を上書き可能です。
- エンドポイント ファイルのポーリングは約 1 秒間隔で行います。
- 起動待機中は 10 秒ごとに `.` を出力します。
- WebSocket エンドポイントを書き出す前に、DevTools API (`/json/version`) が `webSocketDebuggerUrl` を返すことを確認します。
- `browser-server.js` が先に終了した場合は、タイムアウトを待たずにフォールバックします。
- フォールバック時は `browser-server.js` の診断ログを警告として出力します。
- 起動に成功した場合は、ラッパーが最終的に選択したブラウザーの実行パスを表示します。

```text
Starting shared browser... done.
Browser executable: /usr/local/bin/chrome
```

停止処理:

- 正常終了時: ビルド完了後に `kill` → `wait` → ファイル削除
- 異常終了時: `trap` ハンドラー (SIGINT/SIGTERM) で同じ停止処理を実行

## prepare_puppeteer_env.sh との関係

### 二重ラップの回避

`browser-server.js` の起動時に `prepare_puppeteer_env.sh` を適用すると、次の無限ループが発生する可能性があります。

1. 呼び出し元が `prepare_puppeteer_env.sh` を source し、`PUPPETEER_EXECUTABLE_PATH` に `chrome-wrapper.sh` を設定します。
2. `browser-server.js` が同じ準備処理を適用し、`ORG_PUPPETEER_EXECUTABLE_PATH` に `chrome-wrapper.sh` を退避します。
3. `chrome-wrapper.sh` が退避値を復元し、自身を Chrome として再び起動します。

この問題を避けるため、`browser-server.js` は `prepare_puppeteer_env.sh` を経由しません。  
代わりに `chrome-wrapper.sh` を `puppeteer.launch()` の `executablePath` として直接指定し、`ORG_PUPPETEER_EXECUTABLE_PATH` には元の `PUPPETEER_EXECUTABLE_PATH` が `chrome-wrapper.sh` 自身でない場合だけ渡します。  
これにより二重ラップを防ぎつつ、DevTools WebSocket の readiness 待機を共有ブラウザー起動にも適用します。

Linux または WSL で実行可能な外部ブラウザーが `PUPPETEER_EXECUTABLE_PATH` に指定されている場合、`browser-server.js` はその値を `ORG_PUPPETEER_EXECUTABLE_PATH` に退避してから `chrome-wrapper.sh` を起動します。  
フォールバック時は `prepare_puppeteer_env.sh` が同じ退避を行います。  
セットアップ処理はラッパー適用前に保存した判定結果を使うため、ラッパー自身のパスを外部ブラウザーとして扱いません。

### プラットフォーム別の動作

Table: プラットフォーム別の使用ブラウザーとフォールバック動作

| プラットフォーム | browser-server.js のブラウザー | フォールバック時のブラウザー |
|---|---|---|
| Linux | chrome-wrapper.sh 経由の外部 Chrome または Puppeteer Chromium | chrome-wrapper.sh 経由の外部 Chrome または Puppeteer Chromium |
| WSL | chrome-wrapper.sh 経由の外部 Chrome または Puppeteer Chromium | chrome-wrapper.sh 経由の外部 Chrome または Puppeteer Chromium |
| Windows (Git Bash) | Edge (`PUPPETEER_EXECUTABLE_PATH` 経由) | Edge (`PUPPETEER_EXECUTABLE_PATH` 経由) |

## フォールバック機構

共有ブラウザーが利用できない場合は、都度ブラウザーを起動します。

### フォールバック発生条件

1. `browser-server.js` の起動失敗 (Chromium が見つからない等)
2. WebSocket エンドポイント ファイルの作成タイムアウト
3. 共有ブラウザーへの接続失敗 (ブラウザー クラッシュ等)

### フォールバック時の動作

- `PUB_MARKDOWN_BROWSER_WS_FILE` 環境変数が未設定になります
- `rsvg-convert.js` は `puppeteer.launch()` で自前のブラウザーを起動します
- `mmdc-wrapper.sh` は `mmdc` コマンドを使用します

## 前提事項、制約事項

- `browser-server.js` は Linux/WSL では `chrome-wrapper.sh` を直接使用するため、`chrome-wrapper.sh` の DevTools readiness 待機とバージョン フォールバック機能が利用されます
- `browser-server.js` は Windows ネイティブ Node.js では `chrome-wrapper.sh` を使用せず、従来どおり Puppeteer の起動設定に従います
- `mmdc-reuse.js` は `@mermaid-js/mermaid-cli` に同梱される mermaid ライブラリのブラウザー バンドルに依存します
- 同時に複数の pub_markdown ビルドを実行する場合でも、PID ベースのエンドポイント ファイルにより干渉は発生しません

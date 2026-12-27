#!/bin/bash
#set -x

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
HOME_DIR=$(cd "$SCRIPT_DIR/.." && pwd) # bin_internal の上位が home
PATH=$SCRIPT_DIR:$PATH # 優先的に bin フォルダーを選択させる
cd -- "$HOME_DIR" || exit 1

source "${SCRIPT_DIR}/pub-markdown-skip.sh"

# short-title 解決ヘルパーを読み込む
source "${SCRIPT_DIR}/extract-short-title.sh"

# 並列ジョブ内では stdout / stderr を一時ファイルへ集約するため、
# 進捗ログだけは元の stderr を保持した FD 3 へ直接出力する。
exec 3>&2

# PUB_MARKDOWN_PROGRESS_LOG=1 のときだけ、長時間処理の進行状況を stderr に出力する。
# _pm_heartbeat_file が設定されている場合 (.md 処理サブシェル内) は、
# 出力設定にかかわらずハートビート ファイルを touch し、親の無進捗監視に進捗を伝える。
progress_log() {
    if [[ -n "${_pm_heartbeat_file:-}" ]]; then
        touch "$_pm_heartbeat_file" 2>/dev/null
    fi
    [[ "${PUB_MARKDOWN_PROGRESS_LOG:-0}" == "1" ]] || return 0
    printf '[pub_markdown %s] %s\n' "$(date '+%H:%M:%S')" "$*" >&3
}

set_job_phase() {
    local phase="$1"
    [[ -n "${_pm_phase_file:-}" ]] || return 0
    printf '%s\n' "$phase" > "$_pm_phase_file"
    if [[ -n "${_pm_heartbeat_file:-}" ]]; then
        touch "$_pm_heartbeat_file" 2>/dev/null
    fi
}

# publocal.yaml / pubpart.yaml / pubchild.yaml の defaults: ブロックを抽出し、
# pandoc の --metadata-file に渡せる素の YAML を out_tmp に書き出す。
# defaults: が無い、または中身が無い場合は何も書かず 1 を返す。
# 値の解釈 (コメント、クォート、型) は pandoc 側の YAML パーサーに委ねる。
extract_defaults_block() {
    local yaml_file="$1"
    local out_tmp="$2"
    local line
    local content
    local in_defaults=0
    local base_indent=-1
    local indent
    local wrote=0

    [[ -f "$yaml_file" ]] || return 1

    : > "$out_tmp"
    while IFS= read -r line || [[ -n "$line" ]]; do
        line="${line%$'\r'}"
        if [[ $in_defaults -eq 0 ]]; then
            if [[ "$line" =~ ^defaults:[[:space:]]*$ ]]; then
                in_defaults=1
            fi
            continue
        fi
        # 空行・コメント行は読み飛ばす (ブロックの区切りとはしない)
        if [[ "$line" =~ ^[[:space:]]*$ ]] || [[ "$line" =~ ^[[:space:]]*# ]]; then
            continue
        fi
        # 行頭が非空白なら次のトップレベル キー。defaults ブロックは終了。
        if [[ "$line" =~ ^[^[:space:]] ]]; then
            break
        fi
        content="${line#"${line%%[![:space:]]*}"}"
        indent=$(( ${#line} - ${#content} ))
        if [[ $base_indent -lt 0 ]]; then
            base_indent=$indent
        fi
        # 基準より浅いインデントはブロック外とみなす
        if [[ $indent -lt $base_indent ]]; then
            break
        fi
        # 基準インデントぶんだけ除去 (相対ネストは保持) して書き出す
        printf '%s\n' "${line:$base_indent}" >> "$out_tmp"
        wrote=1
    done < "$yaml_file"

    if [[ $wrote -eq 1 ]]; then
        return 0
    fi
    : > "$out_tmp"
    return 1
}

# ファイルが属するソース ルート (defaults 走査の上端境界) を出力する。
# mergeSubfolderDocs のサブフォルダー配下ならその docs ルート、
# そうでなければ主 mdRoot を返す。
resolve_source_root_for_file() {
    local file="$1"
    local entry
    if [[ -n "$mergeSubfolderDocs" ]]; then
        for entry in "${subfolder_mdroot_paths[@]}"; do
            parse_subfolder_mdroot_entry "$entry"
            if [[ "$file" == "${subfolder_mdroot}/"* ]]; then
                printf '%s\n' "$subfolder_mdroot"
                return 0
            fi
        done
    fi
    printf '%s\n' "${PUB_MARKDOWN_MAIN_MDROOT}"
}

# ファイルの所属ディレクトリからソース ルートまでを遡り、各階層の
# publocal / pubpart / pubchild の defaults: を pandoc の --metadata-file 群として構築する。
# 優先順位 (低 -> 高): 遠い階層 -> 近い階層、同一階層では child -> part -> local。
# pandoc は後に指定した --metadata-file を優先し、ドキュメント自身の YAML / -M が
# すべてに勝つため、ドキュメントに指定があれば既定値は適用されない。
# 結果: グローバル配列 defaults_metadata_file_args と defaults_metadata_tmpfiles を設定する。
build_defaults_metadata_args() {
    local file="$1"
    defaults_metadata_file_args=()
    defaults_metadata_tmpfiles=()

    local src_root
    src_root=$(resolve_source_root_for_file "$file")

    local file_dir
    file_dir=$(dirname "$file")

    # file_dir から src_root まで遡ったディレクトリを近い順に集める
    local -a dirs_near_to_far=()
    local d="$file_dir"
    while :; do
        dirs_near_to_far+=("$d")
        [[ "$d" == "$src_root" ]] && break
        local parent
        parent=$(dirname "$d")
        [[ "$parent" == "$d" ]] && break   # ファイル システム ルートに到達
        d="$parent"
    done

    # 遠い階層 -> 近い階層の順に処理し、--metadata-file を後勝ちで積む
    local i dir magic tmp
    local -a magic_order
    for (( i=${#dirs_near_to_far[@]}-1; i>=0; i-- )); do
        dir="${dirs_near_to_far[i]}"
        if [[ $i -eq 0 ]]; then
            # ファイルの居るディレクトリ自身: part (自階層に効く) -> local (最優先)
            magic_order=("pubpart.yaml" "publocal.yaml")
        else
            # 祖先ディレクトリ: child (配下のみ) -> part の順 (part が優先)
            magic_order=("pubchild.yaml" "pubpart.yaml")
        fi
        for magic in "${magic_order[@]}"; do
            tmp=$(mktemp)
            if extract_defaults_block "${dir}/${magic}" "$tmp"; then
                defaults_metadata_file_args+=(--metadata-file "$tmp")
                defaults_metadata_tmpfiles+=("$tmp")
            else
                rm -f "$tmp"
            fi
        done
    done
}

is_windows_host() {
    case "$(uname -s 2>/dev/null)" in
        MINGW*|MSYS*|CYGWIN*) return 0 ;;
        *) return 1 ;;
    esac
}

# Linux ではバックグラウンド ジョブごとに独立したプロセス グループを作る。
# cleanup_resources はグループ全体へシグナルを送り、Pandoc や Node.js などの
# 子孫プロセスが親サブシェルの終了後に残ることを防ぐ。
if ! is_windows_host; then
    set -m
fi

# MSYS2 (Cygwin) の PID は Windows ネイティブの PID と一致しない場合があるため、
# taskkill.exe へ渡す前に /proc/<pid>/winpid で Windows PID に変換する。
# 変換できない場合は入力の PID をそのまま返す。
# see: https://cygwin.com/cygwin-ug-net/proc.html
win_pid_of() {
    local wp
    wp=$(cat "/proc/$1/winpid" 2>/dev/null)
    echo "${wp:-$1}"
}

append_unique_pid() {
    local pid="$1"
    local existing
    [[ -n "$pid" ]] || return 0
    for existing in "${_cleanup_pids[@]}"; do
        [[ "$existing" == "$pid" ]] && return 0
    done
    _cleanup_pids+=("$pid")
}

terminate_managed_pids() {
    local pid
    local attempt
    local any_alive

    [[ ${#_cleanup_pids[@]} -gt 0 ]] || return 0

    if is_windows_host && command -v taskkill.exe >/dev/null 2>&1; then
        # Windows: SIGTERM は native プロセスに届かず、MSYS サブシェルに送ると
        # 親だけが先に死んで native の子 (pandoc.exe、powershell.exe など) が孤児化する。
        # 孤児は継承した stdout/stderr のパイプ ハンドルを保持し続け、
        # スクリプト終了後も呼び出し元 (make やコンソール) に制御が戻らなくなるため、
        # プロセス ツリーが健在なうちに taskkill /T /F で子孫ごと強制終了する。
        # kill -0 による生存確認は PID 再利用による誤爆の防止。
        for pid in "${_cleanup_pids[@]}"; do
            if kill -0 "$pid" 2>/dev/null; then
                MSYS2_ARG_CONV_EXCL='*' taskkill.exe /PID "$(win_pid_of "$pid")" /T /F >/dev/null 2>&1 || true
            fi
        done
    elif is_windows_host; then
        # taskkill.exe を利用できない Windows 環境では、少なくとも管理対象の
        # MSYS プロセスを直接終了する。通常のサポート環境では上の /T /F を使う。
        for pid in "${_cleanup_pids[@]}"; do
            kill -TERM "$pid" 2>/dev/null || true
        done
    else
        for pid in "${_cleanup_pids[@]}"; do
            # monitor mode により pid はバックグラウンド ジョブのプロセス
            # グループ ID でもある。負の PID で子孫を含む全体へ送信する。
            kill -TERM -- "-$pid" 2>/dev/null || true
        done

        # browser.close() のタイムアウトは 5 秒。最大 6 秒の範囲で終了を監視し、
        # 全グループが終了した場合は猶予時間を待たずに次へ進む。
        attempt=0
        while [ "$attempt" -lt 60 ]; do
            any_alive=0
            for pid in "${_cleanup_pids[@]}"; do
                if kill -0 -- "-$pid" 2>/dev/null; then
                    any_alive=1
                    break
                fi
            done
            if [ "$any_alive" -eq 0 ]; then
                break
            fi
            sleep 0.1
            attempt=$((attempt + 1))
        done

        for pid in "${_cleanup_pids[@]}"; do
            if kill -0 -- "-$pid" 2>/dev/null; then
                kill -KILL -- "-$pid" 2>/dev/null || true
            fi
        done
    fi

    # 終了済みの直接の子を wait してリープする。Linux では上でプロセス
    # グループへ SIGKILL 済み、Windows では taskkill /T /F 済みのため、
    # ここで実行中プロセスを無期限に待つことはない。
    for pid in "${_cleanup_pids[@]}"; do
        if kill -0 "$pid" 2>/dev/null; then
            kill -KILL "$pid" 2>/dev/null || true
        fi
        wait "$pid" 2>/dev/null || true
    done
}

# 終了時に実行する共通クリーンアップ処理
cleanup_resources() {
    if [[ "${CLEANUP_DONE:-0}" == "1" ]]; then
        return 0
    fi
    CLEANUP_DONE=1

    _cleanup_pids=()

    # 共有ブラウザー サーバーを停止
    if [[ -n "${BROWSER_SERVER_PID:-}" ]]; then
        append_unique_pid "$BROWSER_SERVER_PID"
    fi

    # Markdown ファイル単位の並列ジョブを停止
    if declare -p _file_pids >/dev/null 2>&1; then
        for _pid in "${_file_pids[@]}"; do
            append_unique_pid "$_pid"
        done
    fi

    # そのほかのバックグラウンド ジョブを停止
    local _bg_jobs
    _bg_jobs=$(jobs -rp 2>/dev/null)
    if [[ -n "$_bg_jobs" ]]; then
        for _pid in $_bg_jobs; do
            append_unique_pid "$_pid"
        done
    fi

    terminate_managed_pids

    if [[ -n "${PUB_MARKDOWN_BROWSER_WS_FILE:-}" ]]; then
        rm -f "$PUB_MARKDOWN_BROWSER_WS_FILE" 2>/dev/null
    fi
    if [[ -n "${BROWSER_EXECUTABLE_REPORT_FILE:-}" ]]; then
        rm -f "$BROWSER_EXECUTABLE_REPORT_FILE" 2>/dev/null
    fi
    if [[ -n "${BROWSER_SERVER_LOG:-}" ]]; then
        rm -f "$BROWSER_SERVER_LOG" 2>/dev/null
    fi
    if [[ -n "${OUTPUT_LOCK:-}" ]]; then
        rm -rf "${OUTPUT_LOCK}.lck" 2>/dev/null
    fi
    if [[ -n "${_PM_STATUS_DIR:-}" ]]; then
        rm -rf "${_PM_STATUS_DIR}" 2>/dev/null
    fi
    if [[ -n "${PUB_MARKDOWN_TOC_OUTPUT_CACHE_DIR:-}" ]]; then
        rm -rf "$PUB_MARKDOWN_TOC_OUTPUT_CACHE_DIR" 2>/dev/null
    fi
    if [[ -n "${_PM_DIAGRAM_HITS_DIR:-}" ]]; then
        rm -rf "$_PM_DIAGRAM_HITS_DIR" 2>/dev/null
    fi
}

# Ctrl+C (SIGINT) や SIGTERM を捕まえて実行する処理
cleanup_on_signal() {
    #echo >&2 "スクリプトが中断されました。"
    CLEANUP_FORCE_WINDOWS_TREE=1
    cleanup_resources
    printf "\e[0m" # 文字色を通常に設定
    exit 1
}

# 途中終了を含むすべての終了経路でリソースを解放する
cleanup_on_exit() {
    local exit_status=$?
    cleanup_resources
    exit "$exit_status"
}

# SIGINT (Ctrl+C)、SIGTERM (kill コマンドなど)、通常終了を捕捉
trap 'cleanup_on_signal' INT TERM
trap 'cleanup_on_exit' EXIT

#-------------------------------------------------------------------
# マルチ プラットフォーム対応
#-------------------------------------------------------------------

LINUX=0
WSL=0
DOCSFW_EXTERNAL_BROWSER=false

# Linux / WSL で利用者が指定した外部ブラウザーを検証する。
# 後段では PUPPETEER_EXECUTABLE_PATH が chrome-wrapper.sh に差し替わるため、
# セットアップ処理はこの関数が保存した判定結果だけを参照する。
configure_external_puppeteer_browser() {
    local executable_path="${PUPPETEER_EXECUTABLE_PATH:-}"
    local wrapper_path="${SCRIPT_DIR}/chrome-wrapper.sh"

    DOCSFW_EXTERNAL_BROWSER=false
    if [[ -z "$executable_path" ]]; then
        return 0
    fi

    if [[ -f "$executable_path" && -x "$executable_path" && ! "$executable_path" -ef "$wrapper_path" ]]; then
        DOCSFW_EXTERNAL_BROWSER=true
        return 0
    fi

    # 無効な指定は未指定時と同じ扱いにする。呼び出し元の環境には影響しない。
    unset PUPPETEER_EXECUTABLE_PATH
    unset ORG_PUPPETEER_EXECUTABLE_PATH
}

if [[ "$(uname -s)" == "Linux" ]]; then
    LINUX=1
    # WSL 環境かどうかを判定
    if grep -qi microsoft /proc/version 2>/dev/null || uname -r | grep -qi microsoft 2>/dev/null; then
        WSL=1
    fi
fi

if [ $LINUX -eq 1 ]; then
    chmod +x "${SCRIPT_DIR}/replace-tag.sh"
    chmod +x "${SCRIPT_DIR}/mmdc-wrapper.sh"
    chmod +x "${SCRIPT_DIR}/chrome-wrapper.sh"
    chmod +x "${SCRIPT_DIR}/pandoc-filters/insert-toc.sh"
    configure_external_puppeteer_browser

    if [ $WSL -eq 1 ]; then
        # NOTE: WSL2 では 127.0.0.1 のネットワーク分離問題があるため、
        # PUPPETEER_EXECUTABLE_PATH に Windows 側の Edge を指定しても、
        # WSL2 から Edge (127.0.0.1 で LISTEN) にアクセスできない。
        # 外部ブラウザーを指定する場合は、WSL 側から実行できる Linux 版を使用する。
        :
    fi
else
    # レジストリから Microsoft Edge のパスを取得
    # /v が MSYS のパス変換対象にならないよう、ネイティブ コマンドの引数変換を止める。
    # see: https://www.msys2.org/docs/filesystem-paths/#automatic-unix-windows-path-conversion
    EDGE_REG_PATH=$(
        MSYS2_ARG_CONV_EXCL='*' reg.exe query "HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\msedge.exe" /v Path 2>/dev/null \
            | tr -d '\r' \
            | sed -n 's/^[[:space:]]*Path[[:space:]]\+REG_SZ[[:space:]]\+//p'
    )
    if [ -n "$EDGE_REG_PATH" ]; then
        EDGE_PATH="${EDGE_REG_PATH}/msedge.exe"
    else
        # フォールバック: 環境変数から取得を試みる
        EDGE_PATH="${ProgramW6432:-${PROGRAMW6432:-}} (x86)/Microsoft/Edge/Application/msedge.exe"
    fi
    if [ -f "$EDGE_PATH" ]; then
        export PUPPETEER_EXECUTABLE_PATH="$EDGE_PATH"
        export PUPPETEER_SKIP_DOWNLOAD=1
        DOCSFW_EXTERNAL_BROWSER=true
        #echo "PUPPETEER_EXECUTABLE_PATH=\"${PUPPETEER_EXECUTABLE_PATH}\""
        #echo "PUPPETEER_SKIP_DOWNLOAD=1"
    else
        echo "Error: Microsoft Edge not found at $EDGE_PATH"
        exit 1
    fi
fi

# Pandoc が ${SCRIPT_DIR} にある または PATH が通っていれば
# PANDOC に Pandoc のパスを設定
if [ -x "${SCRIPT_DIR}/pandoc" ] || [ -x "${SCRIPT_DIR}/pandoc.exe" ]; then
    PANDOC="${SCRIPT_DIR}/pandoc"
elif command -v pandoc >/dev/null 2>&1 || command -v pandoc.exe >/dev/null 2>&1; then
    PANDOC="pandoc"
else
    echo "Error: pandoc not found."
    exit 1
fi

# pandoc-crossref が ${SCRIPT_DIR} にある または PATH が通っていれば
# pandoc_crossref_args に "-F {pandoc-crossref のパス}" を設定
if [ -x "${SCRIPT_DIR}/pandoc-crossref" ] || [ -x "${SCRIPT_DIR}/pandoc-crossref.exe" ]; then
    pandoc_crossref_args=(-F "${SCRIPT_DIR}/pandoc-crossref")
elif command -v pandoc-crossref >/dev/null 2>&1 || command -v pandoc-crossref.exe >/dev/null 2>&1; then
    pandoc_crossref_args=(-F pandoc-crossref)
else
    pandoc_crossref_args=()
fi

# pandoc-crossref の有無を Lua フィルターへ通知する。
# codeblock-caption.lua は、pandoc-crossref がある場合はラベル付きコード ブロックの
# キャプション生成を pandoc-crossref に委譲し、ない場合は自前で生成する。
if [ ${#pandoc_crossref_args[@]} -gt 0 ]; then
    crossref_metadata_args=(--metadata "docsfw-crossref=true")
else
    crossref_metadata_args=(--metadata "docsfw-crossref=false")
fi

# npm コンポーネントの解決と、Linux で外部 Chrome が無い場合のブラウザー導入は別段。
# npm を省略しても、managed ブラウザーが必要なら npx puppeteer browsers install は実行する。
ensure_docsfw_node_components() {
    local node_env
    local require_path
    node_env="$(node "${SCRIPT_DIR}/resolve-node-components.js" --ensure --export-env)" || return 1
    eval "$node_env"
    WIDDERSHINS="${DOCSFW_WIDDERSHINS}"
    # グローバルから採用したパッケージだけを、解決したディレクトリへ固定する。
    # NODE_PATH で探索先ごと差し替えると、semver で不採用としたバージョンが再び参照されてしまう。
    if [[ -n "${DOCSFW_NODE_GLOBAL_PACKAGES:-}" && -f "${DOCSFW_PREFER_GLOBAL_MODULES:-}" ]]; then
        # NODE_OPTIONS 自体をシェルで引用するだけでは、Node の引数分割を防げない。
        # see: https://nodejs.org/api/cli.html#node_optionsoptions
        require_path="${DOCSFW_PREFER_GLOBAL_MODULES//\\//}"
        export NODE_OPTIONS="${NODE_OPTIONS:+$NODE_OPTIONS }--require \"${require_path}\""
    fi
}

ensure_puppeteer_browsers() {
    if [[ "$DOCSFW_EXTERNAL_BROWSER" == "true" ]]; then
        return 0
    fi
    if [[ ${LINUX:-0} -ne 1 ]]; then
        return 0
    fi
    echo "Installing Puppeteer browsers..." >&2
    (
        cd "${SCRIPT_DIR}" || exit 1
        npx puppeteer browsers install chrome || exit 1
        npx puppeteer browsers install chrome-headless-shell || exit 1
    )
}

if ! ensure_docsfw_node_components; then
    echo "Error: node.js modules setup failed." >&2
    exit 1
fi
if ! ensure_puppeteer_browsers; then
    echo "Error: Puppeteer browser setup failed." >&2
    exit 1
fi

# node.js の警告を非表示にする
export NODE_NO_WARNINGS=1

#-------------------------------------------------------------------
# 共有ブラウザー インスタンスの起動設定
#-------------------------------------------------------------------

BROWSER_SERVER_PID=""
BROWSER_SERVER_LOG=""
BROWSER_EXECUTABLE_REPORT_FILE=""
export PUB_MARKDOWN_TOC_OUTPUT_CACHE_DIR="$(mktemp -d)"

PUB_MARKDOWN_BROWSER_REUSE="${PUB_MARKDOWN_BROWSER_REUSE:-auto}"
PUB_MARKDOWN_BROWSER_START_TIMEOUT_SEC="${PUB_MARKDOWN_BROWSER_START_TIMEOUT_SEC:-120}"
if ! [[ "$PUB_MARKDOWN_BROWSER_START_TIMEOUT_SEC" =~ ^[0-9]+$ ]] || [[ "$PUB_MARKDOWN_BROWSER_START_TIMEOUT_SEC" -lt 1 ]]; then
    PUB_MARKDOWN_BROWSER_START_TIMEOUT_SEC=120
fi
export PUB_MARKDOWN_BROWSER_START_TIMEOUT_SEC

summarize_browser_server_log() {
    local log_file="$1"
    if [[ ! -s "$log_file" ]]; then
        echo "(no browser-server diagnostics)"
        return 0
    fi

    tail -n 20 "$log_file" \
        | tr '\n' ' ' \
        | sed -e 's/[[:space:]][[:space:]]*/ /g' -e 's/^ //' -e 's/ $//'
}

print_browser_executable() {
    local report_file="$1"
    local executable_path=""

    if [[ -s "$report_file" ]]; then
        IFS= read -r executable_path < "$report_file"
    fi

    if [[ -n "$executable_path" ]]; then
        printf 'Browser executable: %s\n' "$executable_path"
    else
        printf 'Browser executable: (unknown)\n'
    fi
}

start_shared_browser_server() {
    # ポーリングは 1 秒/tick のため、タイムアウト秒数をそのまま tick 数とする
    local timeout_ticks=$(( PUB_MARKDOWN_BROWSER_START_TIMEOUT_SEC * 1 ))
    local exit_status=0
    local reason=""

    export PUB_MARKDOWN_BROWSER_WS_FILE="/tmp/pub_markdown_browser_ws_$$"
    BROWSER_EXECUTABLE_REPORT_FILE="${PUB_MARKDOWN_BROWSER_WS_FILE}.executable"
    BROWSER_SERVER_LOG=$(mktemp)
    rm -f "$PUB_MARKDOWN_BROWSER_WS_FILE" "$BROWSER_EXECUTABLE_REPORT_FILE"

    # NOTE: browser-server.js は prepare_puppeteer_env.sh を source せず、
    #       chrome-wrapper.sh を直接 executablePath に指定する。
    #       これにより二重ラップを避けながら DevTools readiness 待機を適用する。
    #       フォールバック時 (rsvg-convert 単体実行) は従来通り chrome-wrapper.sh が使われる。
    echo -n "Starting shared browser..."
    node "${SCRIPT_DIR}/browser-server.js" \
        "$PUB_MARKDOWN_BROWSER_WS_FILE" \
        "$BROWSER_EXECUTABLE_REPORT_FILE" >"$BROWSER_SERVER_LOG" 2>&1 &
    BROWSER_SERVER_PID=$!
    progress_log "共有ブラウザ起動待機を開始しました pid=${BROWSER_SERVER_PID} timeout=${PUB_MARKDOWN_BROWSER_START_TIMEOUT_SEC}s"

    for _i in $(seq 1 "$timeout_ticks"); do
        if [[ -s "$PUB_MARKDOWN_BROWSER_WS_FILE" ]]; then
            echo " done."
            print_browser_executable "$BROWSER_EXECUTABLE_REPORT_FILE"
            progress_log "共有ブラウザ起動待機を終了しました result=ready"
            return 0
        fi
        if ! jobs -pr | grep -qx "$BROWSER_SERVER_PID"; then
            wait "$BROWSER_SERVER_PID" 2>/dev/null
            exit_status=$?
            reason="exit=${exit_status}"
            break
        fi
        sleep 1
        if (( _i % 10 == 0 )); then
            echo -n "."
        fi
    done

    if [[ -z "$reason" ]]; then
        reason="timeout=${PUB_MARKDOWN_BROWSER_START_TIMEOUT_SEC}s"
        kill "$BROWSER_SERVER_PID" 2>/dev/null
        wait "$BROWSER_SERVER_PID" 2>/dev/null
    fi

    echo " fallback."
    echo "Warning: Shared browser server failed to start (${reason}). Falling back to per-process browser instances."
    echo "Warning: browser-server diagnostics: $(summarize_browser_server_log "$BROWSER_SERVER_LOG")"
    BROWSER_SERVER_PID=""
    rm -f \
        "$PUB_MARKDOWN_BROWSER_WS_FILE" \
        "$BROWSER_EXECUTABLE_REPORT_FILE" \
        "$BROWSER_SERVER_LOG" 2>/dev/null
    BROWSER_EXECUTABLE_REPORT_FILE=""
    BROWSER_SERVER_LOG=""
    export -n PUB_MARKDOWN_BROWSER_WS_FILE
    progress_log "共有ブラウザ起動待機を終了しました result=fallback ${reason}"
    return 1
}

markdown_needs_shared_browser() {
    local file="$1"
    [[ "$file" == *.md ]] || return 1
    grep -Eiq '(^```[[:space:]]*\{?\.?mermaid\b|^```[[:space:]]*mermaid\b)' "$file" && return 0
    grep -Fqi '.svg' "$file"
}

should_start_shared_browser() {
    local file

    case "$PUB_MARKDOWN_BROWSER_REUSE" in
        always)
            return 0
            ;;
        off|false|0|no)
            return 1
            ;;
        auto|"")
            ;;
        *)
            echo "Warning: Unknown PUB_MARKDOWN_BROWSER_REUSE=${PUB_MARKDOWN_BROWSER_REUSE}; using auto."
            ;;
    esac

    [[ "$docxOutput" == "true" ]] || return 1
    for file in "${files[@]}"; do
        if markdown_needs_shared_browser "$file"; then
            return 0
        fi
    done
    return 1
}

encode_docx_download_name_from_title() {
    python3 -c '
import re
import sys
import urllib.parse

sys.stdin.reconfigure(encoding="utf-8")
stem = sys.stdin.read()
stem = re.sub(r"[<>:\"/\\\\|?*\x00-\x1f\x7f]", "_", stem)
stem = stem.rstrip(" .")
if not stem:
    stem = "index"
if re.match(r"(?i)^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)", stem):
    stem += "_"
sys.stdout.write(urllib.parse.quote(stem + ".docx", safe=""))
'
}

extract_frontmatter_value() {
    local file="$1"
    local key="$2"
    awk -v key="$key" '
        NR==1 { if ($0 !~ /^---[[:space:]]*$/) exit; next }
        /^---[[:space:]]*$/ { exit }
        $0 ~ "^" key ":[[:space:]]*" {
            line=$0
            sub(/\r$/, "", line)
            sub("^" key ":[[:space:]]*", "", line)
            sub(/[[:space:]]+$/, "", line)
            gsub(/^"|"$/, "", line)
            print line
            exit
        }
    ' "$file"
}

relative_url_from_output() {
    local output_html="$1"
    local workspace_root="$2"
    local target_ws_rel="$3"
    python3 -c '
import os
import sys

output_html, workspace_root, target_ws_rel = sys.argv[1:4]
output_dir = os.path.dirname(os.path.abspath(output_html))
target = target_ws_rel.replace("\\", "/")
if "://" in target or target.startswith("/"):
    print(target)
else:
    target_abs = os.path.abspath(os.path.join(workspace_root, target))
    print(os.path.relpath(target_abs, output_dir).replace("\\", "/"))
' "$output_html" "$workspace_root" "$target_ws_rel"
}

build_doxygen_link_metadata_args() {
    local source_file="$1"
    local output_html="$2"
    local icon_url="$3"

    doxygen_link_metadata_args=()
    if [[ "$doxygenLinkEnable" != "true" ]]; then
        return
    fi

    local doxygen_page_url
    doxygen_page_url=$(extract_frontmatter_value "$source_file" "doxygen-page-url")
    if [[ -z "$doxygen_page_url" ]]; then
        return
    fi

    local doxygen_url
    doxygen_url=$(relative_url_from_output "$output_html" "$workspaceFolder" "$doxygen_page_url")
    doxygen_link_metadata_args=(
        --metadata "doxygen-url=${doxygen_url}"
        --metadata "doxygen-icon=${icon_url}"
    )
}

resolve_git_link_target() {
    local source_file="$1"
    local git_link_target="$source_file"
    local git_origin_hint

    # doxyfw 生成 md は先頭フロント マターに git-origin (元ソースの workspace 相対パス) を持つ。
    # ヒントがあり実体が存在すれば、md 自身ではなく元ソースに対して Git リンクを解決する。
    git_origin_hint=$(extract_frontmatter_value "$source_file" "git-origin")
    git_origin_hint="${git_origin_hint//\\//}"
    if [[ -n "$git_origin_hint" && -f "${workspaceFolder}/${git_origin_hint}" ]]; then
        git_link_target="${workspaceFolder}/${git_origin_hint}"
    fi

    printf '%s\n' "$git_link_target"
}

build_git_link_metadata_args() {
    local source_file="$1"
    local output_html="$2"
    local icon_base="$3"

    git_link_metadata_args=()
    if [[ "$gitLinkEnable" != "true" ]]; then
        return
    fi

    local git_link_target git_link_result git_link_url git_link_provider
    git_link_target=$(resolve_git_link_target "$source_file")
    git_link_result=$(sh "${SCRIPT_DIR}/get_file_git_url.sh" "$git_link_target")
    if [[ -n "$git_link_result" ]]; then
        git_link_url="${git_link_result%%$'\t'*}"
        git_link_provider="${git_link_result##*$'\t'}"
    else
        local doxygen_page_url
        doxygen_page_url=$(extract_frontmatter_value "$source_file" "doxygen-page-url")
        if [[ -z "$doxygen_page_url" ]]; then
            return
        fi

        git_link_url=$(relative_url_from_output "$output_html" "$workspaceFolder" "$doxygen_page_url")
        git_link_provider=$(sh "${SCRIPT_DIR}/get_file_git_url.sh" --provider "$git_link_target")
        if [[ -z "$git_link_provider" ]]; then
            git_link_provider="git"
        fi
    fi

    case "$git_link_provider" in
        github|gitlab|gitbucket)
            ;;
        *)
            git_link_provider="git"
            ;;
    esac

    git_link_metadata_args=(
        --metadata "git-url=${git_link_url}"
        --metadata "git-icon=${icon_base}docsfw-${git_link_provider}-icon.svg"
        --metadata "git-provider=${git_link_provider}"
    )
}

#-------------------------------------------------------------------

#-------------------------------------------------------------------
# 並列処理設定
#-------------------------------------------------------------------

# 並列処理の最大ジョブ数
# 環境変数 PUB_MARKDOWN_PARALLEL で上書き可能 (例: PUB_MARKDOWN_PARALLEL=2 pub_markdown_core.sh ...)
# CPU コア数の 1.5 倍を基準とし、端数は切り捨てる
# 上限は 6 に制限する
_nproc=$(nproc 2>/dev/null || echo 4)
_parallel_default=$(( _nproc * 3 / 2 ))
MAX_PARALLEL=${PUB_MARKDOWN_PARALLEL:-$(( _parallel_default > 6 ? 6 : _parallel_default ))}

# FILE_PROCESS_TIMEOUT_SEC を未指定または 0 にすると、無進捗ウォッチドッグを無効にする。
# 正の整数を指定した場合だけ、ハートビートが更新されないジョブを停止する。
_file_job_timeout_sec="${FILE_PROCESS_TIMEOUT_SEC:-0}"
if ! [[ "$_file_job_timeout_sec" =~ ^[0-9]+$ ]]; then
    echo >&2 "Error: FILE_PROCESS_TIMEOUT_SEC must be a non-negative integer."
    exit 1
fi

# 並列出力の排他制御用ロック ベース パス
# flock (Linux 専用) の代わりに mkdir アトミック ロックを使用することで
# MSYS2 (Windows) 環境でも動作する
OUTPUT_LOCK=$(mktemp -u)
_PM_STATUS_DIR=$(mktemp -d)
_running_count=0
declare -a _file_pids=()
declare -a _file_names=()
declare -a _file_status_files=()
declare -a _file_slot_released=()
declare -a _file_mermaid_keys=()
declare -a _file_heartbeat_sigs=()
declare -a _file_last_progress=()
declare -a _file_timeout_reported=()

monitor_file_jobs_once() {
    local _i _cur_pid _cur_statusfile _cur_heartbeat _cur_phase _cur_heartbeat_sig

    for _i in "${!_file_pids[@]}"; do
        [[ "${_file_slot_released[$_i]:-false}" == "true" ]] && continue
        _cur_pid="${_file_pids[$_i]}"
        _cur_statusfile="${_file_status_files[$_i]}"
        _cur_heartbeat="${_cur_statusfile}.hb"
        _cur_phase="${_cur_statusfile}.phase"

        if [[ -s "$_cur_statusfile" ]] || ! kill -0 "$_cur_pid" 2>/dev/null; then
            _file_slot_released[$_i]=true
            (( _running_count > 0 )) && (( _running_count-- ))
            continue
        fi
        (( _file_job_timeout_sec > 0 )) || continue

        _cur_heartbeat_sig=$(stat -c '%Y:%s' "$_cur_heartbeat" 2>/dev/null || echo "")
        if [[ "$_cur_heartbeat_sig" != "${_file_heartbeat_sigs[$_i]:-}" ]]; then
            _file_heartbeat_sigs[$_i]="$_cur_heartbeat_sig"
            _file_last_progress[$_i]=$SECONDS
        fi
        if (( SECONDS - ${_file_last_progress[$_i]} >= _file_job_timeout_sec )) &&
           [[ "${_file_timeout_reported[$_i]:-false}" != "true" ]]; then
            _file_timeout_reported[$_i]=true
            echo >&2 "Warning: No progress for ${_file_job_timeout_sec}s ${_file_names[$_i]}, killing."
            [[ -s "$_cur_phase" ]] && echo >&2 "Warning: Last phase: $(cat "$_cur_phase")"
            if is_windows_host && command -v taskkill.exe >/dev/null 2>&1; then
                MSYS2_ARG_CONV_EXCL='*' taskkill.exe /PID "$(win_pid_of "$_cur_pid")" /T /F >/dev/null 2>&1 || true
            fi
            kill "$_cur_pid" 2>/dev/null || true
        fi
    done
}

# 実行中のバックグラウンド ジョブ数が MAX_PARALLEL に達している場合、
# 監視しながら空きスロットが生じるまで待機する。
wait_for_parallel_slot() {
    while (( _running_count >= MAX_PARALLEL )); do
        monitor_file_jobs_once
        (( _running_count < MAX_PARALLEL )) && break
        sleep 1
    done
}

# 同じ出力ディレクトリを使用する Mermaid 文書が実行中かを確認する。
# Mermaid の一時ファイルと画像ファイルは内容ハッシュだけで名前を決めるため、
# 同じディレクトリの別 Markdown を同時に変換するとファイルを共有してしまう。
mermaid_job_key_is_active() {
    local key="$1"
    local _i

    [[ -n "$key" ]] || return 1
    for _i in "${!_file_pids[@]}"; do
        if [[ "${_file_slot_released[$_i]:-false}" != "true" &&
              "${_file_mermaid_keys[$_i]:-}" == "$key" ]]; then
            return 0
        fi
    done
    return 1
}

# 待機中のファイルから、現在起動可能なファイルの添字を選択する。
# Mermaid の競合キーが使用中の場合は、そのファイルを飛ばして別のキーを選ぶ。
select_next_pending_file() {
    local _i _key

    _selected_pending_index=-1
    _selected_mermaid_key=""
    for _i in "${!_pending_files[@]}"; do
        _key="${_pending_mermaid_keys[$_i]:-}"

        # OpenAPI などの同期処理は、既存の挙動どおり Markdown ジョブ数に
        # 関係なく処理する。
        if [[ "${_pending_files[$_i]}" != *.md ]]; then
            _selected_pending_index=$_i
            _selected_mermaid_key="$_key"
            return 0
        fi

        if (( _running_count < MAX_PARALLEL )) &&
           ! mermaid_job_key_is_active "$_key"; then
            _selected_pending_index=$_i
            _selected_mermaid_key="$_key"
            return 0
        fi
    done
    return 1
}
#-------------------------------------------------------------------

# パスを絶対パスに変換する関数
resolve_path() {
    local input_path="$1"
    local resolved_path=""

    # 絶対パスの判定 (Linux/Unix および Windows Git Bash 対応)
    if [[ "$input_path" == /* || "$input_path" =~ ^[a-zA-Z]:\\ ]]; then
        # 絶対パスの場合はそのまま使用
        resolved_path="$input_path"
    else
        # 相対パスの場合はワークスペース フォルダーからの絶対パスを作成
        local workspace_resolved_path="$(realpath "$workspaceFolder/$input_path" 2>/dev/null)"
        if [[ -e "$workspace_resolved_path" ]]; then
            resolved_path="$workspace_resolved_path"
        else
            # ワークスペース フォルダーに存在しない場合は pub_markdown のホーム ディレクトリを使用
            resolved_path="$(realpath "$HOME_DIR/$input_path")"
        fi
    fi

    echo "$resolved_path"
}

#-------------------------------------------------------------------

while [[ $# -gt 0 ]]; do
    case "$1" in
        --workspaceFolder=*)
            workspaceFolder="${1#*=}"
            workspaceFolder="${workspaceFolder//\\/\/}"
            #echo workspaceFolder=${workspaceFolder}
            shift
        ;;
        --relativeFile=*)
            relativeFile="${1#*=}"
            relativeFile="${relativeFile//\\/\/}"
            #echo relativeFile=${relativeFile}
            shift
        ;;
        --configFile=*)
            configFile="${1#*=}"
            configFile="${configFile//\\/\/}"
            #echo configFile=${configFile}
            shift
        ;;
        --details=*)
            details="${1#*=}"
            #echo details=${details}
            shift
        ;;
        --lang=*)
            lang="${1#*=}"
            lang="${lang//,/ }"  # カンマをスペースに変換
            #echo lang=${lang}
            shift
        ;;
        --docxOutput=*)
            docxOutput="${1#*=}"
            #echo docxOutput=${docxOutput}
            shift
        ;;
        --htmlSelfContainOutput=*)
            htmlSelfContainOutput="${1#*=}"
            #echo htmlSelfContainOutput=${htmlSelfContainOutput}
            shift
        ;;
        *)
            shift
        ;;
    esac
done
#echo ""

# 定義ファイルの既定パス
if [[ -z "$configFile" ]]; then
    configFile="${workspaceFolder}/.vscode/pub_markdown.config.yaml"
else
    configFile=$(resolve_path "$configFile")
fi
export PUB_MARKDOWN_CONFIG_FILE="$configFile"

#-------------------------------------------------------------------

# キーを指定して値を取得する関数
parse_yaml() {
  local yaml="$1"
  local key="$2"
  local value=$(echo "$yaml" | awk -v k="$key" 'BEGIN {FS=":"} $1 == k {sub(/[ \t]*#.*$/, "", $2); sub(/^[ \t]+/, "", $2); print $2}')
  echo "$value"
}

find_mermaid_js() {
    if [[ -n "${DOCSFW_MERMAID_JS:-}" && -f "${DOCSFW_MERMAID_JS}" ]]; then
        echo "${DOCSFW_MERMAID_JS}"
        return 0
    fi
    return 1
}

if [ -f "$configFile" ]; then

    # ファイルの内容を読み込む
    config_content=$(tr -d '\r' < "$configFile")

    # キーを指定して値を取得する
    mdRoot=$(parse_yaml "$config_content" "mdRoot")
    pubRoot=$(parse_yaml "$config_content" "pubRoot")
    siteName=$(parse_yaml "$config_content" "siteName")
    if [[ "$details" == "" ]]; then
        details=$(parse_yaml "$config_content" "details")
    fi
    if [[ "$lang" == "" ]]; then
        lang=$(parse_yaml "$config_content" "lang")
        lang="${lang//,/ }"  # カンマをスペースに変換
    fi
    htmlStyleSheet=$(parse_yaml "$config_content" "htmlStyleSheet")
    htmlTemplate=$(parse_yaml "$config_content" "htmlTemplate")
    htmlSelfContainTemplate=$(parse_yaml "$config_content" "htmlSelfContainTemplate")
    if [[ "$htmlSelfContainOutput" == "" ]]; then
        htmlSelfContainOutput=$(parse_yaml "$config_content" "htmlSelfContainOutput")
    fi
    htmlTocEnable=$(parse_yaml "$config_content" "htmlTocEnable")
    htmlTocDepth=$(parse_yaml "$config_content" "htmlTocDepth")
    docxTemplate=$(parse_yaml "$config_content" "docxTemplate")
    if [[ "$docxOutput" == "" ]]; then
        docxOutput=$(parse_yaml "$config_content" "docxOutput")
    fi
    autoSetDate=$(parse_yaml "$config_content" "autoSetDate")
    autoSetAuthor=$(parse_yaml "$config_content" "autoSetAuthor")
    mergeSubfolderDocs=$(parse_yaml "$config_content" "mergeSubfolderDocs")
    htmlNavigationLinkEnable=$(parse_yaml "$config_content" "htmlNavigationLinkEnable")
    htmlSearchEnable=$(parse_yaml "$config_content" "htmlSearchEnable")
    htmlNavTreeEnable=$(parse_yaml "$config_content" "htmlNavTreeEnable")
    mathLatexEnable=$(parse_yaml "$config_content" "mathLatexEnable")
    gitLinkEnable=$(parse_yaml "$config_content" "gitLinkEnable")
    doxygenLinkEnable=$(parse_yaml "$config_content" "doxygenLinkEnable")
fi

gitLinkConfigFile="${workspaceFolder}/.vscode/git_link.yaml"
if [ -f "$gitLinkConfigFile" ]; then
    git_link_config_content=$(tr -d '\r' < "$gitLinkConfigFile")
    gitLinkHostProvider=$(parse_yaml "$git_link_config_content" "gitLinkHostProvider")
fi

# 設定ファイルに mdRoot が指定されなかった場合の値を "docs" にする
if [[ "$mdRoot" == "" ]]; then
    mdRoot="docs"
fi
export PUB_MARKDOWN_MAIN_MDROOT="${workspaceFolder}/${mdRoot}"

# 設定ファイルに pubRoot が指定されなかった場合の値を "pages" にする
if [[ "$pubRoot" == "" ]]; then
    pubRoot="pages"
fi

#-------------------------------------------------------------------
# 図キャッシュ (インライン PlantUML / Mermaid が docx 用に生成する画像)
#
# 画像名は図のソースのハッシュだけで決まり、言語や詳細度に依存しないため、
# 1 か所へ集約すればバリアントと実行をまたいで再利用できる。
# 発行対象は pubRoot 配下の <言語><詳細度>/ と doxygen/ だけなので、
# pubRoot 直下のドット ディレクトリへ配置すれば発行物に含まれない。
#-------------------------------------------------------------------

_PM_DIAGRAM_CACHE_DIR="${workspaceFolder}/${pubRoot}/.cache/diagrams"

# この実行の参照記録の格納先。実行ごとに分離し、並行する実行との干渉を防ぐ。
_PM_DIAGRAM_HITS_DIR="${_PM_DIAGRAM_CACHE_DIR}/hits/$$"
mkdir -p "${_PM_DIAGRAM_HITS_DIR}"

# 一定期間参照されなかった画像を削除する。
# 参照した画像は実行の最後に mtime を更新するため、継続して使用している図は保持される。
#
# 画像はキャッシュ ルート直下のファイルである。tmp と hits はディレクトリのため対象外になる。
PUB_MARKDOWN_DIAGRAM_CACHE_KEEP_DAYS="${PUB_MARKDOWN_DIAGRAM_CACHE_KEEP_DAYS:-7}"
find "${_PM_DIAGRAM_CACHE_DIR}" -mindepth 1 -maxdepth 1 -type f \
    -mtime "+${PUB_MARKDOWN_DIAGRAM_CACHE_KEEP_DAYS}" -delete 2>/dev/null || true
# 中断した実行が残した作業ファイルを削除する。
# 実行中のファイルを対象としないよう、1 日以上更新のないものだけを対象とする。
find "${_PM_DIAGRAM_CACHE_DIR}/tmp" -mindepth 1 -mmin +1440 -delete 2>/dev/null || true
find "${_PM_DIAGRAM_CACHE_DIR}/hits" -mindepth 1 -maxdepth 1 -type d -mmin +1440 -exec rm -rf {} + 2>/dev/null || true

# Windows (MSYS2) の pandoc.exe (Win32) は Lua から POSIX パスを解決できないため、
# cygpath -m で Windows ネイティブ形式 (ドライブ レター + 順スラッシュ) に変換する
if is_windows_host && command -v cygpath >/dev/null 2>&1; then
    export DOCSFW_DIAGRAM_CACHE_DIR="$(cygpath -m "${_PM_DIAGRAM_CACHE_DIR}")"
    export DOCSFW_DIAGRAM_CACHE_HITS_DIR="$(cygpath -m "${_PM_DIAGRAM_HITS_DIR}")"
else
    export DOCSFW_DIAGRAM_CACHE_DIR="${_PM_DIAGRAM_CACHE_DIR}"
    export DOCSFW_DIAGRAM_CACHE_HITS_DIR="${_PM_DIAGRAM_HITS_DIR}"
fi

# ヘッダーとドロワーに表示するサイト名。動的発行と同じ規則を使う。
if [[ "$siteName" == "" ]]; then
    siteName=$(basename "${workspaceFolder%/}")
fi

# 設定ファイルに details が指定されなかった場合の値を "false" にする
if [[ "$details" == "" ]]; then
    details="false"
fi

# 設定ファイルに lang が指定されなかった場合の値を "ja en" にする
if [[ "$lang" == "" ]]; then
    lang="ja en"
fi

# 設定ファイルに htmlTocEnable が指定されなかった場合の値を true にする
if [[ "$htmlTocEnable" == "" ]]; then
    htmlTocEnable="true"
fi

# --shift-heading-level-by=-1 の後の深さ 3 は、MkDocs の toc_depth: 4 と対応する。
# いずれも Markdown の H2 から H4 までを目次に含める。
# 明示された htmlTocDepth は、従来どおり変換後の見出し深さとして扱う。
if [[ "$htmlTocDepth" == "" ]]; then
    htmlTocDepth="3"
fi

# toc 関連オプションの組み立て
html_toc_args=()
if [[ "$htmlTocEnable" == "true" ]]; then
    html_toc_args=(--toc "--toc-depth=${htmlTocDepth}")
fi

# 設定ファイルに mathLatexEnable が指定されなかった場合の値を true にする
if [[ "$mathLatexEnable" == "" ]]; then
    mathLatexEnable="true"
fi

# 数式サポート (LaTeX 書式) 関連オプションの組み立て
# mathExtension: Pandoc 入力拡張。\[...\] \(...\) 書式の LaTeX 数式を認識させる (HTML/docx 共通)
# math_method_args: 数式の出力方法を指定する Pandoc defaults ファイル (HTML のみ)
#   CLI の --mathjax は Pandoc 3.11 で非推奨警告の対象となり、置き換え先の --math-method は
#   Pandoc 3.9 が解釈できない。双方が解釈できる defaults ファイルへ指定を委ねる。
#   数式方法の既定は Pandoc 3.11 で mathml へ変わるため、無効時も plain を明示する。
math_method_args=(--defaults="${SCRIPT_DIR}/pandoc-defaults/math-plain.yaml")
if [[ "$mathLatexEnable" == "true" ]]; then
    mathExtension="+tex_math_single_backslash"
    math_method_args=(--defaults="${SCRIPT_DIR}/pandoc-defaults/math-mathjax.yaml")
fi

# pandocInputFormat: Pandoc の入力形式。Markdown を変換するすべての呼び出しで共通に使う。
#   +mark: ==text== を <mark> / docx 黄色ハイライトとして認識させる。
#   -grid_tables-simple_tables-multiline_tables: 縦棒で列を区切らない表を無効にする。
#   動的発行 (MkDocs) はこの 3 種類を表にしないため、静的発行の結果をそろえる。
pandocInputFormat="markdown+hard_line_breaks+mark-grid_tables-simple_tables-multiline_tables${mathExtension}"

# 設定ファイルに autoSetDate が指定されなかった場合の値を true にする
if [[ "$autoSetDate" == "" ]]; then
    autoSetDate="true"
fi

# 設定ファイルに autoSetAuthor が指定されなかった場合の値を true にする
if [[ "$autoSetAuthor" == "" ]]; then
    autoSetAuthor="true"
fi

# 設定ファイルに htmlNavigationLinkEnable (ナビゲーション リンク) が指定されなかった場合の値を true にする
if [[ "$htmlNavigationLinkEnable" == "" ]]; then
    htmlNavigationLinkEnable="true"
fi

# 設定ファイルに htmlSearchEnable (全文検索・グローバル ナビゲーション) が指定されなかった場合の値を true にする
if [[ "$htmlSearchEnable" == "" ]]; then
    htmlSearchEnable="true"
fi

# 設定ファイルに htmlNavTreeEnable (全体ナビゲーション ツリー) が指定されなかった場合の値を true にする
if [[ "$htmlNavTreeEnable" == "" ]]; then
    htmlNavTreeEnable="true"
fi

# 設定ファイルに gitLinkEnable (Git 単一ページ リンク) が指定されなかった場合の値を true にする
# (Git URL を解決できなくても doxygen-page-url があれば Doxygen HTML へフォールバックする)
if [[ "$gitLinkEnable" == "" ]]; then
    gitLinkEnable="true"
fi
# 設定ファイルに doxygenLinkEnable (Doxygen 単一ページ リンク) が指定されなかった場合の値を true にする
if [[ "$doxygenLinkEnable" == "" ]]; then
    doxygenLinkEnable="true"
fi

# 自己ホスト用 host=provider マッピングを get_file_git_url.sh へ環境変数で渡す
export GIT_LINK_HOST_PROVIDER="$gitLinkHostProvider"

#-------------------------------------------------------------------

# 設定ファイルに htmlStyleSheet が指定されなかった場合の値を "$HOME_DIR/styles/html/html-style.css" にする
if [[ "$htmlStyleSheet" == "" ]]; then
    htmlStyleSheet="$HOME_DIR/styles/html/html-style.css"
else
    htmlStyleSheet=$(resolve_path ${htmlStyleSheet})
fi
if [[ ! -e "$htmlStyleSheet" ]]; then
    echo "Error: Html style sheets file does not exist: $htmlStyleSheet"
    exit 1
fi

# 設定ファイルに htmlTemplate が指定されなかった場合の値を "$HOME_DIR/styles/html/html-template.html" にする
if [[ "$htmlTemplate" == "" ]]; then
    htmlTemplate="$HOME_DIR/styles/html/html-template.html"
else
    htmlTemplate=$(resolve_path ${htmlTemplate})
fi
if [[ ! -e "$htmlTemplate" ]]; then
    echo "Error: Html template file does not exist: $htmlTemplate"
    exit 1
fi

# 設定ファイルに htmlSelfContainTemplate が指定されなかった場合の値を htmlTemplate にする
if [[ "$htmlSelfContainTemplate" == "" ]]; then
    # 未指定であれば、htmlTemplate と同じでよいだろうという考え
    htmlSelfContainTemplate="${htmlTemplate}"
else
    htmlSelfContainTemplate=$(resolve_path ${htmlSelfContainTemplate})
fi
if [[ ! -e "$htmlSelfContainTemplate" ]]; then
    echo "Error: Html (self-contain) template file does not exist: $htmlSelfContainTemplate"
    exit 1
fi

# 設定ファイルに htmlSelfContainOutput が指定されなかった場合の値を false にする
if [[ "$htmlSelfContainOutput" == "" ]]; then
    htmlSelfContainOutput="false"
fi

mermaidScript=$(find_mermaid_js)
if [[ "$mermaidScript" == "" ]]; then
    echo "Error: Mermaid browser bundle does not exist. Resolve node components in ${SCRIPT_DIR}."
    exit 1
fi

# 検索・ナビゲーション用アセットのパス解決
miniSearchScript=""
if [[ -n "${DOCSFW_MINISEARCH_JS:-}" && -f "${DOCSFW_MINISEARCH_JS}" ]]; then
    miniSearchScript="${DOCSFW_MINISEARCH_JS}"
fi

htmlSearchUiCss="${HOME_DIR}/styles/html/docsfw-ui.css"
htmlSearchScript="${HOME_DIR}/styles/html/docsfw-search.js"
htmlNavScript="${HOME_DIR}/styles/html/docsfw-nav.js"
htmlWordIconSvg="${HOME_DIR}/styles/html/docsfw-word-icon.svg"
htmlPandocIconSvg="${HOME_DIR}/styles/html/docsfw-pandoc-icon.svg"
htmlPandocIconLightSvg="${HOME_DIR}/styles/html/docsfw-pandoc-icon-light.svg"
htmlPandocFaviconSvg="${HOME_DIR}/styles/html/docsfw-pandoc-favicon.svg"
htmlDetailsIconSvg="${HOME_DIR}/styles/html/docsfw-details-icon.svg"
htmlOverviewIconSvg="${HOME_DIR}/styles/html/docsfw-overview-icon.svg"
htmlDoxygenIconSvg="${HOME_DIR}/styles/html/docsfw-doxygen-icon.svg"
# Git 単一ページ リンク用 プロバイダー別アイコン (github / gitlab / gitbucket / gitea は git にフォールバック)
htmlGitIconSvgs=(
    "${HOME_DIR}/styles/html/docsfw-github-icon.svg"
    "${HOME_DIR}/styles/html/docsfw-gitlab-icon.svg"
    "${HOME_DIR}/styles/html/docsfw-gitbucket-icon.svg"
    "${HOME_DIR}/styles/html/docsfw-git-icon.svg"
)
htmlTokenizeScript="${SCRIPT_DIR}/docsfw-tokenize.js"
htmlBuildSearchScript="${SCRIPT_DIR}/build-search-index.mjs"
htmlNavTreeScript="${SCRIPT_DIR}/generate-nav-tree.py"

if [[ "$htmlSearchEnable" == "true" ]]; then
    if [[ "$miniSearchScript" == "" ]]; then
        echo "Warning: MiniSearch bundle not found. Resolve node components in ${SCRIPT_DIR}."
        echo "         Disabling htmlSearchEnable."
        htmlSearchEnable="false"
    fi
fi

# 設定ファイルに docxTemplate が指定されなかった場合の値を "$HOME_DIR/styles/docx/docx-template.dotx" にする
if [[ "$docxTemplate" == "" ]]; then
    docxTemplate="$HOME_DIR/styles/docx/docx-template.dotx"
else
    docxTemplate=$(resolve_path ${docxTemplate})
fi
if [[ ! -e "$docxTemplate" ]]; then
    echo "Error: Docx template file does not exist: $docxTemplate"
    exit 1
fi

# 設定ファイルに docxOutput が指定されなかった場合の値を false にする
if [[ "$docxOutput" == "" ]]; then
    docxOutput="false"
fi

# Adjust output directories based on the `details` flag
# details can be "true", "false", or "both"
if [[ "$details" == "both" ]]; then
    details_suffixes=("" "-details")
elif [[ "$details" == "true" ]]; then
    details_suffixes=("-details")
else
    details_suffixes=("")
fi

#-------------------------------------------------------------------
# 追加ドキュメント サブフォルダー機能
#-------------------------------------------------------------------

# mergeSubfolderDocs の path 部分で使用する環境変数を展開する関数
# 対応形式: $VAR / ${VAR}
expand_subfolder_path_env_vars() {
    local input_path="$1"
    local rest="$input_path"
    local expanded_path=""
    local prefix
    local var_name

    while [[ "$rest" == *'$'* ]]; do
        prefix="${rest%%\$*}"
        expanded_path+="$prefix"
        rest="${rest#*\$}"

        if [[ "$rest" =~ ^\{([A-Za-z_][A-Za-z0-9_]*)\}(.*)$ ]]; then
            var_name="${BASH_REMATCH[1]}"
            rest="${BASH_REMATCH[2]}"
        elif [[ "$rest" =~ ^([A-Za-z_][A-Za-z0-9_]*)(.*)$ ]]; then
            var_name="${BASH_REMATCH[1]}"
            rest="${BASH_REMATCH[2]}"
        else
            expanded_path+='$'
            continue
        fi

        if [[ -z "${!var_name+x}" ]]; then
            echo "Error: mergeSubfolderDocs path references undefined environment variable: ${var_name} (${input_path})" >&2
            return 1
        fi

        expanded_path+="${!var_name}"
    done

    expanded_path+="$rest"
    echo "$expanded_path"
}

# mergeSubfolderDocs の path をワークスペース相対パスへ正規化する関数
normalize_subfolder_path() {
    local input_path="$1"
    local normalized_path
    local workspace_abs_path
    local subfolder_abs_path

    normalized_path=$(expand_subfolder_path_env_vars "$input_path") || return 1
    normalized_path="${normalized_path//\\/\/}"

    while [[ "$normalized_path" == */ && "$normalized_path" != "/" ]]; do
        normalized_path="${normalized_path%/}"
    done

    if [[ "$normalized_path" == /* || "$normalized_path" =~ ^[a-zA-Z]:/ ]]; then
        workspace_abs_path="$(realpath "$workspaceFolder" 2>/dev/null || echo "$workspaceFolder")"
        subfolder_abs_path="$(realpath "$normalized_path" 2>/dev/null || echo "$normalized_path")"
        workspace_abs_path="${workspace_abs_path//\\/\/}"
        subfolder_abs_path="${subfolder_abs_path//\\/\/}"

        if [[ "$subfolder_abs_path" == "$workspace_abs_path" ]]; then
            echo "Error: mergeSubfolderDocs path must point below workspaceFolder, not workspaceFolder itself: ${input_path}" >&2
            return 1
        fi
        if [[ "$subfolder_abs_path" != "${workspace_abs_path}/"* ]]; then
            echo "Error: mergeSubfolderDocs path must be inside workspaceFolder: ${input_path}" >&2
            return 1
        fi

        normalized_path="${subfolder_abs_path#${workspace_abs_path}/}"
    fi

    echo "$normalized_path"
}

# 追加ドキュメント サブフォルダー設定 1 件を解析する関数
# 引数: $1=設定 (例: "docsfw=framework/docsfw/docs")
# 戻り値: グローバル変数 subfolder_alias / subfolder_path
parse_subfolder_spec() {
    local subfolder_spec="$1"

    if [[ "$subfolder_spec" != *=* ]]; then
        echo "Error: mergeSubfolderDocs entries must use alias=path: $subfolder_spec"
        return 1
    fi

    subfolder_alias="${subfolder_spec%%=*}"
    subfolder_path="${subfolder_spec#*=}"
    subfolder_path=$(normalize_subfolder_path "$subfolder_path") || return 1

    while [[ "$subfolder_alias" == */ && "$subfolder_alias" != "/" ]]; do
        subfolder_alias="${subfolder_alias%/}"
    done
    while [[ "$subfolder_path" == */ && "$subfolder_path" != "/" ]]; do
        subfolder_path="${subfolder_path%/}"
    done

    if [[ -z "$subfolder_alias" || -z "$subfolder_path" ]]; then
        echo "Error: mergeSubfolderDocs entries must use non-empty alias and path: $subfolder_spec"
        return 1
    fi
}

# subfolder_paths の要素を解析する関数
# 形式: "alias|path"
parse_subfolder_path_entry() {
    local entry="$1"
    subfolder_alias="${entry%%|*}"
    subfolder_path="${entry#*|}"
}

# subfolder_mdroot_paths の要素を解析する関数
# 形式: "alias|path|mdRoot 絶対パス"
parse_subfolder_mdroot_entry() {
    local entry="$1"
    local rest

    subfolder_alias="${entry%%|*}"
    rest="${entry#*|}"
    subfolder_path="${rest%%|*}"
    subfolder_mdroot="${rest#*|}"
}

# 設定ファイルで指定された追加ドキュメント サブフォルダーのパス リストを設定する関数
# 引数: $1=スペース区切りの一覧 (例: "doxyfw=framework/doxyfw/docs docsfw=framework/docsfw/docs" または "*=app/*/docs")
# 戻り値: グローバル配列 subfolder_paths に "alias|path" を設定
set_subfolder_paths() {
    local subfolder_list="$1"
    local -a subfolder_specs=()
    local spec
    subfolder_paths=()

    if [[ -z "$subfolder_list" ]]; then
        return 0
    fi

    # スペース区切りで配列に変換し、alias/path 形式へ正規化
    read -ra subfolder_specs <<< "$subfolder_list"
    for spec in "${subfolder_specs[@]}"; do
        parse_subfolder_spec "$spec" || return 1

        local alias_stars="${subfolder_alias//[^*]/}"
        local path_stars="${subfolder_path//[^*]/}"
        if [[ -n "$alias_stars" || -n "$path_stars" ]]; then
            if [[ "$subfolder_alias" != "*" || "$path_stars" != "*" ]]; then
                echo "Error: mergeSubfolderDocs wildcard entries must use '*' for alias and once in path: $spec" >&2
                return 1
            fi
            local prefix="${subfolder_path%%\**}"
            local suffix="${subfolder_path#*\*}"
            if [[ ( -n "$prefix" && "$prefix" != */ ) || ( -n "$suffix" && "$suffix" != /* ) ]]; then
                echo "Error: mergeSubfolderDocs wildcard path must use '*' as a full path segment: $spec" >&2
                return 1
            fi
            local parent_rel="${prefix%/}"
            local parent_abs="${workspaceFolder}"
            if [[ -n "$parent_rel" ]]; then
                parent_abs="${workspaceFolder}/${parent_rel}"
            fi
            if [[ ! -d "$parent_abs" ]]; then
                echo "Warning: mergeSubfolderDocs path does not exist or is not a directory; skipping: ${subfolder_path}"
                continue
            fi
            local child_name
            while IFS= read -r child_name; do
                [[ -n "$child_name" ]] || continue
                [[ "$child_name" == .* ]] && continue
                local candidate_rel="${prefix}${child_name}${suffix}"
                local candidate_abs="${workspaceFolder}/${candidate_rel}"
                if [[ -d "$candidate_abs" ]]; then
                    subfolder_paths+=("${child_name}|${candidate_rel}")
                fi
            done < <(
                for child_path in "$parent_abs"/*; do
                    [[ -d "$child_path" ]] || continue
                    printf '%s\n' "${child_path##*/}"
                done | LC_ALL=C sort
            )
            continue
        fi

        subfolder_paths+=("${subfolder_alias}|${subfolder_path}")
    done
}

# mergeSubfolderDocs で指定された追加ドキュメント サブフォルダーを検出する関数
# 戻り値: グローバル配列 subfolder_mdroot_paths に "alias|path|ドキュメント ルート絶対パス" を設定
detect_subfolder_docs() {
    subfolder_mdroot_paths=()

    for entry in "${subfolder_paths[@]}"; do
        parse_subfolder_path_entry "$entry"
        local subfolder_mdroot_path="${workspaceFolder}/${subfolder_path}"
        if [[ ! -d "$subfolder_mdroot_path" ]]; then
            echo "Warning: mergeSubfolderDocs path does not exist or is not a directory; skipping: ${subfolder_path}"
            continue
        fi
        if [[ "${subfolder_path##*/}" != "$mdRoot" && -d "${subfolder_mdroot_path}/${mdRoot}" ]]; then
            echo "Error: mergeSubfolderDocs path must point to the document root itself, not its parent directory: ${subfolder_path}"
            return 1
        fi
        subfolder_mdroot_paths+=("${subfolder_alias}|${subfolder_path}|${subfolder_mdroot_path}")
    done
}

# 実パスを仮想パス (mdRoot 基準) に変換する関数
# 引数: $1=実パス (絶対パス)
# 戻り値: 標準出力に仮想パスを出力
real_to_virtual_path() {
    local real_path="$1"

    # 追加ドキュメント サブフォルダーのパスかチェック
    for entry in "${subfolder_mdroot_paths[@]}"; do
        parse_subfolder_mdroot_entry "$entry"

        if [[ "$real_path" == "${subfolder_mdroot}/"* ]]; then
            # 追加ドキュメント サブフォルダー配下のファイル
            local relative="${real_path#${subfolder_mdroot}/}"
            echo "${workspaceFolder}/${mdRoot}/${subfolder_alias}/${relative}"
            return 0
        elif [[ "$real_path" == "${subfolder_mdroot}" ]]; then
            # 追加ドキュメント サブフォルダー自体
            echo "${workspaceFolder}/${mdRoot}/${subfolder_alias}"
            return 0
        fi
    done

    # メイン mdRoot のファイル (変換不要)
    echo "$real_path"
}

# Mermaid の生成資産を共有する Markdown の競合キーを出力する。
# HTML だけを生成する場合は Mermaid コードをブラウザー側で処理するため、
# DOCX 出力が有効な場合だけキーを割り当てる。
mermaid_job_key_for_file() {
    local file="$1"
    local virtual_file
    local publish_dir

    [[ "$docxOutput" == "true" ]] || return 0
    [[ "$file" == *.md ]] || return 0
    grep -Eiq '(^```[[:space:]]*\{?\.?mermaid\b|^```[[:space:]]*mermaid\b)' "$file" || return 0

    if [[ -n "$mergeSubfolderDocs" ]]; then
        virtual_file=$(real_to_virtual_path "$file")
    else
        virtual_file="$file"
    fi

    publish_dir=$(dirname "${virtual_file}")
    if [[ "$publish_dir" != "${workspaceFolder}/${mdRoot}" ]]; then
        publish_dir="html/${publish_dir#${workspaceFolder}/${mdRoot}/}"
    else
        publish_dir="html"
    fi

    printf '%s/%s/%s\n' "$workspaceFolder" "$pubRoot" "$publish_dir"
}

# 仮想パスを実パスに変換する関数
# 引数: $1=仮想パス (絶対パス)
# 戻り値: 標準出力に実パスを出力
virtual_to_real_path() {
    local virtual_path="$1"
    local mdroot_prefix="${workspaceFolder}/${mdRoot}/"

    # mdRoot 配下のパスかチェック
    if [[ "$virtual_path" != "${mdroot_prefix}"* && "$virtual_path" != "${workspaceFolder}/${mdRoot}" ]]; then
        echo "$virtual_path"
        return 0
    fi

    local relative="${virtual_path#${mdroot_prefix}}"

    # 追加ドキュメント サブフォルダー名で始まるかチェック
    for entry in "${subfolder_mdroot_paths[@]}"; do
        parse_subfolder_mdroot_entry "$entry"

        if [[ "$relative" == "${subfolder_alias}/"* ]]; then
            # 追加ドキュメント サブフォルダーへのパスに変換
            local subfolder_relative="${relative#${subfolder_alias}/}"
            echo "${subfolder_mdroot}/${subfolder_relative}"
            return 0
        elif [[ "$relative" == "${subfolder_alias}" ]]; then
            # 追加ドキュメント サブフォルダー自体
            echo "${subfolder_mdroot}"
            return 0
        fi
    done

    # メイン mdRoot のファイル (変換不要)
    echo "$virtual_path"
}

# mergeSubfolderDocs 情報を初期化
declare -a subfolder_paths=()
declare -a subfolder_mdroot_paths=()

if [[ -n "$mergeSubfolderDocs" ]]; then
    set_subfolder_paths "$mergeSubfolderDocs" || exit 1
    detect_subfolder_docs || exit 1
    # insert-toc.sh 用に展開後の環境変数をエクスポート
    expanded_merge_subfolder_docs=""
    for entry in "${subfolder_mdroot_paths[@]}"; do
        parse_subfolder_mdroot_entry "$entry"
        expanded_merge_subfolder_docs+="${expanded_merge_subfolder_docs:+ }${subfolder_alias}=${subfolder_path}"
    done
    export MERGE_SUBFOLDER_DOCS="$expanded_merge_subfolder_docs"
    export SUBFOLDER_DOCS_PATHS="$(printf '%s\n' "${subfolder_mdroot_paths[@]}")"
fi

#-------------------------------------------------------------------

# relativeFile のパス検証 (追加ドキュメント サブフォルダー対応)
if [[ -n $relativeFile ]]; then
    path_type=""
    resolved_relativeFile="$relativeFile"

    # 1. 追加ドキュメント サブフォルダー実パスのチェック
    if [[ -n "$mergeSubfolderDocs" ]]; then
        for entry in "${subfolder_mdroot_paths[@]}"; do
            parse_subfolder_mdroot_entry "$entry"
            if [[ $relativeFile == ${subfolder_path}/* || $relativeFile == ${subfolder_path} ]]; then
                path_type="subfolder_real"
                break
            fi
        done
    fi

    # 2. 仮想パスのチェック
    if [[ -z "$path_type" && -n "$mergeSubfolderDocs" ]]; then
        for entry in "${subfolder_mdroot_paths[@]}"; do
            parse_subfolder_mdroot_entry "$entry"
            if [[ $relativeFile == ${mdRoot}/${subfolder_alias}/* || $relativeFile == ${mdRoot}/${subfolder_alias} ]]; then
                path_type="subfolder_virtual"
                break
            fi
        done
    fi

    # 3. メイン mdRoot パスのチェック
    if [[ -z "$path_type" && ( $relativeFile == ${mdRoot}/* || $relativeFile == ${mdRoot} ) ]]; then
        path_type="mdroot"
    fi

    # 4. いずれにも該当しない場合はエラー
    if [[ -z "$path_type" ]]; then
        echo "Error: relativeFile is not a valid path: $relativeFile"
        exit 1
    fi

    # relativeFile が実パスの場合、仮想パスに変換 (内部処理の統一のため)
    if [[ "$path_type" == "subfolder_real" ]]; then
        for entry in "${subfolder_mdroot_paths[@]}"; do
            parse_subfolder_mdroot_entry "$entry"
            _subfolder_mdroot_rel="${subfolder_path}"

            if [[ $relativeFile == ${_subfolder_mdroot_rel}/* ]]; then
                _subpath="${relativeFile#${_subfolder_mdroot_rel}/}"
                original_relativeFile="$relativeFile"
                resolved_relativeFile="$relativeFile"
                relativeFile="${mdRoot}/${subfolder_alias}/${_subpath}"
                break
            elif [[ $relativeFile == ${_subfolder_mdroot_rel} ]]; then
                original_relativeFile="$relativeFile"
                resolved_relativeFile="$relativeFile"
                relativeFile="${mdRoot}/${subfolder_alias}"
                break
            fi
        done
    elif [[ "$path_type" == "subfolder_virtual" ]]; then
        for entry in "${subfolder_mdroot_paths[@]}"; do
            parse_subfolder_mdroot_entry "$entry"

            if [[ $relativeFile == ${mdRoot}/${subfolder_alias}/* ]]; then
                _subpath="${relativeFile#${mdRoot}/${subfolder_alias}/}"
                resolved_relativeFile="${subfolder_path}/${_subpath}"
                break
            elif [[ $relativeFile == ${mdRoot}/${subfolder_alias} ]]; then
                resolved_relativeFile="${subfolder_path}"
                break
            fi
        done
    fi
fi

if [ -n "$relativeFile" ]; then
    if [ -d "${workspaceFolder}/$resolved_relativeFile" ]; then
        # 実行モード=フォルダー
        executionMode="folder"

        # $relativeFile がフォルダー名の場合は、そのフォルダーを基準とする
        base_dir="${workspaceFolder}/${relativeFile}"

        # 当該フォルダー配下の clean (再帰)
        if [[ "$base_dir" != "${workspaceFolder}/${mdRoot}" ]]; then
            publish_dir_rel=${base_dir#${workspaceFolder}/${mdRoot}/}
        else
            publish_dir_rel=""
        fi

        for langElement in ${lang}; do
            for details_suffix in "${details_suffixes[@]}"; do
                for _out_type in html html-self-contain docx; do
                    if [[ -n "$publish_dir_rel" ]]; then
                        _target="${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${_out_type}/${publish_dir_rel}"
                    else
                        _target="${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${_out_type}"
                    fi
                    if [[ -d "$_target" ]]; then
                        rm -rf "$_target"
                    fi
                done
                if [[ -n "$publish_dir_rel" ]]; then
                    mkdir -p "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html/${publish_dir_rel}"
                else
                    mkdir -p "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html"
                fi
            done
        done
    else
        # 実行モード=ファイル
        executionMode="singlefile"

        # 単一ファイルの場合は、そのファイルのあるフォルダーを基準とする
        base_dir="${workspaceFolder}/$(dirname "$relativeFile")"
    fi
else
    # 実行モード=ワークスペース
    executionMode="workspace"

    base_dir="${workspaceFolder}/${mdRoot}"
    mkdir -p "${workspaceFolder}/${pubRoot}"

    # 出力フォルダーの clean (対象言語に絞る)
    for langElement in ${lang}; do
        if [[ "$details" == "both" ]]; then
            # 両方出力する場合は、対象言語の通常版と details 版を削除
            rm -rf "${workspaceFolder}/${pubRoot}/${langElement}"
            rm -rf "${workspaceFolder}/${pubRoot}/${langElement}-details"
        elif [[ "$details" == "true" ]]; then
            # 対象言語の "-details" ディレクトリを削除
            rm -rf "${workspaceFolder}/${pubRoot}/${langElement}-details"
        else
            # 対象言語の通常版ディレクトリを削除
            rm -rf "${workspaceFolder}/${pubRoot}/${langElement}"
        fi
    done
fi

#-------------------------------------------------------------------

# ファイルをコピーする関数
# 引数: $1=元ファイル パス, $2=コピー先ファイル パス
copy_if_different_timestamp() {
    local src_file="$1"
    local dest_file="$2"

    # 元ファイルが存在しない場合はエラー
    if [[ ! -e "$src_file" ]]; then
        echo "Error: Source file does not exist: $src_file"
        return 1
    fi

    # コピー先ファイルが存在しない場合は直接コピー
    if [[ ! -e "$dest_file" ]]; then
        #echo "Processing Other file: ${src_file#${workspaceFolder}/}"
        cp -p "$src_file" "$dest_file"
        return 0
    fi

    # タイムスタンプを比較
    if [[ ! "$src_file" -nt "$dest_file" && ! "$dest_file" -ot "$src_file" ]]; then
        # ファイルのタイムスタンプがほぼ同じ場合はコピーしない
        #echo "File not copied: Timestamps are approximately the same."
        return 0
    fi

    # タイムスタンプが異なる場合はコピー
    #echo "Processing Other file: ${src_file#${workspaceFolder}/}"
    cp -p "$src_file" "$dest_file"
    return 0
}

# SVG ファイルのコピー / foreignObject フィルター処理。
# - .svg 以外、または <foreignObject を含まない .svg は copy_if_different_timestamp で素通し。
# - <foreignObject を含む .svg は strip-foreignobject.py を通してフィルター後のファイルを配置する。
#   ソース ファイルは変更しない。冪等性は mtime 比較で保証する。
#   フィルター失敗時は原本をコピーして警告を出す (画像欠落を防ぐ)。
copy_or_filter_svg() {
    local src_file="$1"
    local dest_file="$2"

    # SVG 以外、または foreignObject を含まない SVG は素通し (mtime・バイト温存)
    case "$src_file" in
        *.svg)
            if ! grep -q '<foreignObject' "$src_file" 2>/dev/null; then
                copy_if_different_timestamp "$src_file" "$dest_file"
                return 0
            fi
            ;;
        *)
            copy_if_different_timestamp "$src_file" "$dest_file"
            return 0
            ;;
    esac

    # foreignObject を含む SVG → フィルター処理
    # 冪等性: dest が無い、または src が dest より新しい場合のみ再生成
    if [[ -e "$dest_file" && ! "$src_file" -nt "$dest_file" && ! "$dest_file" -ot "$src_file" ]]; then
        return 0
    fi

    local tmp_file
    tmp_file=$(mktemp)
    if python3 "${SCRIPT_DIR}/strip-foreignobject.py" "$src_file" > "$tmp_file" 2>/dev/null; then
        mv "$tmp_file" "$dest_file"
        touch -r "$src_file" "$dest_file"   # mtime を src に揃えて次回実行をスキップ
    else
        # フィルター失敗時は原本をコピー (画像欠落を防ぐ)
        rm -f "$tmp_file"
        echo "Warning: strip-foreignobject に失敗しました。原本をコピーします: ${src_file}"
        cp -p "$src_file" "$dest_file"
    fi
    return 0
}

#-------------------------------------------------------------------

set_html_lang_attributes() {
    local html_file="$1"
    local lang_code="$2"
    local tmp_file=""

    if [[ ! -f "$html_file" ]]; then
        echo "Warning: Html file does not exist: $html_file"
        return 1
    fi

    tmp_file=$(mktemp)
    if ! HTML_LANG_CODE="$lang_code" HTML_VARIANT="${lang_code}${details_suffix}" perl -0777 -pe '
        my $target_lang = $ENV{HTML_LANG_CODE} // "";
        my $target_variant = $ENV{HTML_VARIANT} // "";
        s{(<span class="docsfw-drawer-site-name">[^<]*) \([^()]*\)(</span>)}{$1 ($target_variant)$2}g;
        s{<html\b([^>]*)>}{
            my $attrs = $1;
            if ($attrs =~ /\blang\s*=\s*(["\x27]).*?\1/i) {
                $attrs =~ s/\blang\s*=\s*(["\x27]).*?\1/ lang="$target_lang"/i;
            } else {
                $attrs .= qq{ lang="$target_lang"};
            }
            if ($attrs =~ /\bxml:lang\s*=\s*(["\x27]).*?\1/i) {
                $attrs =~ s/\bxml:lang\s*=\s*(["\x27]).*?\1/ xml:lang="$target_lang"/i;
            } else {
                $attrs .= qq{ xml:lang="$target_lang"};
            }
            "<html$attrs>";
        }ie;
    ' "$html_file" > "$tmp_file"; then
        rm -f "$tmp_file"
        return 1
    fi

    mv "$tmp_file" "$html_file"
}

# Pandoc が出力した HTML の見出し番号を docsfw の採番形式へ変換する。
format_html_section_numbers() {
    local html_file="$1"
    local tmp_file=""

    if [[ ! -f "$html_file" ]]; then
        echo "Warning: Html file does not exist: $html_file"
        return 1
    fi

    tmp_file=$(mktemp)
    if ! bash "${SCRIPT_DIR}/format-section-numbers.sh" < "$html_file" > "$tmp_file"; then
        rm -f "$tmp_file"
        return 1
    fi

    mv "$tmp_file" "$html_file"
}

#-------------------------------------------------------------------

echo "*** pub_markdown_core start $(date -Is)"
if [ "${MAX_PARALLEL:-0}" -ge 2 ]; then
    echo "Parallelism: ${MAX_PARALLEL}"
fi
progress_log "発行処理を開始しました"

#-------------------------------------------------------------------

# insert-toc.lua のキャッシュをクリア
rm -f /tmp/insert-toc-cache.tsv > /dev/null

#-------------------------------------------------------------------

echo -n "Correcting target files..."
progress_log "対象ファイルの収集を開始しました"

# ── (A) relativeFile を使って初期リストを NUL 区切りで作成 ──
if [ -n "$relativeFile" ]; then
    # 実パスの解決
    # resolved_relativeFile にはメイン mdRoot / サブモジュール実パス / 仮想パスの
    # いずれで指定されても、実ファイル系の相対パスが入っている
    real_relativeFile="$resolved_relativeFile"

    if [ -d "${workspaceFolder}/$real_relativeFile" ]; then
        # relativeFile がディレクトリの場合: そのディレクトリ配下の対象ファイルを再帰的に収集
        # base_dir は実パスを使用 (ファイル探索用)
        real_base_dir="${workspaceFolder}/${real_relativeFile}"
        # 仮想パスの base_dir も設定 (出力パス計算用)
        base_dir="${workspaceFolder}/${relativeFile}"

        # ディレクトリ配下の対象ファイル (.md / .yaml / .json) を再帰的に収集
        # ディレクトリ制御マジック ファイル (pubpart.yaml / pubchild.yaml / publocal.yaml) は発行対象から除外する
        mapfile -d '' -t files_raw_initial < <(
            find -L "${real_base_dir}" -type f \( -name "*.md" -o -name "*.yaml" -o -name "*.json" \) \
                ! -name "pubpart.yaml" ! -name "pubchild.yaml" ! -name "publocal.yaml" -print0 | sort -z -u
        )
    else
        # relativeFile が単一ファイルの場合: そのファイルを対象とする
        # base_dir は実パスを使用
        real_base_dir="${workspaceFolder}/$(dirname "$real_relativeFile")"
        base_dir="${workspaceFolder}/$(dirname "$relativeFile")"

        files_raw_initial=("${workspaceFolder}/${real_relativeFile}")
    fi
else
    # relativeFile が指定されていない場合: mdRoot 配下の対象ファイル (.md / .yaml / .json) を対象
    # -L を付与してシンボリック リンクも対象にする
    # ディレクトリ制御マジック ファイル (pubpart.yaml / pubchild.yaml / publocal.yaml) は発行対象から除外する
    mapfile -d '' -t files_raw_initial < <(
        find -L "${base_dir}" -type f \( -name "*.md" -o -name "*.yaml" -o -name "*.json" \) \
            ! -name "pubpart.yaml" ! -name "pubchild.yaml" ! -name "publocal.yaml" -print0 | sort -z -u
    )

    # 追加ドキュメント サブフォルダーのファイルを追加 (mergeSubfolderDocs が指定されている場合)
    if [[ -n "$mergeSubfolderDocs" ]]; then
        for entry in "${subfolder_mdroot_paths[@]}"; do
            parse_subfolder_mdroot_entry "$entry"

            # 追加ドキュメント サブフォルダー配下の対象ファイルを収集
            # -L を付与してシンボリック リンクも対象にする
            # ディレクトリ制御マジック ファイル (pubpart.yaml / pubchild.yaml / publocal.yaml) は発行対象から除外する
            mapfile -d '' -t subfolder_files < <(
                find -L "${subfolder_mdroot}" -type f \( -name "*.md" -o -name "*.yaml" -o -name "*.json" \) \
                    ! -name "pubpart.yaml" ! -name "pubchild.yaml" ! -name "publocal.yaml" -print0 | sort -z -u
            )

            # files_raw_initial に追加
            files_raw_initial+=("${subfolder_files[@]}")
        done
    fi
fi

# ── (B) Git 管理下なら NUL 区切りでフィルター ──
if git -C "$workspaceFolder" rev-parse --is-inside-work-tree > /dev/null 2>&1; then
    # 追加ドキュメント サブフォルダー配下のファイルを分離 (gitignore フィルタリング対象外)
    declare -a subfolder_files_array=()
    declare -a main_files_array=()

    if [[ -n "$mergeSubfolderDocs" && ${#subfolder_mdroot_paths[@]} -gt 0 ]]; then
        for f in "${files_raw_initial[@]}"; do
            is_subfolder_file=false
            for entry in "${subfolder_mdroot_paths[@]}"; do
                parse_subfolder_mdroot_entry "$entry"
                if [[ "$f" == "${subfolder_mdroot}/"* || "$f" == "${subfolder_mdroot}" ]]; then
                    is_subfolder_file=true
                    break
                fi
            done
            if [[ "$is_subfolder_file" == "true" ]]; then
                subfolder_files_array+=("$f")
            else
                main_files_array+=("$f")
            fi
        done
    else
        main_files_array=("${files_raw_initial[@]}")
    fi

    # 1) workspaceFolder/ を切り落として相対パス化 (NUL 区切り) - メイン ファイルのみ
    mapfile -d '' -t files_rel_zero_array < <(
        printf '%s\0' "${main_files_array[@]}" | \
        sed -z "s|^${workspaceFolder}/||g"
    )

    # 2) Git check-ignore に NUL 区切りで渡し、結果も NUL 区切りで受け取る
    mapfile -d '' -t filtered_rel_array < <(
    printf '%s\0' "${files_rel_zero_array[@]}" | \
    git -C "$workspaceFolder" \
        check-ignore --verbose --non-matching --stdin -z 2>/dev/null | \
    perl -0777 -ne '
        my @records = split(/\x00/, $_);
        my @out;
        # 「rule」「path」のペアで処理。ただし空の path は捨てる
        for (my $i = 0; $i + 1 < @records; $i += 2) {
            my $rule = $records[$i];
            my $path = $records[$i + 1];
            next unless defined($path) && length($path);

            # 処理対象ファイル (.md, .yaml, .yml, .json) は .gitignore を無視
            my $is_source_file = ($path =~ /\.(md|yaml|yml|json)$/i);

            if ($is_source_file) {
                # ソース ファイルは常に含める (.gitignore を無視)
                push @out, $path;
            } elsif ($rule eq "" || $rule =~ /^!/) {
                # その他のファイルは .gitignore ルールを尊重
                push @out, $path;
            }
        }
        # 末尾に余分な NUL を付けないよう、join でまとめて出力
        print join("\0", @out);
        '
    )

    # 3) 絶対パスに戻して改行区切りで files_raw 変数に格納
    files_raw=""
    for relpath in "${filtered_rel_array[@]}"; do
        [ -z "$relpath" ] && continue
        files_raw+="${workspaceFolder}/${relpath}"$'\n'
    done

    # 4) 追加ドキュメント サブフォルダー配下のファイルを追加 (フィルタリング済みとして扱う)
    for f in "${subfolder_files_array[@]}"; do
        files_raw+="${f}"$'\n'
    done

else
    # Git 管理外ならファイル名を NUL→改行区切りに変えてそのまま使う
    files_raw=$(printf '%s\n' "${files_raw_initial[@]}")
fi

# 配列に格納
IFS=$'\n' read -r -d '' -a files <<< "$files_raw"

files_without_skip=()
for file in "${files[@]}"; do
    if is_pub_markdown_skip "$file"; then
        progress_log "pub_markdown.skip により発行対象から除外しました file=${file#${workspaceFolder}/}"
        continue
    fi
    files_without_skip+=("$file")
done
files=("${files_without_skip[@]}")

echo " done."
progress_log "対象ファイルの収集を終了しました count=${#files[@]}"

#-------------------------------------------------------------------

if should_start_shared_browser; then
    start_shared_browser_server || true
else
    export -n PUB_MARKDOWN_BROWSER_WS_FILE
    progress_log "共有ブラウザ起動を省略しました mode=${PUB_MARKDOWN_BROWSER_REUSE} docxOutput=${docxOutput}"
fi

#-------------------------------------------------------------------

for file in "${files[@]}"; do
    # 単一 md の発行で、リンク先のファイルがない場合は処理しない
    # → ファイルが存在する場合のみ処理を行う
    if [[ -e "$file" ]]; then
        # 追加ドキュメント サブフォルダー使用時は仮想パスに変換して出力パスを計算
        if [[ -n "$mergeSubfolderDocs" ]]; then
            virtual_file=$(real_to_virtual_path "$file")
        else
            virtual_file="$file"
        fi

        publish_dir=$(dirname "${virtual_file}")
        if [[ "$publish_dir" != "${workspaceFolder}/${mdRoot}" ]]; then
            publish_dir="html/${publish_dir#${workspaceFolder}/${mdRoot}/}"
        else
            publish_dir="html"
        fi

        for langElement in ${lang}; do
            for details_suffix in "${details_suffixes[@]}"; do
                mkdir -p "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/$publish_dir"
            done
        done
        publish_file="html/${virtual_file#${workspaceFolder}/${mdRoot}/}"

        # NOTE: OpenAPI ファイルは発行時に同梱すべきかと考えたため、コピーを行う (除外処理をしない)
        if [[ "$file" != *.md ]] ; then
            # コンテンツのコピー (実パスを使用)
            echo "Processing Other file: ${virtual_file#${workspaceFolder}/}"
            for langElement in ${lang}; do
                for details_suffix in "${details_suffixes[@]}"; do
                    copy_if_different_timestamp "$file" "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/$publish_file"
                done
            done
        fi
    fi
done

# CSS の配置
for langElement in ${lang}; do
    for details_suffix in "${details_suffixes[@]}"; do
        mkdir -p "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html"
        copy_if_different_timestamp "${htmlStyleSheet}" "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html/html-style.css"
        node "${SCRIPT_DIR}/build-browser-assets.js" "${DOCSFW_PLANTUML_CORE}" "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html" "${mermaidScript}" || exit 1
        # DOCX ダウンロード リンク用アイコン (docxOutput の設定切り替えで既存 HTML が参照する場合に備えて常時配置する)
        copy_if_different_timestamp "${htmlWordIconSvg}" "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html/docsfw-word-icon.svg"
        # ヘッダー左上のロゴ アイコン (ライト/ダーク用の 2 種を常時配置する)
        copy_if_different_timestamp "${htmlPandocIconSvg}" "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html/docsfw-pandoc-icon.svg"
        copy_if_different_timestamp "${htmlPandocIconLightSvg}" "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html/docsfw-pandoc-icon-light.svg"
        # ブラウザー タブ用アイコン (通常 HTML と単一 HTML の両方から参照する)
        copy_if_different_timestamp "${htmlPandocFaviconSvg}" "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html/docsfw-pandoc-favicon.svg"
        # 概要版/詳細版 切替リンク用アイコン (details の設定切り替えで既存 HTML が参照する場合に備えて常時配置する)
        copy_if_different_timestamp "${htmlDetailsIconSvg}" "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html/docsfw-details-icon.svg"
        copy_if_different_timestamp "${htmlOverviewIconSvg}" "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html/docsfw-overview-icon.svg"
        # Doxygen 単一ページ リンク用アイコン (doxygenLinkEnable の設定切り替えで既存 HTML が参照する場合に備えて常時配置する)
        copy_if_different_timestamp "${htmlDoxygenIconSvg}" "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html/docsfw-doxygen-icon.svg"
        # Git 単一ページ リンク用 プロバイダー別アイコン (gitLinkEnable の設定切り替えで既存 HTML が参照する場合に備えて常時配置する)
        for _gitIconSvg in "${htmlGitIconSvgs[@]}"; do
            copy_if_different_timestamp "${_gitIconSvg}" "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html/$(basename "${_gitIconSvg}")"
        done
        # レスポンシブ目次用静的アセットの配置
        if [[ "$htmlTocEnable" == "true" || "$htmlSearchEnable" == "true" || "$htmlNavTreeEnable" == "true" ]]; then
            copy_if_different_timestamp "${htmlNavScript}" "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html/docsfw-nav.js"
            copy_if_different_timestamp "${htmlSearchUiCss}" "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html/docsfw-ui.css"
        fi
        # 全文検索用静的アセットの配置
        if [[ "$htmlSearchEnable" == "true" ]]; then
            copy_if_different_timestamp "${miniSearchScript}" "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html/minisearch.min.js"
            copy_if_different_timestamp "${htmlTokenizeScript}" "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html/docsfw-tokenize.js"
            copy_if_different_timestamp "${htmlSearchScript}" "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html/docsfw-search.js"
        fi
    done
done

# ファイル レベルの並列処理用追跡配列
_pm_job_index=0
_pending_files=("${files[@]}")
_pending_mermaid_keys=()
for _pending_file in "${_pending_files[@]}"; do
    _pending_mermaid_keys+=("$(mermaid_job_key_for_file "$_pending_file")")
done

while ((${#_pending_files[@]} > 0)); do
    # 同じ Mermaid 競合キーのジョブを待機させる間も、別キーのジョブを
    # 起動できるように、待機配列から起動可能なファイルを選択する。
    if ! select_next_pending_file; then
        monitor_file_jobs_once
        sleep 1
        continue
    fi

    file="${_pending_files[$_selected_pending_index]}"
    _current_mermaid_key="$_selected_mermaid_key"
    unset "_pending_files[$_selected_pending_index]"
    unset "_pending_mermaid_keys[$_selected_pending_index]"
    _pending_files=("${_pending_files[@]}")
    _pending_mermaid_keys=("${_pending_mermaid_keys[@]}")

    # 追加ドキュメント サブフォルダー使用時は仮想パスに変換して出力パスを計算
    if [[ -n "$mergeSubfolderDocs" ]]; then
        virtual_file=$(real_to_virtual_path "$file")
    else
        virtual_file="$file"
    fi

    if [[ "$file" == *.yaml ]] || [[ "$file" == *.json ]]; then # TODO: OpenAPI ファイルを .yaml 拡張子で判断してよいかどうかは怪しい。ファイル内に"openapi:"があることくらいは見たほうがいい。

        # FIXME: markdown ファイルとの重複処理は統合すべき。
        # OpenAPI 処理全体を一時ファイルにバッファリングし、ロックでアトミックに出力する
        # (.md の並列ジョブと printf "\e[33m" / "\e[0m" が競合するのを防ぐ)
        _pm_openapi_tmpout=$(mktemp)
        {

        echo "Processing OpenAPI file: ${file#${workspaceFolder}/}"

        # html (仮想パス ベースで出力パスを計算)
        publish_dir=$(dirname "${virtual_file}")
        if [[ "$publish_dir" != "${workspaceFolder}/${mdRoot}" ]]; then
            publish_dir=html/${publish_dir#${workspaceFolder}/${mdRoot}/}
        else
            publish_dir=html
        fi
        publish_file=html/${virtual_file#${workspaceFolder}/${mdRoot}/}

        # html-self-contain
        publish_dir_self_contain=$(dirname "${virtual_file}")
        if [[ "$publish_dir_self_contain" != "${workspaceFolder}/${mdRoot}" ]]; then
            publish_dir_self_contain="html-self-contain/${publish_dir_self_contain#${workspaceFolder}/${mdRoot}/}"
        else
            publish_dir_self_contain="html-self-contain"
        fi
        if [[ "$htmlSelfContainOutput" == "true" ]]; then
            for langElement in ${lang}; do
                for details_suffix in "${details_suffixes[@]}"; do
                    mkdir -p "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/$publish_dir_self_contain"
                done
            done
        fi
        publish_file_self_contain="html-self-contain/${virtual_file#${workspaceFolder}/${mdRoot}/}"

        # docx
        publish_dir_docx=$(dirname "${virtual_file}")
        if [[ "$publish_dir_docx" != "${workspaceFolder}/${mdRoot}" ]]; then
            publish_dir_docx=docx/${publish_dir_docx#${workspaceFolder}/${mdRoot}/}
        else
            publish_dir_docx=docx
        fi
        if [[ "$docxOutput" == "true" ]]; then
            for langElement in ${lang}; do
                for details_suffix in "${details_suffixes[@]}"; do
                    mkdir -p "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/$publish_dir_docx"
                done
            done
        fi
        publish_file_docx=docx/${virtual_file#${workspaceFolder}/${mdRoot}/}

        # path to css
        nest_count=$(echo "$publish_file" | grep -o '/' | wc -l)
        up_dir=""
        for ((i=2; i<=nest_count; i++)); do
            up_dir+="../"
        done

        # ナビゲーション リンク メタデータの構築
        navigation_link_metadata_args=()
        if [[ "$htmlNavigationLinkEnable" == "true" ]]; then
            navigation_link_metadata_args=(--metadata "homelink=${up_dir}index.html")
        fi

        # ヘッダー左上のロゴ アイコン メタデータの構築 (常時渡す)
        logo_icon_metadata_args=(--metadata "docsfw-logo-icon-base=${up_dir}")
        self_contain_logo_icon_metadata_args=(--metadata "docsfw-logo-icon-base=../${up_dir}html/")

        # ヘッダー、検索、ナビゲーション メタデータの構築
        # 自己完結 HTML のサイト横断データは、兄弟の html/ から遅延ロードする。
        _search_current="${publish_file%.*}.html"
        _search_current="${_search_current#html/}"
        ui_metadata_args=()
        self_contain_ui_metadata_args=()
        if [[ "$htmlTocEnable" == "true" || "$htmlSearchEnable" == "true" || "$htmlNavTreeEnable" == "true" ]]; then
            ui_metadata_args=(--metadata "docsfw-ui-enable=true" --metadata "docsfw-asset-base=${up_dir}" --metadata "search-current=${_search_current}")
            self_contain_ui_metadata_args=(--metadata "docsfw-ui-enable=true" --metadata "docsfw-asset-base=../${up_dir}html/" --metadata "search-current=${_search_current}")
        fi
        search_metadata_args=()
        self_contain_search_metadata_args=()
        if [[ "$htmlSearchEnable" == "true" ]]; then
            search_metadata_args+=(--metadata "docsfw-search-enable=true")
            self_contain_search_metadata_args+=(--metadata "docsfw-search-enable=true")
        fi
        if [[ "$htmlNavTreeEnable" == "true" ]]; then
            search_metadata_args+=(--metadata "docsfw-nav-enable=true")
            self_contain_search_metadata_args+=(--metadata "docsfw-nav-enable=true")
        fi
        if [[ "$htmlTocEnable" == "true" || "$htmlNavTreeEnable" == "true" ]]; then
            search_metadata_args+=(--metadata "docsfw-drawer-enable=true")
            self_contain_search_metadata_args+=(--metadata "docsfw-drawer-enable=true")
        fi
        if [[ "$htmlSearchEnable" == "true" || "$htmlNavTreeEnable" == "true" ]]; then
            # 旧カスタム テンプレート向けの互換メタデータ。
            search_metadata_args+=(--metadata "search-enable=true" --metadata "search-base=${up_dir}")
            self_contain_search_metadata_args+=(--metadata "search-enable=true" --metadata "search-base=../${up_dir}html/")
        fi

        # DOCX ダウンロード リンク メタデータの構築
        # docx 出力が有効な場合のみ、対応する docx への相対 URL とアイコンの URL を HTML に埋め込む
        # (self-contain HTML には渡さない。実在確認はテンプレート内の JavaScript が行う)
        docx_link_metadata_args=()
        if [[ "$docxOutput" == "true" ]]; then
            docx_link_metadata_args=(
                --metadata "docx-url=${up_dir}../${publish_file_docx%.*}.docx"
                --metadata "docx-icon=${up_dir}docsfw-word-icon.svg"
            )
        fi

        # 概要版/詳細版 切替リンク メタデータの構築
        # details=both の場合のみ渡す (それ以外は切替先ツリーが存在しない)。
        # 切替先 URL はバリアント コピー最適化と両立させるためビルド時に確定せず、
        # テンプレート内の JavaScript が実行時の URL から算出する (実在確認も JavaScript が行う)
        details_link_metadata_args=()
        if [[ "$details" == "both" ]]; then
            details_link_metadata_args=(
                --metadata "details-switch-root=${up_dir}../../"
                --metadata "details-icon-base=${up_dir}"
            )
        fi

        if [[ "$autoSetDate" == "true" ]]; then
            # get_file_date.sh "$file" を実行し、結果を DOCUMENT_DATE に設定
            export DOCUMENT_DATE=$(sh "${SCRIPT_DIR}/get_file_date.sh" "$file")
        else
            export -n DOCUMENT_DATE
        fi

        if [[ "$autoSetAuthor" == "true" ]]; then
            # get_file_author.sh "$file" を実行し、結果を DOCUMENT_AUTHOR に設定
            export DOCUMENT_AUTHOR=$(sh "${SCRIPT_DIR}/get_file_author.sh" "$file")
        else
            export -n DOCUMENT_AUTHOR
        fi

        # オリジナルのソース ファイル名を環境変数に保持
        export SOURCE_FILE="$file"

        # NOTE: --code true を取り除き、--language_tabs http --language_tabs shell --omitHeader のように与えるとサンプル コードを出力できる。shell, http, javascript, ruby, python, php, java, go
        # TODO: --user_templates の切替機構未実装
        openapi_md=$(${WIDDERSHINS} --code true --user_templates ${HOME_DIR}/styles/widdershins/openapi3 --omitHeader "$file" | sed '1,/^<!--/ d')
        openapi_md_title=$(echo "${openapi_md}" \
            | sed -n '/^#/p' \
            | head -n 1 \
            | sed 's/^# *//' \
            | tr -d '\r')

        firstLang=""
        firstSuffix=""
        for details_suffix in "${details_suffixes[@]}"; do
            for langElement in ${lang}; do

                export DOCUMENT_LANG=$langElement
                build_doxygen_link_metadata_args "$file" "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file%.*}.html" "${up_dir}docsfw-doxygen-icon.svg"
                build_git_link_metadata_args "$file" "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file%.*}.html" "$up_dir"

                if [ "$firstLang" == "" ]; then
                    echo "  > ${pubRoot}/${langElement}${details_suffix}/${publish_file%.*}.html"
                    _pm_pandoc_stderr=$(mktemp)
                    echo "${openapi_md}" | \
                        python3 "${SCRIPT_DIR}/table-caption-preprocess.py" "${file#${workspaceFolder}/}" | \
                        "$PANDOC" -s "${html_toc_args[@]}" --shift-heading-level-by=-1 -N --eol=lf --metadata title="$openapi_md_title" --metadata "lang=${langElement}" --metadata "docsfw-site-name=${siteName}" --metadata "docsfw-variant=${langElement}${details_suffix}" "${navigation_link_metadata_args[@]}" "${logo_icon_metadata_args[@]}" "${ui_metadata_args[@]}" "${search_metadata_args[@]}" "${docx_link_metadata_args[@]}" "${details_link_metadata_args[@]}" "${doxygen_link_metadata_args[@]}" "${git_link_metadata_args[@]}" -f "$pandocInputFormat" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/insert-toc.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/set-meta.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/reset-table-column-width.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/fix-line-break.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/codeblock-caption-line.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/plantuml.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/mermaid.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/pagebreak.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/admonition.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/link-to-html.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/codeblock-caption.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/html-browser.lua" \
                            --template="${htmlTemplate}" -c "${up_dir}html-style.css" \
                            --metadata "mermaid-js=${up_dir}docsfw-mermaid-frame.html" \
                            "${crossref_metadata_args[@]}" \
                            "${pandoc_crossref_args[@]}" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/listing-caption-style.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/table-caption-style.lua" \
                            "${math_method_args[@]}" \
                            --resource-path="${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/$publish_dir" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/heading-content-indent.lua" \
                            --wrap=none -t html -o "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file%.*}.html" \
                            2>"$_pm_pandoc_stderr"
                    if [[ -s "$_pm_pandoc_stderr" ]]; then
                        printf "\e[33m"
                        cat "$_pm_pandoc_stderr"
                        printf "\e[0m"
                    fi
                    rm -f "$_pm_pandoc_stderr"
                    format_html_section_numbers "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file%.*}.html"
                    set_html_lang_attributes "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file%.*}.html" "$langElement"
                    if [[ "$htmlSelfContainOutput" == "true" ]]; then
                        build_doxygen_link_metadata_args "$file" "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_self_contain%.*}.html" "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html/docsfw-doxygen-icon.svg"
                        echo "  > ${pubRoot}/${langElement}${details_suffix}/${publish_file_self_contain%.*}.html"
                        _pm_pandoc_stderr=$(mktemp)
                        echo "${openapi_md}" | \
                            python3 "${SCRIPT_DIR}/table-caption-preprocess.py" "${file#${workspaceFolder}/}" | \
                            "$PANDOC" -s "${html_toc_args[@]}" --shift-heading-level-by=-1 -N --eol=lf --metadata title="$openapi_md_title" --metadata "lang=${langElement}" --metadata "docsfw-site-name=${siteName}" --metadata "docsfw-variant=${langElement}${details_suffix}" "${navigation_link_metadata_args[@]}" "${self_contain_logo_icon_metadata_args[@]}" "${self_contain_ui_metadata_args[@]}" "${self_contain_search_metadata_args[@]}" "${doxygen_link_metadata_args[@]}" -f "$pandocInputFormat" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/insert-toc.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/set-meta.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/reset-table-column-width.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/fix-line-break.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/codeblock-caption-line.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/plantuml.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/mermaid.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/pagebreak.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/admonition.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/link-to-html.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/codeblock-caption.lua" \
                                "${crossref_metadata_args[@]}" \
                                "${pandoc_crossref_args[@]}" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/listing-caption-style.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/table-caption-style.lua" \
                                "${math_method_args[@]}" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/html-browser.lua" \
                                --template="${htmlSelfContainTemplate}" -c "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html/html-style.css" \
                                --metadata "mermaid-js=${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html/docsfw-mermaid-frame.html" \
                                --metadata docsfw-embed-frames=true \
                                --resource-path="${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/$publish_dir" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/heading-content-indent.lua" \
                                --wrap=none -t html --embed-resources --standalone -o "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_self_contain%.*}.html" \
                                2>"$_pm_pandoc_stderr"
                        if [[ -s "$_pm_pandoc_stderr" ]]; then
                            printf "\e[33m"
                            cat "$_pm_pandoc_stderr"
                            printf "\e[0m"
                        fi
                        rm -f "$_pm_pandoc_stderr"
                        format_html_section_numbers "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_self_contain%.*}.html"
                        set_html_lang_attributes "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_self_contain%.*}.html" "$langElement"
                    fi
                    if [[ "$docxOutput" == "true" ]]; then
                        echo "  > ${pubRoot}/${langElement}${details_suffix}/${publish_file_docx%.*}.docx"
                        _pm_pandoc_stderr=$(mktemp)
                        echo "${openapi_md}" | \
                            python3 "${SCRIPT_DIR}/table-caption-preprocess.py" "${file#${workspaceFolder}/}" | \
                            "$PANDOC" -s --shift-heading-level-by=-1 --eol=lf --metadata title="$openapi_md_title" -f "$pandocInputFormat" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/insert-toc.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/set-meta.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/reset-table-column-width.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/fix-line-break.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/codeblock-caption-line.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/plantuml.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/mermaid.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/pagebreak.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/horizontal-rule.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/admonition.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/toc-pagebreak.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/page-break-before-heading.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/separate-consecutive-blockquotes.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/replace-table-br.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/link-to-docx.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/codeblock-caption.lua" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/inline-code-style.lua" \
                                "${crossref_metadata_args[@]}" \
                                "${pandoc_crossref_args[@]}" \
                                --lua-filter="${SCRIPT_DIR}/pandoc-filters/listing-caption-style.lua" \
                                --resource-path="${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/$publish_dir" \
                                --wrap=none -t docx --reference-doc="${docxTemplate}" -o "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_docx%.*}.docx" \
                                2>"$_pm_pandoc_stderr"
                        if [[ -s "$_pm_pandoc_stderr" ]]; then
                            printf "\e[33m"
                            cat "$_pm_pandoc_stderr"
                            printf "\e[0m"
                        fi
                        rm -f "$_pm_pandoc_stderr"
                        python3 "${SCRIPT_DIR}/pandoc-filters/indent-docx-heading-content.py" \
                            "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_docx%.*}.docx" \
                            >/dev/null || true
                        python3 "${SCRIPT_DIR}/pandoc-filters/fit-docx-images-to-page.py" \
                            "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_docx%.*}.docx" \
                            >/dev/null 2>/dev/null || true
                        python3 "${SCRIPT_DIR}/pandoc-filters/inject-toc-placeholder.py" \
                            "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_docx%.*}.docx" \
                            2>/dev/null || true
                    fi
                    firstLang="${langElement}"
                    firstSuffix="${details_suffix}"
                else
                    echo "  > ${pubRoot}/${langElement}${details_suffix}/${publish_file%.*}.html"
                    cp -p "${workspaceFolder}/${pubRoot}/${firstLang}${firstSuffix}/${publish_file%.*}.html" \
                          "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file%.*}.html" \
                        || echo "Warning: Failed to copy HTML file: ${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file%.*}.html"
                    set_html_lang_attributes "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file%.*}.html" "$langElement"
                    if [[ "$htmlSelfContainOutput" == "true" ]]; then
                        echo "  > ${pubRoot}/${langElement}${details_suffix}/${publish_file_self_contain%.*}.html"
                        cp -p "${workspaceFolder}/${pubRoot}/${firstLang}${firstSuffix}/${publish_file_self_contain%.*}.html" \
                              "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_self_contain%.*}.html" \
                            || echo "Warning: Failed to copy HTML file: ${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_self_contain%.*}.html"
                        set_html_lang_attributes "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_self_contain%.*}.html" "$langElement"
                    fi
                    if [[ "$docxOutput" == "true" ]]; then
                        echo "  > ${pubRoot}/${langElement}${details_suffix}/${publish_file_docx%.*}.docx"
                        cp -p "${workspaceFolder}/${pubRoot}/${firstLang}${firstSuffix}/${publish_file_docx%.*}.docx" \
                              "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_docx%.*}.docx" \
                            || echo "Warning: Failed to copy DOCX file: ${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_docx%.*}.docx"
                    fi
                fi
            done
        done

        } >"$_pm_openapi_tmpout" 2>&1
        while ! mkdir "${OUTPUT_LOCK}.lck" 2>/dev/null; do sleep 0.01; done
        cat "$_pm_openapi_tmpout"
        rmdir "${OUTPUT_LOCK}.lck"
        rm -f "$_pm_openapi_tmpout"
    elif [[ "$file" == *.md ]]; then
        # .md ファイルを並列処理する
        # 空きスロットが生じるまで待ってからバックグラウンドで起動する
        _pm_job_index=$((_pm_job_index + 1))
        # 親シェルで確定させる: サブシェル exit 後に親側から読み取る
        _pm_statusfile="${_PM_STATUS_DIR}/job-${_pm_job_index}"
        _pm_infofile="${_pm_statusfile}.info"
        wait_for_parallel_slot
        (
        # サブシェルがどの経路で終了してもステータスを書き込む。
        # あわせて defaults 用の一時ファイルを確実に削除する。
        trap '
            _pm_trap_exit=$?
            rmdir "${OUTPUT_LOCK}.lck" 2>/dev/null
            echo "$_pm_trap_exit" > "$_pm_statusfile"
            [[ ${#defaults_metadata_tmpfiles[@]} -gt 0 ]] && rm -f "${defaults_metadata_tmpfiles[@]}"
        ' EXIT
        # 親の無進捗監視 (ウォッチドッグ) 用ハートビート ファイル。
        # progress_log と pandoc の Lua フィルター (plantuml.lua / mermaid.lua) が
        # 進捗のたびに更新し、親はこの更新を検出してタイムアウトのタイマーをリセットする。
        _pm_heartbeat_file="${_pm_statusfile}.hb"
        _pm_phase_file="${_pm_statusfile}.phase"
        printf 'pid=%s\nfile=%s\n' "$BASHPID" "$file" > "$_pm_infofile"
        touch "$_pm_heartbeat_file"
        # pandoc.exe (Win32) の Lua がパスを解決できるよう
        # cygpath -m で Windows ネイティブ形式に変換して渡す
        if is_windows_host && command -v cygpath >/dev/null 2>&1; then
            export PUB_MARKDOWN_JOB_HEARTBEAT_FILE="$(cygpath -m "$_pm_heartbeat_file")"
            export PUB_MARKDOWN_JOB_PHASE_FILE="$(cygpath -m "$_pm_phase_file")"
        else
            export PUB_MARKDOWN_JOB_HEARTBEAT_FILE="$_pm_heartbeat_file"
            export PUB_MARKDOWN_JOB_PHASE_FILE="$_pm_phase_file"
        fi
        # このサブシェル内の出力を一時ファイルにバッファリングし、
        # 完了後に flock でアトミックに標準出力へ書き出す (並列実行時の出力混在を防ぐ)
        _pm_tmpout=$(mktemp)
        {
        # .md ファイルの処理
        set_job_phase "Markdown 処理"
        progress_log "Markdown 処理を開始しました file=${file#${workspaceFolder}/}"
        echo "Processing Markdown file: ${file#${workspaceFolder}/}"

        # html (仮想パス ベースで出力パスを計算)
        publish_dir=$(dirname "${virtual_file}")
        if [[ "$publish_dir" != "${workspaceFolder}/${mdRoot}" ]]; then
            publish_dir=html/${publish_dir#${workspaceFolder}/${mdRoot}/}
        else
            publish_dir=html
        fi
        publish_file=html/${virtual_file#${workspaceFolder}/${mdRoot}/}

        # html-self-contain
        publish_dir_self_contain=$(dirname "${virtual_file}")
        if [[ "$publish_dir_self_contain" != "${workspaceFolder}/${mdRoot}" ]]; then
            publish_dir_self_contain="html-self-contain/${publish_dir_self_contain#${workspaceFolder}/${mdRoot}/}"
        else
            publish_dir_self_contain="html-self-contain"
        fi
        if [[ "$htmlSelfContainOutput" == "true" ]]; then
            for langElement in ${lang}; do
                for details_suffix in "${details_suffixes[@]}"; do
                    mkdir -p "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/$publish_dir_self_contain"
                done
            done
        fi
        publish_file_self_contain="html-self-contain/${virtual_file#${workspaceFolder}/${mdRoot}/}"

        # docx
        publish_dir_docx=$(dirname "${virtual_file}")
        if [[ "$publish_dir_docx" != "${workspaceFolder}/${mdRoot}" ]]; then
            publish_dir_docx=docx/${publish_dir_docx#${workspaceFolder}/${mdRoot}/}
        else
            publish_dir_docx=docx
        fi
        if [[ "$docxOutput" == "true" ]]; then
            for langElement in ${lang}; do
                for details_suffix in "${details_suffixes[@]}"; do
                    mkdir -p "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/$publish_dir_docx"
                done
            done
        fi
        publish_file_docx=docx/${virtual_file#${workspaceFolder}/${mdRoot}/}

        # README.md / SKILL.md を index.* に変換するロジック
        # 優先順位は index.md > README.md > SKILL.md
        file_basename=$(basename "$file")
        file_basename_lower=$(echo "$file_basename" | tr '[:upper:]' '[:lower:]')
        file_dirname=$(dirname "$file")
        docx_download_name_from_title=false

        if [[ "$file_basename_lower" == "index.md" ]]; then
            docx_download_name_from_title=true
        elif [[ "$file_basename_lower" == "readme.md" || "$file_basename_lower" == "skill.md" ]]; then
            # 同じディレクトリに上位候補が存在するかチェック (大文字小文字を無視)
            index_md_exists=false
            readme_md_exists=false
            if [ -d "$file_dirname" ]; then
                for potential_index in "$file_dirname"/*; do
                    if [[ -f "$potential_index" ]]; then
                        potential_basename=$(basename "$potential_index" | tr '[:upper:]' '[:lower:]')
                        if [[ "$potential_basename" == "index.md" ]]; then
                            index_md_exists=true
                        elif [[ "$potential_basename" == "readme.md" ]]; then
                            readme_md_exists=true
                        fi
                    fi
                done
            fi

            # README.md は index.md がない場合、SKILL.md は index.md / README.md がない場合のみ索引にする
            if [[ "$file_basename_lower" == "readme.md" && "$index_md_exists" == "false" ]] ||
               [[ "$file_basename_lower" == "skill.md" && "$index_md_exists" == "false" && "$readme_md_exists" == "false" ]]; then
                publish_file="${publish_file%/*}/index.md"
                publish_file_self_contain="${publish_file_self_contain%/*}/index.md"
                publish_file_docx="${publish_file_docx%/*}/index.md"
                docx_download_name_from_title=true
            fi
        fi

        # \toc の早期検出 (タイムスタンプ スキップ判定で使用)
        _has_toc=false
        if grep -qF '\toc' "$file" 2>/dev/null; then
            _has_toc=true
        fi

        # タイムスタンプ ベース スキップ判定 (\toc を含まないファイルのみ)
        _skip_generation=false
        if [[ "$_has_toc" == "false" ]]; then
            _all_outputs_fresh=true
            for _chk_lang in ${lang}; do
                for _chk_suffix in "${details_suffixes[@]}"; do
                    _chk_out="${workspaceFolder}/${pubRoot}/${_chk_lang}${_chk_suffix}/${publish_file%.*}.html"
                    if [[ ! -f "$_chk_out" ]] || [[ "$file" -nt "$_chk_out" ]]; then
                        _all_outputs_fresh=false
                        break 2
                    fi
                    if [[ "$htmlSelfContainOutput" == "true" ]]; then
                        _chk_out="${workspaceFolder}/${pubRoot}/${_chk_lang}${_chk_suffix}/${publish_file_self_contain%.*}.html"
                        if [[ ! -f "$_chk_out" ]] || [[ "$file" -nt "$_chk_out" ]]; then
                            _all_outputs_fresh=false
                            break 2
                        fi
                    fi
                    if [[ "$docxOutput" == "true" ]]; then
                        _chk_out="${workspaceFolder}/${pubRoot}/${_chk_lang}${_chk_suffix}/${publish_file_docx%.*}.docx"
                        if [[ ! -f "$_chk_out" ]] || [[ "$file" -nt "$_chk_out" ]]; then
                            _all_outputs_fresh=false
                            break 2
                        fi
                    fi
                done
            done
            if [[ "$_all_outputs_fresh" == "true" ]]; then
                _skip_generation=true
            fi
        fi

        if [[ "$_skip_generation" == "true" ]]; then
            echo "  (up-to-date)"
            progress_log "出力が最新のためスキップしました file=${file#${workspaceFolder}/}"
        else

        # path to css
        nest_count=$(echo "$publish_file" | grep -o '/' | wc -l)
        up_dir=""
        for ((i=2; i<=nest_count; i++)); do
            up_dir+="../"
        done

        # ナビゲーション リンク メタデータの構築
        navigation_link_metadata_args=()
        if [[ "$htmlNavigationLinkEnable" == "true" ]]; then
            navigation_link_metadata_args=(--metadata "homelink=${up_dir}index.html")
        fi

        # ヘッダー左上のロゴ アイコン メタデータの構築 (常時渡す)
        logo_icon_metadata_args=(--metadata "docsfw-logo-icon-base=${up_dir}")
        self_contain_logo_icon_metadata_args=(--metadata "docsfw-logo-icon-base=../${up_dir}html/")

        # ヘッダー、検索、ナビゲーション メタデータの構築
        # 自己完結 HTML のサイト横断データは、兄弟の html/ から遅延ロードする。
        _search_current="${publish_file%.*}.html"
        _search_current="${_search_current#html/}"
        ui_metadata_args=()
        self_contain_ui_metadata_args=()
        if [[ "$htmlTocEnable" == "true" || "$htmlSearchEnable" == "true" || "$htmlNavTreeEnable" == "true" ]]; then
            ui_metadata_args=(--metadata "docsfw-ui-enable=true" --metadata "docsfw-asset-base=${up_dir}" --metadata "search-current=${_search_current}")
            self_contain_ui_metadata_args=(--metadata "docsfw-ui-enable=true" --metadata "docsfw-asset-base=../${up_dir}html/" --metadata "search-current=${_search_current}")
        fi
        search_metadata_args=()
        self_contain_search_metadata_args=()
        if [[ "$htmlSearchEnable" == "true" ]]; then
            search_metadata_args+=(--metadata "docsfw-search-enable=true")
            self_contain_search_metadata_args+=(--metadata "docsfw-search-enable=true")
        fi
        if [[ "$htmlNavTreeEnable" == "true" ]]; then
            search_metadata_args+=(--metadata "docsfw-nav-enable=true")
            self_contain_search_metadata_args+=(--metadata "docsfw-nav-enable=true")
        fi
        if [[ "$htmlTocEnable" == "true" || "$htmlNavTreeEnable" == "true" ]]; then
            search_metadata_args+=(--metadata "docsfw-drawer-enable=true")
            self_contain_search_metadata_args+=(--metadata "docsfw-drawer-enable=true")
        fi
        if [[ "$htmlSearchEnable" == "true" || "$htmlNavTreeEnable" == "true" ]]; then
            # 旧カスタム テンプレート向けの互換メタデータ。
            search_metadata_args+=(--metadata "search-enable=true" --metadata "search-base=${up_dir}")
            self_contain_search_metadata_args+=(--metadata "search-enable=true" --metadata "search-base=../${up_dir}html/")
        fi

        # DOCX ダウンロード リンク メタデータの構築
        # docx 出力が有効な場合のみ、対応する docx への相対 URL とアイコンの URL を HTML に埋め込む
        # (self-contain HTML には渡さない。実在確認はテンプレート内の JavaScript が行う)
        docx_link_metadata_args=()
        if [[ "$docxOutput" == "true" ]]; then
            docx_link_metadata_args=(
                --metadata "docx-url=${up_dir}../${publish_file_docx%.*}.docx"
                --metadata "docx-icon=${up_dir}docsfw-word-icon.svg"
            )
        fi

        # 概要版/詳細版 切替リンク メタデータの構築
        # details=both の場合のみ渡す (それ以外は切替先ツリーが存在しない)。
        # 切替先 URL はバリアント コピー最適化と両立させるためビルド時に確定せず、
        # テンプレート内の JavaScript が実行時の URL から算出する (実在確認も JavaScript が行う)
        details_link_metadata_args=()
        if [[ "$details" == "both" ]]; then
            details_link_metadata_args=(
                --metadata "details-switch-root=${up_dir}../../"
                --metadata "details-icon-base=${up_dir}"
            )
        fi

        if [[ "$autoSetDate" == "true" ]]; then
            # get_file_date.sh "$file" を実行し、結果を DOCUMENT_DATE に設定
            progress_log "文書日付の取得を開始しました file=${file#${workspaceFolder}/}"
            export DOCUMENT_DATE=$(sh "${SCRIPT_DIR}/get_file_date.sh" "$file")
            progress_log "文書日付の取得を終了しました file=${file#${workspaceFolder}/}"
        else
            export -n DOCUMENT_DATE
        fi

        if [[ "$autoSetAuthor" == "true" ]]; then
            # get_file_author.sh "$file" を実行し、結果を DOCUMENT_AUTHOR に設定
            progress_log "文書著者の取得を開始しました file=${file#${workspaceFolder}/}"
            export DOCUMENT_AUTHOR=$(sh "${SCRIPT_DIR}/get_file_author.sh" "$file")
            progress_log "文書著者の取得を終了しました file=${file#${workspaceFolder}/}"
        else
            export -n DOCUMENT_AUTHOR
        fi

        # オリジナルのソース ファイル名を環境変数に保持
        export SOURCE_FILE="$file"

        # Markdown から参照されているリソース ファイルを html 出力ディレクトリにコピー
        # (pandoc の --resource-path は html 出力ディレクトリを参照するため、
        #  files[] に含まれない画像 (images/ サブディレクトリ等) を事前にコピーしておく)
        _pm_src_dir=$(dirname "$file")
        while IFS= read -r img_ref; do
            img_path="${img_ref%%[?#]*}"
            [ -z "$img_path" ] && continue
            src_img="${_pm_src_dir}/${img_path}"
            if [ -f "$src_img" ]; then
                for langElement in ${lang}; do
                    for details_suffix in "${details_suffixes[@]}"; do
                        dest_img="${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_dir}/${img_path}"
                        mkdir -p "$(dirname "$dest_img")"
                        copy_or_filter_svg "$src_img" "$dest_img"
                    done
                done
            fi
        done < <(grep -oE '!\[[^]]*\]\([^)]+\)' "$file" 2>/dev/null \
            | sed 's/.*(\(.*\))/\1/' \
            | grep -Ev '^https?://')

        # バリアント不変性の検出
        _has_lang_tags=false
        _has_details_tags=false
        if grep -qE '^<!--details:(-->)?$|^(<!--)?:details-->$' "$file" 2>/dev/null; then
            _has_details_tags=true
        fi
        if grep -E '^<!--[a-z]+:(-->)?$|^(<!--)?:[a-z]+-->$' "$file" 2>/dev/null \
           | grep -qvF 'details'; then
            _has_lang_tags=true
        fi
        _lang_invariant=false
        _details_invariant=false
        [[ "$_has_lang_tags" == "false" && "$_has_toc" == "false" ]] && _lang_invariant=true
        [[ "$_has_details_tags" == "false" ]] && _details_invariant=true

        declare -A _generated_for_lang=()
        declare -A _generated_for_details=()
        _first_generated_lang=""
        _first_generated_suffix=""

        # ディレクトリ階層の publocal / pubpart / pubchild から
        # フロント マター 既定値 (--metadata-file 群) を構築する。
        # 内容は lang / details に依存しないため 1 回だけ構築する。
        build_defaults_metadata_args "$file"

        for details_suffix in "${details_suffixes[@]}"; do
            # details_suffix から details 値を決定
            if [[ "$details_suffix" == "-details" ]]; then
                current_details="true"
            else
                current_details="false"
            fi

            for langElement in ${lang}; do
                # コピーで済むかどうかの判定
                _need_generate=true
                _copy_source_lang=""
                _copy_source_suffix=""
                if [[ "$_lang_invariant" == "true" && "$_details_invariant" == "true" ]]; then
                    if [[ -n "$_first_generated_lang" ]]; then
                        _need_generate=false
                        _copy_source_lang="$_first_generated_lang"
                        _copy_source_suffix="$_first_generated_suffix"
                    fi
                elif [[ "$_lang_invariant" == "true" && "$_details_invariant" == "false" ]]; then
                    if [[ -v _generated_for_details[${details_suffix:-__normal__}] ]]; then
                        _need_generate=false
                        _copy_source_lang="${_generated_for_details[${details_suffix:-__normal__}]}"
                        _copy_source_suffix="$details_suffix"
                    fi
                elif [[ "$_lang_invariant" == "false" && "$_details_invariant" == "true" ]]; then
                    if [[ -v _generated_for_lang[$langElement] ]]; then
                        _need_generate=false
                        _copy_source_lang="$langElement"
                        _copy_source_suffix="${_generated_for_lang[$langElement]}"
                    fi
                fi

                if [[ "$_need_generate" == "true" ]]; then
                # Markdown の最初にコメントがあると、--shift-heading-level-by=-1 を使った title の抽出に失敗するので
                # 独自に抽出を行う。コードのリファクタリングがなされておらず冗長だが動作はする。
                replaced_md=$(replace-tag.sh --lang=${langElement} --details=${current_details} < "${file}")
                md_title=$(echo "${replaced_md}" \
                    | perl -0777 -pe 's/<!--.*?-->//gs' \
                    | sed -n '/^#/p' \
                    | head -n 1 \
                    | sed 's/^# *//' \
                    | tr -d '\r')
                docx_download_name_metadata_args=()
                if [[ "$docx_download_name_from_title" == "true" && -n "$md_title" ]]; then
                    docx_download_name_encoded=$(printf "%s" "$md_title" | encode_docx_download_name_from_title)
                    docx_download_name_metadata_args=(--metadata "docx-download-name-encoded=${docx_download_name_encoded}")
                fi
                # コード フェンス外のレベル 1 見出し (ドキュメント タイトル) のみを本文から取り除く。
                # sed '/^# /d' はコード フェンス内の行頭 # まで消すため、フェンスを追跡する awk を用いる
                # (フェンス判定の基準は replace-tag.sh に合わせている)。
                md_body=$(echo "${replaced_md}" | awk '
                    /^```/ { in_code = !in_code }
                    !in_code && /^# / { next }
                    { print }
                ')

                # ナビゲーション ツリー / \toc 用の簡潔タイトルを解決する
                # short-title 系フィールドが指定されていない場合は空文字になる
                nav_title=$(extract_short_title "${file}" "${langElement}" "${current_details}")

                export DOCUMENT_LANG=$langElement
                export DOCUMENT_DETAILS=$current_details

                echo "  > ${pubRoot}/${langElement}${details_suffix}/${publish_file%.*}.html"
                # Markdown の最初にコメントがあると、レベル 1 のタイトルを取り除くことができない。md_body 生成時に awk でコード フェンス外のレベル 1 見出しを取り除いている。
                _pm_pandoc_stderr=$(mktemp)
                set_job_phase "HTML 生成 lang=${langElement} details=${current_details}"
                progress_log "HTML 生成を開始しました file=${file#${workspaceFolder}/} lang=${langElement} details=${current_details}"
                # nav_title が指定されている場合、docsfw-nav-title メタデータを付与する
                _nav_title_option=()
                [[ -n "$nav_title" ]] && _nav_title_option=(--metadata "docsfw-nav-title=${nav_title}")
                build_doxygen_link_metadata_args "$file" "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file%.*}.html" "${up_dir}docsfw-doxygen-icon.svg"
                build_git_link_metadata_args "$file" "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file%.*}.html" "$up_dir"
                echo "${md_body}" | \
                    python3 "${SCRIPT_DIR}/table-caption-preprocess.py" "${file#${workspaceFolder}/}" | \
                    "$PANDOC" -s "${html_toc_args[@]}" --shift-heading-level-by=-1 -N --eol=lf --metadata title="$md_title" --metadata "lang=${langElement}" --metadata "docsfw-site-name=${siteName}" --metadata "docsfw-variant=${langElement}${details_suffix}" "${navigation_link_metadata_args[@]}" "${logo_icon_metadata_args[@]}" "${ui_metadata_args[@]}" "${search_metadata_args[@]}" "${docx_link_metadata_args[@]}" "${docx_download_name_metadata_args[@]}" "${details_link_metadata_args[@]}" "${doxygen_link_metadata_args[@]}" "${git_link_metadata_args[@]}" -f "$pandocInputFormat" \
                        "${defaults_metadata_file_args[@]}" \
                        --lua-filter="${SCRIPT_DIR}/pandoc-filters/insert-toc.lua" \
                        --lua-filter="${SCRIPT_DIR}/pandoc-filters/set-meta.lua" \
                        --lua-filter="${SCRIPT_DIR}/pandoc-filters/reset-table-column-width.lua" \
                        --lua-filter="${SCRIPT_DIR}/pandoc-filters/fix-line-break.lua" \
                        --lua-filter="${SCRIPT_DIR}/pandoc-filters/codeblock-caption-line.lua" \
                        --lua-filter="${SCRIPT_DIR}/pandoc-filters/plantuml.lua" \
                        --lua-filter="${SCRIPT_DIR}/pandoc-filters/mermaid.lua" \
                        --lua-filter="${SCRIPT_DIR}/pandoc-filters/pagebreak.lua" \
                        --lua-filter="${SCRIPT_DIR}/pandoc-filters/admonition.lua" \
                        --lua-filter="${SCRIPT_DIR}/pandoc-filters/link-to-html.lua" \
                        --lua-filter="${SCRIPT_DIR}/pandoc-filters/codeblock-caption.lua" \
                        "${crossref_metadata_args[@]}" \
                        "${pandoc_crossref_args[@]}" \
                        --lua-filter="${SCRIPT_DIR}/pandoc-filters/listing-caption-style.lua" \
                        --lua-filter="${SCRIPT_DIR}/pandoc-filters/table-caption-style.lua" \
                        "${math_method_args[@]}" \
                        --lua-filter="${SCRIPT_DIR}/pandoc-filters/html-browser.lua" \
                        --template="${htmlTemplate}" -c "${up_dir}html-style.css" \
                        --metadata "mermaid-js=${up_dir}docsfw-mermaid-frame.html" \
                        --resource-path="${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/$publish_dir" \
                        "${_nav_title_option[@]}" \
                        --lua-filter="${SCRIPT_DIR}/pandoc-filters/heading-content-indent.lua" \
                        --wrap=none -t html -o "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file%.*}.html" \
                        2>"$_pm_pandoc_stderr"
                progress_log "HTML 生成を終了しました file=${file#${workspaceFolder}/} lang=${langElement} details=${current_details}"
                if [[ -s "$_pm_pandoc_stderr" ]]; then
                    printf "\e[33m"
                    cat "$_pm_pandoc_stderr"
                    printf "\e[0m"
                fi
                rm -f "$_pm_pandoc_stderr"
                format_html_section_numbers "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file%.*}.html"
                set_html_lang_attributes "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file%.*}.html" "$langElement"
                if [[ "$htmlSelfContainOutput" == "true" ]]; then
                    build_doxygen_link_metadata_args "$file" "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_self_contain%.*}.html" "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html/docsfw-doxygen-icon.svg"
                    echo "  > ${pubRoot}/${langElement}${details_suffix}/${publish_file_self_contain%.*}.html"
                    # Markdown の最初にコメントがあると、レベル 1 のタイトルを取り除くことができない。md_body 生成時に awk でコード フェンス外のレベル 1 見出しを取り除いている。
                    _pm_pandoc_stderr=$(mktemp)
                    echo "${md_body}" | \
                        python3 "${SCRIPT_DIR}/table-caption-preprocess.py" "${file#${workspaceFolder}/}" | \
                        "$PANDOC" -s "${html_toc_args[@]}" --shift-heading-level-by=-1 -N --eol=lf --metadata title="$md_title" --metadata "lang=${langElement}" --metadata "docsfw-site-name=${siteName}" --metadata "docsfw-variant=${langElement}${details_suffix}" "${navigation_link_metadata_args[@]}" "${self_contain_logo_icon_metadata_args[@]}" "${self_contain_ui_metadata_args[@]}" "${self_contain_search_metadata_args[@]}" "${doxygen_link_metadata_args[@]}" -f "$pandocInputFormat" \
                            "${defaults_metadata_file_args[@]}" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/insert-toc.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/set-meta.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/reset-table-column-width.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/fix-line-break.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/codeblock-caption-line.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/plantuml.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/mermaid.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/pagebreak.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/admonition.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/link-to-html.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/codeblock-caption.lua" \
                            "${crossref_metadata_args[@]}" \
                            "${pandoc_crossref_args[@]}" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/listing-caption-style.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/table-caption-style.lua" \
                            "${math_method_args[@]}" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/html-browser.lua" \
                            --template="${htmlSelfContainTemplate}" -c "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html/html-style.css" \
                            --metadata "mermaid-js=${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html/docsfw-mermaid-frame.html" \
                                --metadata docsfw-embed-frames=true \
                            --resource-path="${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/$publish_dir" \
                            "${_nav_title_option[@]}" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/heading-content-indent.lua" \
                            --wrap=none -t html --embed-resources --standalone -o "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_self_contain%.*}.html" \
                            2>"$_pm_pandoc_stderr"
                    if [[ -s "$_pm_pandoc_stderr" ]]; then
                        printf "\e[33m"
                        cat "$_pm_pandoc_stderr"
                        printf "\e[0m"
                    fi
                    rm -f "$_pm_pandoc_stderr"
                    format_html_section_numbers "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_self_contain%.*}.html"
                    set_html_lang_attributes "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_self_contain%.*}.html" "$langElement"
                fi
                if [[ "$docxOutput" == "true" ]]; then
                    echo "  > ${pubRoot}/${langElement}${details_suffix}/${publish_file_docx%.*}.docx"
                    # Markdown の最初にコメントがあると、レベル 1 のタイトルを取り除くことができない。md_body 生成時に awk でコード フェンス外のレベル 1 見出しを取り除いている。
                    _pm_pandoc_stderr=$(mktemp)
                    set_job_phase "DOCX 生成 lang=${langElement} details=${current_details}"
                    progress_log "DOCX 生成を開始しました file=${file#${workspaceFolder}/} lang=${langElement} details=${current_details}"
                    echo "${md_body}" | \
                        python3 "${SCRIPT_DIR}/table-caption-preprocess.py" "${file#${workspaceFolder}/}" | \
                        "$PANDOC" -s --shift-heading-level-by=-1 --metadata shift-heading-level-by=-1 --eol=lf --metadata title="$md_title" -f "$pandocInputFormat" \
                            "${defaults_metadata_file_args[@]}" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/insert-toc.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/set-meta.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/reset-table-column-width.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/fix-line-break.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/codeblock-caption-line.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/plantuml.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/mermaid.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/pagebreak.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/horizontal-rule.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/admonition.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/toc-pagebreak.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/page-break-before-heading.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/separate-consecutive-blockquotes.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/replace-table-br.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/link-to-docx.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/codeblock-caption.lua" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/inline-code-style.lua" \
                            "${crossref_metadata_args[@]}" \
                            "${pandoc_crossref_args[@]}" \
                            --lua-filter="${SCRIPT_DIR}/pandoc-filters/listing-caption-style.lua" \
                            --resource-path="${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/$publish_dir" \
                            --wrap=none -t docx --reference-doc="${docxTemplate}" -o "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_docx%.*}.docx" \
                            2>"$_pm_pandoc_stderr"
                    progress_log "DOCX 生成を終了しました file=${file#${workspaceFolder}/} lang=${langElement} details=${current_details}"
                    if [[ -s "$_pm_pandoc_stderr" ]]; then
                        printf "\e[33m"
                        cat "$_pm_pandoc_stderr"
                        printf "\e[0m"
                    fi
                    rm -f "$_pm_pandoc_stderr"
                    python3 "${SCRIPT_DIR}/pandoc-filters/indent-docx-heading-content.py" \
                        "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_docx%.*}.docx" \
                        >/dev/null || true
                    python3 "${SCRIPT_DIR}/pandoc-filters/fit-docx-images-to-page.py" \
                        "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_docx%.*}.docx" \
                        >/dev/null 2>/dev/null || true
                    python3 "${SCRIPT_DIR}/pandoc-filters/inject-toc-placeholder.py" \
                        "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_docx%.*}.docx" \
                        2>/dev/null || true
                fi
                # 生成済みとして記録
                if [[ -z "$_first_generated_lang" ]]; then
                    _first_generated_lang="$langElement"
                    _first_generated_suffix="$details_suffix"
                fi
                _generated_for_lang["$langElement"]="$details_suffix"
                _generated_for_details["${details_suffix:-__normal__}"]="$langElement"
                else
                echo "  > ${pubRoot}/${langElement}${details_suffix}/${publish_file%.*}.html (copy)"
                cp -p "${workspaceFolder}/${pubRoot}/${_copy_source_lang}${_copy_source_suffix}/${publish_file%.*}.html" \
                      "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file%.*}.html" \
                    || echo "Warning: Failed to copy HTML file: ${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file%.*}.html"
                set_html_lang_attributes "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file%.*}.html" "$langElement"
                if [[ "$htmlSelfContainOutput" == "true" ]]; then
                    echo "  > ${pubRoot}/${langElement}${details_suffix}/${publish_file_self_contain%.*}.html (copy)"
                    cp -p "${workspaceFolder}/${pubRoot}/${_copy_source_lang}${_copy_source_suffix}/${publish_file_self_contain%.*}.html" \
                          "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_self_contain%.*}.html" \
                        || echo "Warning: Failed to copy HTML file: ${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_self_contain%.*}.html"
                    set_html_lang_attributes "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_self_contain%.*}.html" "$langElement"
                fi
                if [[ "$docxOutput" == "true" ]]; then
                    echo "  > ${pubRoot}/${langElement}${details_suffix}/${publish_file_docx%.*}.docx (copy)"
                    cp -p "${workspaceFolder}/${pubRoot}/${_copy_source_lang}${_copy_source_suffix}/${publish_file_docx%.*}.docx" \
                          "${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_docx%.*}.docx" \
                        || echo "Warning: Failed to copy DOCX file: ${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/${publish_file_docx%.*}.docx"
                fi
                fi
            done
        done
        fi
        } >"$_pm_tmpout" 2>&1
        _pm_exit=$?
        progress_log "Markdown 処理を終了しました file=${file#${workspaceFolder}/} exit=${_pm_exit}"
        # mkdir をアトミック ロックとして使い、バッファリングした出力を表示する
        # (mkdir は Linux/MSYS2/Windows いずれでもアトミック操作)
        while ! mkdir "${OUTPUT_LOCK}.lck" 2>/dev/null; do sleep 0.01; done
        cat "$_pm_tmpout"
        rmdir "${OUTPUT_LOCK}.lck" 2>/dev/null
        rm -f "$_pm_tmpout"
        exit $_pm_exit
        ) &
        _file_pids+=($!)
        _file_names+=("$file")
        _file_status_files+=("$_pm_statusfile")
        _file_slot_released+=(false)
        _file_mermaid_keys+=("$_current_mermaid_key")
        _file_heartbeat_sigs+=("")
        _file_last_progress+=("$SECONDS")
        _file_timeout_reported+=(false)
        (( _running_count++ ))
    fi
done

#-------------------------------------------------------------------

#-------------------------------------------------------------------
# 全ファイル ジョブの完了待機
#-------------------------------------------------------------------

_overall_exit=0
# スロット待機と同じ監視処理を使い、すべてのジョブが完了するまで待機する。
while (( _running_count > 0 )); do
    monitor_file_jobs_once
    (( _running_count == 0 )) && break
    sleep 1
done

for _i in "${!_file_pids[@]}"; do
    _cur_pid="${_file_pids[$_i]}"
    _cur_statusfile="${_file_status_files[$_i]}"
    _cur_infofile="${_cur_statusfile}.info"
    _cur_heartbeat="${_cur_statusfile}.hb"
    _cur_phase="${_cur_statusfile}.phase"
    wait "$_cur_pid" 2>/dev/null
    # bash の cleanup_dead_jobs で PID がすでに回収されていても、
    # サブシェル EXIT trap が書き込んだステータスを参照する
    _pm_job_exit=$(cat "$_cur_statusfile" 2>/dev/null || echo "127")
    if [[ "$_pm_job_exit" == "127" && ! -s "$_cur_statusfile" ]]; then
        echo >&2 "Error: Process exited without a result status: ${_file_names[$_i]}"
        if [[ -s "$_cur_infofile" ]]; then
            sed 's/^/Error: Job /' "$_cur_infofile" >&2
        fi
    fi
    rm -f "$_cur_statusfile" "$_cur_infofile" "$_cur_heartbeat" "$_cur_phase"
    if [[ "${_pm_job_exit}" -ne 0 ]]; then
        echo >&2 "Error: Failed to process ${_file_names[$_i]}"
        _overall_exit=1
    fi
done

if [[ $_overall_exit -ne 0 ]]; then
    exit 1
fi

#-------------------------------------------------------------------
# 検索インデックス・ナビゲーション ツリーの後処理生成
# (全 HTML ファイルの生成完了後にバリアントごとに 1 回実行)
#-------------------------------------------------------------------

for langElement in ${lang}; do
    for details_suffix in "${details_suffixes[@]}"; do
        _html_root="${workspaceFolder}/${pubRoot}/${langElement}${details_suffix}/html"
        if [[ ! -d "${_html_root}" ]]; then
            continue
        fi
        if [[ "$htmlNavTreeEnable" == "true" ]]; then
            echo "Generating nav tree: ${pubRoot}/${langElement}${details_suffix}/html/"
            # 第 2 引数にソース mdRoot を渡す。各ディレクトリの publocal.yaml の order を
            # 参照して並び順を上書きするために使う (未指定時は従来の名前順)。
            # 第 3 引数以降に mergeSubfolderDocs の "alias=実ソース ディレクトリ" を渡し、
            # マージされたサブフォルダー配下の publocal.yaml も解決できるようにする。
            _nav_merge_map=()
            if [[ -n "$mergeSubfolderDocs" ]]; then
                for entry in "${subfolder_mdroot_paths[@]}"; do
                    parse_subfolder_mdroot_entry "$entry"
                    _nav_merge_map+=("${subfolder_alias}=${subfolder_mdroot}")
                done
            fi
            if ! python3 "${htmlNavTreeScript}" "${_html_root}" "${PUB_MARKDOWN_MAIN_MDROOT}" "${_nav_merge_map[@]}"; then
                echo >&2 "Error: Failed to generate nav tree: ${pubRoot}/${langElement}${details_suffix}/html/"
                exit 1
            fi
        fi
        if [[ "$htmlSearchEnable" == "true" ]]; then
            echo "Generating search index: ${pubRoot}/${langElement}${details_suffix}/html/"
            # 生成に失敗すると検索インデックスだけが欠落し、HTML の検索が無反応になる。
            # 発行の失敗として扱い、後続の言語やバリアントへ進めない。
            if ! node "${htmlBuildSearchScript}" "${_html_root}"; then
                echo >&2 "Error: Failed to generate search index: ${pubRoot}/${langElement}${details_suffix}/html/"
                exit 1
            fi
        fi
    done
done

#-------------------------------------------------------------------
# 図キャッシュの参照記録を反映する
#
# フィルターが記録したパスの mtime を更新し、この実行で使用した画像が
# 次回以降の prune で削除されないようにする。
#-------------------------------------------------------------------

if [[ -n "${_PM_DIAGRAM_HITS_DIR:-}" ]]; then
    # 記録はキャッシュ ルートからの相対パス。
    # ルートへ移動して渡すことで、パスの連結と引用符の扱いを避ける。
    _pm_hits_list=$(mktemp)
    cat "${_PM_DIAGRAM_HITS_DIR}"/*.hits 2>/dev/null | sort -u > "$_pm_hits_list"
    if [[ -s "$_pm_hits_list" ]]; then
        ( cd "${_PM_DIAGRAM_CACHE_DIR}" && tr '\n' '\0' < "$_pm_hits_list" | xargs -0 -r touch -c ) 2>/dev/null || true
    fi
    rm -f "$_pm_hits_list"
    rm -rf "${_PM_DIAGRAM_HITS_DIR}"
fi

#-------------------------------------------------------------------

echo "*** pub_markdown_core end   $(date -Is)"

#-------------------------------------------------------------------

exit 0

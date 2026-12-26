local utils = require 'pandoc.utils'
local paths = require 'pandoc.path'
local mediabags = require 'pandoc.mediabag'
local root_dir = paths.directory(paths.directory(PANDOC_SCRIPT_FILE))

-- docx 出力用画像の共有キャッシュ (plantuml.lua と共用)
local cache = dofile(paths.join({ paths.directory(PANDOC_SCRIPT_FILE), "diagram-cache.lua" }))

-- OS 判定関数
local function is_windows()
    local os_name = os.getenv("OS")
    return os_name and string.match(os_name:lower(), "windows")
end

-- 一時ディレクトリを取得
function create_temp_file()
    if not is_windows() then
        -- Linux
        return os.tmpname()
    end

    -- Windows
    local temp_dir = os.getenv("TEMP") or os.getenv("TMP") or os.getenv("USERPROFILE") or "."

    -- 一意なファイル名を生成
    local timestamp = os.time()
    local random_num = math.random(1000, 9999)
    local temp_file = temp_dir .. "\\pandoc_temp_" .. timestamp .. "_" .. random_num .. ".txt"

    --io.stderr:write("DBG_TEMP_FILE: " .. temp_file .. "\n")
    return temp_file
end

-- コードページ変換のスキップ判定
local function needs_conversion(text)
  -- 空や ASCII のみならそのまま返す
  return text and text ~= "" and text:match("[\128-\255]") ~= nil
end

-- UTF-8 -> 現在のアクティブコードページ (Windows)
local function utf8_to_active_cp(text)
    if (not is_windows()) or (not needs_conversion(text)) then
        return text
    end
    local ps = table.concat({
        "$ErrorActionPreference='Stop'",
        "[Console]::InputEncoding  = [System.Text.Encoding]::UTF8",
        "[Console]::OutputEncoding = [System.Text.Encoding]::Default",
        "$in = [Console]::In.ReadToEnd()",
        "[Console]::Out.Write($in)",
        "[Console]::InputEncoding  = [System.Text.Encoding]::Default",
        "[Console]::OutputEncoding = [System.Text.Encoding]::Default"
    }, "; ")
    local ok, out = pcall(pandoc.pipe, "powershell", {
        "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
        "-Command", ps
    }, text)
    if ok and out and out ~= "" then
        -- 末尾の改行を除去する
        return (out:gsub("[\r\n]+$", ""))
    end
    return text
end

-- 現在のアクティブコードページ -> UTF-8 (Windows)
local function active_cp_to_utf8(text)
    if (not is_windows()) or (not needs_conversion(text)) then
        return text
    end
    local ps = table.concat({
        "$ErrorActionPreference='Stop'",
        "[Console]::InputEncoding  = [System.Text.Encoding]::Default",
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8",
        "$in = [Console]::In.ReadToEnd()",
        "[Console]::Out.Write($in)",
        "[Console]::InputEncoding  = [System.Text.Encoding]::Default",
        "[Console]::OutputEncoding = [System.Text.Encoding]::Default"
    }, "; ")
    local ok, out = pcall(pandoc.pipe, "powershell", {
        "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
        "-Command", ps
    }, text)
    if ok and out and out ~= "" then
        -- 末尾の改行を除去する
        return (out:gsub("[\r\n]+$", ""))
    end
    return text
end

local _root_dir = utf8_to_active_cp(root_dir)

-- pub_markdown_core.sh の無進捗ウォッチドッグへ図 1 個分の進捗を伝える。
-- 図の生成が続く限りハートビート ファイルが更新され、親はジョブを kill しない。
local function touch_heartbeat()
    local hb = os.getenv("PUB_MARKDOWN_JOB_HEARTBEAT_FILE")
    if hb == nil or hb == "" then
        return
    end
    local f = io.open(hb, "ab")
    if f then
        f:write(".")
        f:close()
    end
end

local function set_job_phase(phase)
    local phase_file = os.getenv("PUB_MARKDOWN_JOB_PHASE_FILE")
    if phase_file ~= nil and phase_file ~= "" then
        local f = io.open(phase_file, "wb")
        if f then
            f:write(phase)
            f:close()
        end
    end
    touch_heartbeat()
end

local function file_exists(name)
    local _name = utf8_to_active_cp(name)

    local f = io.open(_name, "r")
    if f ~= nil then
        io.close(f)
        --io.stderr:write("exists " .. _name .. "\n")
        return true
    else
        --io.stderr:write("not exists " .. _name .. "\n")
        return false
    end
end

local function is_html_format()
    return FORMAT and FORMAT:match("html")
end

local function escape_html(text)
    text = text:gsub("&", "&amp;")
    text = text:gsub("<", "&lt;")
    text = text:gsub(">", "&gt;")
    text = text:gsub('"', "&quot;")
    return text
end

--- キャプション文字列をインライン列へ変換する。"\n" は改行として扱う。
local function caption_to_inlines(caption)
    caption = caption:gsub("\\n", "\n")
    local inlines = {}
    for line in caption:gmatch("[^\n]+") do
        table.insert(inlines, pandoc.Str(line))
        table.insert(inlines, pandoc.LineBreak())
    end
    if #inlines == 0 then
        return { pandoc.Str(caption) }
    end
    -- 末尾の LineBreak を除去する
    table.remove(inlines)
    return inlines
end

-- NOTE: HTML 出力では mermaid を画像化せず、ブラウザー側の mermaid.min.js に描画させる。
-- キャプションがある場合は RawBlock ではなく Figure として返す。
-- Figure にしておくと pandoc-crossref が identifier を見て採番できる。
local function mermaid_html_block(text, caption, identifier)
    local source = escape_html(text)
    local block = pandoc.RawBlock("html", '<div class="docsfw-mermaid" data-docsfw-view="diagram">' ..
        '<pre class="docsfw-diagram-source"><code>' .. source .. '</code></pre></div>')
    if caption == nil then
        return block
    end
    return pandoc.Figure(
        { block },
        pandoc.Caption({ pandoc.Plain(caption_to_inlines(caption)) }),
        pandoc.Attr(identifier or "", { "mermaid-figure", "docsfw-diagram-source-host" })
    )
end

-- NOTE: Microsoft Word では、最初のフォント以外は評価されない
local mermaid_svg_font_family = "\'Segoe UI\', Meiryo, \'Hiragino Sans\', \'Hiragino Kaku Gothic ProN\', sans-serif"

-- 配色。bin_internal/build-browser-assets.js の明るい画面の配色と揃える。
-- look と layout は指定せず、Mermaid の図の種類ごとの既定に任せる。
-- see: https://github.com/mermaid-js/mermaid/blob/mermaid%4012.4.1/docs/config/theming.md
local MERMAID_THEME = "redux-color"

-- docx 出力時の SVG → PNG 変換 DPI
-- rsvg-convert.js の計算式: scale = max(dpiX, dpiY) * 1.5 / 96
-- DPI 120 → scale = 1.875 → 実効 180 DPI
-- 生成 PNG は rsvg-convert.js 内で sharp によるパレット減色再エンコードを行う
local RSVG_DPI_X = 120
local RSVG_DPI_Y = 120

-- docx の貼り込み寸法は、これまで Image 属性へ渡していた幅と高さの 80% とする。
-- 0.875 倍は SVG の width / height に既に入っている。ここでの 0.8 はその後段である。
-- 幅が本文に収まらない場合の縮小は Pandoc の docx writer が行い、高さは fit-docx-images-to-page.py が行う。
local DOCX_DISPLAY_SCALE = 0.8

local function scale_docx_display_size(width, height)
    if not (FORMAT and FORMAT:match("docx") and width and height) then
        return width, height
    end
    return width * DOCX_DISPLAY_SCALE, height * DOCX_DISPLAY_SCALE
end

--- SVG ファイルのルートタグから表示用の幅と高さ (px) を取得する。
--- width/height 属性を優先し、なければ viewBox から取得する。
local function get_svg_display_size(svg_path)
    local f = io.open(svg_path, "r")
    if not f then return nil, nil end
    local content = f:read(4096)
    f:close()
    if not content then return nil, nil end
    local tag_end = content:find(">", 1, true)
    if not tag_end then return nil, nil end
    local root_tag = content:sub(1, tag_end)
    local w = tonumber(root_tag:match('width="([%d%.]+)'))
    local h = tonumber(root_tag:match('height="([%d%.]+)'))
    if w and h then return w, h end
    local vb = root_tag:match('viewBox="([^"]+)"')
    if vb then
        local _, _, vw, vh = vb:match("([%-%d%.]+)%s+([%-%d%.]+)%s+([%d%.]+)%s+([%d%.]+)")
        return tonumber(vw), tonumber(vh)
    end
    return nil, nil
end

--- パッチ済み SVG を rsvg-convert で PNG に変換する。
--- 既に PNG が存在する場合はスキップする。
local function convert_svg_to_png(svg_path, png_path)
    if file_exists(png_path) then
        return true
    end

    local _svg_path = utf8_to_active_cp(svg_path)
    local _png_path = utf8_to_active_cp(png_path)

    local cmd
    if package.config:sub(1,1) == '\\' then -- Windows
        cmd = string.format(
            'type "%s" | "%s" --dpi-x %d --dpi-y %d -f png -a > "%s"',
            _svg_path, _root_dir .. "\\rsvg-convert.cmd",
            RSVG_DPI_X, RSVG_DPI_Y, _png_path)
    else
        cmd = string.format(
            'cat "%s" | "%s" --dpi-x %d --dpi-y %d -f png -a > "%s"',
            svg_path, root_dir .. "/rsvg-convert",
            RSVG_DPI_X, RSVG_DPI_Y, png_path)
    end

    local result = os.execute(cmd)
    if result ~= true then
        io.stderr:write("[mermaid] Error: rsvg-convert failed for " .. svg_path .. "\n")
        return false
    end
    return true
end

return {
    {
        CodeBlock = function(el)

            ---------------------------------------------------------------------

            -- コード種別判定
            if (el.classes[1] or "") ~= "mermaid" then
                return el
            end

            ---------------------------------------------------------------------

            -- キャプションは codeblock-caption-line.lua が "CodeBlock:" 行から
            -- caption 属性へ設定する
            local caption = el.attributes["caption"]
            if caption then
                -- 属性を消す
                el.attributes["caption"] = nil
            end

            -- pandoc-crossref による採番用のラベル
            local identifier = el.identifier

            ---------------------------------------------------------------------

            if is_html_format() then
                return mermaid_html_block(el.text, caption, identifier)
            end

            ---------------------------------------------------------------------

            local MMDC_CMD
            local env_mmdc = os.getenv("DOCSFW_MMDC")
            -- Use platform-specific commands to create the directory
            if package.config:sub(1,1) == '\\' then -- Windows
                if env_mmdc and env_mmdc ~= "" then
                    MMDC_CMD = env_mmdc
                else
                    MMDC_CMD = root_dir .. "\\node_modules\\.bin\\mmdc.cmd"
                end
            else -- Unix-like systems (Linux, macOS, etc.)
                MMDC_CMD = root_dir .. "/mmdc-wrapper.sh"
            end

            cache.init(utf8_to_active_cp)

            local resource_dir = PANDOC_STATE.resource_path[1] or ""

            local image_filename = string.format("mermaid_%s.svg", utils.sha1(el.text))

            -- 画像名は図のソースのハッシュだけで決まり、言語や詳細度に依存しない。
            -- 共有キャッシュが有効な場合は、発行先ではなくキャッシュへ集約する。
            local cache_dir = cache.dir()
            local out_dir = cache_dir or resource_dir
            local image_file_path = paths.join({out_dir, image_filename})

            set_job_phase("Mermaid 生成: " .. (caption or "名称なし"))

            if not file_exists(image_file_path) then
                -- mmdc は -i / -o をクオートできないため、作業用ディレクトリへ cd して実行する。
                -- 図ごとに専用のディレクトリを使用することで、複数の pandoc プロセスが
                -- 同じ図を同時に生成しても、入力と出力が混在しない。
                local work_dir = cache.tempdir(resource_dir)
                local mmd_filename = "diagram.mmd"
                local svg_filename = "diagram.svg"
                local work_svg_path = work_dir .. "/" .. svg_filename
                local _work_dir = utf8_to_active_cp(work_dir)
                local _work_svg_path = utf8_to_active_cp(work_svg_path)

                -- el.text を作業ファイルに書き込む
                local f = io.open(utf8_to_active_cp(work_dir .. "/" .. mmd_filename), "w")
                if not f then
                    io.stderr:write("[mermaid] Error: cannot create working file in " .. work_dir .. "\n")
                    cache.remove_dir(work_dir)
                    return el
                end
                f:write(el.text)
                f:close()

                -- root_dir .. "/node_modules/.bin/mmdc" を呼び出して mermaid-cli を実行し、image_file_path に出力する。
                -- NOTE: mmdc は -i や -o を クオートできないので、cd して実行
                --
                -- 次の出力行を除外する
                -- Generating single mermaid chart
                -- -ms-high-contrast-adjust is in the process of being deprecated. Please see https://blogs.windows.com/msedgedev/2024/04/29/deprecating-ms-high-contrast/ for tips on updating to the new Forced Colors Mode standard.
                -- [@zenuml/core] Store is a function and is not initiated in 1 second.
                --io.stderr:write(string.format("cd \"%s\" && \"%s\" -i %s -o %s -t %s -b transparent | grep -v -E \"Generating|deprecated|Store is a function\"\n", _work_dir, utf8_to_active_cp(MMDC_CMD), mmd_filename, svg_filename, MERMAID_THEME))
                -- Windows では作業先が別ドライブにあると、cd だけではカレント ドライブが変わらない。
                -- see: https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/cd
                local cd_command = package.config:sub(1, 1) == '\\' and "cd /d" or "cd"
                os.execute(string.format("%s \"%s\" && \"%s\" -i %s -o %s -t %s -b transparent | grep -v -E \"Generating|deprecated|Store is a function\"", cd_command, _work_dir, utf8_to_active_cp(MMDC_CMD), mmd_filename, svg_filename, MERMAID_THEME))

                -- SVG にパッチを適用する
                -- Mermaid はサイズ指定を 100% で出力するため、SVG の viewBox を取得して width / height を上書きする。
                -- before sample
                -- <svg aria-roledescription="sequence" role="graphics-document document" viewBox="-50 -10 485 259" style="max-width: 485px; background-color: white;" xmlns:xlink="http://www.w3.org/1999/xlink" xmlns="http://www.w3.org/2000/svg" width="100%" id="my-svg">
                -- after sample
                -- <svg width="485px" height="259px" aria-roledescription="sequence" role="graphics-document document" viewBox="-50 -10 485 259" style="width:535px; height:269px; background-color: white;" xmlns:xlink="http://www.w3.org/1999/xlink" xmlns="http://www.w3.org/2000/svg" width="100%" id="my-svg">

                -- SVG を読み込む
                local svg_content = ""
                do
                    local f = io.open(_work_svg_path, "r")
                    if not f then
                        io.stderr:write("[mermaid] Error: SVG file was not generated: " .. image_file_path .. "\n")
                        cache.remove_dir(work_dir)
                        return el
                    end
                    svg_content = f:read("*a")
                    f:close()
                end

                -- viewBox から幅と高さを取得する
                local width, height
                do
                    local viewBox = svg_content:match('viewBox="([^"]+)"')
                    if viewBox then
                        local _, _, w, h = viewBox:match("([%-%d%.]+) ([%-%d%.]+) ([%d%.]+) ([%d%.]+)")
                        width = w
                        height = h
                    end
                end

                -- style 属性から max-width を削除し、width / height を追加または上書き
                local patched_svg = svg_content

                -- PlantUML に対する mermaid svg の倍率
                -- ※ mermaid svg のほうが、やや大きいため
                local multiply_svg = 0.875

                if width and height then
                    -- ルート svg 開始タグを抽出し、その中だけを書き換える
                    -- (ネストされた svg 要素を誤って変更しないための安全策)
                    local root_tag_end_pos = patched_svg:find(">", 1, true)
                    if root_tag_end_pos then
                        local root_tag = patched_svg:sub(1, root_tag_end_pos)
                        local rest = patched_svg:sub(root_tag_end_pos + 1)

                        -- style 属性から max-width を削除し、width / height を追加または上書き
                        root_tag = root_tag:gsub('style="([^"]*)"', function(style)
                            style = style:gsub("max%-width:[^;]*;? ?", "")
                            style = style:gsub("width:[^;]*;?", "")
                            style = style:gsub("height:[^;]*;?", "")
                            return string.format('style="width:%spx; height:%spx; %s"',
                                width * multiply_svg, height * multiply_svg, style)
                        end)

                        -- width / height 属性を削除して新しい値を追加
                        root_tag = root_tag:gsub('%swidth="[^"]*"', '')
                        root_tag = root_tag:gsub('%sheight="[^"]*"', '')
                        root_tag = root_tag:gsub('^<svg',
                            '<svg width="' .. width * multiply_svg .. 'px" height="' .. height * multiply_svg .. 'px"')

                        patched_svg = root_tag .. rest
                    end
                end

                -- font-family:"trebuchet ms",verdana,arial,sans-serif; (既定の場合のフォント名) を、
                -- Word で日本語フォントとして解釈されやすいフォントスタックに置換する。
                -- (docx にインポートした際に MS ゴシック になってしまうことへの対応)
                --patched_svg = string.gsub(patched_svg, 'font%-family:"trebuchet ms",verdana,arial,sans%-serif;', 'font-family:' .. mermaid_svg_font_family .. ';')

                -- 作業用ファイルへ上書きしてから、最終パスへ確定する
                local fout = io.open(_work_svg_path, "w")
                if fout then
                    fout:write(patched_svg)
                    fout:close()
                end

                cache.commit(work_svg_path, image_file_path)
                cache.remove_dir(work_dir)
            end

            if not file_exists(image_file_path) then
                io.stderr:write("[mermaid] Error: image was not generated: " .. image_file_path .. "\n")
                return el
            end

            cache.hit(image_file_path)

            -- docx 出力時: パッチ済み SVG を PNG に変換して、PNG パスに切り替える
            -- (Pandoc が SVG を検出して rsvg-convert で二重変換するのを防ぐ)
            local display_width, display_height
            if not is_html_format() then
                local png_filename = string.format("mermaid_%s.png", utils.sha1(el.text))
                local png_file_path = paths.join({out_dir, png_filename})
                display_width, display_height = get_svg_display_size(utf8_to_active_cp(image_file_path))
                display_width, display_height = scale_docx_display_size(display_width, display_height)
                if not file_exists(png_file_path) then
                    set_job_phase("Mermaid SVG から PNG への変換: " .. (caption or "名称なし"))
                    local png_temp_path = cache.tempfile(png_filename, resource_dir)
                    if convert_svg_to_png(image_file_path, png_temp_path) then
                        cache.commit(png_temp_path, png_file_path)
                    end
                end
                if file_exists(png_file_path) then
                    image_file_path = png_file_path
                    cache.hit(png_file_path)
                end
            end

            -- 図 1 個分の生成 (mmdc 実行や PNG 変換を含む) が完了した
            set_job_phase("Mermaid 生成完了: " .. (caption or "名称なし"))

            local image_src = image_file_path

            -- output relative
            --
            -- キャッシュへ集約した場合は絶対パスのまま渡す。
            -- Pandoc は絶対パスを --resource-path の探索を経ずに読むため、
            -- Markdown が参照する画像の解決規則には影響しない。
            if PANDOC_STATE.output_file ~= nil and cache_dir == nil then
                if is_html_format() then
                    local output_dir = paths.directory(PANDOC_STATE.output_file)
                    image_src = paths.make_relative(image_file_path, output_dir)
                else
                    image_src = paths.make_relative(image_file_path, resource_dir)
                end
            end

            -- replace tag
            if caption == nil then
                if display_width and display_height then
                    return pandoc.Figure(pandoc.Image("mermaid", image_src, "",
                        pandoc.Attr("", {}, {{"width", tostring(display_width) .. "px"},
                                            {"height", tostring(display_height) .. "px"}})))
                end
                return pandoc.Figure(pandoc.Image("mermaid", image_src, ""))
            end

            local caption_elements = caption_to_inlines(caption)
            -- インライン列を一つの段落にまとめ、DOCX でも段落内の改行を保持する。
            local figure_caption = pandoc.Caption({ pandoc.Plain(caption_elements) })

            -- identifier は pandoc-crossref の採番に使用する
            local figure_attr = pandoc.Attr(identifier)

            if display_width and display_height then
                return pandoc.Figure(pandoc.Image(caption, image_src, "",
                    pandoc.Attr("", {}, {{"width", tostring(display_width) .. "px"},
                                        {"height", tostring(display_height) .. "px"}})), figure_caption, figure_attr)
            end
            return pandoc.Figure(pandoc.Image(caption, image_src, ""), figure_caption, figure_attr)

        end
    }
}

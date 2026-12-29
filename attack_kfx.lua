--[[
  attack_kfx.lua — Arabic Anime Attack KFX Automation 4 Macro for Aegisub
  Tailored for Arabic anime fansubbing: slices exact audio (±150ms buffer),
  sends it to Gemini via attack_kfx_worker.py, and inserts audio-synced
  multi-layer ASS effects + \p1 particles while preserving Arabic cursive ligatures.

  Compatible with Aegisub 3.2.2 (Lua 5.1) and modern forks (arch1t3cht 3.4+ / LuaJIT).
]]

script_name = "Arabic Attack KFX"
script_description = "Audio-synced Arabic anime attack special effects powered by Gemini"
script_author = "aminelazz"
script_version = "1.0.0"

local IS_WINDOWS = package.config:sub(1, 1) == "\\"
local PATH_SEP = IS_WINDOWS and "\\" or "/"

local MODELS = {
  "gemini-helium",
  "gemini-4-neon",
}

local GRANULARITIES = {
  "Per Whole Word (Arabic Cursive Safe)",
  "Per Syllable (Clip-Masked RTL)",
}

local CONFIG_NAMESPACE = "attack_kfx"

local DEFAULT_CONFIG = {
  worker_path = "attack_kfx_worker.py",
  ffmpeg_path = "",
  python_executable = "",
  api_key = "",
  model = "gemini-helium",
  custom_model = "",
  granularity = GRANULARITIES[1],
  audio_track = "",
  prompt = "",
  padding_ms = 150,
}

-- ===========================================================================
-- Minimal Pure-Lua 5.1 / LuaJIT UTF-8 JSON Codec (Zero External Dependencies)
-- ===========================================================================

local function utf8_from_codepoint(cp)
  if cp <= 0x7F then
    return string.char(cp)
  elseif cp <= 0x7FF then
    return string.char(
      0xC0 + math.floor(cp / 0x40),
      0x80 + (cp % 0x40)
    )
  elseif cp <= 0xFFFF then
    return string.char(
      0xE0 + math.floor(cp / 0x1000),
      0x80 + (math.floor(cp / 0x40) % 0x40),
      0x80 + (cp % 0x40)
    )
  elseif cp <= 0x10FFFF then
    return string.char(
      0xF0 + math.floor(cp / 0x40000),
      0x80 + (math.floor(cp / 0x1000) % 0x40),
      0x80 + (math.floor(cp / 0x40) % 0x40),
      0x80 + (cp % 0x40)
    )
  end
  return "?"
end

local function is_array_table(t)
  if type(t) ~= "table" then return false end
  local count = 0
  local max_idx = 0
  for k, _ in pairs(t) do
    if type(k) ~= "number" or k <= 0 or math.floor(k) ~= k then
      return false
    end
    count = count + 1
    if k > max_idx then max_idx = k end
  end
  if count == 0 then
    return getmetatable(t) and getmetatable(t).__is_array == true or false
  end
  return max_idx == count
end

local function escape_json_string(s)
  local map = {
    ['"'] = '\\"',
    ['\\'] = '\\\\',
    ['\b'] = '\\b',
    ['\f'] = '\\f',
    ['\n'] = '\\n',
    ['\r'] = '\\r',
    ['\t'] = '\\t',
  }
  return '"' .. s:gsub('[\\"%z\1-\31]', function(c)
    return map[c] or string.format("\\u%04x", string.byte(c))
  end) .. '"'
end

local function json_encode(val)
  local vtype = type(val)
  if val == nil then
    return "null"
  elseif vtype == "boolean" then
    return val and "true" or "false"
  elseif vtype == "number" then
    if val ~= val or val == math.huge or val == -math.huge then
      return "null"
    end
    if math.floor(val) == val and math.abs(val) < 1e15 then
      return string.format("%.0f", val)
    end
    return tostring(val)
  elseif vtype == "string" then
    return escape_json_string(val)
  elseif vtype == "table" then
    if is_array_table(val) then
      local parts = {}
      for i = 1, #val do
        parts[#parts + 1] = json_encode(val[i])
      end
      return "[" .. table.concat(parts, ",") .. "]"
    else
      local parts = {}
      for k, v in pairs(val) do
        if type(k) == "string" and v ~= nil then
          parts[#parts + 1] = escape_json_string(k) .. ":" .. json_encode(v)
        end
      end
      return "{" .. table.concat(parts, ",") .. "}"
    end
  end
  return "null"
end

local function json_decode(str)
  if type(str) ~= "string" then
    return nil, "JSON input must be a string"
  end
  local pos = 1
  local len = #str

  -- Strip optional UTF-8 BOM
  if str:sub(1, 3) == "\239\187\191" then
    pos = 4
  end

  local function skip_ws()
    while pos <= len do
      local b = str:byte(pos)
      if b == 32 or b == 9 or b == 10 or b == 13 then
        pos = pos + 1
      else
        break
      end
    end
  end

  local parse_value

  local function parse_string()
    pos = pos + 1 -- skip opening quote
    local buf = {}
    while pos <= len do
      local ch = str:sub(pos, pos)
      if ch == '"' then
        pos = pos + 1
        return table.concat(buf)
      elseif ch == "\\" then
        pos = pos + 1
        if pos > len then return nil, "Unterminated escape sequence" end
        local esc = str:sub(pos, pos)
        if esc == '"' or esc == "\\" or esc == "/" then
          buf[#buf + 1] = esc
          pos = pos + 1
        elseif esc == "b" then buf[#buf + 1] = "\b"; pos = pos + 1
        elseif esc == "f" then buf[#buf + 1] = "\f"; pos = pos + 1
        elseif esc == "n" then buf[#buf + 1] = "\n"; pos = pos + 1
        elseif esc == "r" then buf[#buf + 1] = "\r"; pos = pos + 1
        elseif esc == "t" then buf[#buf + 1] = "\t"; pos = pos + 1
        elseif esc == "u" then
          local hex = str:sub(pos + 1, pos + 4)
          if #hex < 4 or not hex:match("^[0-9a-fA-F]+$") then
            return nil, "Invalid \\uXXXX escape at pos " .. pos
          end
          local cp = tonumber(hex, 16)
          pos = pos + 5
          -- Handle UTF-16 surrogate pairs
          if cp >= 0xD800 and cp <= 0xDBFF then
            if str:sub(pos, pos + 1) == "\\u" then
              local hex2 = str:sub(pos + 2, pos + 5)
              if #hex2 == 4 and hex2:match("^[0-9a-fA-F]+$") then
                local low = tonumber(hex2, 16)
                if low >= 0xDC00 and low <= 0xDFFF then
                  cp = 0x10000 + (cp - 0xD800) * 0x400 + (low - 0xDC00)
                  pos = pos + 6
                end
              end
            end
          end
          buf[#buf + 1] = utf8_from_codepoint(cp)
        else
          return nil, "Invalid escape character: \\" .. esc
        end
      else
        buf[#buf + 1] = ch
        pos = pos + 1
      end
    end
    return nil, "Unterminated JSON string"
  end

  local function parse_number()
    local start_p = pos
    local matched = str:match("^-?%d+%.?%d*[eE]?[+-]?%d*", pos)
    if not matched or #matched == 0 then
      return nil, "Invalid number at pos " .. pos
    end
    local num = tonumber(matched)
    if num == nil then
      return nil, "Could not parse number: " .. matched
    end
    pos = start_p + #matched
    return num
  end

  local function parse_array()
    pos = pos + 1 -- skip '['
    local arr = setmetatable({}, { __is_array = true })
    skip_ws()
    if pos <= len and str:sub(pos, pos) == "]" then
      pos = pos + 1
      return arr
    end
    while pos <= len do
      local val, err = parse_value()
      if err then return nil, err end
      arr[#arr + 1] = val
      skip_ws()
      local sep = str:sub(pos, pos)
      if sep == "]" then
        pos = pos + 1
        return arr
      elseif sep == "," then
        pos = pos + 1
        skip_ws()
      else
        return nil, "Expected ',' or ']' in array at pos " .. pos
      end
    end
    return nil, "Unterminated JSON array"
  end

  local function parse_object()
    pos = pos + 1 -- skip '{'
    local obj = {}
    skip_ws()
    if pos <= len and str:sub(pos, pos) == "}" then
      pos = pos + 1
      return obj
    end
    while pos <= len do
      skip_ws()
      if str:sub(pos, pos) ~= '"' then
        return nil, "Expected string key in object at pos " .. pos
      end
      local key, kerr = parse_string()
      if kerr then return nil, kerr end
      skip_ws()
      if str:sub(pos, pos) ~= ":" then
        return nil, "Expected ':' after key at pos " .. pos
      end
      pos = pos + 1
      skip_ws()
      local val, verr = parse_value()
      if verr then return nil, verr end
      obj[key] = val
      skip_ws()
      local sep = str:sub(pos, pos)
      if sep == "}" then
        pos = pos + 1
        return obj
      elseif sep == "," then
        pos = pos + 1
        skip_ws()
      else
        return nil, "Expected ',' or '}' in object at pos " .. pos
      end
    end
    return nil, "Unterminated JSON object"
  end

  parse_value = function()
    skip_ws()
    if pos > len then return nil, "Unexpected end of JSON" end
    local ch = str:sub(pos, pos)
    if ch == '"' then
      return parse_string()
    elseif ch == "{" then
      return parse_object()
    elseif ch == "[" then
      return parse_array()
    elseif ch == "t" and str:sub(pos, pos + 3) == "true" then
      pos = pos + 4
      return true
    elseif ch == "f" and str:sub(pos, pos + 4) == "false" then
      pos = pos + 5
      return false
    elseif ch == "n" and str:sub(pos, pos + 3) == "null" then
      pos = pos + 4
      return nil
    elseif ch == "-" or (ch >= "0" and ch <= "9") then
      return parse_number()
    end
    return nil, "Unexpected character '" .. ch .. "' at pos " .. pos
  end

  local result, err = parse_value()
  if err then return nil, err end
  return result, nil
end

-- ===========================================================================
-- OS, File, Path & Cross-Platform Config Persistence
-- ===========================================================================

local function shell_quote(s)
  if IS_WINDOWS then
    return '"' .. tostring(s):gsub('"', '\\"') .. '"'
  end
  return "'" .. tostring(s):gsub("'", "'\\''") .. "'"
end

local function file_exists(path)
  if not path or path == "" then return false end
  local f = io.open(path, "rb")
  if f then
    f:close()
    return true
  end
  return false
end

local function read_file(path)
  local f = io.open(path, "rb")
  if not f then return nil end
  local data = f:read("*a")
  f:close()
  return data
end

local function write_file(path, content)
  local f, err = io.open(path, "wb")
  if not f then return false, err end
  f:write(content)
  f:close()
  return true, nil
end

local function trim(s)
  if type(s) ~= "string" then return "" end
  return s:match("^%s*(.-)%s*$") or ""
end

local function get_parent_dir(path)
  if not path or path == "" then return "" end
  local clean = path:gsub("^%s+", ""):gsub("%s+$", "")
  if clean == "" then return "" end
  -- Strip trailing separators unless it's a root path like "/" or "C:\"
  if clean:match("^%a:[/\\]+$") then
    return clean:sub(1, 2) .. "\\"
  end
  if clean:match("^[/\\]+$") then
    return "/"
  end
  clean = clean:gsub("[/\\]+$", "")
  local parent, sep = clean:match("^(.*)([/\\])[^/\\]+$")
  if not parent then
    return ""
  end
  if parent == "" then
    return sep == "\\" and "\\" or "/"
  end
  if parent:match("^%a:$") then
    return parent .. "\\"
  end
  return parent
end

local function dirname(path)
  return get_parent_dir(path)
end

local function join_path(a, b)
  if not a or a == "" then return b end
  if not b or b == "" then return a end
  local left = a:gsub("[/\\]+$", "")
  local right = b:gsub("^[/\\]+", "")
  return left .. PATH_SEP .. right
end

local function is_absolute_path(path)
  if not path or path == "" then return false end
  if IS_WINDOWS then
    return path:match("^%a:[/\\]") ~= nil or path:match("^\\\\") ~= nil
  end
  return path:sub(1, 1) == "/"
end

local function get_config_dir(override_is_win, override_env)
  local win = override_is_win
  if win == nil then win = IS_WINDOWS end
  local getenv = override_env or os.getenv
  if win then
    local appdata = getenv("APPDATA")
    if appdata and appdata ~= "" then
      return appdata:gsub("[/\\]+$", "") .. "\\aegisub\\config"
    end
    if aegisub and aegisub.decode_path then
      local ok, user_dir = pcall(aegisub.decode_path, "?user")
      if ok and user_dir and user_dir ~= "" and user_dir ~= "?user" then
        return user_dir:gsub("[/\\]+$", "") .. "\\config"
      end
    end
    local userprof = getenv("USERPROFILE") or "."
    return userprof:gsub("[/\\]+$", "") .. "\\AppData\\Roaming\\aegisub\\config"
  else
    local xdg = getenv("XDG_CONFIG_HOME")
    if xdg and xdg ~= "" then
      return xdg:gsub("/+$", "") .. "/aegisub/config"
    end
    local home = getenv("HOME") or "."
    return home:gsub("/+$", "") .. "/.config/aegisub/config"
  end
end

local function get_config_path(override_is_win, override_env)
  local sep = (override_is_win ~= nil and override_is_win or IS_WINDOWS) and "\\" or "/"
  return get_config_dir(override_is_win, override_env) .. sep .. "aegisub-attack-kfx.json"
end

local function get_bin_dir(override_is_win, override_env)
  local sep = (override_is_win ~= nil and override_is_win or IS_WINDOWS) and "\\" or "/"
  return get_config_dir(override_is_win, override_env) .. sep .. "bin"
end

local function default_ffmpeg_suggestion(override_is_win, override_env, exists_fn)
  local win = override_is_win
  if win == nil then win = IS_WINDOWS end
  local sep = win and "\\" or "/"
  local exe = win and "ffmpeg.exe" or "ffmpeg"
  local candidate = get_bin_dir(override_is_win, override_env) .. sep .. exe
  local check = exists_fn or file_exists
  if check(candidate) then
    return candidate
  end
  return "ffmpeg"
end

local function ensure_dir(dir)
  if not dir or dir == "" then return end
  if IS_WINDOWS then
    os.execute('cmd /c mkdir "' .. dir:gsub("/", "\\") .. '" >NUL 2>NUL')
  else
    os.execute("mkdir -p " .. shell_quote(dir) .. " >/dev/null 2>&1")
  end
end

local function get_temp_dir()
  if IS_WINDOWS then
    local t = os.getenv("TEMP") or os.getenv("TMP") or "."
    return t:gsub("[/\\]+$", "")
  end
  local t = os.getenv("TMPDIR") or "/tmp"
  return t:gsub("/+$", "")
end

local temp_counter = 0
local function make_temp_path(prefix, ext)
  temp_counter = temp_counter + 1
  local stamp = string.format("%d_%d_%d", os.time(), math.random(10000, 99999), temp_counter)
  return join_path(get_temp_dir(), prefix .. "_" .. stamp .. (ext or ".json"))
end

local function load_config(override_path)
  local cfg = {}
  for k, v in pairs(DEFAULT_CONFIG) do
    cfg[k] = v
  end
  local path = override_path or get_config_path()
  local raw = read_file(path)
  if raw and raw ~= "" then
    local parsed, err = json_decode(raw)
    if not err and type(parsed) == "table" then
      local source = parsed
      if type(parsed[CONFIG_NAMESPACE]) == "table" then
        source = parsed[CONFIG_NAMESPACE]
      end
      for k, _ in pairs(DEFAULT_CONFIG) do
        if source[k] ~= nil then
          cfg[k] = source[k]
        end
      end
    end
  end
  if not cfg.ffmpeg_path or trim(cfg.ffmpeg_path) == "" then
    cfg.ffmpeg_path = default_ffmpeg_suggestion()
  end
  return cfg
end

local function save_config(cfg, override_path)
  local path = override_path or get_config_path()
  local dir = dirname(path)
  if dir ~= "" then ensure_dir(dir) end

  -- Preserve unrelated sibling keys in the JSON file
  local root = {}
  local existing_raw = read_file(path)
  if existing_raw and existing_raw ~= "" then
    local parsed, err = json_decode(existing_raw)
    if not err and type(parsed) == "table" then
      root = parsed
    end
  end

  local payload = {}
  if type(root[CONFIG_NAMESPACE]) == "table" then
    for k, v in pairs(root[CONFIG_NAMESPACE]) do
      payload[k] = v
    end
  end
  for k, default_v in pairs(DEFAULT_CONFIG) do
    payload[k] = (cfg[k] ~= nil) and cfg[k] or default_v
  end
  root[CONFIG_NAMESPACE] = payload

  local ok, err = write_file(path, json_encode(root))
  return ok, err, path
end

-- ===========================================================================
-- Python Interpreter Auto-Detection
-- ===========================================================================

local function detect_python(cfg, worker_path)
  if cfg and cfg.python_executable and cfg.python_executable ~= "" then
    return cfg.python_executable
  end
  local wdir = dirname(worker_path)
  if wdir ~= "" then
    local candidates
    if IS_WINDOWS then
      candidates = {
        join_path(wdir, ".venv\\Scripts\\python.exe"),
        join_path(wdir, "venv\\Scripts\\python.exe"),
      }
    else
      candidates = {
        join_path(wdir, ".venv/bin/python"),
        join_path(wdir, "venv/bin/python"),
        join_path(wdir, ".venv/bin/python3"),
        join_path(wdir, "venv/bin/python3"),
      }
    end
    for _, c in ipairs(candidates) do
      if file_exists(c) then
        return c
      end
    end
  end
  return IS_WINDOWS and "python" or "python3"
end

-- ===========================================================================
-- Subtitle Style, Metadata & Override Tag Parser
-- ===========================================================================

local function normalize_ass_color(raw, fallback)
  if not raw or raw == "" then return fallback or "&HFFFFFF&" end
  local s = tostring(raw):match("^%s*(.-)%s*$")
  local h6 = s:match("^&[Hh]([0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F])&?$")
  if h6 then
    return "&H" .. h6:upper() .. "&"
  end
  local h8 = s:match("^&[Hh][0-9a-fA-F][0-9a-fA-F]([0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F])&?$")
  if h8 then
    return "&H" .. h8:upper() .. "&"
  end
  return fallback or "&HFFFFFF&"
end

local function parse_script_info(subs)
  local play_res_x, play_res_y = nil, nil
  for i = 1, #subs do
    local line = subs[i]
    if line.class == "info" then
      local key = line.key and line.key:lower() or ""
      if key == "playresx" then
        play_res_x = tonumber(line.value)
      elseif key == "playresy" then
        play_res_y = tonumber(line.value)
      end
    elseif line.class == "dialogue" then
      break
    end
  end
  if (not play_res_x or not play_res_y) and aegisub.video_size then
    local ok, vw, vh = pcall(aegisub.video_size)
    if ok and vw and vh and vw > 0 and vh > 0 then
      play_res_x = play_res_x or vw
      play_res_y = play_res_y or vh
    end
  end
  return math.floor(play_res_x or 1920), math.floor(play_res_y or 1080)
end

local function find_style(subs, style_name)
  local fallback = nil
  for i = 1, #subs do
    local line = subs[i]
    if line.class == "style" then
      if not fallback then fallback = line end
      if line.name == style_name then
        return line
      end
    end
  end
  return fallback
end

local function copy_table(t)
  local out = {}
  if not t then return out end
  for k, v in pairs(t) do
    out[k] = v
  end
  return out
end

local function parse_line_style_and_text(raw_ass_text, base_style)
  local s = {
    name = (base_style and base_style.name) or "Default",
    fontname = (base_style and base_style.fontname) or "Noto Sans Arabic",
    fontsize = (base_style and tonumber(base_style.fontsize)) or 64,
    bold = base_style and (base_style.bold == true or base_style.bold == -1 or base_style.bold == 1) or false,
    italic = base_style and (base_style.italic == true or base_style.italic == -1 or base_style.italic == 1) or false,
    scale_x = (base_style and tonumber(base_style.scale_x)) or 100,
    scale_y = (base_style and tonumber(base_style.scale_y)) or 100,
    spacing = (base_style and tonumber(base_style.spacing)) or 0,
    alignment = (base_style and tonumber(base_style.align)) or 2,
    margin_l = (base_style and tonumber(base_style.margin_l)) or 40,
    margin_r = (base_style and tonumber(base_style.margin_r)) or 40,
    margin_v = (base_style and tonumber(base_style.margin_v)) or 40,
    outline = (base_style and tonumber(base_style.outline)) or 3,
    shadow = (base_style and tonumber(base_style.shadow)) or 1.5,
    primary_color = normalize_ass_color(base_style and base_style.color1, "&HFFFFFF&"),
    secondary_color = normalize_ass_color(base_style and base_style.color2, "&H00FFFF&"),
    outline_color = normalize_ass_color(base_style and base_style.color3, "&H000000&"),
    back_color = normalize_ass_color(base_style and base_style.color4, "&H000000&"),
    pos_x = nil,
    pos_y = nil,
  }

  local text = raw_ass_text or ""

  -- Inspect override blocks for style/geometry tags
  for block in text:gmatch("{(.-)}") do
    local fn = block:match("\\fn([^\\}]+)")
    if fn and fn ~= "" then
      s.fontname = fn:match("^%s*(.-)%s*$")
    end

    local fs = block:match("\\fs([%d%.]+)")
    if fs then s.fontsize = tonumber(fs) or s.fontsize end

    local px, py = block:match("\\pos%(%s*([%-%d%.]+)%s*,%s*([%-%d%.]+)%s*%)")
    if px and py then
      s.pos_x = tonumber(px)
      s.pos_y = tonumber(py)
    end

    local an = block:match("\\an([1-9])")
    if an then s.alignment = tonumber(an) or s.alignment end

    local b = block:match("\\b(%d+)")
    if b then s.bold = (tonumber(b) or 0) ~= 0 end

    local it = block:match("\\i([01])")
    if it then s.italic = (it == "1") end

    local fscx = block:match("\\fscx([%d%.]+)")
    if fscx then s.scale_x = tonumber(fscx) or s.scale_x end

    local fscy = block:match("\\fscy([%d%.]+)")
    if fscy then s.scale_y = tonumber(fscy) or s.scale_y end

    local fsp = block:match("\\fsp([%-%d%.]+)")
    if fsp then s.spacing = tonumber(fsp) or s.spacing end

    local bord = block:match("\\bord([%d%.]+)")
    if bord then s.outline = tonumber(bord) or s.outline end

    local shad = block:match("\\shad([%d%.]+)")
    if shad then s.shadow = tonumber(shad) or s.shadow end

    local c1 = block:match("\\1c(&[Hh][0-9a-fA-F]+&?)")
    if c1 then
      s.primary_color = normalize_ass_color(c1, s.primary_color)
    else
      local c = block:match("\\c(&[Hh][0-9a-fA-F]+&?)")
      if c then s.primary_color = normalize_ass_color(c, s.primary_color) end
    end

    local c2 = block:match("\\2c(&[Hh][0-9a-fA-F]+&?)")
    if c2 then s.secondary_color = normalize_ass_color(c2, s.secondary_color) end

    local c3 = block:match("\\3c(&[Hh][0-9a-fA-F]+&?)")
    if c3 then s.outline_color = normalize_ass_color(c3, s.outline_color) end

    local c4 = block:match("\\4c(&[Hh][0-9a-fA-F]+&?)")
    if c4 then s.back_color = normalize_ass_color(c4, s.back_color) end
  end

  -- Strip {...} override tags while preserving \N line breaks
  local clean_text = text:gsub("{[^}]*}", "")
  clean_text = clean_text:gsub("\\n", "\\N")
  clean_text = clean_text:match("^%s*(.-)%s*$") or ""

  return s, clean_text
end

local function split_ass_rows(clean_text)
  local rows = setmetatable({}, { __is_array = true })
  local norm = clean_text:gsub("\\n", "\\N") .. "\\N"
  for part in norm:gmatch("(.-)\\N") do
    local trimmed = part:match("^%s*(.-)%s*$") or ""
    if trimmed ~= "" then
      rows[#rows + 1] = trimmed
    end
  end
  if #rows == 0 and clean_text ~= "" then
    rows[1] = clean_text
  end
  return rows
end

local function measure_row_extents(base_style, eff_style, clean_text)
  local extents = setmetatable({}, { __is_array = true })
  if not aegisub.text_extents then
    return extents
  end
  local ext_style = copy_table(base_style)
  ext_style.fontname = eff_style.fontname
  ext_style.fontsize = eff_style.fontsize
  ext_style.bold = eff_style.bold
  ext_style.italic = eff_style.italic
  ext_style.scale_x = eff_style.scale_x
  ext_style.scale_y = eff_style.scale_y
  ext_style.spacing = eff_style.spacing

  local rows = split_ass_rows(clean_text)
  for _, rtext in ipairs(rows) do
    local ok, w, h, desc, lead = pcall(aegisub.text_extents, ext_style, rtext)
    if ok and w and w > 0 then
      extents[#extents + 1] = {
        text = rtext,
        width = w,
        height = h or 0,
        descent = desc or 0,
        ext_lead = lead or 0,
      }
    end
  end
  return extents
end

local function resolve_media_path()
  local props = aegisub.project_properties and aegisub.project_properties() or {}
  local raw = props.audio_file
  if not raw or raw == "" or raw:match("^%?dummy") then
    raw = props.video_file
  end
  if not raw or raw == "" or raw:match("^%?dummy") then
    return nil
  end
  if not is_absolute_path(raw) and aegisub.decode_path then
    local script_dir = aegisub.decode_path("?script")
    if script_dir and script_dir ~= "" then
      local joined = join_path(script_dir, raw)
      if file_exists(joined) then return joined end
    end
  end
  return raw
end

local function granularity_to_key(label)
  if type(label) == "string" and (label:lower():find("syllable") or label:lower():find("clip")) then
    return "syllable"
  end
  return "word"
end

-- ===========================================================================
-- Subprocess Worker Execution
-- ===========================================================================

local function is_python_script(path)
  if type(path) ~= "string" then return false end
  return path:lower():match("%.py$") ~= nil
end

local function build_worker_command(cfg, worker_path, req_file, resp_file, override_is_win)
  local win = override_is_win
  if win == nil then win = IS_WINDOWS end
  local is_py = is_python_script(worker_path)

  local function quote_arg(s)
    if win then
      return '"' .. tostring(s):gsub('"', '\\"') .. '"'
    end
    return "'" .. tostring(s):gsub("'", "'\\''") .. "'"
  end

  if is_py then
    local py_bin = detect_python(cfg, worker_path)
    if win then
      return string.format(
        'cmd /c ""%s" "%s" --input "%s" --output "%s" 2>&1"',
        py_bin, worker_path, req_file, resp_file
      ), py_bin
    else
      return string.format(
        "%s %s --input %s --output %s 2>&1",
        quote_arg(py_bin),
        quote_arg(worker_path),
        quote_arg(req_file),
        quote_arg(resp_file)
      ), py_bin
    end
  else
    if win then
      return string.format(
        'cmd /c ""%s" --input "%s" --output "%s" 2>&1"',
        worker_path, req_file, resp_file
      ), nil
    else
      return string.format(
        "%s --input %s --output %s 2>&1",
        quote_arg(worker_path),
        quote_arg(req_file),
        quote_arg(resp_file)
      ), nil
    end
  end
end

local function invoke_worker(cfg, request_payload)
  local worker_path = cfg.worker_path
  if not worker_path or worker_path == "" or not file_exists(worker_path) then
    return nil, "Worker script/binary not found:\n" .. tostring(worker_path)
  end

  local req_file = make_temp_path("aegisub_attack_kfx_req", ".json")
  local resp_file = make_temp_path("aegisub_attack_kfx_resp", ".json")

  local wrote, werr = write_file(req_file, json_encode(request_payload))
  if not wrote then
    return nil, "Failed to write temporary request JSON: " .. tostring(werr)
  end

  local cmd, py_bin = build_worker_command(cfg, worker_path, req_file, resp_file)

  local pipe = io.popen(cmd, "r")
  local cli_out = ""
  if pipe then
    cli_out = pipe:read("*a") or ""
    pipe:close()
  end

  local resp_raw = read_file(resp_file)
  os.remove(req_file)
  os.remove(resp_file)

  if not resp_raw or resp_raw == "" then
    local runner_info = py_bin and ("Python: " .. py_bin) or ("Worker: " .. worker_path)
    return nil, "Worker produced no output.\n" .. runner_info .. "\nDetails:\n" .. cli_out
  end

  local parsed, derr = json_decode(resp_raw)
  if derr or type(parsed) ~= "table" then
    return nil, "Failed to parse worker JSON response: " .. tostring(derr) .. "\n" .. resp_raw
  end

  if not parsed.ok then
    return nil, "Worker error: " .. tostring(parsed.error or "Unknown error")
  end

  return parsed, nil
end

local function build_download_ffmpeg_command(cfg, worker_path, config_path, out_file, override_is_win)
  local win = override_is_win
  if win == nil then win = IS_WINDOWS end
  local is_py = is_python_script(worker_path)

  local function quote_arg(s)
    if win then
      return '"' .. tostring(s):gsub('"', '\\"') .. '"'
    end
    return "'" .. tostring(s):gsub("'", "'\\''") .. "'"
  end

  if is_py then
    local py_bin = detect_python(cfg, worker_path)
    if win then
      return string.format(
        'cmd /c ""%s" "%s" --download-ffmpeg --config "%s" --out "%s" 2>&1"',
        py_bin, worker_path, config_path, out_file
      ), py_bin
    else
      return string.format(
        "%s %s --download-ffmpeg --config %s --out %s 2>&1",
        quote_arg(py_bin),
        quote_arg(worker_path),
        quote_arg(config_path),
        quote_arg(out_file)
      ), py_bin
    end
  else
    if win then
      return string.format(
        'cmd /c ""%s" --download-ffmpeg --config "%s" --out "%s" 2>&1"',
        worker_path, config_path, out_file
      ), nil
    else
      return string.format(
        "%s --download-ffmpeg --config %s --out %s 2>&1",
        quote_arg(worker_path),
        quote_arg(config_path),
        quote_arg(out_file)
      ), nil
    end
  end
end

local function browse_worker(cfg, override_is_win, config_path)
  if not (aegisub and aegisub.dialog and aegisub.dialog.open) then
    aegisub.dialog.display(
      { { class = "label", x = 0, y = 0, width = 40, height = 1,
          label = "File browser dialog is unavailable. Please paste the worker path manually." } },
      { "OK" }
    )
    return false
  end

  local win = override_is_win
  if win == nil then win = IS_WINDOWS end
  local init_dir = get_parent_dir(cfg.worker_path) or ""
  local wildcard
  if win then
    wildcard = "Worker (*.exe;*.py)|*.exe;*.py|Executables (*.exe)|*.exe|Python scripts (*.py)|*.py|All files (*.*)|*.*"
  else
    wildcard = "All files (*)|*|Python scripts (*.py)|*.py"
  end

  local chosen = aegisub.dialog.open(
    "Select attack_kfx_worker (.exe, binary, or .py)",
    tostring(init_dir),
    "",
    wildcard,
    false,
    true
  )
  local cleaned = trim(chosen)
  if cleaned == "" then
    return false
  end
  cfg.worker_path = cleaned
  save_config(cfg, config_path)
  return true
end

local function browse_ffmpeg(cfg, override_is_win, config_path, exists_fn)
  if not (aegisub and aegisub.dialog and aegisub.dialog.open) then
    aegisub.dialog.display(
      { { class = "label", x = 0, y = 0, width = 40, height = 1,
          label = "File browser dialog is unavailable. Please paste the FFmpeg path manually." } },
      { "OK" }
    )
    return false
  end

  local win = override_is_win
  if win == nil then win = IS_WINDOWS end
  local sep = win and "\\" or "/"
  local exe = win and "ffmpeg.exe" or "ffmpeg"
  local check = exists_fn or file_exists

  local init_dir = get_parent_dir(cfg.ffmpeg_path)
  if not init_dir or init_dir == "" then
    local bdir = get_bin_dir(override_is_win)
    if check(bdir .. sep .. exe) then
      init_dir = bdir
    else
      init_dir = ""
    end
  end

  local wildcard
  if win then
    wildcard = "FFmpeg (ffmpeg.exe)|ffmpeg.exe|Executables (*.exe)|*.exe|All files (*.*)|*.*"
  else
    wildcard = "All files (*)|*"
  end

  local chosen = aegisub.dialog.open(
    "Select FFmpeg binary",
    tostring(init_dir),
    "",
    wildcard,
    false,
    true
  )
  local cleaned = trim(chosen)
  if cleaned == "" then
    return false
  end
  cfg.ffmpeg_path = cleaned
  save_config(cfg, config_path)
  return true
end

local function download_ffmpeg_action(cfg, config_path)
  local worker_path = trim(cfg.worker_path)
  if worker_path == "" or not file_exists(worker_path) then
    aegisub.dialog.display(
      { { class = "label", x = 0, y = 0, width = 40, height = 2,
          label = "Worker script/binary not found:\n" .. tostring(worker_path) .. "\n\nPlease select a valid worker first using 'Browse Worker'." } },
      { "OK" }
    )
    return false
  end

  local cfg_path = config_path or get_config_path()
  local out_file = make_temp_path("aegisub_attack_kfx_ffmpeg", ".json")
  local cmd = build_download_ffmpeg_command(cfg, worker_path, cfg_path, out_file)

  local pipe = io.popen(cmd, "r")
  local cli_out = ""
  if pipe then
    cli_out = pipe:read("*a") or ""
    pipe:close()
  end

  local resp_raw = read_file(out_file)
  os.remove(out_file)

  if not resp_raw or resp_raw == "" then
    aegisub.dialog.display(
      { { class = "label", x = 0, y = 0, width = 40, height = 3,
          label = "FFmpeg download produced no output.\nDetails:\n" .. cli_out } },
      { "OK" }
    )
    return false
  end

  local parsed, derr = json_decode(resp_raw)
  if derr or type(parsed) ~= "table" then
    aegisub.dialog.display(
      { { class = "label", x = 0, y = 0, width = 40, height = 3,
          label = "Failed to parse FFmpeg download response:\n" .. tostring(derr) .. "\n" .. resp_raw } },
      { "OK" }
    )
    return false
  end

  if parsed.ok and parsed.ffmpeg_path and trim(parsed.ffmpeg_path) ~= "" then
    cfg.ffmpeg_path = trim(parsed.ffmpeg_path)
    save_config(cfg, cfg_path)
    aegisub.dialog.display(
      { { class = "label", x = 0, y = 0, width = 40, height = 2,
          label = "FFmpeg installed successfully to:\n" .. cfg.ffmpeg_path } },
      { "OK" }
    )
    return true
  end

  aegisub.dialog.display(
    { { class = "label", x = 0, y = 0, width = 40, height = 3,
        label = "FFmpeg download failed:\n" .. tostring(parsed.error or "Unknown error") } },
    { "OK" }
  )
  return false
end

-- ===========================================================================
-- GUI Dialog
-- ===========================================================================

local function show_config_dialog(cfg, config_path)
  while true do
    local model_val = cfg.model or MODELS[1]
    local found_model = false
    for _, m in ipairs(MODELS) do
      if m == model_val then found_model = true; break end
    end
    if not found_model then model_val = MODELS[1] end

    local gran_val = cfg.granularity or GRANULARITIES[1]
    local found_gran = false
    for _, g in ipairs(GRANULARITIES) do
      if g == gran_val then found_gran = true; break end
    end
    if not found_gran then gran_val = GRANULARITIES[1] end

    local dialog = {
      { class = "label", x = 0, y = 0, width = 1,  height = 1, label = "Worker (.py / .exe / bin):" },
      { class = "edit",  x = 1, y = 0, width = 40, height = 1, name = "worker_path", text = cfg.worker_path or "" },

      { class = "label", x = 0, y = 1, width = 1,  height = 1, label = "FFmpeg Path:" },
      { class = "edit",  x = 1, y = 1, width = 40, height = 1, name = "ffmpeg_path", text = cfg.ffmpeg_path or "", hint = "Auto-detected or click 'Download FFmpeg'" },

      { class = "label", x = 0, y = 2, width = 1,  height = 1, label = "Gemini API Key:" },
      { class = "edit",  x = 1, y = 2, width = 40, height = 1, name = "api_key", text = cfg.api_key or "", hint = "Blank = use GEMINI_API_KEY env var" },

      { class = "label",    x = 0,  y = 3, width = 1,  height = 1, label = "Gemini Model:" },
      { class = "dropdown", x = 1,  y = 3, width = 20, height = 1, name = "model", items = MODELS, value = model_val },
      { class = "edit",     x = 21, y = 3, width = 20, height = 1, name = "custom_model", text = cfg.custom_model or "", hint = "Optional custom model ID override" },

      { class = "label",    x = 0,  y = 4, width = 1,  height = 1, label = "Effect Granularity:" },
      { class = "dropdown", x = 1,  y = 4, width = 20, height = 1, name = "granularity", items = GRANULARITIES, value = gran_val },
      { class = "label",    x = 21, y = 4, width = 6,  height = 1, label = "Audio Track (opt):" },
      { class = "edit",     x = 27, y = 4, width = 14, height = 1, name = "audio_track", text = tostring(cfg.audio_track or ""), hint = "0-based MKV index" },

      { class = "label",   x = 0, y = 5, width = 41, height = 1, label = "Context & Effect Prompt (optional — e.g. \"هجوم برق خاطف، ألوان زرقاء وبيضاء، اهتزاز قوي عند الكلمة الأخيرة مع شرارات طاقة\"):" },
      { class = "textbox", x = 0, y = 6, width = 41, height = 4, name = "prompt", text = cfg.prompt or "" },
    }

    local buttons = { "Generate KFX", "Browse Worker", "Browse FFmpeg", "Download FFmpeg", "Cancel" }
    local pressed, results = aegisub.dialog.display(dialog, buttons, { ok = "Generate KFX", cancel = "Cancel" })

    if not pressed or pressed == "Cancel" then
      return false, cfg
    end

    if results then
      cfg.worker_path = results.worker_path or cfg.worker_path
      cfg.ffmpeg_path = results.ffmpeg_path or cfg.ffmpeg_path
      cfg.api_key = results.api_key or ""
      cfg.model = results.model or MODELS[1]
      cfg.custom_model = results.custom_model or ""
      cfg.granularity = results.granularity or GRANULARITIES[1]
      cfg.audio_track = results.audio_track or ""
      cfg.prompt = results.prompt or ""
    end

    save_config(cfg, config_path)

    if pressed == "Browse Worker" then
      browse_worker(cfg, nil, config_path)
    elseif pressed == "Browse FFmpeg" then
      browse_ffmpeg(cfg, nil, config_path)
    elseif pressed == "Download FFmpeg" then
      download_ffmpeg_action(cfg, config_path)
    elseif pressed == "Generate KFX" then
      return true, cfg
    end
  end
end

-- ===========================================================================
-- Macro 1: Generate Effects
-- ===========================================================================

local function generate_group_id(line_idx)
  return string.format("%x%x", os.time() % 0xFFFFF, (line_idx * 97 + math.random(0, 999)) % 0xFFF)
end

local function macro_generate(subs, sel)
  local media_file = resolve_media_path()
  if not media_file then
    aegisub.dialog.display(
      { { class = "label", x = 0, y = 0, width = 4, height = 1,
          label = "No video or audio file is loaded.\nPlease open a video/audio file in Aegisub before running Attack KFX." } },
      { "OK" }
    )
    return
  end

  local cfg = load_config()
  local confirmed
  confirmed, cfg = show_config_dialog(cfg)
  if not confirmed then
    return
  end

  local play_res_x, play_res_y = parse_script_info(subs)
  local active_model = (cfg.custom_model and cfg.custom_model:match("^%s*(.-)%s*$") ~= "")
    and cfg.custom_model:match("^%s*(.-)%s*$")
    or cfg.model

  local padding_ms = tonumber(cfg.padding_ms) or 150
  local audio_track = nil
  if cfg.audio_track and tostring(cfg.audio_track):match("^%s*%d+%s*$") then
    audio_track = tonumber(tostring(cfg.audio_track):match("%d+"))
  end

  -- Sort selected indices descending so inserting above does not shift earlier indices
  local target_indices = {}
  for _, idx in ipairs(sel) do
    local line = subs[idx]
    if line and line.class == "dialogue" and not line.comment then
      target_indices[#target_indices + 1] = idx
    end
  end
  table.sort(target_indices, function(a, b) return a > b end)

  if #target_indices == 0 then
    aegisub.dialog.display(
      { { class = "label", x = 0, y = 0, width = 3, height = 1, label = "No active (uncommented) dialogue lines selected." } },
      { "OK" }
    )
    return
  end

  local total = #target_indices
  local generated_count = 0

  for i, line_idx in ipairs(target_indices) do
    if aegisub.progress and aegisub.progress.is_cancelled and aegisub.progress.is_cancelled() then
      break
    end
    if aegisub.progress and aegisub.progress.task then
      aegisub.progress.task(string.format("Generating Arabic Attack KFX (%d/%d)...", i, total))
    end
    if aegisub.progress and aegisub.progress.set then
      aegisub.progress.set(math.floor(((i - 1) / total) * 100))
    end

    local orig = subs[line_idx]
    local base_style = find_style(subs, orig.style)
    local eff_style, clean_text = parse_line_style_and_text(orig.text, base_style)

    if clean_text ~= "" then
      local row_extents = measure_row_extents(base_style, eff_style, clean_text)
      local req = {
        media_file = media_file,
        audio_track = audio_track,
        start_ms = orig.start_time,
        end_ms = orig.end_time,
        padding_ms = padding_ms,
        raw_text = clean_text,
        play_res_x = play_res_x,
        play_res_y = play_res_y,
        style = eff_style,
        row_extents = row_extents,
        granularity = granularity_to_key(cfg.granularity),
        prompt = cfg.prompt or "",
        model = active_model,
        api_key = cfg.api_key or "",
        ffmpeg_path = cfg.ffmpeg_path or "",
      }

      local resp, err = invoke_worker(cfg, req)
      if not resp then
        aegisub.dialog.display(
          { { class = "label", x = 0, y = 0, width = 5, height = 3,
              label = "Attack KFX failed on line " .. tostring(i) .. ":\n" .. tostring(err) } },
          { "OK" }
        )
        return
      end

      local group_id = generate_group_id(line_idx)
      local orig_effect = orig.effect or ""
      orig.comment = true
      orig.effect = "attack-kfx-src:" .. group_id .. "|" .. orig_effect
      subs[line_idx] = orig

      local new_lines = resp.lines or {}
      for j = #new_lines, 1, -1 do
        local ev = new_lines[j]
        local d = copy_table(orig)
        d.comment = false
        d.layer = ev.layer or 0
        d.start_time = ev.start_ms or orig.start_time
        d.end_time = ev.end_ms or orig.end_time
        d.style = ev.style or orig.style
        d.effect = "attack-kfx:" .. group_id
        d.text = ev.text or ""
        subs.insert(line_idx, d)
        generated_count = generated_count + 1
      end
    end
  end

  if aegisub.progress and aegisub.progress.set then
    aegisub.progress.set(100)
  end
  if aegisub.set_undo_point then
    aegisub.set_undo_point("Arabic Attack KFX")
  end
end

local function validate_generate(subs, sel)
  if not sel or #sel == 0 then return false end
  for _, idx in ipairs(sel) do
    local line = subs[idx]
    if line and line.class == "dialogue" and not line.comment then
      return true
    end
  end
  return false
end

-- ===========================================================================
-- Macro 2: Revert & Clean
-- ===========================================================================

local function extract_group_id(effect)
  if not effect or effect == "" then return nil end
  local gid = effect:match("^attack%-kfx:([^|%s]+)")
  if gid then return gid end
  gid = effect:match("^attack%-kfx%-src:([^|%s]+)")
  return gid
end

local function macro_revert(subs, sel)
  local group_ids = {}
  local has_groups = false
  for _, idx in ipairs(sel) do
    local line = subs[idx]
    if line and line.class == "dialogue" then
      local gid = extract_group_id(line.effect)
      if gid then
        group_ids[gid] = true
        has_groups = true
      end
    end
  end

  if not has_groups then
    aegisub.dialog.display(
      { { class = "label", x = 0, y = 0, width = 3, height = 1, label = "Select at least one 'attack-kfx' or 'attack-kfx-src' line to revert." } },
      { "OK" }
    )
    return
  end

  for i = #subs, 1, -1 do
    local line = subs[i]
    if line and line.class == "dialogue" then
      local eff = line.effect or ""
      local gen_gid = eff:match("^attack%-kfx:([^|%s]+)")
      if gen_gid and group_ids[gen_gid] then
        subs.delete(i)
      else
        local src_gid, orig_eff = eff:match("^attack%-kfx%-src:([^|%s]+)|?(.*)$")
        if src_gid and group_ids[src_gid] then
          line.comment = false
          line.effect = orig_eff or ""
          subs[i] = line
        end
      end
    end
  end

  if aegisub.set_undo_point then
    aegisub.set_undo_point("Revert Attack KFX")
  end
end

local function validate_revert(subs, sel)
  if not sel or #sel == 0 then return false end
  for _, idx in ipairs(sel) do
    local line = subs[idx]
    if line and line.class == "dialogue" and extract_group_id(line.effect) then
      return true
    end
  end
  return false
end

-- ===========================================================================
-- Macro Registration
-- ===========================================================================

aegisub.register_macro("Attack KFX/Generate Effects", "Generate audio-synced Arabic attack KFX via Gemini", macro_generate, validate_generate)
aegisub.register_macro("Attack KFX/Revert & Clean", "Remove generated attack KFX layers and restore original guide line", macro_revert, validate_revert)

-- Internal export hook used exclusively by headless Lua unit tests
if aegisub._TEST_EXPORT then
  return {
    CONFIG_NAMESPACE = CONFIG_NAMESPACE,
    json_encode = json_encode,
    json_decode = json_decode,
    get_parent_dir = get_parent_dir,
    get_config_dir = get_config_dir,
    get_config_path = get_config_path,
    get_bin_dir = get_bin_dir,
    default_ffmpeg_suggestion = default_ffmpeg_suggestion,
    load_config = load_config,
    save_config = save_config,
    detect_python = detect_python,
    is_python_script = is_python_script,
    build_worker_command = build_worker_command,
    build_download_ffmpeg_command = build_download_ffmpeg_command,
    browse_worker = browse_worker,
    browse_ffmpeg = browse_ffmpeg,
    download_ffmpeg_action = download_ffmpeg_action,
    show_config_dialog = show_config_dialog,
    parse_line_style_and_text = parse_line_style_and_text,
    split_ass_rows = split_ass_rows,
    normalize_ass_color = normalize_ass_color,
    granularity_to_key = granularity_to_key,
    extract_group_id = extract_group_id,
    macro_generate = macro_generate,
    macro_revert = macro_revert,
    validate_generate = validate_generate,
    validate_revert = validate_revert,
    DEFAULT_CONFIG = DEFAULT_CONFIG,
  }
end

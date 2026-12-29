-- Headless LuaJIT test harness for attack_kfx.lua
-- Run with: luajit tests/test_attack_kfx.lua

local registered_macros = {}
local last_undo = nil
local dialog_queue = {}

-- Mock Aegisub Automation 4 runtime
aegisub = {
  _TEST_EXPORT = true,
  register_macro = function(name, desc, fn, val)
    registered_macros[name] = { desc = desc, fn = fn, validate = val }
  end,
  dialog = {
    display = function(controls, buttons, btn_ids)
      local next_reply = table.remove(dialog_queue, 1)
      if next_reply then
        return next_reply.button, next_reply.results
      end
      return "Cancel", {}
    end,
    open = function(...)
      return "/tmp/selected_worker.py"
    end,
  },
  project_properties = function()
    return {
      audio_file = "/tmp/test_audio.wav",
      video_file = "",
    }
  end,
  video_size = function()
    return 1920, 1080
  end,
  text_extents = function(style, text)
    return #text * 18, style.fontsize * 1.1, 8, 2
  end,
  decode_path = function(p)
    return "/tmp"
  end,
  progress = {
    task = function() end,
    set = function() end,
    is_cancelled = function() return false end,
  },
  set_undo_point = function(name)
    last_undo = name
  end,
}

local mod = dofile("attack_kfx.lua")

local function assert_eq(actual, expected, msg)
  if actual ~= expected then
    error(string.format("ASSERTION FAILED: %s\n  expected: %s\n  actual:   %s", msg or "", tostring(expected), tostring(actual)), 2)
  end
end

local function assert_true(cond, msg)
  if not cond then
    error("ASSERTION FAILED: " .. (msg or "expected true"), 2)
  end
end

-- 1. Macro registration
assert_true(registered_macros["Attack KFX/Generate Effects"] ~= nil, "Generate Effects macro registered")
assert_true(registered_macros["Attack KFX/Revert & Clean"] ~= nil, "Revert & Clean macro registered")

-- 2. UTF-8 Arabic JSON round-trip
local payload = {
  prompt = "هجوم برق خاطف، ألوان زرقاء وبيضاء \"مع\" شرارات\nوسطر ثاني",
  granularity = "Per Whole Word (Arabic Cursive Safe)",
  padding_ms = 150,
  enabled = true,
  nested = { a = 1, b = -2.5 },
  arr = { "كاميهاميها", "نصل البرق" },
}
local encoded = mod.json_encode(payload)
local decoded, err = mod.json_decode(encoded)
assert_true(err == nil, "JSON decode succeeded: " .. tostring(err))
assert_eq(decoded.prompt, payload.prompt, "Arabic UTF-8 string round-trip")
assert_eq(decoded.padding_ms, 150, "Integer round-trip")
assert_eq(decoded.enabled, true, "Boolean round-trip")
assert_eq(decoded.nested.b, -2.5, "Float round-trip")
assert_eq(decoded.arr[1], "كاميهاميها", "Array element 1 round-trip")
assert_eq(decoded.arr[2], "نصل البرق", "Array element 2 round-trip")

-- Surrogate / \uXXXX decode check
local udec, uerr = mod.json_decode('{"s":"\\u0646\\u0635\\u0644"}')
assert_true(uerr == nil, "\\uXXXX decode succeeded")
assert_eq(udec.s, "نصل", "Decoded Arabic from \\uXXXX escapes")

-- 3. Cross-platform config path selection
local win_cfg = mod.get_config_path(true, function(k)
  if k == "APPDATA" then return "C:\\Users\\Subber\\AppData\\Roaming" end
  return nil
end)
assert_eq(win_cfg, "C:\\Users\\Subber\\AppData\\Roaming\\aegisub\\config\\aegisub-attack-kfx.json", "Windows config path")

local linux_cfg = mod.get_config_path(false, function(k)
  if k == "HOME" then return "/home/subber" end
  return nil
end)
assert_eq(linux_cfg, "/home/subber/.config/aegisub/config/aegisub-attack-kfx.json", "Linux config path")

-- 4. Config auto-create, save, and reload
local tmp_cfg = "/tmp/test_aegisub_attack_kfx_cfg/sub/aegisub-attack-kfx.json"
local ok_save, serr = mod.save_config({
  worker_path = "/opt/kfx/attack_kfx_worker.py",
  api_key = "demo-key",
  model = "gemini-4-neon",
  custom_model = "",
  granularity = "Per Syllable (Clip-Masked RTL)",
  audio_track = "1",
  prompt = "هجوم ناري",
  padding_ms = 150,
}, tmp_cfg)
assert_true(ok_save, "save_config succeeded: " .. tostring(serr))
local reloaded = mod.load_config(tmp_cfg)
assert_eq(reloaded.model, "gemini-4-neon", "Reloaded model")
assert_eq(reloaded.granularity, "Per Syllable (Clip-Masked RTL)", "Reloaded granularity")
assert_eq(reloaded.audio_track, "1", "Reloaded audio_track")
assert_eq(reloaded.prompt, "هجوم ناري", "Reloaded Arabic prompt")
os.remove(tmp_cfg)

-- 5. Override tag parsing & style color normalization
local base_style = {
  name = "AttackStyle",
  fontname = "Cairo",
  fontsize = 64,
  bold = false,
  italic = false,
  scale_x = 100,
  scale_y = 100,
  spacing = 0,
  align = 2,
  margin_l = 40,
  margin_r = 40,
  margin_v = 40,
  outline = 3,
  shadow = 1,
  color1 = "&H00FFFFFF",
  color2 = "&H0000FFFF",
  color3 = "&H00000000",
  color4 = "&H00000000",
}
local eff, clean = mod.parse_line_style_and_text(
  "{\\an5\\pos(960,540)\\fnNoto Sans Arabic\\fs80\\b1\\1c&HFFE0AA&\\3c&HFF5500&}نصل البرق\\Nالقاطع",
  base_style
)
assert_eq(eff.fontname, "Noto Sans Arabic", "Parsed \\fn")
assert_eq(eff.fontsize, 80, "Parsed \\fs")
assert_eq(eff.alignment, 5, "Parsed \\an")
assert_eq(eff.pos_x, 960, "Parsed \\pos x")
assert_eq(eff.pos_y, 540, "Parsed \\pos y")
assert_eq(eff.bold, true, "Parsed \\b1")
assert_eq(eff.primary_color, "&HFFE0AA&", "Parsed \\1c")
assert_eq(eff.outline_color, "&HFF5500&", "Parsed \\3c")
assert_eq(clean, "نصل البرق\\Nالقاطع", "Clean Arabic text preserving \\N")

local rows = mod.split_ass_rows(clean)
assert_eq(#rows, 2, "Split into 2 rows")
assert_eq(rows[1], "نصل البرق", "Row 1 text")
assert_eq(rows[2], "القاطع", "Row 2 text")

-- 6. Revert & Clean workflow on mock subtitle table
local function make_subs(initial)
  local t = {}
  for i, v in ipairs(initial) do t[i] = v end
  local mt = {
    __index = {
      insert = function(idx, item)
        table.insert(t, idx, item)
      end,
      delete = function(idx)
        table.remove(t, idx)
      end,
    }
  }
  setmetatable(t, mt)
  t.insert = function(idx, item) table.insert(t, idx, item) end
  t.delete = function(idx) table.remove(t, idx) end
  return t
end

local subs = make_subs({
  { class = "info", key = "PlayResX", value = "1920" },
  { class = "info", key = "PlayResY", value = "1080" },
  { class = "style", name = "Default", fontname = "DejaVu Sans", fontsize = 72 },
  { class = "dialogue", comment = false, layer = 0, start_time = 1000, end_time = 2500, style = "Default", effect = "attack-kfx:abc1", text = "fx0" },
  { class = "dialogue", comment = false, layer = 2, start_time = 1000, end_time = 2500, style = "Default", effect = "attack-kfx:abc1", text = "fx1" },
  { class = "dialogue", comment = true,  layer = 0, start_time = 1000, end_time = 2500, style = "Default", effect = "attack-kfx-src:abc1|my-note", text = "نصل البرق" },
  { class = "dialogue", comment = false, layer = 0, start_time = 3000, end_time = 4000, style = "Default", effect = "", text = "سطر آخر" },
})

assert_true(mod.validate_revert(subs, { 4 }), "validate_revert true on generated line")
assert_true(not mod.validate_revert(subs, { 7 }), "validate_revert false on unrelated line")
mod.macro_revert(subs, { 4 })
assert_eq(#subs, 5, "Generated lines deleted on revert")
assert_eq(subs[4].comment, false, "Original guide line uncommented")
assert_eq(subs[4].effect, "my-note", "Original effect text restored")
assert_eq(subs[4].text, "نصل البرق", "Original Arabic text preserved")
assert_eq(last_undo, "Revert Attack KFX", "Undo point set on revert")

-- 7. Python auto-detection fallback
local py = mod.detect_python({ python_executable = "" }, "/nonexistent/dir/attack_kfx_worker.py")
assert_eq(py, "python3", "POSIX fallback python3")

-- 8. Standalone binary vs .py detection and command building
assert_true(mod.is_python_script("attack_kfx_worker.py"), ".py recognized as Python script")
assert_true(mod.is_python_script("/opt/kfx/WORKER.PY"), "Uppercase .PY recognized")
assert_true(not mod.is_python_script("attack_kfx_worker.exe"), ".exe treated as standalone binary")
assert_true(not mod.is_python_script("/usr/local/bin/attack_kfx_worker"), "Linux binary treated as standalone binary")

local win_exe_cmd, win_exe_py = mod.build_worker_command({}, "C:\\kfx\\attack_kfx_worker.exe", "C:\\tmp\\r.json", "C:\\tmp\\o.json", true)
assert_eq(win_exe_py, nil, "Windows .exe does not use python")
assert_eq(win_exe_cmd, 'cmd /c ""C:\\kfx\\attack_kfx_worker.exe" --input "C:\\tmp\\r.json" --output "C:\\tmp\\o.json" 2>&1"', "Windows .exe command")

local lin_bin_cmd, lin_bin_py = mod.build_worker_command({}, "/opt/kfx/attack_kfx_worker", "/tmp/r.json", "/tmp/o.json", false)
assert_eq(lin_bin_py, nil, "Linux binary does not use python")
assert_eq(lin_bin_cmd, "'/opt/kfx/attack_kfx_worker' --input '/tmp/r.json' --output '/tmp/o.json' 2>&1", "Linux binary command")

local lin_py_cmd, lin_py_bin = mod.build_worker_command({ python_executable = "python3" }, "/opt/kfx/attack_kfx_worker.py", "/tmp/r.json", "/tmp/o.json", false)
assert_eq(lin_py_bin, "python3", "Linux .py uses python3")
assert_eq(lin_py_cmd, "'python3' '/opt/kfx/attack_kfx_worker.py' --input '/tmp/r.json' --output '/tmp/o.json' 2>&1", "Linux .py command")

-- 9. get_parent_dir & XDG_CONFIG_HOME
assert_eq(mod.get_parent_dir("C:\\ffmpeg.exe"), "C:\\", "Windows drive root preserved")
assert_eq(mod.get_parent_dir("C:\\tools\\bin\\ffmpeg.exe"), "C:\\tools\\bin", "Windows parent dir")
assert_eq(mod.get_parent_dir("/ffmpeg"), "/", "Unix root preserved")
assert_eq(mod.get_parent_dir("/usr/local/bin/ffmpeg"), "/usr/local/bin", "Unix parent dir")
assert_eq(mod.get_parent_dir("ffmpeg"), "", "Bare filename yields empty parent dir")

local xdg_cfg = mod.get_config_dir(false, function(k)
  if k == "XDG_CONFIG_HOME" then return "/tmp/xdg_home" end
  return "/home/subber"
end)
assert_eq(xdg_cfg, "/tmp/xdg_home/aegisub/config", "XDG_CONFIG_HOME honored on Linux")

-- 10. Namespaced config save preserves unrelated sibling keys
local ns_cfg_path = "/tmp/test_aegisub_attack_kfx_cfg/ns/aegisub-attack-kfx.json"
os.execute("mkdir -p /tmp/test_aegisub_attack_kfx_cfg/ns")
local f_seed = io.open(ns_cfg_path, "wb")
f_seed:write('{"other_plugin":{"flag":true},"attack_kfx":{"api_key":"old"}}')
f_seed:close()
mod.save_config({ ffmpeg_path = "/custom/bin/ffmpeg", api_key = "new-key" }, ns_cfg_path)
local f_read = io.open(ns_cfg_path, "rb")
local raw_ns = f_read:read("*a")
f_read:close()
local parsed_ns, ns_err = mod.json_decode(raw_ns)
assert_true(ns_err == nil, "Namespaced JSON decodes cleanly")
assert_eq(parsed_ns.other_plugin.flag, true, "Unrelated sibling top-level key preserved")
assert_eq(parsed_ns.attack_kfx.api_key, "new-key", "Namespaced key updated")
assert_eq(parsed_ns.attack_kfx.ffmpeg_path, "/custom/bin/ffmpeg", "Namespaced ffmpeg_path saved")
local reloaded_ns = mod.load_config(ns_cfg_path)
assert_eq(reloaded_ns.ffmpeg_path, "/custom/bin/ffmpeg", "load_config reads namespaced ffmpeg_path")
os.remove(ns_cfg_path)

-- 11. browse_ffmpeg enforces aegisub.dialog.open(msg, dir, file, wildcard, false, true)
local open_calls = {}
aegisub.dialog.open = function(msg, dir, file, wildcard, allow_multiple, must_exist)
  open_calls[#open_calls + 1] = {
    msg = msg, dir = dir, file = file, wildcard = wildcard,
    allow_multiple = allow_multiple, must_exist = must_exist,
  }
  return "/opt/ffmpeg/bin/ffmpeg  "
end
local bcfg = { ffmpeg_path = "/usr/bin/ffmpeg" }
local b_ok = mod.browse_ffmpeg(bcfg, false, ns_cfg_path)
assert_true(b_ok, "browse_ffmpeg returns true when user picks a file")
assert_eq(#open_calls, 1, "dialog.open called once")
assert_eq(type(open_calls[1].msg), "string", "arg1 msg is string")
assert_eq(type(open_calls[1].dir), "string", "arg2 dir is string")
assert_eq(open_calls[1].dir, "/usr/bin", "arg2 dir seeded from existing ffmpeg_path")
assert_eq(type(open_calls[1].file), "string", "arg3 file is string")
assert_eq(type(open_calls[1].wildcard), "string", "arg4 wildcard is string")
assert_eq(open_calls[1].wildcard, "All files (*)|*", "Linux wildcard matches all extensionless files")
assert_eq(open_calls[1].allow_multiple, false, "arg5 allow_multiple is false")
assert_eq(open_calls[1].must_exist, true, "arg6 must_exist is true")
assert_eq(bcfg.ffmpeg_path, "/opt/ffmpeg/bin/ffmpeg", "Picked path trimmed and assigned")

-- Cancel (nil) preserves existing ffmpeg_path
aegisub.dialog.open = function(msg, dir, file, wildcard, allow_multiple, must_exist)
  assert_eq(wildcard, "FFmpeg (ffmpeg.exe)|ffmpeg.exe|Executables (*.exe)|*.exe|All files (*.*)|*.*", "Windows wildcard")
  return nil
end
local c_ok = mod.browse_ffmpeg(bcfg, true, ns_cfg_path)
assert_true(not c_ok, "browse_ffmpeg returns false on cancel")
assert_eq(bcfg.ffmpeg_path, "/opt/ffmpeg/bin/ffmpeg", "Cancel preserves existing ffmpeg_path")
os.remove(ns_cfg_path)

-- 12. Dialog button bar, wide grid spans, re-open pre-fill, and download command builder
local captured_dialogs = {}
local step_idx = 0
aegisub.dialog.open = function()
  return "/picked/ffmpeg"
end
aegisub.dialog.display = function(controls, buttons, btn_ids)
  captured_dialogs[#captured_dialogs + 1] = { controls = controls, buttons = buttons }
  step_idx = step_idx + 1
  if step_idx == 1 then
    return "Browse FFmpeg", { worker_path = "attack_kfx_worker.py", ffmpeg_path = "ffmpeg", api_key = "k" }
  else
    return "Generate KFX", { worker_path = "attack_kfx_worker.py", ffmpeg_path = "/picked/ffmpeg", api_key = "k" }
  end
end
local dcfg = { worker_path = "attack_kfx_worker.py", ffmpeg_path = "ffmpeg", api_key = "" }
local d_ok, d_out = mod.show_config_dialog(dcfg, ns_cfg_path)
assert_true(d_ok, "show_config_dialog returns true on Generate KFX")
assert_eq(#captured_dialogs, 2, "Dialog re-opened after Browse FFmpeg")
assert_eq(d_out.ffmpeg_path, "/picked/ffmpeg", "Updated ffmpeg_path returned")
local btns = table.concat(captured_dialogs[1].buttons, "|")
assert_true(btns:find("Browse Worker", 1, true) ~= nil, "Browse Worker button present")
assert_true(btns:find("Browse FFmpeg", 1, true) ~= nil, "Browse FFmpeg button present")
assert_true(btns:find("Download FFmpeg", 1, true) ~= nil, "Download FFmpeg button present")
local found_prefill = false
local found_wide = false
for _, ctrl in ipairs(captured_dialogs[2].controls) do
  if ctrl.name == "ffmpeg_path" then
    found_prefill = (ctrl.text == "/picked/ffmpeg")
    found_wide = (ctrl.width >= 40)
  end
end
assert_true(found_prefill, "Re-opened dialog pre-fills updated ffmpeg_path")
assert_true(found_wide, "ffmpeg_path edit control uses wide grid span (>= 40)")
os.remove(ns_cfg_path)

local dl_win_cmd = mod.build_download_ffmpeg_command({}, "C:\\kfx\\attack_kfx_worker.exe", "C:\\cfg\\a.json", "C:\\tmp\\o.json", true)
assert_eq(dl_win_cmd, 'cmd /c ""C:\\kfx\\attack_kfx_worker.exe" --download-ffmpeg --config "C:\\cfg\\a.json" --out "C:\\tmp\\o.json" 2>&1"', "Windows exe --download-ffmpeg command")
local dl_lin_cmd = mod.build_download_ffmpeg_command({ python_executable = "python3" }, "/opt/kfx/attack_kfx_worker.py", "/cfg/a.json", "/tmp/o.json", false)
assert_eq(dl_lin_cmd, "'python3' '/opt/kfx/attack_kfx_worker.py' --download-ffmpeg --config '/cfg/a.json' --out '/tmp/o.json' 2>&1", "Linux .py --download-ffmpeg command")

print("ALL LUA TESTS PASSED")

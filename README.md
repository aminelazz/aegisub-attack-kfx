# Aegisub Arabic Attack KFX (`aegisub-attack-kfx`)

Audio-synced anime special move / attack effects (**KFX**) for **Arabic fansubbing** inside Aegisub, powered by the **Gemini Interactions API** (`google-genai >= 3.8.0`), **FFmpeg**, and **Pillow + libraqm (HarfBuzz/FriBidi)** RTL Arabic shaping.

---

## Features

- **100% Arabic Cursive & Ligature Safe**:
  - **Per Whole Word (Default):** Places every complete Arabic word at its exact RTL `(x, y)` coordinate so cursive connections and ligatures remain untouched.
  - **Per Syllable (Clip-Masked RTL):** Keeps the **entire connected Arabic word intact** and applies rectangular RTL sweeps or slanted vector `\clip(...)` masks over each syllable's ZWJ-measured contextual boundary—never splitting letters or breaking mandatory `لا / لأ / لإ / لآ` ligatures or harakat.
- **Audio-Synced Timing (±150 ms Buffer):** Slices the exact audio clip via `ffmpeg`, sends inline mono 16 kHz `.wav` to Gemini (`gemini-helium` default or `gemini-4-neon`), and syncs hits, dramatic pauses, impact shake (at probed video FPS), climax shockwave rings, and procedural `\p1` vector particles (`sparks`, `slashes`, `embers`, `rings`, `orbs`, `shards`).
- **libass Pixel Parity:** Calibrates Pillow + `raqm` RTL shaping against Aegisub's `text_extents()`, with multi-line (`\N`) support across `\an1`–`\an9` and `\pos(x, y)`.
- **Cross-Platform Config Persistence:** Auto-creates and loads/saves `aegisub-attack-kfx.json` (under the `attack_kfx` namespace key) at:
  - **Windows:** `%APPDATA%\aegisub\config\aegisub-attack-kfx.json`
  - **Linux/macOS:** `$XDG_CONFIG_HOME/aegisub/config/aegisub-attack-kfx.json` (or `~/.config/aegisub/config/aegisub-attack-kfx.json`)
- **Built-in FFmpeg Setup:** Includes **Browse FFmpeg** and **Download FFmpeg** buttons to automatically fetch and install static `ffmpeg` + `ffprobe` binaries into `<config_dir>/bin/`.
- **One-Click Iteration:** Tags generated lines with `attack-kfx:<id>` and comments the guide line as `attack-kfx-src:<id>`, paired with a **`Attack KFX / Revert & Clean`** macro to restore the original line instantly.
- **Compatible with Aegisub 3.2.2 & Modern Forks (arch1t3cht 3.4+ / LuaJIT):** Zero external Lua libraries required.

---

## Prerequisites

- **Aegisub** 3.2.2+ (or arch1t3cht fork 3.4+)
- **Python 3.10+** *(only if running from source; not required for Release binaries)*
- **FFmpeg & FFprobe** *(can be downloaded automatically via the **Download FFmpeg** button into `<config_dir>/bin/`)*
- **Pillow with `libraqm` (HarfBuzz + FriBidi)** for Arabic RTL shaping *(bundled in Linux/Windows Release binaries)*
- **Gemini API Key** (from Google AI Studio) — entered in the dialog or set via `GEMINI_API_KEY`

---

## Installation

### Option A: Prebuilt Release (Recommended — No Python Required)

Download the archive for your OS from **GitHub Releases**:
- **Windows:** `aegisub-attack-kfx-vX.X.X-windows.zip` (contains `attack_kfx_worker.exe` + `attack_kfx.lua`)
- **Linux:** `aegisub-attack-kfx-vX.X.X-linux.zip` (contains `attack_kfx_worker` binary + `attack_kfx.lua`)

1. Extract the archive. On Linux, make sure the binary is executable: `chmod +x attack_kfx_worker`.
2. Copy `attack_kfx.lua` into Aegisub's `automation/autoload/` folder.
3. In the Aegisub dialog, click **Browse Worker** and select `attack_kfx_worker.exe` (Windows) or `attack_kfx_worker` (Linux).
4. Click **Download FFmpeg** (or **Browse FFmpeg** if you already have FFmpeg installed).

### Option B: Run from Source (Python `.py`)

`attack_kfx.lua` automatically detects a `.venv` or `venv` folder next to `attack_kfx_worker.py` (falling back to `python` / `python3`).

**Linux / macOS:**
```bash
sudo apt-get install -y ffmpeg libharfbuzz0b libfribidi0 libraqm0   # Ubuntu/Debian
cd /path/to/aegisub-attack-kfx
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Verify `raqm` is enabled:
```bash
python -c "from PIL import features; print('raqm:', features.check('raqm'))"
```

**Windows (PowerShell):**
```powershell
winget install Gyan.FFmpeg
cd C:\path\to\aegisub-attack-kfx
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### Aegisub Autoload Directory

Copy `attack_kfx.lua` into Aegisub's `automation/autoload/` directory:
- **Windows:** `%APPDATA%\Aegisub\automation\autoload\`
- **Linux:** `~/.aegisub/automation/autoload/` (or `~/.config/aegisub/automation/autoload/` depending on your Aegisub build)
- **macOS:** `~/Library/Application Support/Aegisub/automation/autoload/`

Restart Aegisub or click **Automation → Automation... → Rescan Autoload Dir**.

### Publishing a Release (Maintainers)

Push a semantic version tag matching `vX.X.X` or `X.X.X`:

```bash
git tag v1.0.0
git push origin v1.0.0
```

The GitHub Actions workflow (`.github/workflows/release.yml`) strips any leading `v`, builds standalone Windows (`.exe`) and Linux binaries via PyInstaller, packages each with `attack_kfx.lua`, and publishes them under the release title **`Aegisub Arabic Attack KFX v1.0.0`**.

---

## Usage

1. Open your anime video (and audio) + `.ass` subtitle script in Aegisub.
2. Select one or more dialogue lines containing Arabic attack/special move names (transliterated like `كاميهاميها` / `غيتسوغا تينشو` or translated like `نصل البرق القاطع`).
3. Run **Automation → Attack KFX → Generate Effects**.
4. Configure the dialog (settings auto-save on every action button):
   - **Worker (.py / .exe / bin):** Click **Browse Worker** to select `attack_kfx_worker.exe`, `attack_kfx_worker`, or `attack_kfx_worker.py`.
   - **FFmpeg Path:** Click **Download FFmpeg** to install/update `ffmpeg` + `ffprobe` into `<config_dir>/bin/`, or **Browse FFmpeg** to pick an existing binary.
   - **Gemini API Key:** Enter your key, or leave blank to use the `GEMINI_API_KEY` environment variable.
   - **Gemini Model:** `gemini-helium` (fast/default) or `gemini-4-neon` (complex choreography), plus optional custom model override.
   - **Effect Granularity:**
     - `Per Whole Word (Arabic Cursive Safe)` *(default)*
     - `Per Syllable (Clip-Masked RTL)`
   - **Audio Track (opt):** Leave blank for auto/first audio track, or enter a 0-based index for dual-audio MKVs.
   - **Context & Effect Prompt (optional):** Describe element/colors/motion in Arabic or English, e.g.:
     - `هجوم برق خاطف، ألوان زرقاء وبيضاء، اهتزاز قوي عند الكلمة الأخيرة مع شرارات طاقة`
     - `Crimson slash attack, diagonal flash, embers drifting upward on climax`
5. Click **Generate KFX**. Multi-layer ASS lines appear directly above your guide line, and the guide line is commented out.
6. To tweak and re-run, select any line in the generated group and run **Automation → Attack KFX → Revert & Clean**.

---

## CLI Debugging & Offline Testing

`attack_kfx_worker.py` can be tested standalone without live Gemini API calls:

```bash
python3 attack_kfx_worker.py \
  --input request.json \
  --output response.json \
  --mock-response mock_plan.json \
  --debug-boxes
```

- `--mock-response <path>`: runs the full `ffmpeg` + Pillow/`raqm` + ASS synthesis pipeline using a local `ChoreographyPlan` JSON file.
- `--debug-boxes`: emits Layer 5 `\p1` bounding boxes for every word and syllable clip region.

---

## Running Automated Tests

```bash
python3 -m pytest -v tests/test_worker.py
luajit tests/test_attack_kfx.lua
```

---

## Troubleshooting

- **`Pillow does not have 'raqm' layout support enabled`:** Install `libharfbuzz0b libfribidi0 libraqm0` on Linux, or reinstall official Pillow wheels on Windows/macOS (`pip install -U --force-reinstall Pillow`).
- **`ffmpeg was not found on PATH`:** Install FFmpeg and restart Aegisub so it inherits the updated `PATH`.
- **Dual-audio MKV picks the wrong language:** Enter the 0-based audio stream index (e.g., `1`) in **Audio Track (opt)**.
- **Custom Python executable:** Set `"python_executable"` inside `aegisub-attack-kfx.json` to override `.venv` auto-detection.

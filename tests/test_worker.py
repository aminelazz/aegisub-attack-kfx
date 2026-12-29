"""
Comprehensive unit and end-to-end tests for attack_kfx_worker.py.
"""

from __future__ import annotations

import json
import math
import re
import struct
import subprocess
import sys
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

import attack_kfx_worker as worker  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def make_synthetic_wav(path: Path, duration_sec: float = 4.0, sample_rate: int = 16000) -> Path:
    """Create a valid PCM 16-bit mono WAV file with simple tone bursts."""
    n_samples = int(duration_sec * sample_rate)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n_samples):
            t = i / sample_rate
            amp = 0.6 if (0.8 <= t <= 2.4) else 0.05
            sample = int(amp * 32767 * math.sin(2 * math.pi * 440 * t))
            frames.extend(struct.pack("<h", sample))
        wf.writeframes(bytes(frames))
    return path


def make_sample_request(wav_path: Path, **overrides) -> dict:
    base = {
        "media_file": str(wav_path),
        "audio_track": None,
        "start_ms": 1000,
        "end_ms": 2600,
        "padding_ms": 150,
        "raw_text": "نصل البرق القاطع",
        "play_res_x": 1920,
        "play_res_y": 1080,
        "style": {
            "name": "Default",
            "fontname": "DejaVu Sans",
            "fontsize": 72,
            "bold": True,
            "italic": False,
            "scale_x": 100,
            "scale_y": 100,
            "spacing": 0,
            "alignment": 2,
            "margin_l": 40,
            "margin_r": 40,
            "margin_v": 60,
            "outline": 3,
            "shadow": 1.5,
            "primary_color": "&HFFFFFF&",
            "secondary_color": "&H00FFFF&",
            "outline_color": "&H000000&",
            "back_color": "&H000000&",
            "pos_x": 960,
            "pos_y": 900,
        },
        "row_extents": [],
        "granularity": "word",
        "prompt": "هجوم برق خاطف، ألوان زرقاء وبيضاء، اهتزاز قوي عند الكلمة الأخيرة مع شرارات طاقة",
        "model": "gemini-helium",
        "api_key": "",
        "debug_boxes": False,
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# Color & Formatting Tests
# ---------------------------------------------------------------------------


def test_color_sanitization_and_time_formatting():
    assert worker.sanitize_ass_color("#FF8800") == "&H0088FF&"
    assert worker.sanitize_ass_color("#0F0") == "&H00FF00&"
    assert worker.sanitize_ass_color("&H00FFCC33&") == "&HFFCC33&"
    assert worker.sanitize_ass_color("&hffaa11&") == "&HFFAA11&"
    assert worker.sanitize_ass_color("invalid", "&H123456&") == "&H123456&"

    assert worker.format_ass_time(0) == "0:00:00.00"
    assert worker.format_ass_time(1250) == "0:00:01.25"
    assert worker.format_ass_time(3723450) == "1:02:03.45"


def test_granularity_normalization():
    assert worker.normalize_granularity("Per Whole Word (Arabic Cursive Safe)") == "word"
    assert worker.normalize_granularity("Per Syllable (Clip-Masked RTL)") == "syllable"
    assert worker.normalize_granularity("word") == "word"
    assert worker.normalize_granularity("syllable") == "syllable"
    assert worker.normalize_granularity(None) == "word"


# ---------------------------------------------------------------------------
# Arabic Shaping, Ligature & RTL Layout Tests
# ---------------------------------------------------------------------------


def test_rtl_word_ordering_arabic():
    style = worker.StyleInfo(fontname="DejaVu Sans", fontsize=72, alignment=5, pos_x=960, pos_y=540)
    engine = worker.ArabicLayoutEngine(style, 1920, 1080)

    for phrase in ["نصل البرق القاطع", "غيتسوغا تينشو", "الضَّرْبَةُ القَاضِيَةُ"]:
        rows, words = engine.compute_layout(phrase)
        assert len(rows) == 1
        assert len(words) == len(phrase.split())
        # Strict RTL invariant: first logical word must be rightmost
        for i in range(len(words) - 1):
            assert words[i].center_x > words[i + 1].center_x, (
                f"Expected RTL order for '{phrase}': word {i} ({words[i].text}) "
                f"center_x={words[i].center_x} should be > word {i+1} ({words[i+1].text}) "
                f"center_x={words[i+1].center_x}"
            )
            assert words[i].left_x >= words[i + 1].right_x - 2.0


def test_text_extents_calibration():
    style = worker.StyleInfo(fontname="DejaVu Sans", fontsize=72, alignment=5, pos_x=960, pos_y=540)
    engine = worker.ArabicLayoutEngine(style, 1920, 1080)

    phrase = "نصل البرق القاطع"
    raw_rows, _ = engine.compute_layout(phrase)
    target_w = raw_rows[0].width * 1.24
    target_h = raw_rows[0].height * 1.15

    cal_rows, cal_words = engine.compute_layout(
        phrase,
        row_extents=[worker.RowExtent(text=phrase, width=target_w, height=target_h)],
    )
    assert abs(cal_rows[0].width - target_w) < 1.0
    assert abs(cal_rows[0].height - target_h) < 1.0
    assert cal_rows[0].cal_x == pytest.approx(1.24, rel=0.02)
    assert cal_rows[0].cal_y == pytest.approx(1.15, rel=0.02)
    # Words remain strictly RTL after calibration
    assert cal_words[0].center_x > cal_words[1].center_x > cal_words[2].center_x


@pytest.mark.parametrize("an", [1, 2, 5, 8, 9])
def test_multiline_row_stacking_across_alignments(an: int):
    style = worker.StyleInfo(
        fontname="DejaVu Sans",
        fontsize=64,
        alignment=an,
        margin_l=50,
        margin_r=50,
        margin_v=50,
    )
    engine = worker.ArabicLayoutEngine(style, 1920, 1080)
    rows, words = engine.compute_layout("نصل البرق\\Nالقاطع المدمر")
    assert len(rows) == 2
    assert rows[0].center_y < rows[1].center_y
    assert len(words) == 4
    # Within each row, RTL holds
    assert words[0].center_x > words[1].center_x
    assert words[2].center_x > words[3].center_x
    # Row boundaries stay within reasonable canvas area
    for r in rows:
        assert 0 <= r.left_x < r.right_x <= 1920
        assert 0 <= r.top_y < r.bottom_y <= 1080


def test_lam_alef_ligature_and_harakat_protection():
    # Attempt to split right inside the Lam-Alef ligature of "سلام" (between ل and ا)
    word = "سَلامٌ"
    lam_idx = word.index("\u0644")
    alef_idx = word.index("\u0627")
    snapped = worker.snap_arabic_boundary(word, alef_idx)
    # Boundary must NOT land between ل and ا
    assert snapped != alef_idx
    assert snapped > alef_idx or snapped <= lam_idx

    # Combining mark (fatha on س at index 1) must stay attached to س
    assert worker.snap_arabic_boundary(word, 1) >= 2

    # Fallback syllable splitter must keep every character and keep لا intact
    for test_word in ["كاميهاميها", "الظلام", "لا", "القَاضِيَةُ", "سَلامٌ"]:
        syllables = worker.fallback_arabic_syllables(test_word)
        assert "".join(syllables) == test_word
        for s in syllables:
            assert not worker.is_combining_mark(s[0]), f"Orphan harakat at start of syllable '{s}'"
            # Ensure no syllable ends with bare ل when the next starts with alef
        for a, b in zip(syllables[:-1], syllables[1:]):
            a_base = worker.strip_diacritics(a)
            b_base = worker.strip_diacritics(b)
            assert not (a_base.endswith("\u0644") and b_base and b_base[0] in worker.ALEF_LIGATURE_TAILS)


def test_syllable_boxes_monotonic_and_contiguous():
    style = worker.StyleInfo(fontname="DejaVu Sans", fontsize=72, alignment=5, pos_x=960, pos_y=540)
    engine = worker.ArabicLayoutEngine(style, 1920, 1080)
    _, words = engine.compute_layout("كاميهاميها")
    wb = words[0]
    syls = engine.compute_syllable_boxes(wb, ["كا", "مي", "ها", "مي", "ها"])
    assert len(syls) == 5
    # Verify exact contiguous RTL shared edges
    assert syls[0].right_x == pytest.approx(wb.right_x)
    assert syls[-1].left_x == pytest.approx(wb.left_x)
    for i in range(len(syls) - 1):
        assert syls[i].left_x >= syls[i + 1].right_x - 0.01
        assert syls[i].left_x == pytest.approx(syls[i + 1].right_x)
        assert syls[i].center_x >= syls[i + 1].center_x
    # Outer clip pads protect outlines/glows
    assert syls[0].clip_right_x > wb.right_x
    assert syls[-1].clip_left_x < wb.left_x
    assert syls[0].clip_top_y < wb.top_y
    assert syls[0].clip_bottom_y > wb.bottom_y


# ---------------------------------------------------------------------------
# FFmpeg Extraction & Temp Cleanup Test
# ---------------------------------------------------------------------------


def test_ffmpeg_extract_and_temp_cleanup(tmp_path: Path):
    src_wav = make_synthetic_wav(tmp_path / "source.wav", duration_sec=4.0)
    out_wav = tmp_path / "trimmed.wav"
    res = worker.extract_audio_clip(str(src_wav), clip_start_ms=850, clip_duration_ms=1900, output_wav=str(out_wav))
    assert res.is_file()
    with wave.open(str(res), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getframerate() == 16000
        assert wf.getsampwidth() == 2
        dur = wf.getnframes() / wf.getframerate()
        assert 1.85 <= dur <= 1.95


# ---------------------------------------------------------------------------
# End-to-End CLI Tests (Whole Word & Per Syllable + Debug Boxes)
# ---------------------------------------------------------------------------


def test_cli_end_to_end_word_mode(tmp_path: Path):
    src_wav = make_synthetic_wav(tmp_path / "attack.wav", duration_sec=4.0)
    req_path = tmp_path / "req.json"
    resp_path = tmp_path / "resp.json"
    mock_path = tmp_path / "mock.json"

    req_path.write_text(json.dumps(make_sample_request(src_wav, granularity="word"), ensure_ascii=False), encoding="utf-8")
    mock_plan = {
        "mood": "lightning",
        "reveal_style": "progressive",
        "palette": {
            "primary_1c": "#CCEFFF",
            "highlight_2c": "#FFFFFF",
            "glow_3c": "#0099FF",
            "particle_1c": "#66EEFF",
        },
        "particle_style": "sparks",
        "clip_style": "rect_sweep",
        "climax_index": 2,
        "segments": [
            {"text": "نصل", "word_index": 0, "start_offset_ms": 150, "end_offset_ms": 580, "intensity": 0.6, "is_climax": False, "shake_px": 5},
            {"text": "البرق", "word_index": 1, "start_offset_ms": 580, "end_offset_ms": 1080, "intensity": 0.78, "is_climax": False, "shake_px": 8},
            {"text": "القاطع", "word_index": 2, "start_offset_ms": 1080, "end_offset_ms": 1750, "intensity": 1.0, "is_climax": True, "shake_px": 14},
        ],
    }
    mock_path.write_text(json.dumps(mock_plan, ensure_ascii=False), encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "attack_kfx_worker.py"), "--input", str(req_path), "--output", str(resp_path), "--mock-response", str(mock_path)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    data = json.loads(resp_path.read_text(encoding="utf-8"))
    assert data["ok"] is True
    lines = data["lines"]
    assert 20 <= len(lines) <= 180
    layers_present = {e["layer"] for e in lines}
    assert {0, 1, 2, 3, 4}.issubset(layers_present)

    # Verify BGR color sanitization happened (#0099FF -> &HFF9900&)
    assert data["meta"]["palette"]["glow_3c"] == "&HFF9900&"
    # Verify Arabic words remain intact in text events
    joined_text = "\n".join(e["text"] for e in lines)
    assert "نصل" in joined_text and "البرق" in joined_text and "القاطع" in joined_text
    assert "\\p1" in joined_text and "{\\p0}" in joined_text
    # Ensure valid Dialogue lines
    for dl in data["dialogue_lines"]:
        assert dl.startswith("Dialogue: ")


@pytest.mark.parametrize("clip_style", ["rect_sweep", "slanted_flash", "rect_flash"])
def test_cli_end_to_end_syllable_mode_keeps_words_intact(tmp_path: Path, clip_style: str):
    src_wav = make_synthetic_wav(tmp_path / "kame.wav", duration_sec=4.0)
    req_path = tmp_path / "req.json"
    resp_path = tmp_path / "resp.json"
    mock_path = tmp_path / "mock.json"

    req_path.write_text(
        json.dumps(
            make_sample_request(src_wav, raw_text="كاميهاميها", granularity="syllable", debug_boxes=True),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    mock_plan = {
        "mood": "energy",
        "reveal_style": "karaoke_highlight",
        "palette": {
            "primary_1c": "&HFFE0BB&",
            "highlight_2c": "&HFFFFFF&",
            "glow_3c": "&HFF6622&",
            "particle_1c": "&HFFCC55&",
        },
        "particle_style": "orbs",
        "clip_style": clip_style,
        "climax_index": 4,
        "segments": [
            {"text": "كا", "word_index": 0, "start_offset_ms": 150, "end_offset_ms": 420, "intensity": 0.5, "is_climax": False, "shake_px": 0},
            {"text": "مي", "word_index": 0, "start_offset_ms": 420, "end_offset_ms": 680, "intensity": 0.55, "is_climax": False, "shake_px": 0},
            {"text": "ها", "word_index": 0, "start_offset_ms": 680, "end_offset_ms": 960, "intensity": 0.7, "is_climax": False, "shake_px": 0},
            {"text": "مي", "word_index": 0, "start_offset_ms": 960, "end_offset_ms": 1280, "intensity": 0.85, "is_climax": False, "shake_px": 0},
            {"text": "ها", "word_index": 0, "start_offset_ms": 1280, "end_offset_ms": 1750, "intensity": 1.0, "is_climax": True, "shake_px": 10},
        ],
    }
    mock_path.write_text(json.dumps(mock_plan, ensure_ascii=False), encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "attack_kfx_worker.py"), "--input", str(req_path), "--output", str(resp_path), "--mock-response", str(mock_path)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    data = json.loads(resp_path.read_text(encoding="utf-8"))
    assert data["ok"] is True

    # Layer 2 must contain \clip(...) masks AND ONLY the FULL connected Arabic word "كاميهاميها"
    layer2 = [e for e in data["lines"] if e["layer"] == 2]
    assert layer2
    for ev in layer2:
        stripped = re.sub(r"\{[^}]*\}", "", ev["text"])
        assert stripped == "كاميهاميها", f"Arabic word was broken in Layer 2: '{stripped}'"
        assert "\\clip(" in ev["text"]

    # Debug boxes should be on Layer 5
    assert any(e["layer"] == 5 for e in data["lines"])


# ---------------------------------------------------------------------------
# Gemini Interactions API Contract Test (Mocked Client)
# ---------------------------------------------------------------------------


def test_gemini_interactions_api_contract(tmp_path: Path):
    wav_path = make_synthetic_wav(tmp_path / "clip.wav", duration_sec=2.0)
    req = worker.parse_request(make_sample_request(wav_path, api_key="test-key-123"))
    layout = worker.ArabicLayoutEngine(req.style, req.play_res_x, req.play_res_y)
    _, word_boxes = layout.compute_layout(req.raw_text)

    fake_plan = {
        "mood": "lightning",
        "reveal_style": "progressive",
        "palette": {
            "primary_1c": "&HFFF0CC&",
            "highlight_2c": "&HFFFFFF&",
            "glow_3c": "&HFF9900&",
            "particle_1c": "&HFFEE66&",
        },
        "particle_style": "sparks",
        "clip_style": "rect_sweep",
        "climax_index": 2,
        "segments": [
            {"text": "نصل", "word_index": 0, "start_offset_ms": 150, "end_offset_ms": 500, "intensity": 0.6, "is_climax": False, "shake_px": 4},
            {"text": "البرق", "word_index": 1, "start_offset_ms": 500, "end_offset_ms": 950, "intensity": 0.8, "is_climax": False, "shake_px": 7},
            {"text": "القاطع", "word_index": 2, "start_offset_ms": 950, "end_offset_ms": 1650, "intensity": 1.0, "is_climax": True, "shake_px": 12},
        ],
    }

    mock_client = MagicMock()
    mock_client.interactions.create.return_value = SimpleNamespace(
        output_text=json.dumps(fake_plan, ensure_ascii=False)
    )

    with patch("google.genai.Client", return_value=mock_client) as mock_ctor:
        plan = worker.request_choreography_gemini(req, wav_path, word_boxes, 1900, 150)

    mock_ctor.assert_called_once_with(api_key="test-key-123")
    mock_client.interactions.create.assert_called_once()
    kwargs = mock_client.interactions.create.call_args.kwargs
    assert kwargs["model"] == "gemini-helium"
    assert kwargs["store"] is False
    assert isinstance(kwargs["response_format"], dict)
    assert kwargs["response_format"]["type"] == "text"
    assert kwargs["response_format"]["mime_type"] == "application/json"
    assert "schema" in kwargs["response_format"]
    assert "$defs" not in json.dumps(kwargs["response_format"]["schema"])
    assert "temperature" not in kwargs
    assert "top_p" not in kwargs
    assert "top_k" not in kwargs
    assert any(item["type"] == "audio" and item["mime_type"] == "audio/wav" for item in kwargs["input"])
    assert plan.mood == "lightning"
    assert len(plan.segments) == 3


# ---------------------------------------------------------------------------
# Cross-Platform FFmpeg Fetcher & Config Tests (aegisub-ffmpeg-setup)
# ---------------------------------------------------------------------------


def test_select_windows_ffmpeg_asset_prefers_non_v3():
    assets = [
        {"name": "ffmpeg-x86_64-v3-20261201-git.7z", "browser_download_url": "https://example.com/v3.7z"},
        {"name": "ffmpeg-x86_64-20261201-git.7z", "browser_download_url": "https://example.com/std.7z"},
        {"name": "ffmpeg-i686-20261201-git.7z", "browser_download_url": "https://example.com/x86.7z"},
    ]
    picked = worker.select_windows_ffmpeg_asset(assets, "AMD64")
    assert picked["name"] == "ffmpeg-x86_64-20261201-git.7z"

    # Falls back to -v3- only when no standard build exists
    v3_only = [assets[0]]
    picked_v3 = worker.select_windows_ffmpeg_asset(v3_only, "x86_64")
    assert picked_v3["name"] == "ffmpeg-x86_64-v3-20261201-git.7z"

    # 32-bit selects i686
    picked_i686 = worker.select_windows_ffmpeg_asset(assets, "x86")
    assert picked_i686["name"] == "ffmpeg-i686-20261201-git.7z"


def test_select_linux_ffmpeg_asset_prefers_static_gpl_excludes_shared():
    assets = [
        {"name": "ffmpeg-master-latest-linux64-gpl-shared.tar.xz", "browser_download_url": "https://example.com/shared.tar.xz"},
        {"name": "ffmpeg-n7.1-latest-linux64-gpl-shared.tar.xz", "browser_download_url": "https://example.com/n7shared.tar.xz"},
        {"name": "ffmpeg-n7.1-latest-linux64-gpl.tar.xz", "browser_download_url": "https://example.com/n7static.tar.xz"},
        {"name": "ffmpeg-master-latest-linux64-gpl.tar.xz", "browser_download_url": "https://example.com/master.tar.xz"},
        {"name": "ffmpeg-master-latest-linuxarm64-gpl.tar.xz", "browser_download_url": "https://example.com/arm.tar.xz"},
    ]
    assert worker.select_linux_ffmpeg_asset(assets, "x86_64")["name"] == "ffmpeg-master-latest-linux64-gpl.tar.xz"
    assert worker.select_linux_ffmpeg_asset(assets, "aarch64")["name"] == "ffmpeg-master-latest-linuxarm64-gpl.tar.xz"

    # Without master-latest, fallback picks static GPL and excludes shared
    without_master = [a for a in assets if "master-latest" not in a["name"]]
    picked = worker.select_linux_ffmpeg_asset(without_master, "x86_64")
    assert picked["name"] == "ffmpeg-n7.1-latest-linux64-gpl.tar.xz"
    assert "shared" not in picked["name"].lower()

    # Shared-only list must fail
    shared_only = [assets[0], assets[1]]
    with pytest.raises(RuntimeError):
        worker.select_linux_ffmpeg_asset(shared_only, "x86_64")


def test_get_aegisub_config_dir_conventions():
    win_dir = worker.get_aegisub_config_dir(system="Windows", env={"APPDATA": r"C:\Users\Subber\AppData\Roaming"})
    assert str(win_dir).replace("\\", "/") == "C:/Users/Subber/AppData/Roaming/aegisub/config"

    xdg_dir = worker.get_aegisub_config_dir(system="Linux", env={"XDG_CONFIG_HOME": "/tmp/custom_xdg"})
    assert xdg_dir == Path("/tmp/custom_xdg/aegisub/config")

    home_dir = worker.get_aegisub_config_dir(system="Linux", env={})
    assert home_dir == Path.home() / ".config" / "aegisub" / "config"


def test_update_config_ffmpeg_path_preserves_siblings(tmp_path: Path):
    cfg_path = tmp_path / "aegisub-attack-kfx.json"
    cfg_path.write_text(
        json.dumps(
            {
                "other_plugin": {"enabled": True, "theme": "dark"},
                "attack_kfx": {"api_key": "keep-me", "model": "gemini-4-neon"},
            }
        ),
        encoding="utf-8",
    )

    worker.update_config_ffmpeg_path(cfg_path, "/opt/bin/ffmpeg")
    updated = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert updated["other_plugin"] == {"enabled": True, "theme": "dark"}
    assert updated["attack_kfx"]["api_key"] == "keep-me"
    assert updated["attack_kfx"]["model"] == "gemini-4-neon"
    assert updated["attack_kfx"]["ffmpeg_path"] == "/opt/bin/ffmpeg"


def test_download_ffmpeg_updates_only_namespaced_key(tmp_path: Path):
    cfg_path = tmp_path / "aegisub-attack-kfx.json"
    cfg_path.write_text(
        json.dumps(
            {
                "sibling": "untouched",
                "attack_kfx": {"api_key": "secret-123"},
            }
        ),
        encoding="utf-8",
    )
    fake_ffmpeg = tmp_path / "bin" / "ffmpeg"
    fake_ffprobe = tmp_path / "bin" / "ffprobe"
    fake_ffmpeg.parent.mkdir(parents=True, exist_ok=True)
    fake_ffmpeg.write_bytes(b"#!/bin/sh\n")
    fake_ffprobe.write_bytes(b"#!/bin/sh\n")

    with patch.object(worker, "_download_linux_ffmpeg", return_value=(fake_ffmpeg, fake_ffprobe)):
        res = worker.download_ffmpeg(config_path=str(cfg_path), system="Linux")

    assert res["ok"] is True
    assert res["ffmpeg_path"] == str(fake_ffmpeg)
    assert res["ffprobe_path"] == str(fake_ffprobe)

    updated = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert updated["sibling"] == "untouched"
    assert updated["attack_kfx"]["api_key"] == "secret-123"
    assert updated["attack_kfx"]["ffmpeg_path"] == str(fake_ffmpeg)


def test_resolve_ffmpeg_and_ffprobe_lookup_order(tmp_path: Path):
    cfg_dir = tmp_path / "cfg"
    bin_dir = cfg_dir / "bin"
    bin_dir.mkdir(parents=True)
    local_ffmpeg = bin_dir / "ffmpeg"
    local_ffprobe = bin_dir / "ffprobe"
    local_ffmpeg.write_bytes(b"bin")
    local_ffprobe.write_bytes(b"bin")

    explicit_dir = tmp_path / "explicit"
    explicit_dir.mkdir()
    exp_ffmpeg = explicit_dir / "ffmpeg"
    exp_ffprobe = explicit_dir / "ffprobe"
    exp_ffmpeg.write_bytes(b"exp")
    exp_ffprobe.write_bytes(b"exp")

    # 1. Explicit wins over local bin and PATH
    assert worker.resolve_ffmpeg_binary(str(exp_ffmpeg), config_dir=cfg_dir, system="Linux") == str(exp_ffmpeg)
    assert worker.resolve_ffprobe_binary(str(exp_ffmpeg), config_dir=cfg_dir, system="Linux") == str(exp_ffprobe)

    # 2. Local <config_dir>/bin wins when no explicit path
    assert worker.resolve_ffmpeg_binary("", config_dir=cfg_dir, system="Linux") == str(local_ffmpeg)
    assert worker.resolve_ffprobe_binary("", config_dir=cfg_dir, system="Linux") == str(local_ffprobe)

    # 3. Missing explicit and local falls back to system PATH
    empty_cfg = tmp_path / "empty_cfg"
    with patch("shutil.which", side_effect=lambda name: "/usr/bin/" + name if name in ("ffmpeg", "ffprobe") else None):
        assert worker.resolve_ffmpeg_binary("/does/not/exist/ffmpeg", config_dir=empty_cfg, system="Linux") == "/usr/bin/ffmpeg"
        assert worker.resolve_ffprobe_binary("/does/not/exist/ffmpeg", config_dir=empty_cfg, system="Linux") == "/usr/bin/ffprobe"


def test_build_ssl_context_fallback_when_default_missing(tmp_path: Path):
    fake_ca = tmp_path / "ca.pem"
    fake_ca.write_text("dummy", encoding="utf-8")
    fake_paths = SimpleNamespace(cafile="/nonexistent/ca.pem", capath="/nonexistent/capath")
    with (
        patch("ssl.get_default_verify_paths", return_value=fake_paths),
        patch("ssl.create_default_context") as mock_ctx,
    ):
        worker.build_ssl_context(ca_candidates=("/nope/1.pem", str(fake_ca)))
        mock_ctx.assert_called_once_with(cafile=str(fake_ca))


def test_cli_download_ffmpeg_flag(tmp_path: Path):
    cfg_path = tmp_path / "aegisub-attack-kfx.json"
    out_path = tmp_path / "out.json"
    fake_bin = tmp_path / "bin" / "ffmpeg"
    fake_bin.parent.mkdir(parents=True)
    fake_bin.write_bytes(b"bin")

    with patch.object(worker, "_download_linux_ffmpeg", return_value=(fake_bin, None)):
        rc = worker.main(["--download-ffmpeg", "--config", str(cfg_path), "--out", str(out_path)])

    assert rc == 0
    out = json.loads(out_path.read_text(encoding="utf-8"))
    assert out["ok"] is True
    assert out["ffmpeg_path"] == str(fake_bin)


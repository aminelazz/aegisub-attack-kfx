#!/usr/bin/env python3
"""
attack_kfx_worker.py — Arabic Anime Attack KFX Worker for Aegisub.

Slices the exact audio segment of a subtitle line (±150ms buffer) with ffmpeg,
shapes Arabic RTL text with Pillow + libraqm/HarfBuzz (calibrated to Aegisub
text_extents), queries the Gemini Interactions API (google-genai >= 3.8.0) for
audio-synced choreography, and compiles multi-layer ASS special effects with
intact Arabic cursive ligatures and procedural \\p1 vector particles.
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import platform
import random
import re
import shutil
import ssl
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Optional

from PIL import ImageFont, features as pil_features
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Constants & Arabic Unicode Joining Tables
# ---------------------------------------------------------------------------

CONFIG_NAMESPACE = "attack_kfx"
DEFAULT_MODEL = "gemini-helium"
DEFAULT_FPS = 24000.0 / 1001.0  # 23.976 fps
DEFAULT_PADDING_MS = 150

WINDOWS_FFMPEG_API = "https://api.github.com/repos/shinchiro/mpv-winbuild-cmake/releases/latest"
LINUX_FFMPEG_API = "https://api.github.com/repos/BtbN/FFmpeg-Builds/releases/latest"
MACOS_FFMPEG_URL = "https://evermeet.cx/ffmpeg/getrelease/zip"
MACOS_FFPROBE_URL = "https://evermeet.cx/ffmpeg/getrelease/ffprobe/zip"
SEVEN_ZIP_URL = "https://www.7-zip.org/a/7zr.exe"

SSL_CA_CANDIDATES = (
    "/etc/ssl/certs/ca-certificates.crt",
    "/etc/pki/tls/certs/ca-bundle.crt",
    "/etc/ssl/ca-bundle.pem",
    "/etc/ssl/cert.pem",
)

# Arabic combining diacritics (harakat, shadda, sukun, tanwin, superscript alef, etc.)
ARABIC_COMBINING_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]")

# Right-joining-only Arabic letters (connect to preceding letter, NOT following letter)
RIGHT_JOINING_ONLY = frozenset(
    "\u0622\u0623\u0624\u0625\u0627\u0629\u062F\u0630\u0631\u0632\u0648\u0649\u0671"
    "\u0672\u0673\u0675\u0688\u0689\u068A\u068B\u068C\u068D\u068E\u068F\u0690"
    "\u0691\u0692\u0693\u0694\u0695\u0696\u0697\u0698\u0699\u06C0\u06C3\u06C4"
    "\u06C5\u06C6\u06C7\u06C8\u06C9\u06CA\u06CB\u06CD\u06CF\u06D2\u06D3\u06D5"
)

# Alef variants that form the mandatory Lam-Alef ligature (لا، لأ، لإ، لآ)
ALEF_LIGATURE_TAILS = frozenset("\u0622\u0623\u0625\u0627\u0671")

# Long vowels / common syllable-ending letters used by fallback splitter
ARABIC_LONG_VOWELS = frozenset("\u0627\u0648\u064A\u0649\u0622\u0623\u0625")

ZWJ = "\u200D"

MOOD_TYPES = (
    "lightning",
    "fire",
    "ice",
    "wind",
    "water",
    "dark",
    "holy",
    "slash",
    "impact",
    "energy",
)

REVEAL_TYPES = ("progressive", "karaoke_highlight", "flash_all")
PARTICLE_TYPES = ("sparks", "slashes", "embers", "rings", "orbs", "shards")
CLIP_TYPES = ("rect_sweep", "slanted_flash", "rect_flash")

# Default fallback palettes in ASS &HBBGGRR& (Blue-Green-Red!) format
MOOD_PALETTES: dict[str, dict[str, str]] = {
    "lightning": {
        "primary_1c": "&HFFF0CC&",
        "highlight_2c": "&HFFFFFF&",
        "glow_3c": "&HFF9900&",
        "particle_1c": "&HFFEE66&",
    },
    "fire": {
        "primary_1c": "&H66CCFF&",
        "highlight_2c": "&HFFFFFF&",
        "glow_3c": "&H1155FF&",
        "particle_1c": "&H2299FF&",
    },
    "ice": {
        "primary_1c": "&HFFEECC&",
        "highlight_2c": "&HFFFFFF&",
        "glow_3c": "&HFFAA33&",
        "particle_1c": "&HFFDD88&",
    },
    "wind": {
        "primary_1c": "&HDDFFEE&",
        "highlight_2c": "&HFFFFFF&",
        "glow_3c": "&H88CC33&",
        "particle_1c": "&HAAEE77&",
    },
    "water": {
        "primary_1c": "&HFFE8B0&",
        "highlight_2c": "&HFFFFFF&",
        "glow_3c": "&HDD7700&",
        "particle_1c": "&HFFBB44&",
    },
    "dark": {
        "primary_1c": "&HEEC0EE&",
        "highlight_2c": "&HFFFFFF&",
        "glow_3c": "&H9900AA&",
        "particle_1c": "&HCC44DD&",
    },
    "holy": {
        "primary_1c": "&HBBFFFF&",
        "highlight_2c": "&HFFFFFF&",
        "glow_3c": "&H33CCFF&",
        "particle_1c": "&H88EEFF&",
    },
    "slash": {
        "primary_1c": "&HF0F0FF&",
        "highlight_2c": "&HFFFFFF&",
        "glow_3c": "&H3333FF&",
        "particle_1c": "&H99AAFF&",
    },
    "impact": {
        "primary_1c": "&HAAEEFF&",
        "highlight_2c": "&HFFFFFF&",
        "glow_3c": "&H0066FF&",
        "particle_1c": "&H44BBFF&",
    },
    "energy": {
        "primary_1c": "&HFFE0BB&",
        "highlight_2c": "&HFFFFFF&",
        "glow_3c": "&HFF6622&",
        "particle_1c": "&HFFCC55&",
    },
}

ARABIC_FALLBACK_FONTS = [
    "Noto Naskh Arabic",
    "Noto Sans Arabic",
    "Cairo",
    "Amiri",
    "Tajawal",
    "Tahoma",
    "Arial",
    "DejaVu Sans",
    "FreeSerif",
]


# ---------------------------------------------------------------------------
# Pydantic Models & Gemini JSON Schema
# ---------------------------------------------------------------------------


class PaletteModel(BaseModel):
    primary_1c: str = Field(description="Primary fill color in ASS &HBBGGRR& format")
    highlight_2c: str = Field(description="Peak impact/flash color in ASS &HBBGGRR& format")
    glow_3c: str = Field(description="Glow/outline aura color in ASS &HBBGGRR& format")
    particle_1c: str = Field(description="Vector particle fill color in ASS &HBBGGRR& format")


class SegmentModel(BaseModel):
    text: str = Field(description="Exact Arabic word or syllable text from the input line")
    word_index: int = Field(description="0-based RTL index of the parent Arabic word")
    start_offset_ms: int = Field(description="Start offset in ms relative to start of trimmed audio clip")
    end_offset_ms: int = Field(description="End offset in ms relative to start of trimmed audio clip")
    intensity: float = Field(description="Vocal/impact intensity from 0.0 to 1.0")
    is_climax: bool = Field(description="True if this segment is the peak shout/climax")
    shake_px: int = Field(description="Peak pixel shake amplitude (0 to 18)")


class ChoreographyPlan(BaseModel):
    mood: Literal[
        "lightning",
        "fire",
        "ice",
        "wind",
        "water",
        "dark",
        "holy",
        "slash",
        "impact",
        "energy",
    ]
    reveal_style: Literal["progressive", "karaoke_highlight", "flash_all"]
    palette: PaletteModel
    particle_style: Literal["sparks", "slashes", "embers", "rings", "orbs", "shards"]
    clip_style: Literal["rect_sweep", "slanted_flash", "rect_flash"]
    climax_index: int
    segments: list[SegmentModel]


def build_gemini_json_schema() -> dict[str, Any]:
    """Return a clean, fully inlined JSON Schema accepted by the Gemini Interactions API."""
    return {
        "type": "object",
        "properties": {
            "mood": {
                "type": "string",
                "enum": list(MOOD_TYPES),
                "description": "Elemental or visual tone inferred from prompt and vocal delivery.",
            },
            "reveal_style": {
                "type": "string",
                "enum": list(REVEAL_TYPES),
                "description": (
                    "progressive reveals each word/syllable as shouted; "
                    "karaoke_highlight keeps full text visible and lights each hit; "
                    "flash_all slams the full attack text together then highlights hits."
                ),
            },
            "palette": {
                "type": "object",
                "properties": {
                    "primary_1c": {
                        "type": "string",
                        "description": "ASS BGR color &HBBGGRR& for main text.",
                    },
                    "highlight_2c": {
                        "type": "string",
                        "description": "ASS BGR color &HBBGGRR& for peak flash/hit.",
                    },
                    "glow_3c": {
                        "type": "string",
                        "description": "ASS BGR color &HBBGGRR& for aura/glow outline.",
                    },
                    "particle_1c": {
                        "type": "string",
                        "description": "ASS BGR color &HBBGGRR& for \\p1 particles.",
                    },
                },
                "required": ["primary_1c", "highlight_2c", "glow_3c", "particle_1c"],
            },
            "particle_style": {
                "type": "string",
                "enum": list(PARTICLE_TYPES),
                "description": "Procedural ASS \\p1 vector particle shape family.",
            },
            "clip_style": {
                "type": "string",
                "enum": list(CLIP_TYPES),
                "description": "Mask transition style for Per Syllable mode.",
            },
            "climax_index": {
                "type": "integer",
                "description": "0-based index into segments identifying the strongest shout/climax.",
            },
            "segments": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "text": {
                            "type": "string",
                            "description": "Exact Arabic word (word mode) or syllable slice (syllable mode).",
                        },
                        "word_index": {
                            "type": "integer",
                            "description": "0-based RTL index of the parent word from the numbered word list.",
                        },
                        "start_offset_ms": {
                            "type": "integer",
                            "description": "Start time in milliseconds from the start of the audio clip (0).",
                        },
                        "end_offset_ms": {
                            "type": "integer",
                            "description": "End time in milliseconds from the start of the audio clip.",
                        },
                        "intensity": {
                            "type": "number",
                            "description": "Normalized energy from 0.0 (soft) to 1.0 (full shout climax).",
                        },
                        "is_climax": {
                            "type": "boolean",
                            "description": "True for the peak impact shout segment(s).",
                        },
                        "shake_px": {
                            "type": "integer",
                            "description": "Impact shake amplitude in pixels (0 for calm, 4-16 for heavy shout).",
                        },
                    },
                    "required": [
                        "text",
                        "word_index",
                        "start_offset_ms",
                        "end_offset_ms",
                        "intensity",
                        "is_climax",
                        "shake_px",
                    ],
                },
            },
        },
        "required": [
            "mood",
            "reveal_style",
            "palette",
            "particle_style",
            "clip_style",
            "climax_index",
            "segments",
        ],
    }


# ---------------------------------------------------------------------------
# Internal Layout & Timing Dataclasses
# ---------------------------------------------------------------------------


@dataclass
class StyleInfo:
    name: str = "Default"
    fontname: str = "Noto Sans Arabic"
    fontsize: float = 64.0
    bold: bool = False
    italic: bool = False
    scale_x: float = 100.0
    scale_y: float = 100.0
    spacing: float = 0.0
    alignment: int = 2
    margin_l: float = 40.0
    margin_r: float = 40.0
    margin_v: float = 40.0
    outline: float = 3.0
    shadow: float = 1.5
    primary_color: str = "&HFFFFFF&"
    secondary_color: str = "&H00FFFF&"
    outline_color: str = "&H000000&"
    back_color: str = "&H000000&"
    pos_x: Optional[float] = None
    pos_y: Optional[float] = None
    font_path: Optional[str] = None


@dataclass
class RowExtent:
    text: str
    width: float = 0.0
    height: float = 0.0
    descent: float = 0.0
    ext_lead: float = 0.0


@dataclass
class RowBox:
    row_index: int
    text: str
    left_x: float
    top_y: float
    right_x: float
    bottom_y: float
    width: float
    height: float
    center_x: float
    center_y: float
    eff_scale_x: float
    eff_scale_y: float
    cal_x: float = 1.0
    cal_y: float = 1.0


@dataclass
class WordBox:
    word_index: int
    row_index: int
    text: str
    char_start: int
    char_end: int
    left_x: float
    right_x: float
    top_y: float
    bottom_y: float
    width: float
    height: float
    center_x: float
    center_y: float
    row_text: str
    row_left_x: float
    row_right_x: float
    row_center_x: float
    row_center_y: float
    eff_scale_x: float
    eff_scale_y: float


@dataclass
class SyllableBox:
    word_index: int
    syllable_index: int
    text: str
    parent_word: str
    char_start: int
    char_end: int
    left_x: float
    right_x: float
    top_y: float
    bottom_y: float
    clip_left_x: float
    clip_right_x: float
    clip_top_y: float
    clip_bottom_y: float
    center_x: float
    center_y: float
    word_center_x: float
    word_center_y: float


@dataclass
class TimedSegment:
    segment_index: int
    word_box: WordBox
    text: str
    start_ms: int
    end_ms: int
    intensity: float
    is_climax: bool
    shake_px: int
    syllable_box: Optional[SyllableBox] = None


@dataclass
class WorkerRequest:
    media_file: str
    audio_track: Optional[int]
    start_ms: int
    end_ms: int
    padding_ms: int
    raw_text: str
    play_res_x: int
    play_res_y: int
    style: StyleInfo
    row_extents: list[RowExtent]
    granularity: Literal["word", "syllable"]
    prompt: str
    model: str
    api_key: str
    ffmpeg_path: str = ""
    debug_boxes: bool = False
    fps_override: Optional[float] = None


# ---------------------------------------------------------------------------
# General Helpers
# ---------------------------------------------------------------------------


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def normalize_granularity(value: Optional[str]) -> Literal["word", "syllable"]:
    if not value:
        return "word"
    low = value.strip().lower()
    if "syllable" in low or "clip" in low or low in ("syl", "s"):
        return "syllable"
    return "word"


def normalize_row_breaks(raw_text: str) -> list[str]:
    text = raw_text.replace("\\n", "\\N").replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\n", "\\N")
    rows = [r.strip() for r in text.split("\\N")]
    rows = [r for r in rows if r]
    return rows if rows else [raw_text.strip()]


def sanitize_ass_color(value: Optional[str], fallback: str = "&HFFFFFF&") -> str:
    """Normalize ASS color (&HBBGGRR& / &HAABBGGRR) or hex (#RRGGBB) to &HBBGGRR&."""
    if not value or not isinstance(value, str):
        return fallback
    s = value.strip()
    # Hex #RRGGBB or #RGB -> &HBBGGRR&
    m_hex = re.fullmatch(r"#?([0-9A-Fa-f]{6})", s)
    if m_hex:
        rgb = m_hex.group(1).upper()
        rr, gg, bb = rgb[0:2], rgb[2:4], rgb[4:6]
        return f"&H{bb}{gg}{rr}&"
    m_hex3 = re.fullmatch(r"#([0-9A-Fa-f]{3})", s)
    if m_hex3:
        h = m_hex3.group(1).upper()
        rr, gg, bb = h[0] * 2, h[1] * 2, h[2] * 2
        return f"&H{bb}{gg}{rr}&"
    # ASS &HBBGGRR& or &HAABBGGRR&
    m_ass6 = re.fullmatch(r"&[Hh]([0-9A-Fa-f]{6})&?", s)
    if m_ass6:
        return f"&H{m_ass6.group(1).upper()}&"
    m_ass8 = re.fullmatch(r"&[Hh][0-9A-Fa-f]{2}([0-9A-Fa-f]{6})&?", s)
    if m_ass8:
        return f"&H{m_ass8.group(1).upper()}&"
    return fallback


def format_ass_time(ms: int) -> str:
    """Format integer milliseconds as H:MM:SS.cc (centiseconds)."""
    clamped = max(0, int(round(ms)))
    total_cs = clamped // 10
    cs = total_cs % 100
    total_sec = total_cs // 100
    sec = total_sec % 60
    total_min = total_sec // 60
    minute = total_min % 60
    hour = total_min // 60
    return f"{hour}:{minute:02d}:{sec:02d}.{cs:02d}"


def format_dialogue_line(
    layer: int, start_ms: int, end_ms: int, style: str, text: str, effect: str = "attack-kfx"
) -> str:
    return (
        f"Dialogue: {layer},{format_ass_time(start_ms)},{format_ass_time(end_ms)},"
        f"{style},,0,0,0,{effect},{text}"
    )


def strip_diacritics(s: str) -> str:
    return ARABIC_COMBINING_RE.sub("", s)


def is_combining_mark(ch: str) -> bool:
    return bool(ARABIC_COMBINING_RE.fullmatch(ch))


def is_arabic_letter(ch: str) -> bool:
    code = ord(ch)
    return (0x0620 <= code <= 0x064A) or (0x066E <= code <= 0x06D5)


def is_right_joining_only(ch: str) -> bool:
    return ch in RIGHT_JOINING_ONLY


def is_dual_joining(ch: str) -> bool:
    if ch == "\u0640":  # Tatweel
        return True
    return is_arabic_letter(ch) and not is_right_joining_only(ch)


def fmt_num(val: float, decimals: int = 1) -> str:
    if decimals <= 0:
        return str(int(round(val)))
    text = f"{val:.{decimals}f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def parse_request(data: dict[str, Any]) -> WorkerRequest:
    style_raw = data.get("style") or {}
    style = StyleInfo(
        name=str(style_raw.get("name") or "Default"),
        fontname=str(style_raw.get("fontname") or "Noto Sans Arabic"),
        fontsize=float(style_raw.get("fontsize") or 64.0),
        bold=bool(style_raw.get("bold", False)),
        italic=bool(style_raw.get("italic", False)),
        scale_x=float(style_raw.get("scale_x") or 100.0),
        scale_y=float(style_raw.get("scale_y") or 100.0),
        spacing=float(style_raw.get("spacing") or 0.0),
        alignment=int(style_raw.get("alignment") or 2),
        margin_l=float(style_raw.get("margin_l") or 40.0),
        margin_r=float(style_raw.get("margin_r") or 40.0),
        margin_v=float(style_raw.get("margin_v") or 40.0),
        outline=float(style_raw.get("outline") if style_raw.get("outline") is not None else 3.0),
        shadow=float(style_raw.get("shadow") if style_raw.get("shadow") is not None else 1.5),
        primary_color=sanitize_ass_color(style_raw.get("primary_color"), "&HFFFFFF&"),
        secondary_color=sanitize_ass_color(style_raw.get("secondary_color"), "&H00FFFF&"),
        outline_color=sanitize_ass_color(style_raw.get("outline_color"), "&H000000&"),
        back_color=sanitize_ass_color(style_raw.get("back_color"), "&H000000&"),
        pos_x=float(style_raw["pos_x"]) if style_raw.get("pos_x") is not None else None,
        pos_y=float(style_raw["pos_y"]) if style_raw.get("pos_y") is not None else None,
        font_path=str(style_raw["font_path"]) if style_raw.get("font_path") else None,
    )

    row_extents: list[RowExtent] = []
    for item in data.get("row_extents") or []:
        if isinstance(item, dict):
            row_extents.append(
                RowExtent(
                    text=str(item.get("text") or ""),
                    width=float(item.get("width") or 0.0),
                    height=float(item.get("height") or 0.0),
                    descent=float(item.get("descent") or 0.0),
                    ext_lead=float(item.get("ext_lead") or 0.0),
                )
            )

    audio_track_raw = data.get("audio_track")
    audio_track: Optional[int] = None
    if audio_track_raw is not None and str(audio_track_raw).strip() != "":
        audio_track = int(audio_track_raw)

    padding_ms = int(data.get("padding_ms") if data.get("padding_ms") is not None else DEFAULT_PADDING_MS)
    padding_ms = max(0, min(padding_ms, 2000))

    raw_model = str(data.get("model") or DEFAULT_MODEL).strip() or DEFAULT_MODEL

    return WorkerRequest(
        media_file=str(data.get("media_file") or ""),
        audio_track=audio_track,
        start_ms=int(data.get("start_ms") or 0),
        end_ms=int(data.get("end_ms") or 2000),
        padding_ms=padding_ms,
        raw_text=str(data.get("raw_text") or "").strip(),
        play_res_x=max(64, int(data.get("play_res_x") or 1920)),
        play_res_y=max(64, int(data.get("play_res_y") or 1080)),
        style=style,
        row_extents=row_extents,
        granularity=normalize_granularity(data.get("granularity")),
        prompt=str(data.get("prompt") or "").strip(),
        model=raw_model,
        api_key=str(data.get("api_key") or "").strip(),
        ffmpeg_path=str(data.get("ffmpeg_path") or "").strip(),
        debug_boxes=bool(data.get("debug_boxes", False)),
        fps_override=float(data["fps"]) if data.get("fps") else None,
    )


# ---------------------------------------------------------------------------
# Cross-Platform Config Dir & Zero-Dependency FFmpeg / FFprobe Fetcher
# ---------------------------------------------------------------------------


def get_aegisub_config_dir(
    system: Optional[str] = None, env: Optional[dict[str, str]] = None
) -> Path:
    """Resolve Aegisub's config directory matching the Lua macro conventions."""
    sys_name = (system or platform.system() or "").lower()
    environ = env if env is not None else os.environ
    if sys_name == "windows":
        appdata = (environ.get("APPDATA") or "").strip()
        if appdata:
            return Path(appdata) / "aegisub" / "config"
        return Path.home() / "AppData" / "Roaming" / "aegisub" / "config"
    xdg = (environ.get("XDG_CONFIG_HOME") or "").strip()
    if xdg:
        return Path(xdg) / "aegisub" / "config"
    return Path.home() / ".config" / "aegisub" / "config"


def get_ffmpeg_bin_dir(config_dir: Optional[Path] = None) -> Path:
    return (config_dir or get_aegisub_config_dir()) / "bin"


def build_ssl_context(ca_candidates: tuple[str, ...] = SSL_CA_CANDIDATES) -> ssl.SSLContext:
    """Create an SSLContext with system CA bundle fallback for frozen Linux binaries."""
    paths = ssl.get_default_verify_paths()
    if (paths.cafile and os.path.isfile(paths.cafile)) or (
        paths.capath and os.path.isdir(paths.capath)
    ):
        return ssl.create_default_context()
    for candidate in ca_candidates:
        if os.path.isfile(candidate):
            return ssl.create_default_context(cafile=candidate)
    return ssl.create_default_context()


def _http_get_json(url: str, ctx: ssl.SSLContext) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "aegisub-attack-kfx/1.0",
            "Accept": "application/vnd.github+json",
        },
    )
    with urllib.request.urlopen(req, context=ctx, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _http_download(url: str, dest: Path, ctx: ssl.SSLContext) -> Path:
    req = urllib.request.Request(url, headers={"User-Agent": "aegisub-attack-kfx/1.0"})
    dest.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(req, context=ctx, timeout=300) as resp, open(dest, "wb") as out:
        shutil.copyfileobj(resp, out)
    return dest


def select_windows_ffmpeg_asset(assets: list[dict[str, Any]], machine: str) -> dict[str, Any]:
    """
    Pick Windows FFmpeg .7z asset from shinchiro/mpv-winbuild-cmake.
    Checks ffmpeg-x86_64-v3- into fallback_matches BEFORE ffmpeg-{arch}-
    so standard non-AVX2 builds are preferred.
    """
    m = (machine or "").lower()
    arch = "x86_64" if m in ("amd64", "x86_64", "arm64") else "i686"
    exact_matches: list[dict[str, Any]] = []
    fallback_matches: list[dict[str, Any]] = []
    for asset in assets:
        name = str(asset.get("name") or "")
        if not name.endswith(".7z"):
            continue
        if arch == "x86_64" and name.startswith("ffmpeg-x86_64-v3-"):
            fallback_matches.append(asset)
        elif name.startswith(f"ffmpeg-{arch}-"):
            exact_matches.append(asset)
    if exact_matches:
        return exact_matches[0]
    if fallback_matches:
        return fallback_matches[0]
    raise RuntimeError(
        f"No matching Windows FFmpeg .7z asset found for architecture '{arch}'."
    )


def select_linux_ffmpeg_asset(assets: list[dict[str, Any]], machine: str) -> dict[str, Any]:
    """
    Pick static Linux GPL .tar.xz asset from BtbN/FFmpeg-Builds.
    Prefers ffmpeg-master-latest-{arch}-gpl.tar.xz and excludes 'shared' builds.
    """
    m = (machine or "").lower()
    arch = "linuxarm64" if m in ("aarch64", "arm64") else "linux64"
    preferred = f"ffmpeg-master-latest-{arch}-gpl.tar.xz"
    fallbacks: list[dict[str, Any]] = []
    for asset in assets:
        name = str(asset.get("name") or "")
        if name == preferred:
            return asset
        low = name.lower()
        if f"{arch}-gpl.tar.xz" in low and "shared" not in low:
            fallbacks.append(asset)
    if fallbacks:
        return fallbacks[0]
    raise RuntimeError(
        f"No matching static Linux FFmpeg .tar.xz asset found for architecture '{arch}'."
    )


def _resolve_or_download_7z(dest_dir: Path, ctx: ssl.SSLContext) -> str:
    found = shutil.which("7z.exe") or shutil.which("7z")
    if found:
        return found
    for candidate in (
        r"C:\Program Files\7-Zip\7z.exe",
        r"C:\Program Files (x86)\7-Zip\7z.exe",
    ):
        if os.path.isfile(candidate):
            return candidate
    seven_z_path = dest_dir / "7z" / "7zr.exe"
    if not seven_z_path.is_file():
        _http_download(SEVEN_ZIP_URL, seven_z_path, ctx)
    return str(seven_z_path)


def _download_windows_ffmpeg(
    dest_dir: Path, ctx: ssl.SSLContext, machine: Optional[str] = None
) -> tuple[Path, Optional[Path]]:
    release = _http_get_json(WINDOWS_FFMPEG_API, ctx)
    asset = select_windows_ffmpeg_asset(release.get("assets") or [], machine or platform.machine())
    url = str(asset.get("browser_download_url") or "")
    if not url:
        raise RuntimeError("Selected Windows FFmpeg asset is missing browser_download_url.")

    dest_dir.mkdir(parents=True, exist_ok=True)
    archive_path = dest_dir / str(asset.get("name") or "ffmpeg.7z")
    try:
        _http_download(url, archive_path, ctx)
        seven_z = _resolve_or_download_7z(dest_dir, ctx)
        cmd = [seven_z, "e", "-y", str(archive_path), f"-o{dest_dir}", "ffmpeg.exe", "ffprobe.exe", "-r"]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(f"7-Zip failed to extract FFmpeg: {err}")
    finally:
        if archive_path.exists():
            try:
                archive_path.unlink()
            except OSError:
                pass

    ffmpeg_exe = dest_dir / "ffmpeg.exe"
    if not ffmpeg_exe.is_file():
        raise RuntimeError("Extracted Windows archive did not contain ffmpeg.exe.")
    ffprobe_exe = dest_dir / "ffprobe.exe"
    return ffmpeg_exe, (ffprobe_exe if ffprobe_exe.is_file() else None)


def _download_linux_ffmpeg(
    dest_dir: Path, ctx: ssl.SSLContext, machine: Optional[str] = None
) -> tuple[Path, Optional[Path]]:
    release = _http_get_json(LINUX_FFMPEG_API, ctx)
    asset = select_linux_ffmpeg_asset(release.get("assets") or [], machine or platform.machine())
    url = str(asset.get("browser_download_url") or "")
    if not url:
        raise RuntimeError("Selected Linux FFmpeg asset is missing browser_download_url.")

    dest_dir.mkdir(parents=True, exist_ok=True)
    archive_path = dest_dir / str(asset.get("name") or "ffmpeg.tar.xz")
    ffmpeg_out = dest_dir / "ffmpeg"
    ffprobe_out = dest_dir / "ffprobe"
    try:
        _http_download(url, archive_path, ctx)
        extracted_ffmpeg = False
        extracted_ffprobe = False
        with tarfile.open(archive_path, mode="r:xz") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                norm_name = member.name.replace("\\", "/")
                if norm_name.endswith("/bin/ffmpeg"):
                    src = tf.extractfile(member)
                    if src is not None:
                        with src, open(ffmpeg_out, "wb") as out:
                            shutil.copyfileobj(src, out)
                        os.chmod(ffmpeg_out, 0o755)
                        extracted_ffmpeg = True
                elif norm_name.endswith("/bin/ffprobe"):
                    src = tf.extractfile(member)
                    if src is not None:
                        with src, open(ffprobe_out, "wb") as out:
                            shutil.copyfileobj(src, out)
                        os.chmod(ffprobe_out, 0o755)
                        extracted_ffprobe = True
        if not extracted_ffmpeg:
            raise RuntimeError("Extracted Linux archive did not contain bin/ffmpeg.")
    finally:
        if archive_path.exists():
            try:
                archive_path.unlink()
            except OSError:
                pass

    return ffmpeg_out, (ffprobe_out if extracted_ffprobe and ffprobe_out.is_file() else None)


def _download_macos_ffmpeg(dest_dir: Path, ctx: ssl.SSLContext) -> tuple[Path, Optional[Path]]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg_zip = dest_dir / "ffmpeg_macos.zip"
    ffprobe_zip = dest_dir / "ffprobe_macos.zip"
    ffmpeg_out = dest_dir / "ffmpeg"
    ffprobe_out = dest_dir / "ffprobe"
    extracted_ffprobe = False
    try:
        _http_download(MACOS_FFMPEG_URL, ffmpeg_zip, ctx)
        with zipfile.ZipFile(ffmpeg_zip, "r") as zf:
            members = [n for n in zf.namelist() if os.path.basename(n) == "ffmpeg"]
            if not members:
                raise RuntimeError("Downloaded macOS zip did not contain ffmpeg.")
            with zf.open(members[0]) as src, open(ffmpeg_out, "wb") as out:
                shutil.copyfileobj(src, out)
        os.chmod(ffmpeg_out, 0o755)

        try:
            _http_download(MACOS_FFPROBE_URL, ffprobe_zip, ctx)
            with zipfile.ZipFile(ffprobe_zip, "r") as zf:
                members = [n for n in zf.namelist() if os.path.basename(n) == "ffprobe"]
                if members:
                    with zf.open(members[0]) as src, open(ffprobe_out, "wb") as out:
                        shutil.copyfileobj(src, out)
                    os.chmod(ffprobe_out, 0o755)
                    extracted_ffprobe = True
        except Exception:
            extracted_ffprobe = False
    finally:
        for z in (ffmpeg_zip, ffprobe_zip):
            if z.exists():
                try:
                    z.unlink()
                except OSError:
                    pass

    return ffmpeg_out, (ffprobe_out if extracted_ffprobe and ffprobe_out.is_file() else None)


def update_config_ffmpeg_path(
    config_path: Path, ffmpeg_path: str, namespace: str = CONFIG_NAMESPACE
) -> None:
    """Atomically update only <namespace>.ffmpeg_path, preserving all sibling JSON keys."""
    config_path.parent.mkdir(parents=True, exist_ok=True)
    data: dict[str, Any] = {}
    if config_path.is_file():
        try:
            loaded = json.loads(config_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            data = {}
    ns_obj = data.get(namespace)
    if not isinstance(ns_obj, dict):
        ns_obj = {}
    ns_obj["ffmpeg_path"] = ffmpeg_path
    data[namespace] = ns_obj

    fd, tmp_name = tempfile.mkstemp(prefix=".kfx_cfg_", suffix=".json", dir=str(config_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp_name, config_path)
    except Exception:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        raise


def download_ffmpeg(
    config_path: Optional[str] = None,
    dest_dir: Optional[Path] = None,
    system: Optional[str] = None,
) -> dict[str, Any]:
    """Download/update ffmpeg & ffprobe into <config_dir>/bin/ (overwrites unconditionally)."""
    sys_name = (system or platform.system() or "").lower()
    cfg_dir = Path(config_path).parent if config_path else get_aegisub_config_dir(system=sys_name)
    target_dir = dest_dir or get_ffmpeg_bin_dir(cfg_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    ctx = build_ssl_context()
    if sys_name == "windows":
        ffmpeg_bin, ffprobe_bin = _download_windows_ffmpeg(target_dir, ctx)
    elif sys_name == "darwin":
        ffmpeg_bin, ffprobe_bin = _download_macos_ffmpeg(target_dir, ctx)
    else:
        ffmpeg_bin, ffprobe_bin = _download_linux_ffmpeg(target_dir, ctx)

    if config_path:
        update_config_ffmpeg_path(Path(config_path), str(ffmpeg_bin))

    return {
        "ok": True,
        "ffmpeg_path": str(ffmpeg_bin),
        "ffprobe_path": str(ffprobe_bin) if ffprobe_bin else None,
    }


# ---------------------------------------------------------------------------
# Audio Extraction & Video FPS Probing (ffmpeg / ffprobe)
# ---------------------------------------------------------------------------


def resolve_ffmpeg_binary(
    explicit_path: Optional[str] = None,
    config_dir: Optional[Path] = None,
    system: Optional[str] = None,
) -> str:
    """Lookup order: explicit configured path -> <config_dir>/bin/ -> system PATH."""
    sys_name = (system or platform.system() or "").lower()
    exe_name = "ffmpeg.exe" if sys_name == "windows" else "ffmpeg"

    if explicit_path and explicit_path.strip():
        cand = explicit_path.strip()
        if os.path.isfile(cand):
            return cand
        found_explicit = shutil.which(cand)
        if found_explicit:
            return found_explicit

    local_bin = get_ffmpeg_bin_dir(config_dir) / exe_name
    if local_bin.is_file():
        return str(local_bin)

    path_bin = shutil.which("ffmpeg")
    if path_bin:
        return path_bin

    raise RuntimeError(
        "Required tool 'ffmpeg' was not found. "
        "Use 'Download FFmpeg' or 'Browse FFmpeg' in the Attack KFX dialog, "
        "or install FFmpeg and add it to PATH."
    )


def resolve_ffprobe_binary(
    explicit_ffmpeg_path: Optional[str] = None,
    config_dir: Optional[Path] = None,
    system: Optional[str] = None,
) -> Optional[str]:
    """Lookup order: sibling of explicit ffmpeg -> <config_dir>/bin/ -> system PATH."""
    sys_name = (system or platform.system() or "").lower()
    probe_name = "ffprobe.exe" if sys_name == "windows" else "ffprobe"

    if explicit_ffmpeg_path and explicit_ffmpeg_path.strip():
        cand = explicit_ffmpeg_path.strip()
        resolved = cand if os.path.isfile(cand) else shutil.which(cand)
        if resolved:
            sibling = Path(resolved).parent / probe_name
            if sibling.is_file():
                return str(sibling)

    local_probe = get_ffmpeg_bin_dir(config_dir) / probe_name
    if local_probe.is_file():
        return str(local_probe)

    return shutil.which("ffprobe")


def _require_tool(name: str) -> str:
    if name == "ffmpeg":
        return resolve_ffmpeg_binary()
    path = shutil.which(name)
    if not path:
        raise RuntimeError(
            f"Required tool '{name}' was not found on PATH. "
            "Install FFmpeg and ensure both ffmpeg and ffprobe are available."
        )
    return path


def compute_clip_bounds(start_ms: int, end_ms: int, padding_ms: int) -> tuple[int, int, int, int]:
    """Return (clip_start_ms, clip_end_ms, pad_left_ms, clip_duration_ms)."""
    safe_start = max(0, start_ms)
    safe_end = max(safe_start + 100, end_ms)
    clip_start = max(0, safe_start - padding_ms)
    clip_end = safe_end + padding_ms
    pad_left = safe_start - clip_start
    clip_dur = max(100, clip_end - clip_start)
    return clip_start, clip_end, pad_left, clip_dur


def extract_audio_clip(
    media_file: str,
    clip_start_ms: int,
    clip_duration_ms: int,
    output_wav: str,
    audio_track: Optional[int] = None,
    ffmpeg_path: Optional[str] = None,
) -> Path:
    """Trim [clip_start_ms, clip_start_ms + clip_duration_ms] to mono 16kHz 16-bit PCM WAV."""
    if not media_file or not os.path.isfile(media_file):
        raise FileNotFoundError(f"Media file not found: {media_file}")

    ffmpeg_bin = resolve_ffmpeg_binary(explicit_path=ffmpeg_path)
    cmd = [
        ffmpeg_bin,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        f"{clip_start_ms / 1000.0:.3f}",
        "-i",
        media_file,
        "-t",
        f"{clip_duration_ms / 1000.0:.3f}",
    ]
    if audio_track is not None:
        cmd.extend(["-map", f"0:a:{audio_track}"])
    cmd.extend(
        [
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            output_wav,
        ]
    )

    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"ffmpeg failed to extract audio clip: {err}")

    out_path = Path(output_wav)
    if not out_path.is_file() or out_path.stat().st_size == 0:
        raise RuntimeError("ffmpeg produced an empty WAV file.")
    return out_path


def probe_video_fps(media_file: str, ffmpeg_path: Optional[str] = None) -> float:
    """Probe video stream frame rate with ffprobe; fallback to 23.976 fps."""
    if not media_file or not os.path.isfile(media_file):
        return DEFAULT_FPS
    ffprobe_bin = resolve_ffprobe_binary(explicit_ffmpeg_path=ffmpeg_path)
    if not ffprobe_bin:
        return DEFAULT_FPS

    cmd = [
        ffprobe_bin,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=r_frame_rate",
        "-of",
        "default=nw=1:nk=1",
        media_file,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if proc.returncode != 0:
            return DEFAULT_FPS
        raw = (proc.stdout or "").strip().splitlines()[0].strip()
        if not raw or raw in ("0/0", "N/A"):
            return DEFAULT_FPS
        if "/" in raw:
            num_s, den_s = raw.split("/", 1)
            num, den = float(num_s), float(den_s)
            fps = num / den if den > 0 else DEFAULT_FPS
        else:
            fps = float(raw)
        if 10.0 <= fps <= 120.0:
            return fps
    except Exception:
        return DEFAULT_FPS
    return DEFAULT_FPS


# ---------------------------------------------------------------------------
# OS Font Discovery (Windows Registry + fontconfig + Arabic Fallback)
# ---------------------------------------------------------------------------


def _windows_font_lookup(fontname: str) -> Optional[str]:
    if sys.platform != "win32":
        return None
    try:
        import winreg
    except ImportError:
        return None

    target = fontname.strip().lower()
    font_dirs = []
    windir = os.environ.get("WINDIR", r"C:\Windows")
    font_dirs.append(Path(windir) / "Fonts")
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        font_dirs.append(Path(local_app) / "Microsoft" / "Windows" / "Fonts")

    reg_paths = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"),
    ]
    partial_match: Optional[str] = None
    for hive, subkey in reg_paths:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                count = winreg.QueryInfoKey(key)[1]
                for idx in range(count):
                    name, val, _ = winreg.EnumValue(key, idx)
                    if not isinstance(val, str):
                        continue
                    clean_name = re.sub(r"\s*\(.*?\)\s*$", "", name).strip().lower()
                    candidate = Path(val)
                    if not candidate.is_absolute():
                        for d in font_dirs:
                            p = d / val
                            if p.is_file():
                                candidate = p
                                break
                    if not candidate.is_file():
                        continue
                    if clean_name == target:
                        return str(candidate)
                    if target in clean_name and partial_match is None:
                        partial_match = str(candidate)
        except OSError:
            continue
    return partial_match


def _fontconfig_lookup(fontname: str, bold: bool = False, italic: bool = False) -> Optional[str]:
    fc_match = shutil.which("fc-match")
    if not fc_match:
        return None
    pattern = fontname.strip()
    if bold:
        pattern += ":weight=bold"
    if italic:
        pattern += ":slant=italic"
    try:
        proc = subprocess.run(
            [fc_match, "-f", "%{file}\n", pattern],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0:
            path = (proc.stdout or "").strip().splitlines()[0].strip()
            if path and os.path.isfile(path):
                return path
    except Exception:
        return None
    return None


def resolve_font_path(
    fontname: str,
    bold: bool = False,
    italic: bool = False,
    explicit_path: Optional[str] = None,
) -> str:
    """Locate a TTF/OTF font file matching fontname, with Arabic-capable fallbacks."""
    if explicit_path and os.path.isfile(explicit_path):
        return explicit_path
    if fontname and os.path.isfile(fontname):
        return fontname

    candidates: list[str] = [fontname] if fontname else []
    candidates.extend(ARABIC_FALLBACK_FONTS)

    for family in candidates:
        if sys.platform == "win32":
            found = _windows_font_lookup(family)
            if found:
                return found
        else:
            found = _fontconfig_lookup(family, bold=bold, italic=italic)
            if found:
                return found

    # Direct filesystem scan fallback
    search_dirs = [
        Path("/usr/share/fonts"),
        Path("/usr/local/share/fonts"),
        Path.home() / ".fonts",
        Path.home() / ".local/share/fonts",
        Path("/Library/Fonts"),
        Path("/System/Library/Fonts"),
    ]
    preferred_names = [
        "NotoNaskhArabic",
        "NotoSansArabic",
        "DejaVuSans",
        "FreeSerif",
        "FreeSans",
        "Arial",
    ]
    found_files: list[Path] = []
    for base in search_dirs:
        if not base.is_dir():
            continue
        for ext in ("*.ttf", "*.otf"):
            found_files.extend(base.rglob(ext))
    for pref in preferred_names:
        for p in found_files:
            if pref.lower() in p.stem.lower():
                return str(p)
    if found_files:
        return str(found_files[0])

    raise RuntimeError(
        f"Could not locate font '{fontname}' or any Arabic-capable fallback font on this system."
    )


# ---------------------------------------------------------------------------
# Arabic Text Shaping, Ligature Protection & RTL Layout Engine
# ---------------------------------------------------------------------------


def ensure_raqm_available() -> None:
    if not pil_features.check("raqm"):
        raise RuntimeError(
            "Pillow does not have 'raqm' (HarfBuzz/FriBidi) layout support enabled. "
            "Arabic cursive shaping requires libraqm.\n"
            "• Linux (Ubuntu/Debian): sudo apt-get install libharfbuzz0b libfribidi0 libraqm0\n"
            "• Windows/macOS: reinstall official Pillow wheels via pip install -U --force-reinstall Pillow"
        )


def snap_arabic_boundary(word: str, idx: int) -> int:
    """
    Adjust a character split index inside an Arabic word so that:
      1. Combining diacritics (harakat/shadda/tanwin) remain attached to their base letter.
      2. Mandatory Lam-Alef ligatures (لا، لأ، لإ، لآ) are never split across two syllables.
    """
    n = len(word)
    if idx <= 0:
        return 0
    if idx >= n:
        return n

    # 1. Advance past any combining diacritics at the boundary
    while idx < n and is_combining_mark(word[idx]):
        idx += 1
    if idx >= n:
        return n

    # 2. Protect Lam-Alef ligature (ل + optional harakat + alef variant)
    prev_pos = idx - 1
    while prev_pos >= 0 and is_combining_mark(word[prev_pos]):
        prev_pos -= 1

    if prev_pos >= 0 and word[prev_pos] == "\u0644" and word[idx] in ALEF_LIGATURE_TAILS:
        # Advance past the alef and any combining marks attached to it
        after_alef = idx + 1
        while after_alef < n and is_combining_mark(word[after_alef]):
            after_alef += 1
        # If advancing consumes the entire word, snap before Lam instead (if Lam isn't index 0)
        if after_alef >= n and prev_pos > 0:
            return prev_pos
        return after_alef

    return idx


def fallback_arabic_syllables(word: str) -> list[str]:
    """
    Deterministic Arabic syllable splitter used as a fallback when Gemini omits
    a word or returns mismatched syllable text. Always preserves every character,
    attaches harakat to base letters, and never splits Lam-Alef ligatures.
    """
    if not word:
        return []

    # Group base characters with their trailing combining diacritics
    clusters: list[str] = []
    for ch in word:
        if is_combining_mark(ch) and clusters:
            clusters[-1] += ch
        else:
            clusters.append(ch)

    # Merge Lam-Alef ligature into a single atomic cluster
    merged: list[str] = []
    i = 0
    while i < len(clusters):
        cur = clusters[i]
        base = strip_diacritics(cur)
        if i + 1 < len(clusters):
            nxt_base = strip_diacritics(clusters[i + 1])
            if base == "\u0644" and nxt_base in ALEF_LIGATURE_TAILS:
                merged.append(cur + clusters[i + 1])
                i += 2
                continue
        merged.append(cur)
        i += 1

    if len(merged) <= 2:
        return ["".join(merged)]

    # Split primarily after long vowels (ا و ي) or in chunks of 2 clusters
    syllables: list[str] = []
    buf: list[str] = []
    for idx, cl in enumerate(merged):
        buf.append(cl)
        base = strip_diacritics(cl)
        remaining = len(merged) - (idx + 1)
        is_long = base in ARABIC_LONG_VOWELS and len(buf) >= 2
        if (is_long or len(buf) >= 2) and remaining >= 1:
            # Don't leave a lone single consonant dangling unless it's >= 1 long vowel
            if remaining == 1 and len(buf) == 2 and not is_long:
                continue
            syllables.append("".join(buf))
            buf = []
    if buf:
        syllables.append("".join(buf))
    return syllables if syllables else [word]


def split_word_by_syllable_texts(word: str, candidate_syllables: list[str]) -> list[tuple[str, int, int]]:
    """
    Map candidate syllable strings back to exact (text, char_start, char_end) slices
    of the original Arabic word. Falls back to `fallback_arabic_syllables` if the
    candidate slices do not faithfully cover the word.
    """
    if not candidate_syllables:
        parts = fallback_arabic_syllables(word)
    else:
        joined = "".join(s.strip() for s in candidate_syllables)
        if joined == word or strip_diacritics(joined) == strip_diacritics(word):
            parts = [s.strip() for s in candidate_syllables if s.strip()]
        else:
            parts = fallback_arabic_syllables(word)

    # Convert parts to character index ranges, snapping safely for harakat & Lam-Alef
    boundaries: list[int] = [0]
    cursor = 0
    for part in parts[:-1]:
        if word[cursor:].startswith(part):
            next_idx = cursor + len(part)
        else:
            # Match by stripped length when Gemini drops/adds diacritics
            target_len = len(strip_diacritics(part))
            seen = 0
            next_idx = cursor
            while next_idx < len(word) and seen < target_len:
                if not is_combining_mark(word[next_idx]):
                    seen += 1
                next_idx += 1
        snapped = snap_arabic_boundary(word, next_idx)
        if snapped > boundaries[-1] and snapped < len(word):
            boundaries.append(snapped)
            cursor = snapped
        else:
            cursor = max(cursor, next_idx)
    boundaries.append(len(word))

    slices: list[tuple[str, int, int]] = []
    for a, b in zip(boundaries[:-1], boundaries[1:]):
        if b > a:
            slices.append((word[a:b], a, b))
    return slices if slices else [(word, 0, len(word))]


class ArabicLayoutEngine:
    """Pillow + libraqm RTL Arabic layout engine calibrated to Aegisub text_extents."""

    def __init__(self, style: StyleInfo, play_res_x: int, play_res_y: int) -> None:
        ensure_raqm_available()
        self.style = style
        self.play_res_x = play_res_x
        self.play_res_y = play_res_y
        self.font_path = resolve_font_path(
            style.fontname,
            bold=style.bold,
            italic=style.italic,
            explicit_path=style.font_path,
        )
        font_px = max(8, int(round(style.fontsize)))
        self.font = ImageFont.truetype(
            self.font_path,
            size=font_px,
            layout_engine=ImageFont.Layout.RAQM,
        )

    def _measure_rtl(self, text: str) -> tuple[float, float]:
        if not text:
            return 0.0, self.style.fontsize
        adv = float(self.font.getlength(text, direction="rtl", language="ar"))
        if self.style.spacing:
            adv += max(0, len(text) - 1) * self.style.spacing
        try:
            bbox = self.font.getbbox(text, direction="rtl", language="ar")
            raw_h = float(bbox[3] - bbox[1])
        except Exception:
            ascent, descent = self.font.getmetrics()
            raw_h = float(ascent + descent)
        raw_h = max(self.style.fontsize * 0.85, raw_h)
        return max(0.0, adv), raw_h

    def measure_contextual_prefix(self, word: str, end_idx: int) -> float:
        """
        Measure prefix `word[:end_idx]` in its connected Arabic medial/initial context.
        Appends ZWJ (U+200D) when the boundary falls between two joining letters so
        FreeType/HarfBuzz does not shape the trailing letter in its wide final form.
        """
        if end_idx <= 0:
            return 0.0
        if end_idx >= len(word):
            return self._measure_rtl(word)[0]

        prefix = word[:end_idx]

        # Find previous non-combining letter before boundary
        prev_pos = end_idx - 1
        while prev_pos >= 0 and is_combining_mark(word[prev_pos]):
            prev_pos -= 1

        # Find next non-combining letter at/after boundary
        next_pos = end_idx
        while next_pos < len(word) and is_combining_mark(word[next_pos]):
            next_pos += 1

        if (
            prev_pos >= 0
            and next_pos < len(word)
            and is_dual_joining(word[prev_pos])
            and is_arabic_letter(word[next_pos])
        ):
            prefix = prefix + ZWJ

        return max(0.0, float(self.font.getlength(prefix, direction="rtl", language="ar")))

    def compute_layout(
        self, raw_text: str, row_extents: Optional[list[RowExtent]] = None
    ) -> tuple[list[RowBox], list[WordBox]]:
        rows_text = normalize_row_breaks(raw_text)
        extents = row_extents or []

        base_sx = self.style.scale_x / 100.0 if self.style.scale_x > 0 else 1.0
        base_sy = self.style.scale_y / 100.0 if self.style.scale_y > 0 else 1.0

        raw_rows: list[tuple[str, float, float, float, float, float, float]] = []
        total_h = 0.0
        max_w = 0.0

        for idx, rtext in enumerate(rows_text):
            raw_w, raw_h = self._measure_rtl(rtext)
            scaled_w = max(1.0, raw_w * base_sx)
            scaled_h = max(1.0, raw_h * base_sy)
            cal_x = 1.0
            cal_y = 1.0

            if idx < len(extents):
                ext = extents[idx]
                if ext.width > 0 and scaled_w > 0:
                    cal_x = clamp(ext.width / scaled_w, 0.5, 2.0)
                if ext.height > 0 and scaled_h > 0:
                    cal_y = clamp(ext.height / scaled_h, 0.5, 2.0)

            eff_sx = base_sx * cal_x
            eff_sy = base_sy * cal_y
            final_w = raw_w * eff_sx
            final_h = raw_h * eff_sy
            total_h += final_h
            max_w = max(max_w, final_w)
            raw_rows.append((rtext, final_w, final_h, eff_sx, eff_sy, cal_x, cal_y))

        # Compute anchor point from \pos or ASS \an1..\an9 + margins
        an = self.style.alignment if 1 <= self.style.alignment <= 9 else 2
        h_align = (an - 1) % 3  # 0=left, 1=center, 2=right
        v_row = (an - 1) // 3   # 0=bottom, 1=middle, 2=top

        if self.style.pos_x is not None and self.style.pos_y is not None:
            anchor_x = self.style.pos_x
            anchor_y = self.style.pos_y
        else:
            if h_align == 0:
                anchor_x = self.style.margin_l
            elif h_align == 1:
                anchor_x = self.play_res_x / 2.0
            else:
                anchor_x = self.play_res_x - self.style.margin_r

            if v_row == 0:
                anchor_y = self.play_res_y - self.style.margin_v
            elif v_row == 1:
                anchor_y = self.play_res_y / 2.0
            else:
                anchor_y = self.style.margin_v

        if v_row == 0:  # bottom-anchored
            block_top = anchor_y - total_h
        elif v_row == 1:  # middle-anchored
            block_top = anchor_y - (total_h / 2.0)
        else:  # top-anchored
            block_top = anchor_y

        row_boxes: list[RowBox] = []
        word_boxes: list[WordBox] = []
        cur_top = block_top
        word_counter = 0

        for r_idx, (rtext, rw, rh, eff_sx, eff_sy, cal_x, cal_y) in enumerate(raw_rows):
            if h_align == 0:
                r_left = anchor_x
            elif h_align == 1:
                r_left = anchor_x - (rw / 2.0)
            else:
                r_left = anchor_x - rw

            r_right = r_left + rw
            r_bottom = cur_top + rh
            rb = RowBox(
                row_index=r_idx,
                text=rtext,
                left_x=r_left,
                top_y=cur_top,
                right_x=r_right,
                bottom_y=r_bottom,
                width=rw,
                height=rh,
                center_x=(r_left + r_right) / 2.0,
                center_y=(cur_top + r_bottom) / 2.0,
                eff_scale_x=eff_sx,
                eff_scale_y=eff_sy,
                cal_x=cal_x,
                cal_y=cal_y,
            )
            row_boxes.append(rb)

            # Extract words in logical RTL order (first word = rightmost!)
            full_row_raw = max(1.0, self._measure_rtl(rtext)[0])
            for match in re.finditer(r"\S+", rtext):
                w_start, w_end = match.start(), match.end()
                w_text = match.group(0)
                adv_before_raw = self.measure_contextual_prefix(rtext, w_start)
                adv_incl_raw = self.measure_contextual_prefix(rtext, w_end)

                ratio_before = clamp(adv_before_raw / full_row_raw, 0.0, 1.0)
                ratio_incl = clamp(adv_incl_raw / full_row_raw, ratio_before, 1.0)

                w_right = r_right - ratio_before * rw
                w_left = r_right - ratio_incl * rw
                if w_left > w_right:
                    w_left, w_right = w_right, w_left

                word_boxes.append(
                    WordBox(
                        word_index=word_counter,
                        row_index=r_idx,
                        text=w_text,
                        char_start=w_start,
                        char_end=w_end,
                        left_x=w_left,
                        right_x=w_right,
                        top_y=cur_top,
                        bottom_y=r_bottom,
                        width=max(1.0, w_right - w_left),
                        height=rh,
                        center_x=(w_left + w_right) / 2.0,
                        center_y=(cur_top + r_bottom) / 2.0,
                        row_text=rtext,
                        row_left_x=r_left,
                        row_right_x=r_right,
                        row_center_x=rb.center_x,
                        row_center_y=rb.center_y,
                        eff_scale_x=eff_sx,
                        eff_scale_y=eff_sy,
                    )
                )
                word_counter += 1

            cur_top = r_bottom

        return row_boxes, word_boxes

    def compute_syllable_boxes(
        self, word_box: WordBox, syllable_texts: list[str]
    ) -> list[SyllableBox]:
        """
        Compute contiguous RTL clip rectangles for syllables inside an intact Arabic word.
        Uses ZWJ contextual prefix shaping so medial letter advances remain accurate.
        """
        word = word_box.text
        slices = split_word_by_syllable_texts(word, syllable_texts)
        full_adv = max(1.0, self._measure_rtl(word)[0])
        span = max(1.0, word_box.right_x - word_box.left_x)

        pad_y = max(24.0, self.style.fontsize * 0.65)
        pad_x = max(16.0, self.style.fontsize * 0.40)

        # Compute monotonic RTL boundaries from right_x down to left_x
        x_bounds: list[float] = [word_box.right_x]
        for idx, (_, _, c_end) in enumerate(slices[:-1]):
            adv = self.measure_contextual_prefix(word, c_end)
            ratio = clamp(adv / full_adv, 0.0, 1.0)
            bx = word_box.right_x - ratio * span
            bx = min(x_bounds[-1], max(word_box.left_x, bx))
            x_bounds.append(bx)
        x_bounds.append(word_box.left_x)

        result: list[SyllableBox] = []
        last_idx = len(slices) - 1
        for s_idx, (s_text, c_start, c_end) in enumerate(slices):
            right_x = x_bounds[s_idx]
            left_x = x_bounds[s_idx + 1]
            clip_right = right_x + (pad_x if s_idx == 0 else 0.0)
            clip_left = left_x - (pad_x if s_idx == last_idx else 0.0)
            clip_top = word_box.top_y - pad_y
            clip_bottom = word_box.bottom_y + pad_y

            result.append(
                SyllableBox(
                    word_index=word_box.word_index,
                    syllable_index=s_idx,
                    text=s_text,
                    parent_word=word,
                    char_start=c_start,
                    char_end=c_end,
                    left_x=left_x,
                    right_x=right_x,
                    top_y=word_box.top_y,
                    bottom_y=word_box.bottom_y,
                    clip_left_x=clip_left,
                    clip_right_x=clip_right,
                    clip_top_y=clip_top,
                    clip_bottom_y=clip_bottom,
                    center_x=(left_x + right_x) / 2.0,
                    center_y=word_box.center_y,
                    word_center_x=word_box.center_x,
                    word_center_y=word_box.center_y,
                )
            )
        return result


# ---------------------------------------------------------------------------
# Gemini Interactions API Client
# ---------------------------------------------------------------------------

SYSTEM_INSTRUCTION = """You are an expert anime fansubbing KFX choreographer specializing in Arabic typography and audio-synced ASS special effects.
You will receive a short trimmed audio clip of an anime attack/special move shout along with the Arabic subtitle text, resolution, granularity mode, and an optional user mood/effect prompt.

Rules:
1. Listen closely to the audio clip's vocal bursts, dramatic pauses, energy ramp-ups, and climax shout.
2. The audio may be Japanese voice acting paired with either transliterated Arabic (e.g., كاميهاميها) or translated Arabic (e.g., نصل البرق القاطع), OR Arabic-dubbed voice acting. Align the Arabic words or syllables rhythmically to the spoken cadence and climax.
3. Return offsets in milliseconds relative to the start of the provided audio clip (0 ms). You are given `pad_left_ms` and `line_duration_ms` so you know where the subtitle line starts and ends inside the padded clip. Extend into the pre/post padding ONLY when the shout onset or impact tail clearly crosses the guide line boundary.
4. Preserve exact Arabic spelling and diacritics from the numbered word list. Never split mandatory Lam-Alef ligatures (لا، لأ، لإ، لآ).
5. Return ASS colors in strict &HBBGGRR& (Blue-Green-Red!) hex order, NOT RGB! Examples: bright electric blue = &HFFCC33&, fiery orange = &H2277FF&, emerald = &H55EE55&, gold = &H33DDFF&, pure white = &HFFFFFF&.
6. Choose `reveal_style` based on the audio and prompt:
   - `progressive` for dramatic shouts that build word-by-word or syllable-by-syllable.
   - `karaoke_highlight` when the full attack name should stay readable and light up as each part hits.
   - `flash_all` for rapid explosive combo bursts.
7. Output strictly JSON matching the provided schema."""


def build_user_prompt(
    req: WorkerRequest,
    word_boxes: list[WordBox],
    clip_duration_ms: int,
    pad_left_ms: int,
) -> str:
    line_duration_ms = max(100, req.end_ms - req.start_ms)
    word_list = "\n".join(
        f"  {wb.word_index}: {wb.text} (row {wb.row_index})" for wb in word_boxes
    )
    granularity_note = (
        "Emit exactly ONE segment per numbered Arabic word in RTL order (word_index 0..N-1). "
        "Keep each word completely intact."
        if req.granularity == "word"
        else "Split each numbered Arabic word into natural spoken RTL syllables (e.g. كاميهاميها -> كا, مي, ها, مي, ها). "
        "Concatenating a word's syllables MUST reconstruct the exact original Arabic word without dropping letters or diacritics. "
        "Never split لا/لأ/لإ/لآ ligatures."
    )
    context_block = (
        req.prompt
        if req.prompt
        else "(No extra prompt provided — infer the elemental mood, color palette, reveal style, and particle style purely from the voice acting energy and attack name.)"
    )
    return (
        f"Arabic attack text: {req.raw_text}\n"
        f"Numbered RTL words:\n{word_list}\n"
        f"Granularity mode: {req.granularity}\n"
        f"Segmentation rule: {granularity_note}\n"
        f"Audio clip duration: {clip_duration_ms} ms "
        f"(line starts at {pad_left_ms} ms, line ends at {pad_left_ms + line_duration_ms} ms, "
        f"padding_ms={req.padding_ms})\n"
        f"Video resolution: {req.play_res_x}x{req.play_res_y}\n"
        f"User context / effect prompt: {context_block}\n"
    )


def request_choreography_gemini(
    req: WorkerRequest,
    wav_path: Path,
    word_boxes: list[WordBox],
    clip_duration_ms: int,
    pad_left_ms: int,
) -> ChoreographyPlan:
    api_key = req.api_key or os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError(
            "Missing Gemini API key. Provide it in the Aegisub dialog or set the GEMINI_API_KEY environment variable."
        )

    from google import genai

    wav_bytes = wav_path.read_bytes()
    b64_wav = base64.b64encode(wav_bytes).decode("ascii")
    user_prompt = build_user_prompt(req, word_boxes, clip_duration_ms, pad_left_ms)

    client = genai.Client(api_key=api_key)
    interaction = client.interactions.create(
        model=req.model,
        system_instruction=SYSTEM_INSTRUCTION,
        input=[
            {"type": "text", "text": user_prompt},
            {
                "type": "audio",
                "data": b64_wav,
                "mime_type": "audio/wav",
            },
        ],
        response_format={
            "type": "text",
            "mime_type": "application/json",
            "schema": build_gemini_json_schema(),
        },
        store=False,
    )

    output_text = getattr(interaction, "output_text", None)
    if not output_text:
        raise RuntimeError("Gemini Interactions API returned empty output_text.")

    return ChoreographyPlan.model_validate_json(output_text)


# ---------------------------------------------------------------------------
# Post-Validation & Reconciliation
# ---------------------------------------------------------------------------


def reconcile_choreography(
    plan: ChoreographyPlan,
    req: WorkerRequest,
    layout: ArabicLayoutEngine,
    word_boxes: list[WordBox],
    clip_start_ms: int,
    clip_end_ms: int,
    pad_left_ms: int,
) -> tuple[dict[str, str], list[TimedSegment]]:
    """
    Sanitize palette colors, reconcile Gemini segments against real RTL WordBoxes
    (guaranteeing zero dropped Arabic letters/diacritics), and map WAV-relative
    offsets into absolute ASS timestamps bounded to [clip_start_ms, clip_end_ms].
    """
    fallback_pal = MOOD_PALETTES.get(plan.mood, MOOD_PALETTES["energy"])
    palette = {
        "primary_1c": sanitize_ass_color(plan.palette.primary_1c, fallback_pal["primary_1c"]),
        "highlight_2c": sanitize_ass_color(plan.palette.highlight_2c, fallback_pal["highlight_2c"]),
        "glow_3c": sanitize_ass_color(plan.palette.glow_3c, fallback_pal["glow_3c"]),
        "particle_1c": sanitize_ass_color(plan.palette.particle_1c, fallback_pal["particle_1c"]),
    }

    if not word_boxes:
        return palette, []

    clip_dur = max(100, clip_end_ms - clip_start_ms)
    default_start = clip_start_ms + pad_left_ms
    default_end = max(default_start + 100, req.end_ms)
    n_words = len(word_boxes)

    def _to_abs_window(seg_start_off: int, seg_end_off: int) -> tuple[int, int]:
        s_off = int(clamp(seg_start_off, 0, max(0, clip_dur - 40)))
        e_off = int(clamp(seg_end_off, s_off + 40, clip_dur))
        return clip_start_ms + s_off, clip_start_ms + e_off

    timed_segments: list[TimedSegment] = []

    if req.granularity == "word":
        by_word: dict[int, SegmentModel] = {}
        for idx, seg in enumerate(plan.segments):
            w_idx = seg.word_index if 0 <= seg.word_index < n_words else min(idx, n_words - 1)
            if w_idx not in by_word:
                by_word[w_idx] = seg

        slot_ms = max(80.0, (default_end - default_start) / n_words)
        for wb in word_boxes:
            seg = by_word.get(wb.word_index)
            if seg is not None:
                s_ms, e_ms = _to_abs_window(seg.start_offset_ms, seg.end_offset_ms)
                intensity = clamp(float(seg.intensity), 0.1, 1.0)
                is_climax = bool(seg.is_climax)
                shake_px = int(clamp(seg.shake_px, 0, 20))
            else:
                s_ms = int(round(default_start + wb.word_index * slot_ms))
                e_ms = int(round(s_ms + slot_ms))
                e_ms = min(clip_end_ms, max(s_ms + 60, e_ms))
                intensity = 0.9 if wb.word_index == n_words - 1 else 0.55
                is_climax = wb.word_index == n_words - 1
                shake_px = 10 if is_climax else 4

            timed_segments.append(
                TimedSegment(
                    segment_index=len(timed_segments),
                    word_box=wb,
                    text=wb.text,
                    start_ms=s_ms,
                    end_ms=e_ms,
                    intensity=intensity,
                    is_climax=is_climax,
                    shake_px=shake_px,
                )
            )
    else:
        # Group candidate syllable segments by parent word_index
        grouped: dict[int, list[SegmentModel]] = {wb.word_index: [] for wb in word_boxes}
        for seg in plan.segments:
            if 0 <= seg.word_index < n_words:
                grouped[seg.word_index].append(seg)
            else:
                grouped[0].append(seg)

        word_slot = max(120.0, (default_end - default_start) / n_words)
        for wb in word_boxes:
            word_segs = grouped.get(wb.word_index) or []
            candidate_texts = [s.text for s in word_segs if s.text and s.text.strip()]
            syl_boxes = layout.compute_syllable_boxes(wb, candidate_texts)

            # Determine timing window for this word
            if word_segs:
                w_start_off = min(s.start_offset_ms for s in word_segs)
                w_end_off = max(s.end_offset_ms for s in word_segs)
                w_start_ms, w_end_ms = _to_abs_window(w_start_off, w_end_off)
            else:
                w_start_ms = int(round(default_start + wb.word_index * word_slot))
                w_end_ms = int(round(min(clip_end_ms, w_start_ms + word_slot)))

            exact_match = len(word_segs) == len(syl_boxes)
            syl_slot = max(45.0, (w_end_ms - w_start_ms) / max(1, len(syl_boxes)))

            for s_idx, sb in enumerate(syl_boxes):
                if exact_match:
                    raw_s = word_segs[s_idx]
                    s_ms, e_ms = _to_abs_window(raw_s.start_offset_ms, raw_s.end_offset_ms)
                    intensity = clamp(float(raw_s.intensity), 0.1, 1.0)
                    is_climax = bool(raw_s.is_climax)
                    shake_px = int(clamp(raw_s.shake_px, 0, 20))
                else:
                    s_ms = int(round(w_start_ms + s_idx * syl_slot))
                    e_ms = int(round(min(clip_end_ms, max(s_ms + 45, s_ms + syl_slot))))
                    ratio = (s_idx + 1) / len(syl_boxes)
                    intensity = clamp(0.4 + 0.55 * ratio, 0.1, 1.0)
                    is_climax = wb.word_index == n_words - 1 and s_idx == len(syl_boxes) - 1
                    shake_px = 10 if is_climax else (4 if intensity > 0.65 else 0)

                timed_segments.append(
                    TimedSegment(
                        segment_index=len(timed_segments),
                        word_box=wb,
                        text=sb.text,
                        start_ms=s_ms,
                        end_ms=e_ms,
                        intensity=intensity,
                        is_climax=is_climax,
                        shake_px=shake_px,
                        syllable_box=sb,
                    )
                )

    # Guarantee at least one climax segment
    if timed_segments and not any(s.is_climax for s in timed_segments):
        if 0 <= plan.climax_index < len(timed_segments):
            timed_segments[plan.climax_index].is_climax = True
        else:
            best = max(timed_segments, key=lambda s: (s.intensity, s.end_ms))
            best.is_climax = True

    return palette, timed_segments


# ---------------------------------------------------------------------------
# Procedural \p1 Vector Particle Generator
# ---------------------------------------------------------------------------


def _vector_shape_path(particle_style: str, size: float) -> str:
    s = max(2.0, size)
    if particle_style == "sparks":
        # Sharp elongated lightning diamond/spark
        w = s * 0.28
        h = s * 1.4
        return (
            f"m 0 {fmt_num(-h, 0)} "
            f"l {fmt_num(w, 0)} 0 "
            f"0 {fmt_num(h, 0)} "
            f"{fmt_num(-w, 0)} 0"
        )
    if particle_style == "slashes":
        # Crisp katana slash ribbon
        w = s * 2.2
        h = s * 0.22
        return (
            f"m {fmt_num(-w, 0)} 0 "
            f"l 0 {fmt_num(-h, 0)} "
            f"{fmt_num(w, 0)} 0 "
            f"0 {fmt_num(h, 0)}"
        )
    if particle_style == "shards":
        # Jagged crystal/ice shard
        return (
            f"m 0 {fmt_num(-s * 1.2, 0)} "
            f"l {fmt_num(s * 0.55, 0)} {fmt_num(-s * 0.15, 0)} "
            f"{fmt_num(s * 0.2, 0)} {fmt_num(s, 0)} "
            f"{fmt_num(-s * 0.6, 0)} {fmt_num(s * 0.2, 0)}"
        )
    if particle_style == "rings":
        # Hollow-feeling soft ring approximated with outer circle (thick bord + transparent fill)
        r = s
        c = r * 0.5523
        return (
            f"m 0 {fmt_num(-r, 0)} "
            f"b {fmt_num(c, 0)} {fmt_num(-r, 0)} {fmt_num(r, 0)} {fmt_num(-c, 0)} {fmt_num(r, 0)} 0 "
            f"b {fmt_num(r, 0)} {fmt_num(c, 0)} {fmt_num(c, 0)} {fmt_num(r, 0)} 0 {fmt_num(r, 0)} "
            f"b {fmt_num(-c, 0)} {fmt_num(r, 0)} {fmt_num(-r, 0)} {fmt_num(c, 0)} {fmt_num(-r, 0)} 0 "
            f"b {fmt_num(-r, 0)} {fmt_num(-c, 0)} {fmt_num(-c, 0)} {fmt_num(-r, 0)} 0 {fmt_num(-r, 0)}"
        )
    # "orbs" and "embers": smooth bezier circle
    r = s * 0.75
    c = r * 0.5523
    return (
        f"m 0 {fmt_num(-r, 0)} "
        f"b {fmt_num(c, 0)} {fmt_num(-r, 0)} {fmt_num(r, 0)} {fmt_num(-c, 0)} {fmt_num(r, 0)} 0 "
        f"b {fmt_num(r, 0)} {fmt_num(c, 0)} {fmt_num(c, 0)} {fmt_num(r, 0)} 0 {fmt_num(r, 0)} "
        f"b {fmt_num(-c, 0)} {fmt_num(r, 0)} {fmt_num(-r, 0)} {fmt_num(c, 0)} {fmt_num(-r, 0)} 0 "
        f"b {fmt_num(-r, 0)} {fmt_num(-c, 0)} {fmt_num(-c, 0)} {fmt_num(-r, 0)} 0 {fmt_num(-r, 0)}"
    )


def _shockwave_ring_event(
    layer: int,
    start_ms: int,
    end_ms: int,
    cx: float,
    cy: float,
    style_name: str,
    glow_3c: str,
    res_scale: float,
) -> dict[str, Any]:
    r = 40.0 * res_scale
    path = _vector_shape_path("rings", r)
    dur = max(120, end_ms - start_ms)
    bord = max(3.0, 7.0 * res_scale)
    text = (
        f"{{\\an5\\pos({fmt_num(cx)},{fmt_num(cy)})"
        f"\\bord{fmt_num(bord)}\\shad0\\blur{fmt_num(6.0 * res_scale)}"
        f"\\1a&HFF&\\3c{glow_3c}\\3a&H20&"
        f"\\fscx40\\fscy40"
        f"\\t(0,{dur},0.65,\\fscx420\\fscy420\\3a&HFF&\\bord1)"
        f"\\p1}}{path}{{\\p0}}"
    )
    return {
        "layer": layer,
        "start_ms": start_ms,
        "end_ms": end_ms,
        "style": style_name,
        "text": text,
    }


def _generate_particles(
    segments: list[TimedSegment],
    particle_style: str,
    palette: dict[str, str],
    style_name: str,
    res_scale: float,
    clip_end_ms: int,
    max_total_particles: int = 56,
    seed: int = 42,
) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    events: list[dict[str, Any]] = []
    if not segments:
        return events

    per_seg_base = max(2, min(8, max_total_particles // max(1, len(segments))))
    remaining_budget = max_total_particles

    for seg in segments:
        if remaining_budget <= 0:
            break
        target_count = int(round(per_seg_base * (1.6 if seg.is_climax else (0.7 + seg.intensity * 0.6))))
        count = max(1, min(remaining_budget, target_count, 14 if seg.is_climax else 8))
        remaining_budget -= count

        if seg.syllable_box is not None:
            ox, oy = seg.syllable_box.center_x, seg.syllable_box.center_y
            spread_x = max(18.0, (seg.syllable_box.right_x - seg.syllable_box.left_x) * 0.5)
            spread_y = max(18.0, (seg.syllable_box.bottom_y - seg.syllable_box.top_y) * 0.35)
        else:
            ox, oy = seg.word_box.center_x, seg.word_box.center_y
            spread_x = max(24.0, seg.word_box.width * 0.5)
            spread_y = max(18.0, seg.word_box.height * 0.35)

        for _ in range(count):
            angle = rng.uniform(0.0, math.tau)
            dist = rng.uniform(55.0, 195.0 if seg.is_climax else 135.0) * res_scale
            if particle_style == "embers":
                angle = rng.uniform(-math.pi * 0.85, -math.pi * 0.15)
                dist = rng.uniform(60.0, 175.0) * res_scale

            x1 = ox + rng.uniform(-spread_x, spread_x)
            y1 = oy + rng.uniform(-spread_y, spread_y)
            x2 = x1 + math.cos(angle) * dist
            y2 = y1 + math.sin(angle) * dist

            delay = rng.randint(0, 70)
            dur = rng.randint(240, 560)
            p_start = seg.start_ms + delay
            p_end = min(clip_end_ms, p_start + dur)
            if p_end <= p_start + 50:
                continue

            size = rng.uniform(7.0, 15.0 if seg.is_climax else 12.0) * res_scale
            path = _vector_shape_path(particle_style, size)
            rot = math.degrees(angle) + 90.0 if particle_style in ("sparks", "slashes", "shards") else rng.uniform(0, 360)
            end_rot = rot + rng.uniform(-55.0, 55.0)

            if particle_style == "rings":
                color_tags = f"\\bord{fmt_num(max(1.5, 3.0 * res_scale))}\\1a&HFF&\\3c{palette['particle_1c']}\\3a&H15&"
            else:
                color_tags = f"\\bord0\\1c{palette['particle_1c']}\\3c{palette['glow_3c']}\\1a&H10&"

            blur = fmt_num(max(1.5, 3.5 * res_scale))
            text = (
                f"{{\\an5\\move({fmt_num(x1)},{fmt_num(y1)},{fmt_num(x2)},{fmt_num(y2)})"
                f"\\shad0\\blur{blur}{color_tags}"
                f"\\frz{fmt_num(rot, 0)}\\fscx115\\fscy115"
                f"\\t(0,{p_end - p_start},0.6,\\fscx20\\fscy20\\frz{fmt_num(end_rot, 0)}\\alpha&HFF&)"
                f"\\p1}}{path}{{\\p0}}"
            )
            events.append(
                {
                    "layer": 4,
                    "start_ms": p_start,
                    "end_ms": p_end,
                    "style": style_name,
                    "text": text,
                }
            )
    return events


# ---------------------------------------------------------------------------
# Multi-Layer ASS Compiler
# ---------------------------------------------------------------------------


def _style_tag_prefix(style: StyleInfo) -> str:
    b_val = 1 if style.bold else 0
    i_val = 1 if style.italic else 0
    parts = [
        f"\\fn{style.fontname}",
        f"\\fs{fmt_num(style.fontsize)}",
        f"\\b{b_val}\\i{i_val}",
    ]
    if style.spacing:
        parts.append(f"\\fsp{fmt_num(style.spacing)}")
    return "".join(parts)


def _shake_events(
    layer: int,
    start_ms: int,
    end_ms: int,
    style_name: str,
    frame_ms: int,
    shake_px: int,
    base_cx: float,
    base_cy: float,
    static_tags: str,
    display_text: str,
    clip_rect: Optional[tuple[float, float, float, float]] = None,
    rng: Optional[random.Random] = None,
    max_frames: int = 8,
) -> list[dict[str, Any]]:
    """
    Emit frame-by-frame decaying impact shake events.
    When `clip_rect` is supplied (Per Syllable mode), BOTH \\pos and \\clip shift
    by the identical (dx, dy) delta so the mask never drifts off the syllable.
    """
    r = rng or random.Random(101)
    events: list[dict[str, Any]] = []
    step = max(25, frame_ms)
    total_dur = max(step, end_ms - start_ms)
    n_frames = min(max_frames, max(2, int(total_dur // step)))

    for f in range(n_frames):
        f_start = start_ms + f * step
        f_end = min(end_ms, f_start + step) if f < n_frames - 1 else end_ms
        if f_end <= f_start:
            continue
        decay = (1.0 - (f / max(1, n_frames))) ** 1.35
        amp = shake_px * decay
        dx = r.uniform(-amp, amp) if f < n_frames - 1 else 0.0
        dy = r.uniform(-amp, amp) if f < n_frames - 1 else 0.0

        clip_tag = ""
        if clip_rect is not None:
            lx, ty, rx, by = clip_rect
            clip_tag = (
                f"\\clip({fmt_num(lx + dx)},{fmt_num(ty + dy)},"
                f"{fmt_num(rx + dx)},{fmt_num(by + dy)})"
            )

        pos_tag = f"\\an5\\pos({fmt_num(base_cx + dx)},{fmt_num(base_cy + dy)})"
        events.append(
            {
                "layer": layer,
                "start_ms": f_start,
                "end_ms": f_end,
                "style": style_name,
                "text": f"{{{pos_tag}{clip_tag}{static_tags}}}{display_text}",
            }
        )
    return events


def compile_ass_events(
    req: WorkerRequest,
    plan: ChoreographyPlan,
    palette: dict[str, str],
    row_boxes: list[RowBox],
    word_boxes: list[WordBox],
    segments: list[TimedSegment],
    fps: float,
    clip_end_ms: int,
) -> list[dict[str, Any]]:
    """Compile the reconciled choreography plan into multi-layer ASS Dialogue events."""
    events: list[dict[str, Any]] = []
    if not row_boxes or not segments:
        return events

    style = req.style
    s_prefix = _style_tag_prefix(style)
    res_scale = req.play_res_x / 1920.0
    frame_ms = max(25, int(round(1000.0 / max(12.0, fps))))
    sx_pct = fmt_num(style.scale_x, 0)
    sy_pct = fmt_num(style.scale_y, 0)

    eff_start = min(s.start_ms for s in segments)
    eff_end = max(max(s.end_ms for s in segments), req.end_ms)
    eff_end = min(clip_end_ms, eff_end)
    if eff_end <= eff_start:
        eff_end = eff_start + 500

    glow_bord = fmt_num(max(style.outline + 4.0 * res_scale, 6.0 * res_scale))
    glow_blur = fmt_num(max(6.0, 12.0 * res_scale))
    base_bord = fmt_num(max(1.0, style.outline))
    base_shad = fmt_num(max(0.0, style.shadow))

    # ------------------------------------------------------------------
    # Layer 0: Soft Glow / Aura Underlay across intact rows
    # ------------------------------------------------------------------
    for rb in row_boxes:
        if plan.reveal_style == "progressive":
            # Keep glow subtle behind revealed line
            r_start = eff_start
        else:
            r_start = eff_start
        glow_text = (
            f"{{\\an5\\pos({fmt_num(rb.center_x)},{fmt_num(rb.center_y)})"
            f"{s_prefix}\\fscx{sx_pct}\\fscy{sy_pct}"
            f"\\bord{glow_bord}\\shad0\\blur{glow_blur}"
            f"\\1a&HFF&\\3c{palette['glow_3c']}\\3a&H65&"
            f"\\fad(80,180)}}{rb.text}"
        )
        events.append(
            {
                "layer": 0,
                "start_ms": r_start,
                "end_ms": eff_end,
                "style": style.name,
                "text": glow_text,
            }
        )

    # ------------------------------------------------------------------
    # Layer 1: Base Text (reveal_style aware, Arabic cursive 100% intact)
    # ------------------------------------------------------------------
    if plan.reveal_style == "progressive":
        if req.granularity == "word":
            for seg in segments:
                wb = seg.word_box
                hold_start = min(seg.start_ms, eff_end - 40)
                text = (
                    f"{{\\an5\\pos({fmt_num(wb.center_x)},{fmt_num(wb.center_y)})"
                    f"{s_prefix}\\fscx{sx_pct}\\fscy{sy_pct}"
                    f"\\bord{base_bord}\\shad{base_shad}\\blur0.6"
                    f"\\1c{palette['primary_1c']}\\3c{style.outline_color}"
                    f"\\fad(40,160)}}{wb.text}"
                )
                events.append(
                    {
                        "layer": 1,
                        "start_ms": hold_start,
                        "end_ms": eff_end,
                        "style": style.name,
                        "text": text,
                    }
                )
        else:
            # Progressive reveal keeping full connected word intact via expanding RTL \clip
            for seg in segments:
                sb = seg.syllable_box
                if sb is None:
                    continue
                wb = seg.word_box
                sweep_dur = max(40, min(220, seg.end_ms - seg.start_ms))
                wipe_tag = (
                    f"\\clip({fmt_num(sb.clip_right_x)},{fmt_num(sb.clip_top_y)},"
                    f"{fmt_num(sb.clip_right_x)},{fmt_num(sb.clip_bottom_y)})"
                    f"\\t(0,{sweep_dur},"
                    f"\\clip({fmt_num(sb.clip_left_x)},{fmt_num(sb.clip_top_y)},"
                    f"{fmt_num(sb.clip_right_x)},{fmt_num(sb.clip_bottom_y)}))"
                )
                text = (
                    f"{{\\an5\\pos({fmt_num(wb.center_x)},{fmt_num(wb.center_y)})"
                    f"{s_prefix}\\fscx{sx_pct}\\fscy{sy_pct}"
                    f"\\bord{base_bord}\\shad{base_shad}\\blur0.6"
                    f"\\1c{palette['primary_1c']}\\3c{style.outline_color}"
                    f"{wipe_tag}\\fad(0,160)}}{wb.text}"
                )
                events.append(
                    {
                        "layer": 1,
                        "start_ms": seg.start_ms,
                        "end_ms": eff_end,
                        "style": style.name,
                        "text": text,
                    }
                )
    elif plan.reveal_style == "flash_all":
        for rb in row_boxes:
            slam_x = fmt_num(style.scale_x * 1.18, 0)
            slam_y = fmt_num(style.scale_y * 1.18, 0)
            text = (
                f"{{\\an5\\pos({fmt_num(rb.center_x)},{fmt_num(rb.center_y)})"
                f"{s_prefix}\\fscx{slam_x}\\fscy{slam_y}"
                f"\\t(0,140,0.45,\\fscx{sx_pct}\\fscy{sy_pct})"
                f"\\bord{base_bord}\\shad{base_shad}\\blur0.6"
                f"\\1c{palette['primary_1c']}\\3c{style.outline_color}"
                f"\\fad(30,180)}}{rb.text}"
            )
            events.append(
                {
                    "layer": 1,
                    "start_ms": eff_start,
                    "end_ms": eff_end,
                    "style": style.name,
                    "text": text,
                }
            )
    else:
        # karaoke_highlight: keep full intact rows visible throughout
        for rb in row_boxes:
            text = (
                f"{{\\an5\\pos({fmt_num(rb.center_x)},{fmt_num(rb.center_y)})"
                f"{s_prefix}\\fscx{sx_pct}\\fscy{sy_pct}"
                f"\\bord{base_bord}\\shad{base_shad}\\blur0.6"
                f"\\1c{palette['primary_1c']}\\3c{style.outline_color}"
                f"\\fad(70,180)}}{rb.text}"
            )
            events.append(
                {
                    "layer": 1,
                    "start_ms": eff_start,
                    "end_ms": eff_end,
                    "style": style.name,
                    "text": text,
                }
            )

    # ------------------------------------------------------------------
    # Layer 2: Active Impact Hits (Whole Word OR Clip-Masked RTL Syllable)
    # ------------------------------------------------------------------
    shake_rng = random.Random(2026)
    for seg in segments:
        wb = seg.word_box
        dur = max(60, seg.end_ms - seg.start_ms)
        boost_factor = 1.0 + (0.16 + 0.22 * seg.intensity) + (0.08 if seg.is_climax else 0.0)
        boost_sx = fmt_num(style.scale_x * boost_factor, 0)
        boost_sy = fmt_num(style.scale_y * boost_factor, 0)
        hit_bord = fmt_num(style.outline + 2.5 * res_scale * (1.0 + seg.intensity))
        hit_blur = fmt_num(max(2.5, (4.0 + 5.0 * seg.intensity) * res_scale))
        effective_shake = seg.shake_px if seg.shake_px > 0 else (int(round(9 * seg.intensity)) if seg.intensity >= 0.5 else 0)

        if req.granularity == "word" or seg.syllable_box is None:
            # Whole Word Mode — 100% intact Arabic word positioned at exact RTL (cx, cy)
            hit_tags = (
                f"{s_prefix}\\bord{hit_bord}\\shad0\\blur{hit_blur}"
                f"\\1c{palette['highlight_2c']}\\3c{palette['glow_3c']}"
                f"\\fscx{boost_sx}\\fscy{boost_sy}"
                f"\\t(0,{dur},0.55,\\fscx{sx_pct}\\fscy{sy_pct}"
                f"\\1c{palette['primary_1c']}\\blur1.2\\bord{base_bord})"
            )
            if effective_shake >= 2 and dur >= frame_ms * 2:
                events.extend(
                    _shake_events(
                        layer=2,
                        start_ms=seg.start_ms,
                        end_ms=seg.end_ms,
                        style_name=style.name,
                        frame_ms=frame_ms,
                        shake_px=int(round(effective_shake * res_scale)),
                        base_cx=wb.center_x,
                        base_cy=wb.center_y,
                        static_tags=hit_tags,
                        display_text=wb.text,
                        clip_rect=None,
                        rng=shake_rng,
                        max_frames=8 if seg.is_climax else 5,
                    )
                )
            else:
                events.append(
                    {
                        "layer": 2,
                        "start_ms": seg.start_ms,
                        "end_ms": seg.end_ms,
                        "style": style.name,
                        "text": f"{{\\an5\\pos({fmt_num(wb.center_x)},{fmt_num(wb.center_y)}){hit_tags}}}{wb.text}",
                    }
                )
        else:
            # Per Syllable Mode — NEVER break Arabic letters! Keep full connected word + \clip mask
            sb = seg.syllable_box
            lx, rx, ty, by = sb.clip_left_x, sb.clip_right_x, sb.clip_top_y, sb.clip_bottom_y
            base_hit_tags = (
                f"{s_prefix}\\fscx{sx_pct}\\fscy{sy_pct}"
                f"\\bord{hit_bord}\\shad0\\blur{hit_blur}"
                f"\\1c{palette['highlight_2c']}\\3c{palette['glow_3c']}"
                f"\\t(0,{dur},0.6,\\1c{palette['primary_1c']}\\blur1.5\\bord{base_bord})"
            )

            if effective_shake >= 3 and dur >= frame_ms * 2 and seg.intensity >= 0.65:
                events.extend(
                    _shake_events(
                        layer=2,
                        start_ms=seg.start_ms,
                        end_ms=seg.end_ms,
                        style_name=style.name,
                        frame_ms=frame_ms,
                        shake_px=int(round(effective_shake * res_scale)),
                        base_cx=wb.center_x,
                        base_cy=wb.center_y,
                        static_tags=base_hit_tags,
                        display_text=wb.text,
                        clip_rect=(lx, ty, rx, by),
                        rng=shake_rng,
                        max_frames=6 if seg.is_climax else 4,
                    )
                )
            else:
                if plan.clip_style == "slanted_flash":
                    skew = max(8.0, style.fontsize * 0.18)
                    clip_tag = (
                        f"\\clip(m {fmt_num(rx + skew, 0)} {fmt_num(ty, 0)} "
                        f"l {fmt_num(lx + skew, 0)} {fmt_num(ty, 0)} "
                        f"{fmt_num(lx - skew, 0)} {fmt_num(by, 0)} "
                        f"{fmt_num(rx - skew, 0)} {fmt_num(by, 0)})"
                    )
                elif plan.clip_style == "rect_sweep":
                    sweep = max(40, min(180, dur))
                    clip_tag = (
                        f"\\clip({fmt_num(rx)},{fmt_num(ty)},{fmt_num(rx)},{fmt_num(by)})"
                        f"\\t(0,{sweep},\\clip({fmt_num(lx)},{fmt_num(ty)},{fmt_num(rx)},{fmt_num(by)}))"
                    )
                else:
                    clip_tag = f"\\clip({fmt_num(lx)},{fmt_num(ty)},{fmt_num(rx)},{fmt_num(by)})"

                events.append(
                    {
                        "layer": 2,
                        "start_ms": seg.start_ms,
                        "end_ms": seg.end_ms,
                        "style": style.name,
                        "text": (
                            f"{{\\an5\\pos({fmt_num(wb.center_x)},{fmt_num(wb.center_y)})"
                            f"{clip_tag}{base_hit_tags}}}{wb.text}"
                        ),
                    }
                )

    # ------------------------------------------------------------------
    # Layer 3: Climax Echo & Shockwave Ring
    # ------------------------------------------------------------------
    climax_segs = [s for s in segments if s.is_climax]
    for cseg in climax_segs[:2]:
        c_end = min(clip_end_ms, cseg.end_ms + 220)
        c_dur = max(160, c_end - cseg.start_ms)
        if cseg.syllable_box is not None and req.granularity == "syllable":
            cx, cy = cseg.syllable_box.center_x, cseg.syllable_box.center_y
            echo_text = cseg.word_box.text
            echo_cx, echo_cy = cseg.word_box.center_x, cseg.word_box.center_y
        else:
            cx, cy = cseg.word_box.center_x, cseg.word_box.center_y
            echo_text = cseg.word_box.text
            echo_cx, echo_cy = cx, cy

        echo_sx = fmt_num(style.scale_x * 1.42, 0)
        echo_sy = fmt_num(style.scale_y * 1.42, 0)
        events.append(
            {
                "layer": 3,
                "start_ms": cseg.start_ms,
                "end_ms": c_end,
                "style": style.name,
                "text": (
                    f"{{\\an5\\pos({fmt_num(echo_cx)},{fmt_num(echo_cy)})"
                    f"{s_prefix}\\bord{glow_bord}\\shad0\\blur{fmt_num(10.0 * res_scale)}"
                    f"\\1c{palette['highlight_2c']}\\3c{palette['glow_3c']}"
                    f"\\1a&H40&\\3a&H20&\\fscx{sx_pct}\\fscy{sy_pct}"
                    f"\\t(0,{c_dur},0.6,\\fscx{echo_sx}\\fscy{echo_sy}\\alpha&HFF&)}}{echo_text}"
                ),
            }
        )
        events.append(
            _shockwave_ring_event(
                layer=3,
                start_ms=cseg.start_ms,
                end_ms=c_end,
                cx=cx,
                cy=cy,
                style_name=style.name,
                glow_3c=palette["glow_3c"],
                res_scale=res_scale,
            )
        )

    # ------------------------------------------------------------------
    # Layer 4: Procedural \p1 Vector Particles
    # ------------------------------------------------------------------
    events.extend(
        _generate_particles(
            segments=segments,
            particle_style=plan.particle_style,
            palette=palette,
            style_name=style.name,
            res_scale=res_scale,
            clip_end_ms=clip_end_ms,
            max_total_particles=52,
            seed=abs(hash((req.raw_text, req.start_ms, plan.mood))) % 100000,
        )
    )

    # ------------------------------------------------------------------
    # Optional Layer 5: Debug Bounding Boxes (--debug-boxes)
    # ------------------------------------------------------------------
    if req.debug_boxes:
        for wb in word_boxes:
            w = max(2.0, wb.right_x - wb.left_x)
            h = max(2.0, wb.bottom_y - wb.top_y)
            rect = f"m 0 0 l {fmt_num(w, 0)} 0 {fmt_num(w, 0)} {fmt_num(h, 0)} 0 {fmt_num(h, 0)}"
            events.append(
                {
                    "layer": 5,
                    "start_ms": eff_start,
                    "end_ms": eff_end,
                    "style": style.name,
                    "text": (
                        f"{{\\an7\\pos({fmt_num(wb.left_x)},{fmt_num(wb.top_y)})"
                        f"\\bord2\\shad0\\1a&HFF&\\3c&H00FF00&\\3a&H30&\\p1}}{rect}{{\\p0}}"
                    ),
                }
            )
        for seg in segments:
            if seg.syllable_box is not None:
                sb = seg.syllable_box
                w = max(2.0, sb.right_x - sb.left_x)
                h = max(2.0, sb.bottom_y - sb.top_y)
                rect = f"m 0 0 l {fmt_num(w, 0)} 0 {fmt_num(w, 0)} {fmt_num(h, 0)} 0 {fmt_num(h, 0)}"
                events.append(
                    {
                        "layer": 5,
                        "start_ms": seg.start_ms,
                        "end_ms": seg.end_ms,
                        "style": style.name,
                        "text": (
                            f"{{\\an7\\pos({fmt_num(sb.left_x)},{fmt_num(sb.top_y)})"
                            f"\\bord1.5\\shad0\\1a&HFF&\\3c&H00FFFF&\\3a&H20&\\p1}}{rect}{{\\p0}}"
                        ),
                    }
                )

    events.sort(key=lambda e: (e["layer"], e["start_ms"], e["end_ms"]))
    return events


# ---------------------------------------------------------------------------
# End-to-End Pipeline Runner
# ---------------------------------------------------------------------------


def run_pipeline(
    req: WorkerRequest,
    mock_response_path: Optional[str] = None,
) -> dict[str, Any]:
    if not req.raw_text:
        raise ValueError("Subtitle line text is empty.")

    clip_start_ms, clip_end_ms, pad_left_ms, clip_duration_ms = compute_clip_bounds(
        req.start_ms, req.end_ms, req.padding_ms
    )

    layout = ArabicLayoutEngine(req.style, req.play_res_x, req.play_res_y)
    row_boxes, word_boxes = layout.compute_layout(req.raw_text, req.row_extents)
    fps = (
        req.fps_override
        if req.fps_override and req.fps_override > 0
        else probe_video_fps(req.media_file, ffmpeg_path=req.ffmpeg_path)
    )

    with tempfile.TemporaryDirectory(prefix="attack_kfx_") as tmpdir:
        wav_path = Path(tmpdir) / "segment.wav"
        extract_audio_clip(
            media_file=req.media_file,
            clip_start_ms=clip_start_ms,
            clip_duration_ms=clip_duration_ms,
            output_wav=str(wav_path),
            audio_track=req.audio_track,
            ffmpeg_path=req.ffmpeg_path,
        )

        if mock_response_path:
            mock_raw = Path(mock_response_path).read_text(encoding="utf-8")
            plan = ChoreographyPlan.model_validate_json(mock_raw)
        else:
            plan = request_choreography_gemini(
                req=req,
                wav_path=wav_path,
                word_boxes=word_boxes,
                clip_duration_ms=clip_duration_ms,
                pad_left_ms=pad_left_ms,
            )

    palette, timed_segments = reconcile_choreography(
        plan=plan,
        req=req,
        layout=layout,
        word_boxes=word_boxes,
        clip_start_ms=clip_start_ms,
        clip_end_ms=clip_end_ms,
        pad_left_ms=pad_left_ms,
    )

    events = compile_ass_events(
        req=req,
        plan=plan,
        palette=palette,
        row_boxes=row_boxes,
        word_boxes=word_boxes,
        segments=timed_segments,
        fps=fps,
        clip_end_ms=clip_end_ms,
    )

    dialogue_strings = [
        format_dialogue_line(e["layer"], e["start_ms"], e["end_ms"], e["style"], e["text"])
        for e in events
    ]

    return {
        "ok": True,
        "lines": events,
        "dialogue_lines": dialogue_strings,
        "meta": {
            "model": req.model,
            "granularity": req.granularity,
            "mood": plan.mood,
            "reveal_style": plan.reveal_style,
            "particle_style": plan.particle_style,
            "clip_style": plan.clip_style,
            "palette": palette,
            "font_path": layout.font_path,
            "fps": round(fps, 3),
            "clip_start_ms": clip_start_ms,
            "clip_end_ms": clip_end_ms,
            "line_count": len(events),
            "word_count": len(word_boxes),
        },
    }


def _write_json_output(payload: dict[str, Any], output_path: Optional[str]) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if output_path:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text + "\n")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Arabic anime attack KFX worker for Aegisub powered by Gemini."
    )
    parser.add_argument("--input", "-i", dest="input_path", help="Path to UTF-8 JSON request file (default: stdin)")
    parser.add_argument("--output", "--out", "-o", dest="output_path", help="Path to UTF-8 JSON response file (default: stdout)")
    parser.add_argument("--mock-response", dest="mock_response", help="Path to mock ChoreographyPlan JSON (skips live Gemini call)")
    parser.add_argument("--debug-boxes", action="store_true", help="Emit Layer 5 debug bounding-box guides")
    parser.add_argument("--download-ffmpeg", action="store_true", help="Download/update ffmpeg & ffprobe into <config_dir>/bin/")
    parser.add_argument("--config", dest="config_path", help="Optional path to config JSON to update after --download-ffmpeg")
    args = parser.parse_args(argv)

    try:
        if args.download_ffmpeg:
            result = download_ffmpeg(config_path=args.config_path)
            _write_json_output(result, args.output_path)
            return 0

        if args.input_path:
            raw_json = Path(args.input_path).read_text(encoding="utf-8")
        else:
            raw_json = sys.stdin.read()
        data = json.loads(raw_json)
        req = parse_request(data)
        if args.debug_boxes:
            req.debug_boxes = True
        result = run_pipeline(req, mock_response_path=args.mock_response)
        _write_json_output(result, args.output_path)
        return 0
    except Exception as exc:
        err_payload = {
            "ok": False,
            "error": str(exc),
        }
        _write_json_output(err_payload, args.output_path)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

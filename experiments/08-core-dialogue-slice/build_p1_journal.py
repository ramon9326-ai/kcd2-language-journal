#!/usr/bin/env python3
"""Build KCD2 Language Journal Phase P1 native Scaleform GFx screen and PAK.

Generates:
  - Libs/UI/LanguageJournal.gfx (CFX / SWF v8 1920x1080 with embedded DefineFont3
    vector glyphs for Cyrillic, Czech/Polish/French/German diacritics, Japanese CJK,
    and UI icons generated locally via Windows GDI GetGlyphOutlineW — zero copyrighted
    game assets copied into the mod).
  - Libs/UI/UIElements/LanguageJournal.xml (native CFlashUI element on layer 46 with
    mouseevents=1, keyevents=1, cursor=1, controller_input=1, events_exclusive=1).
  - Scripts/Mods/lj_uiprobe.lua (Home toggle, console commands, and audio bridge hooks).
"""
from __future__ import annotations

import ctypes
import hashlib
import io
import json
import shutil
import struct
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile, ZipInfo

try:
    import soundfile as sf
except ImportError:
    sf = None

ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = ROOT.parent.parent
GAME_DEFAULT = Path(r"D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2")
RECORDS_PATH = PROJECT_ROOT / "logs" / "capture_first_enriched.jsonl"
HISTORY_PATH = PROJECT_ROOT / "storage" / "journal_history.jsonl"

OUT_DIR = ROOT / "source_p1"
OUT_PAK = ROOT / "lj_uiprobe_p1_journal.pak"
OUT_MANIFEST = ROOT / "mod_p1.manifest"

LANG_CONFIG = [
    ("ru", "RU", "Russian", "Русский", "none_official"),
    ("cs", "CS", "Czech", "Čeština", "installed"),
    ("en", "EN", "English", "English", "installed"),
    ("pl", "PL", "Polish", "Polski", "not_installed"),
    ("fr", "FR", "French", "Français", "not_installed"),
    ("de", "DE", "German", "Deutsch", "not_installed"),
    ("ja", "JA", "Japanese", "日本語", "not_installed"),
    ("es", "ES", "Spanish", "Español", "not_installed"),
]


def html_safe(text: str) -> str:
    """Clean raw KCD2 localization XML text for Scaleform HTML text fields."""
    t = text.replace("\r\n", "\n").replace("\r", "\n")
    t = t.replace("<br/>", "\n").replace("<br>", "\n").replace("<BR/>", "\n")
    t = t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    t = t.replace("\n", "<br/>")
    return t


def format_world_datetime(log_prefix: str) -> str:
    """Extract 'DD.MM.YYYY HH:MM:SS' from '[2026-11-21 04:33:37.187] [INFO   ] ::'."""
    if "[" in log_prefix and "]" in log_prefix:
        inner = log_prefix.split("[", 1)[1].split("]", 1)[0].strip()
        parts = inner.split(" ")
        if len(parts) >= 2:
            ymd = parts[0].split("-")
            hms = parts[1].split(".")[0]
            if len(ymd) == 3:
                return f"{ymd[2]}.{ymd[1]}.{ymd[0]} {hms}"
    return log_prefix[:19]


def format_pak_info(
    candidates: list[dict] | None,
    pak_cache: dict[str, ZipFile] | None = None,
) -> tuple[str, int]:
    if not candidates:
        return "не найден", 2000
    c0 = candidates[0]
    arch_full = str(c0.get("archive", ""))
    arch = Path(arch_full).name or "?"
    entry_path = str(c0.get("path", ""))
    sz = int(c0.get("size_bytes", 0))
    dur_ms = None
    if sf is not None and arch_full and entry_path:
        arch_p = Path(arch_full)
        if arch_p.is_file():
            try:
                if pak_cache is not None:
                    zf = pak_cache.get(arch_full)
                    if zf is None:
                        zf = ZipFile(arch_p)
                        pak_cache[arch_full] = zf
                    ogg_bytes = zf.read(entry_path)
                else:
                    with ZipFile(arch_p) as zf:
                        ogg_bytes = zf.read(entry_path)
                info = sf.info(io.BytesIO(ogg_bytes))
                dur_ms = max(200, int(round(info.duration * 1000)))
            except (OSError, KeyError, RuntimeError, ValueError):
                dur_ms = None
    if dur_ms is None:
        dur_ms = max(1100, int(sz / 8.5))
    return f"{arch} ({sz / 1024:.1f} KB)", dur_ms


def load_real_project_data(game_dir: Path) -> dict:
    """Load real captured lines and translations from storage history (or seed capture) and game *_xml.pak archives."""
    loc_dir = game_dir / "Localization"
    source_records = HISTORY_PATH if HISTORY_PATH.is_file() else RECORDS_PATH
    records = [
        json.loads(line)
        for line in source_records.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ][:62]
    by_seq = {r["sequence_in_log"]: r for r in records}

    needed_keys = {r["text_key"] for r in records if r.get("text_key")}

    translations: dict[str, dict[str, str]] = {code: {} for code, *_ in LANG_CONFIG}
    for code, _short, xml_name, _native, _vstatus in LANG_CONFIG:
        pak_path = loc_dir / f"{xml_name}_xml.pak"
        if not pak_path.is_file():
            continue
        with ZipFile(pak_path) as z, z.open("text_ui_dialog.xml") as f:
            for _, row in ET.iterparse(f, events=("end",)):
                if row.tag == "Row":
                    cells = row.findall("Cell")
                    if len(cells) >= 2:
                        k = "".join(cells[0].itertext())
                        if k in needed_keys:
                            translations[code][k] = "".join(cells[-1].itertext()).strip()
                            if len(translations[code]) == len(needed_keys):
                                break
                    row.clear()

    all_xml_paks = sorted(p.stem.replace("_xml", "") for p in loc_dir.glob("*_xml.pak"))
    voice_folders = {
        "cs": "czech",
        "en": "english",
        "fr": "french",
        "de": "german",
        "ja": "japanese",
        "es": "spanish",
    }
    voice_packs: dict[str, dict] = {}
    for vcode, vname in voice_folders.items():
        vpaks = sorted(loc_dir.glob(f"{vname}-part*.pak")) if loc_dir.is_dir() else []
        ipl_p = loc_dir / f"IPL_{vname}.pak"
        if ipl_p.is_file():
            vpaks.append(ipl_p)
        tot_b = sum(p.stat().st_size for p in vpaks if p.is_file())
        voice_packs[vcode] = {
            "installed": len(vpaks) > 0,
            "pak_count": len(vpaks),
            "total_gib": round(tot_b / (1024 ** 3), 2),
        }
    cs_voice_ok = voice_packs["cs"]["installed"]
    en_voice_ok = voice_packs["en"]["installed"]

    active_game_voice = "en"
    acf_path = game_dir.resolve().parents[1] / "appmanifest_1771300.acf"
    if acf_path.is_file():
        try:
            import re as _re
            txt = acf_path.read_text(encoding="utf-8", errors="replace")
            m = _re.search(r'"language"\s+"([a-zA-Z]+)"', txt)
            if m:
                rev = {v: k for k, v in voice_folders.items()}
                active_game_voice = rev.get(m.group(1).strip().lower(), "en")
        except OSError:
            pass

    events_meta = []
    pak_cache: dict[str, ZipFile] = {}
    try:
        for r in records:
            seq = int(r["sequence_in_log"])
            k = r.get("text_key") or ""
            vp = r.get("voice_path") or ""
            kl = k.lower()
            vpl = vp.lower()
            if "henry" in kl or "jindr" in kl:
                role = "protagonist"
                src_kind = "conversation"
                conf = "inferred"
                spk_ru, spk_en, spk_cs, spk_pl = "Генри (Герой)", "Henry (Hero)", "Jindřich (Hrdina)", "Henryk (Bohater)"
            elif "open_world" in vpl or "ambient" in vpl or "bark" in vpl:
                role = "ambient"
                src_kind = "ambient_npc"
                conf = "inferred"
                spk_ru, spk_en, spk_cs, spk_pl = "Мир / NPC (Фон)", "World / NPC (Ambient)", "Svět / NPC (Okolí)", "Świat / NPC (Tło)"
            else:
                role = "npc"
                src_kind = "conversation"
                conf = "inferred"
                if "cert" in kl:
                    spk_ru, spk_en, spk_cs, spk_pl = "Сухой Чёрт (NPC)", "Dry Devil (NPC)", "Suchý Čert (NPC)", "Suchy Diabeł (NPC)"
                elif "ptac" in kl:
                    spk_ru, spk_en, spk_cs, spk_pl = "Птачек (NPC)", "Hans Capon (NPC)", "Jan Ptáček (NPC)", "Jan Ptaszek (NPC)"
                else:
                    spk_ru, spk_en, spk_cs, spk_pl = "Собеседник (NPC)", "Speaker (NPC)", "Mluvčí (NPC)", "Rozmówca (NPC)"

            texts = {}
            fallback_map = {
                "ru": (r.get("translations", {}).get("Russian") or [""])[0],
                "cs": (r.get("translations", {}).get("Czech") or [""])[0],
                "en": (r.get("translations", {}).get("English") or [""])[0],
            }
            for code, *_ in LANG_CONFIG:
                raw_t = translations[code].get(k) or fallback_map.get(code) or f"[Ключ {k} отсутствует в {code}]"
                texts[code] = html_safe(raw_t)

            cs_info, cs_dur = format_pak_info(r.get("voice_candidates", {}).get("czech"), pak_cache=pak_cache)
            en_info, en_dur = format_pak_info(r.get("voice_candidates", {}).get("english"), pak_cache=pak_cache)
            events_meta.append(
                {
                    "seq": seq,
                    "time": format_world_datetime(r.get("log_prefix", "")),
                    "game_time": "",
                    "speaker_ru": spk_ru,
                    "speaker_en": spk_en,
                    "speaker_cs": spk_cs,
                    "speaker_pl": spk_pl,
                    "role": role,
                    "source_kind": src_kind,
                    "confidence": conf,
                    "key": k,
                    "cs_pak": cs_info,
                    "en_pak": en_info,
                    "cs_dur_ms": cs_dur,
                    "en_dur_ms": en_dur,
                    "bridge_ready": "1",
                    "texts": texts,
                }
            )
    finally:
        for zf in pak_cache.values():
            try:
                zf.close()
            except OSError:
                pass

    # Event #63 (seq=99): Multi-line long dialogue scroll stress-test assembled from real captured keys
    scroll_seqs = [1, 2, 4, 6, 7, 8, 10, 11]
    ev_by_seq = {e["seq"]: e for e in events_meta}
    cs_multi_dur = sum(ev_by_seq[s]["cs_dur_ms"] for s in scroll_seqs if s in ev_by_seq) + (len(scroll_seqs) - 1) * 350
    en_multi_dur = sum(ev_by_seq[s]["en_dur_ms"] for s in scroll_seqs if s in ev_by_seq) + (len(scroll_seqs) - 1) * 350
    long_texts = {}
    for code, *_ in LANG_CONFIG:
        spk_field = f"speaker_{code}" if code in ("ru", "en", "cs", "pl") else "speaker_en"
        parts = []
        for idx, s in enumerate(scroll_seqs, start=1):
            k = by_seq[s]["text_key"]
            raw_t = translations[code].get(k, "")
            clean_t = html_safe(raw_t).replace("<br/>", " ")
            spk_full = ev_by_seq[s].get(spk_field, ev_by_seq[s]["speaker_en"])
            spk_short = spk_full.split(" (")[0]
            parts.append(f"[{idx}/{len(scroll_seqs)} · {spk_short}] {clean_t}")
        long_texts[code] = "<br/>".join(parts)

    events_meta.append(
        {
            "seq": 99,
            "time": "21.11.2026 04:33..34",
            "game_time": "",
            "speaker_ru": "Сводка сцены (Тест прокрутки 8 реплик)",
            "speaker_en": "Scene Digest (8-line Scroll Test)",
            "speaker_cs": "Souhrn scény (Test posuvu 8 replik)",
            "speaker_pl": "Podsumowanie sceny (Test przewijania)",
            "role": "npc",
            "source_kind": "conversation",
            "confidence": "inferred",
            "key": "hladAZmar_multi_line_scroll_test",
            "cs_pak": "czech-part0.pak (8 записей)",
            "en_pak": "english-part0.pak (8 записей)",
            "cs_dur_ms": cs_multi_dur,
            "en_dur_ms": en_multi_dur,
            "bridge_ready": "1",
            "texts": long_texts,
        }
    )

    return {
        "events": events_meta,
        "installed_xml_paks": all_xml_paks,
        "cs_voice_ok": cs_voice_ok,
        "en_voice_ok": en_voice_ok,
        "voice_packs": voice_packs,
        "active_game_voice": active_game_voice,
    }


# ============================================================================
# SWF / Scaleform GFx Bitstream & DefineFont3 Vector Glyph Compiler (GDI)
# ============================================================================

class BitWriter:
    def __init__(self) -> None:
        self.buf = bytearray()
        self.cur = 0
        self.bit_pos = 0

    def write_ub(self, val: int, nbits: int) -> None:
        for i in range(nbits - 1, -1, -1):
            bit = (val >> i) & 1
            self.cur |= bit << (7 - self.bit_pos)
            self.bit_pos += 1
            if self.bit_pos == 8:
                self.buf.append(self.cur)
                self.cur = 0
                self.bit_pos = 0

    def write_sb(self, val: int, nbits: int) -> None:
        if val < 0:
            val = (1 << nbits) + val
        self.write_ub(val, nbits)

    def align(self) -> None:
        if self.bit_pos > 0:
            self.buf.append(self.cur)
            self.cur = 0
            self.bit_pos = 0

    def to_bytes(self) -> bytes:
        self.align()
        return bytes(self.buf)


def min_sbits(*vals: int) -> int:
    res = 1
    for v in vals:
        if v == 0:
            b = 1
        elif v > 0:
            b = v.bit_length() + 1
        else:
            b = (-v - 1).bit_length() + 1
        if b > res:
            res = b
    return max(1, res)


def encode_rect(xmin: int, xmax: int, ymin: int, ymax: int) -> bytes:
    nb = min_sbits(xmin, xmax, ymin, ymax)
    bw = BitWriter()
    bw.write_ub(nb, 5)
    bw.write_sb(xmin, nb)
    bw.write_sb(xmax, nb)
    bw.write_sb(ymin, nb)
    bw.write_sb(ymax, nb)
    return bw.to_bytes()


class MAT2(ctypes.Structure):
    _fields_ = [
        ("eM11", ctypes.c_uint32),
        ("eM12", ctypes.c_uint32),
        ("eM21", ctypes.c_uint32),
        ("eM22", ctypes.c_uint32),
    ]


class GLYPHMETRICS(ctypes.Structure):
    _fields_ = [
        ("gmBlackBoxX", ctypes.c_uint32),
        ("gmBlackBoxY", ctypes.c_uint32),
        ("gmptGlyphOriginX", ctypes.c_int32),
        ("gmptGlyphOriginY", ctypes.c_int32),
        ("gmCellIncX", ctypes.c_int16),
        ("gmCellIncY", ctypes.c_int16),
    ]


def compile_gdi_glyph_shape(raw: bytes) -> bytes:
    if not raw:
        return b"\x00\x00"
    bw = BitWriter()
    bw.write_ub(1, 4)  # NumFillBits = 1
    bw.write_ub(0, 4)  # NumLineBits = 0

    pos = 0
    c_idx = 0

    def emit_line(dx: int, dy: int) -> None:
        if dx == 0 and dy == 0:
            return
        nb = max(2, min_sbits(dx, dy))
        bw.write_ub(1, 1)  # TypeFlag = Edge
        bw.write_ub(1, 1)  # StraightFlag = 1
        bw.write_ub(nb - 2, 4)
        if dx != 0 and dy != 0:
            bw.write_ub(1, 1)  # GeneralLineFlag = 1
            bw.write_sb(dx, nb)
            bw.write_sb(dy, nb)
        elif dx == 0:
            bw.write_ub(0, 1)
            bw.write_ub(1, 1)  # VertLineFlag = 1
            bw.write_sb(dy, nb)
        else:
            bw.write_ub(0, 1)
            bw.write_ub(0, 1)  # VertLineFlag = 0
            bw.write_sb(dx, nb)

    def emit_curve(cdx: int, cdy: int, adx: int, ady: int) -> None:
        if cdx == 0 and cdy == 0 and adx == 0 and ady == 0:
            return
        nb = max(2, min_sbits(cdx, cdy, adx, ady))
        bw.write_ub(1, 1)  # TypeFlag = Edge
        bw.write_ub(0, 1)  # StraightFlag = 0
        bw.write_ub(nb - 2, 4)
        bw.write_sb(cdx, nb)
        bw.write_sb(cdy, nb)
        bw.write_sb(adx, nb)
        bw.write_sb(ady, nb)

    while pos + 16 <= len(raw):
        cb, _ptype, fx_x, fx_y = struct.unpack_from("<IIii", raw, pos)
        if cb < 16 or pos + cb > len(raw):
            break
        x0 = int(round((fx_x / 65536.0) * 20))
        y0 = int(round(-(fx_y / 65536.0) * 20))

        # StyleChangeRecord
        bw.write_ub(0, 1)  # TypeFlag = 0
        bw.write_ub(0, 1)  # StateNewStyles = 0
        bw.write_ub(0, 1)  # StateLineStyle = 0
        bw.write_ub(0, 1)  # StateFillStyle1 = 0
        bw.write_ub(1 if c_idx == 0 else 0, 1)  # StateFillStyle0
        bw.write_ub(1, 1)  # StateMoveTo = 1
        mb = min_sbits(x0, y0)
        bw.write_ub(mb, 5)
        bw.write_sb(x0, mb)
        bw.write_sb(y0, mb)
        if c_idx == 0:
            bw.write_ub(1, 1)  # FillStyle0 = 1

        cur_x, cur_y = x0, y0
        p = pos + 16
        end = pos + cb
        while p + 4 <= end:
            wtype, cpfx = struct.unpack_from("<HH", raw, p)
            p += 4
            pts = []
            for _ in range(cpfx):
                if p + 8 > end:
                    break
                px, py = struct.unpack_from("<ii", raw, p)
                p += 8
                pts.append(
                    (
                        int(round((px / 65536.0) * 20)),
                        int(round(-(py / 65536.0) * 20)),
                    )
                )
            if wtype == 1:  # TT_PRIM_LINE
                for nx, ny in pts:
                    emit_line(nx - cur_x, ny - cur_y)
                    cur_x, cur_y = nx, ny
            elif wtype == 2 and len(pts) >= 2:  # TT_PRIM_QSPLINE
                for j in range(len(pts) - 1):
                    cx, cy = pts[j]
                    if j == len(pts) - 2:
                        ax, ay = pts[j + 1]
                    else:
                        ax = (cx + pts[j + 1][0]) // 2
                        ay = (cy + pts[j + 1][1]) // 2
                    emit_curve(cx - cur_x, cy - cur_y, ax - cx, ay - cy)
                    cur_x, cur_y = ax, ay
            else:
                for nx, ny in pts:
                    emit_line(nx - cur_x, ny - cur_y)
                    cur_x, cur_y = nx, ny

        if cur_x != x0 or cur_y != y0:
            emit_line(x0 - cur_x, y0 - cur_y)

        pos = end
        c_idx += 1

    bw.write_ub(0, 6)  # EndShapeRecord
    return bw.to_bytes()


def build_define_font3(font_id: int, font_name: str, chars: set[str]) -> bytes:
    """Build a SWF v8 DefineFont3 (tag 75) payload using Windows GDI vector outlines."""
    gdi32 = ctypes.windll.gdi32
    hdc = gdi32.CreateCompatibleDC(0)

    font_names = ["Segoe UI", "Yu Gothic UI", "Segoe UI Symbol"]
    hfonts = [
        gdi32.CreateFontW(-1024, 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 0, 0, fn)
        for fn in font_names
    ]
    mat = MAT2(0x00010000, 0, 0, 0x00010000)
    gm = GLYPHMETRICS()
    GGO_NATIVE = 2

    codepoints = sorted({0, 10, 13, 32, 0xA0} | {ord(c) for c in chars if 0 <= ord(c) <= 0xFFFF})
    shapes: list[bytes] = []
    advances: list[int] = []

    try:
        for cp in codepoints:
            if cp in (0, 10, 13):
                shapes.append(b"\x00\x00")
                advances.append(0)
                continue
            if cp in (32, 0xA0):
                gdi32.SelectObject(hdc, hfonts[0])
                gdi32.GetGlyphOutlineW(hdc, 32, GGO_NATIVE, ctypes.byref(gm), 0, None, ctypes.byref(mat))
                shapes.append(b"\x00\x00")
                advances.append(max(4000, int(gm.gmCellIncX) * 20))
                continue

            ch = chr(cp)
            chosen_hf = hfonts[0]
            for hf in hfonts:
                gdi32.SelectObject(hdc, hf)
                idx_arr = (ctypes.c_uint16 * 1)()
                gdi32.GetGlyphIndicesW(hdc, ch, 1, idx_arr, 1)
                if idx_arr[0] != 0xFFFF:
                    chosen_hf = hf
                    break

            gdi32.SelectObject(hdc, chosen_hf)
            sz = gdi32.GetGlyphOutlineW(hdc, cp, GGO_NATIVE, ctypes.byref(gm), 0, None, ctypes.byref(mat))
            if sz <= 0:
                shapes.append(b"\x00\x00")
                advances.append(max(4000, int(gm.gmCellIncX) * 20))
            else:
                buf = ctypes.create_string_buffer(sz)
                gdi32.GetGlyphOutlineW(hdc, cp, GGO_NATIVE, ctypes.byref(gm), sz, buf, ctypes.byref(mat))
                shapes.append(compile_gdi_glyph_shape(buf.raw))
                advances.append(max(2000, int(gm.gmCellIncX) * 20))
    finally:
        for hf in hfonts:
            gdi32.DeleteObject(hf)
        gdi32.DeleteDC(hdc)

    n = len(codepoints)
    name_bytes = font_name.encode("utf-8") + b"\x00"
    flags = 0x8C  # HasLayout (0x80) | WideOffsets (0x08) | WideCodes (0x04)
    lang_code = 1

    header = struct.pack("<HBBB", font_id, flags, lang_code, len(name_bytes)) + name_bytes + struct.pack("<H", n)

    offsets = []
    cur_off = (n + 1) * 4
    for sh in shapes:
        offsets.append(cur_off)
        cur_off += len(sh)
    offsets.append(cur_off)  # CodeTableOffset

    offset_table = b"".join(struct.pack("<I", o) for o in offsets)
    shape_table = b"".join(shapes)
    code_table = b"".join(struct.pack("<H", cp) for cp in codepoints)

    ascent = 17060
    descent = 5500
    leading = 2400
    layout_header = struct.pack("<hhh", ascent, descent, leading)
    advance_table = b"".join(struct.pack("<h", min(32767, max(-32768, a))) for a in advances)
    bounds_table = b"\x08\x00" * n
    kerning_count = b"\x00\x00"

    return header + offset_table + shape_table + code_table + layout_header + advance_table + bounds_table + kerning_count


def swf_tag(code: int, payload: bytes) -> bytes:
    length = len(payload)
    if length < 0x3F:
        return struct.pack("<H", (code << 6) | length) + payload
    return struct.pack("<HI", (code << 6) | 0x3F, length) + payload


def build_define_edit_text(char_id: int, font_id: int, width_px: int, height_px: int, selectable: bool) -> bytes:
    bounds = encode_rect(0, width_px * 20, 0, height_px * 20)
    # Byte 0: HasText(0x80) | WordWrap(0x40) | Multiline(0x20) | ReadOnly(0x08) | HasTextColor(0x04) | HasFont(0x01) = 0xED
    # Byte 1: HasLayout(0x20) | NoSelect(0x10 if not selectable else 0) | Html(0x02) | UseOutlines(0x01)
    b0 = 0xED
    b1 = 0x23 if selectable else 0x33
    font_height = 440  # 22px default
    rgba = b"\xF2\xE8\xD5\xFF"
    layout = struct.pack("<BHHHh", 0, 0, 0, 0, 60)  # Align=left, margins=0, leading=3px (60 twips)
    var_name = b"\x00"
    init_text = b"\x00"
    return struct.pack("<H", char_id) + bounds + bytes([b0, b1]) + struct.pack("<HH", font_id, font_height) + rgba + layout + var_name + init_text


def build_text_sprite(sprite_id: int, edit_text_id: int) -> bytes:
    # PlaceObject2 (tag 26): Flags=0x26 (HasName|HasMatrix|HasCharacter), Depth=1, CharID=edit_text_id, Matrix=0x00, Name="tField\0"
    place_payload = struct.pack("<BHHB", 0x26, 1, edit_text_id, 0x00) + b"tField\x00"
    inner = swf_tag(26, place_payload) + swf_tag(1, b"") + swf_tag(0, b"")
    return struct.pack("<HH", sprite_id, 1) + inner


# ============================================================================
# ActionScript 2.0 Bytecode Assembler for LanguageJournal.gfx
# ============================================================================

class AS2Builder:
    def __init__(self, pool: list[str] | None = None, pool_map: dict[str, int] | None = None) -> None:
        self.pool = pool if pool is not None else []
        self.pool_map = pool_map if pool_map is not None else {}
        self.code = bytearray()

    def sub_builder(self) -> "AS2Builder":
        return AS2Builder(self.pool, self.pool_map)

    def c_idx(self, s: str) -> int:
        idx = self.pool_map.get(s)
        if idx is None:
            idx = len(self.pool)
            self.pool.append(s)
            self.pool_map[s] = idx
        return idx

    def emit_op(self, op: int, payload: bytes = b"") -> None:
        if op >= 0x80:
            self.code.append(op)
            self.code.extend(struct.pack("<H", len(payload)))
            self.code.extend(payload)
        else:
            self.code.append(op)

    def push(self, *items) -> "AS2Builder":
        buf = bytearray()
        for it in items:
            if it is None:
                buf.append(2)  # null
            elif isinstance(it, bool):
                buf.append(5)
                buf.append(1 if it else 0)
            elif isinstance(it, int):
                buf.append(7)
                buf.extend(struct.pack("<i", it))
            elif isinstance(it, float):
                buf.append(6)
                raw_d = struct.pack("<d", it)
                buf.extend(raw_d[4:8] + raw_d[0:4])  # SWF double: high 32-bit word first, then low 32-bit word
            elif isinstance(it, str):
                ix = self.c_idx(it)
                if ix < 256:
                    buf.append(8)
                    buf.append(ix)
                else:
                    buf.append(9)
                    buf.extend(struct.pack("<H", ix))
            else:
                raise TypeError(f"Unsupported push item: {it!r}")
        self.emit_op(0x96, bytes(buf))
        return self

    def pop(self) -> "AS2Builder":
        self.emit_op(0x17)
        return self

    def get_var(self, name: str) -> "AS2Builder":
        self.push(name)
        self.emit_op(0x1C)
        return self

    def set_var(self) -> "AS2Builder":
        self.emit_op(0x1D)
        return self

    def def_local(self) -> "AS2Builder":
        self.emit_op(0x3C)
        return self

    def get_mem(self) -> "AS2Builder":
        self.emit_op(0x4E)
        return self

    def set_mem(self) -> "AS2Builder":
        self.emit_op(0x4F)
        return self

    def prop(self, name: str) -> "AS2Builder":
        self.push(name)
        self.emit_op(0x4E)
        return self

    def set_prop_const(self, obj_var: str, prop_name: str, val) -> "AS2Builder":
        self.get_var(obj_var).push(prop_name, val).set_mem()
        return self

    def call_func(self, func_name: str, nargs: int) -> "AS2Builder":
        self.push(nargs, func_name)
        self.emit_op(0x3D)
        return self

    def call_meth(self, meth_name: str) -> "AS2Builder":
        # Assumes args and nargs and object are already pushed!
        self.push(meth_name)
        self.emit_op(0x52)
        return self

    def add(self) -> "AS2Builder":
        self.emit_op(0x47)
        return self

    def sub(self) -> "AS2Builder":
        self.emit_op(0x0B)
        return self

    def mul(self) -> "AS2Builder":
        self.emit_op(0x0C)
        return self

    def div(self) -> "AS2Builder":
        self.emit_op(0x0D)
        return self

    def eq(self) -> "AS2Builder":
        self.emit_op(0x49)
        return self

    def lt(self) -> "AS2Builder":
        self.emit_op(0x48)
        return self

    def gt(self) -> "AS2Builder":
        self.emit_op(0x67)
        return self

    def not_(self) -> "AS2Builder":
        self.emit_op(0x12)
        return self

    def dup(self) -> "AS2Builder":
        self.emit_op(0x4C)
        return self

    def ret(self) -> "AS2Builder":
        self.emit_op(0x3E)
        return self

    def get_timer(self) -> "AS2Builder":
        self.emit_op(0x34)
        return self

    def init_array(self, count: int) -> "AS2Builder":
        self.push(count)
        self.emit_op(0x42)
        return self

    def init_object(self, count: int) -> "AS2Builder":
        self.push(count)
        self.emit_op(0x43)
        return self

    def new_object(self, nargs: int, cls_name: str) -> "AS2Builder":
        self.push(nargs, cls_name)
        self.emit_op(0x40)
        return self

    def define_function(self, name: str, params: list[str], body_fn) -> "AS2Builder":
        sub = self.sub_builder()
        body_fn(sub)
        body_bytes = bytes(sub.code)
        hdr = bytearray()
        hdr.extend(name.encode("utf-8") + b"\x00")
        hdr.extend(struct.pack("<H", len(params)))
        for p in params:
            hdr.extend(p.encode("utf-8") + b"\x00")
        hdr.extend(struct.pack("<H", len(body_bytes)))
        self.emit_op(0x9B, bytes(hdr))
        self.code.extend(body_bytes)
        return self

    def if_true(self, then_fn, else_fn=None) -> "AS2Builder":
        # Top of stack is condition. Invert with Not (0x12) and jump over then_block
        self.not_()
        then_b = self.sub_builder()
        then_fn(then_b)
        if else_fn is not None:
            else_b = self.sub_builder()
            else_fn(else_b)
            # At end of then_b, jump over else_b
            then_b.emit_op(0x99, struct.pack("<h", len(else_b.code)))
            self.emit_op(0x9D, struct.pack("<h", len(then_b.code)))
            self.code.extend(then_b.code)
            self.code.extend(else_b.code)
        else:
            self.emit_op(0x9D, struct.pack("<h", len(then_b.code)))
            self.code.extend(then_b.code)
        return self

    def while_loop(self, cond_fn, body_fn) -> "AS2Builder":
        start_pos = len(self.code)
        cond_fn(self)
        self.not_()
        body_b = self.sub_builder()
        body_fn(body_b)
        jump_back_offset = start_pos - (len(self.code) + 5 + len(body_b.code) + 5)
        body_b.emit_op(0x99, struct.pack("<h", jump_back_offset))
        self.emit_op(0x9D, struct.pack("<h", len(body_b.code)))
        self.code.extend(body_b.code)
        return self

    def to_do_action_payload(self) -> bytes:
        pool_buf = bytearray()
        pool_buf.extend(struct.pack("<H", len(self.pool)))
        for s in self.pool:
            pool_buf.extend(s.encode("utf-8") + b"\x00")
        out = bytearray()
        out.append(0x88)
        out.extend(struct.pack("<H", len(pool_buf)))
        out.extend(pool_buf)
        out.extend(self.code)
        out.append(0x00)  # ActionEnd
        return bytes(out)


def build_journal_do_action(data: dict) -> bytes:
    """Assemble the complete ActionScript 2.0 application for LanguageJournal.gfx."""
    b = AS2Builder()

    # 1. Global initialization
    b.get_var("_global").push("gfxExtensions", True).set_mem()
    b.push("g_uiLang", "ru").set_var()
    b.push("g_primaryLang", "ru").set_var()
    b.push("g_primaryVoiceMode", "auto").set_var()
    b.push("g_lane1Lang", "cs").set_var()
    b.push("g_lane2Lang", "en").set_var()
    b.push("g_activeTab", 1).set_var()
    b.push("g_selectedIdx", 0).set_var()
    b.push("g_listOffset", 0).set_var()
    b.push("g_filterRole", "all").set_var()
    b.push("g_searchQuery", "").set_var()
    b.push("g_searchMode", "all").set_var()
    b.push("g_statusMsg", "").set_var()
    b.push("g_lastPlayed", "—").set_var()
    b.push("g_savedCount", 2).set_var()
    b.push("g_abMode", 0).set_var()
    b.push("g_abStartMs", 0).set_var()
    b.push("g_abEndMs", 2000).set_var()
    b.push("g_speedIdx", 1).set_var()
    b.push("g_speedRate", 1.0).set_var()
    b.push("g_speedLbl", "1.0x").set_var()
    b.push("g_loopMode", 0).set_var()
    b.push("g_lastTickMs").get_timer().set_var()
    b.push("g_lastSpaceMs", -1000).set_var()
    b.push("g_playLeadInMs", 0).set_var()
    b.push("g_preloadedSeq", -1).set_var()
    b.push("g_spaceWasDown", False).set_var()
    b.push("g_flySparkFrames", 0).set_var()
    b.push("g_flySparkTotal", 32).set_var()
    b.push("g_flySparkX0", 1310).set_var()
    b.push("g_flySparkY0", 451).set_var()
    b.push("g_tab3PulseFrames", 0).set_var()
    b.push("g_playState", "stopped").set_var()
    b.push("g_playLang", "cs").set_var()
    b.push("g_playPosMs", 0).set_var()
    b.push("g_playDurMs", 2000).set_var()
    b.push("g_viewIndices").init_array(0).set_var()
    b.push("g_convGroups").init_array(0).set_var()
    b.push("g_convOpen", False).set_var()
    b.push("g_selectedConvIdx", 0).set_var()
    b.push("g_convSection", "hero").set_var()
    b.push("g_convLineOffset", 0).set_var()
    b.push("g_convHeroCount", 0).set_var()
    b.push("g_convNpcCount", 0).set_var()
    b.push("g_sortNewestFirst", True).set_var()
    b.push("g_profilesList").init_array(0).set_var()
    b.push("g_profileId", "default").set_var()
    b.push("g_profileName", "Default").set_var()
    b.push("g_profileCount", len(data["events"])).set_var()
    b.push("g_profileOffset", 0).set_var()
    b.push("g_confirmDeleteProfile", "").set_var()
    b.push("g_confirmClearProfile", "").set_var()
    b.push("g_cntAll", len(data["events"])).set_var()
    b.push("g_cntNpc", sum(1 for e in data["events"] if e["role"] == "npc")).set_var()
    b.push("g_cntHero", sum(1 for e in data["events"] if e["role"] == "protagonist")).set_var()
    b.push("g_cntAmb", sum(1 for e in data["events"] if e["role"] == "ambient")).set_var()
    b.push("g_renderSlot", 0).set_var()
    b.push("g_gcClip", None).set_var()
    b.push("g_recordAmbient", False).set_var()

    # Build g_langMeta dictionary: {ru: {code:"RU", native:"Русский", voice:"none_official"}, ...}
    b.push("g_langMeta")
    for code, short, _xml_name, native, vstatus in LANG_CONFIG:
        b.push(
            code,
            "code", short,
            "native", native,
            "voice", vstatus,
        ).init_object(3)
    b.init_object(len(LANG_CONFIG)).set_var()

    # Dynamic installed voice packs dictionary + human-readable info
    vpacks = data.get("voice_packs") or {}
    b.push("g_voiceInstalled")
    for vcode in ("ru", "cs", "en", "pl", "fr", "de", "ja", "es"):
        b.push(vcode, bool(vpacks.get(vcode, {}).get("installed", False)))
    b.init_object(8).set_var()
    b.push("g_activeGameVoice", data.get("active_game_voice", "en")).set_var()
    b.push("g_confirmRemoveLang", "").set_var()
    b.push("g_dlLang", "").set_var()
    b.push("g_dlPct", 0.0).set_var()
    b.push("g_dlGib", "").set_var()
    b.push("g_lastPollMs", 0).set_var()

    # Structured voice pack status for localized Tab IV rendering
    b.push("g_voiceKind")
    for vcode in ("ru", "cs", "en", "pl", "fr", "de", "ja", "es"):
        vp = vpacks.get(vcode, {})
        if vcode in ("ru", "pl"):
            b.push(vcode, "none")
        elif vp.get("installed"):
            b.push(vcode, "installed")
        else:
            b.push(vcode, "missing")
    b.init_object(8).set_var()

    b.push("g_voiceDetail")
    for vcode in ("ru", "cs", "en", "pl", "fr", "de", "ja", "es"):
        vp = vpacks.get(vcode, {})
        if vp.get("installed") and vcode not in ("ru", "pl"):
            b.push(vcode, f" ({vp.get('pak_count', 0)} PAK, {vp.get('total_gib', 0):.2f} GiB)")
        else:
            b.push(vcode, "")
    b.init_object(8).set_var()

    b.push("g_voiceInfo")
    for vcode in ("ru", "cs", "en", "pl", "fr", "de", "ja", "es"):
        vp = vpacks.get(vcode, {})
        if vcode in ("ru", "pl"):
            vinfo = "Не предусмотрена в игре"
        elif vp.get("installed"):
            vinfo = f"УСТАНОВЛЕНА ({vp.get('pak_count', 0)} PAK, {vp.get('total_gib', 0):.2f} GiB)"
        else:
            vinfo = "НЕ УСТАНОВЛЕНА"
        b.push(vcode, vinfo)
    b.init_object(8).set_var()

    events = data["events"]
    cnt_all = len(events)
    cnt_npc = sum(1 for e in events if e["role"] == "npc")
    cnt_hero = sum(1 for e in events if e["role"] == "protagonist")
    cnt_amb = sum(1 for e in events if e["role"] == "ambient")
    cnt_speak = max(0, cnt_all - 1)

    # Load UI strings table g_uiStrings[uiLang] from locales/ui_<lang>.arb
    locales_dir = PROJECT_ROOT / "locales"
    ui_strings: dict[str, dict[str, str]] = {}
    fmt_args = {
        "cnt_all": cnt_all,
        "cnt_npc": cnt_npc,
        "cnt_hero": cnt_hero,
        "cnt_amb": cnt_amb,
        "cnt_speak": cnt_speak,
    }
    tab_overrides = {
        "ru": {
            "tab4": "IV. Профили",
            "tab5": "V. Языки и настройки",
            "list_hdr_4": "ПРОФИЛИ И ПРОХОЖДЕНИЯ",
            "list_hdr_5": "ОБНАРУЖЕННЫЕ ЯЗЫКОВЫЕ ПАКЕТЫ В LOCALIZATION/",
        },
        "en": {
            "tab4": "IV. Profiles",
            "tab5": "V. Languages & Settings",
            "list_hdr_4": "PROFILES & PLAYTHROUGHS",
            "list_hdr_5": "DETECTED LANGUAGE PACKS IN LOCALIZATION/",
        },
        "cs": {
            "tab4": "IV. Profily",
            "tab5": "V. Jazyky a nastavení",
            "list_hdr_4": "PROFILY A PRŮCHODY",
            "list_hdr_5": "NALEZENÉ JAZYKOVÉ BALÍČKY V LOCALIZATION/",
        },
        "pl": {
            "tab4": "IV. Profile",
            "tab5": "V. Języki i ustawienia",
            "list_hdr_4": "PROFILE I PRZEJŚCIA",
            "list_hdr_5": "WYKRYTE PAKIETY JĘZYKOWE W LOCALIZATION/",
        },
    }
    for ucode in ("ru", "en", "cs", "pl"):
        arb_path = locales_dir / f"ui_{ucode}.arb"
        raw_arb = json.loads(arb_path.read_text(encoding="utf-8"))
        udict = {
            k: (v.format(**fmt_args) if isinstance(v, str) and "{" in v else v)
            for k, v in raw_arb.items()
            if not k.startswith("@@")
        }
        for fk in ("f_all", "f_npc", "f_hero", "f_amb"):
            udict[f"{fk}_base"] = str(raw_arb.get(fk, fk)).split(" (")[0]
        udict.update(tab_overrides[ucode])
        ui_strings[ucode] = udict

    b.push("g_uiStrings")
    for ucode, udict in ui_strings.items():
        b.push(ucode)
        for k, v in udict.items():
            b.push(k, v)
        b.init_object(len(udict))
    b.init_object(len(ui_strings)).set_var()

    # Build g_events array from real captured events (newest first, matching Desktop & live unshift)
    events = data["events"]
    b.push("g_events")
    for ev in sorted(events, key=lambda e: int(e.get("seq", 0)), reverse=True):
        # Push texts object
        b.push(
            "seq", ev["seq"],
            "time", ev["time"],
            "game_time", ev["game_time"],
            "speaker_ru", ev["speaker_ru"],
            "speaker_en", ev["speaker_en"],
            "speaker_cs", ev["speaker_cs"],
            "speaker_pl", ev["speaker_pl"],
            "role", ev["role"],
            "source_kind", ev["source_kind"],
            "confidence", ev["confidence"],
            "key", ev["key"],
            "cs_pak", ev["cs_pak"],
            "en_pak", ev["en_pak"],
            "cs_dur_ms", ev["cs_dur_ms"],
            "en_dur_ms", ev["en_dur_ms"],
            "saved", ev["seq"] in (1, 4),
            "study_status", "learning" if ev["seq"] in (1, 4) else "new",
        )
        b.push("texts")
        for lcode, ltxt in ev["texts"].items():
            b.push(lcode, ltxt)
        b.init_object(len(ev["texts"]))
        b.init_object(18)
    b.init_array(len(events)).set_var()
    b.get_var("_root").push("g_playDurMs").get_var("_root").prop("g_events").push(0).get_mem().prop("cs_dur_ms").set_mem()
    b.get_var("_root").push("g_abEndMs").get_var("_root").prop("g_events").push(0).get_mem().prop("cs_dur_ms").set_mem()

    # Global helper: rebuildConvGroups() — builds chronological fixed conversation groups ("Диалог с <NPC>")
    def fn_rebuild_conv_groups(sb: AS2Builder) -> None:
        sb.push("cidx").init_array(0).def_local()
        sb.push("i", 0).def_local()
        sb.push("n").get_var("_root").prop("g_events").prop("length").def_local()
        sb.while_loop(
            lambda c: c.get_var("i").get_var("n").lt(),
            lambda lb: (
                lb.push("ev").get_var("_root").prop("g_events").get_var("i").get_mem().def_local(),
                lb.get_var("ev").prop("source_kind").push("conversation").eq().if_true(
                    lambda k1: k1.get_var("ev").prop("seq").push(99).eq().not_().if_true(
                        lambda k2: k2.get_var("i").push(1).get_var("cidx").call_meth("push").pop()
                    )
                ),
                lb.push("i").get_var("i").push(1).add().set_var(),
            ),
        )
        # Bubble sort cidx by ascending ev.seq so dialogue choices stay in exact spoken order
        sb.push("m").get_var("cidx").prop("length").def_local()
        sb.push("a", 0).def_local()
        sb.while_loop(
            lambda c: c.get_var("a").get_var("m").lt(),
            lambda oa: (
                oa.push("b", 0).def_local(),
                oa.while_loop(
                    lambda c2: c2.get_var("b").get_var("m").push(1).sub().lt(),
                    lambda ib: (
                        ib.push("ia").get_var("cidx").get_var("b").get_mem().def_local(),
                        ib.push("ib2").get_var("cidx").get_var("b").push(1).add().get_mem().def_local(),
                        ib.get_var("_root").prop("g_events").get_var("ia").get_mem().prop("seq").get_var("_root").prop("g_events").get_var("ib2").get_mem().prop("seq").gt().if_true(
                            lambda sw: (
                                sw.get_var("cidx").get_var("b").get_var("ib2").set_mem(),
                                sw.get_var("cidx").get_var("b").push(1).add().get_var("ia").set_mem(),
                            )
                        ),
                        ib.push("b").get_var("b").push(1).add().set_var(),
                    ),
                ),
                oa.push("a").get_var("a").push(1).add().set_var(),
            ),
        )
        sb.push("groups").init_array(0).def_local()
        sb.push("curGrp", None).def_local()
        sb.push("prevSeq", -1000).def_local()
        sb.push("k", 0).def_local()
        sb.while_loop(
            lambda c: c.get_var("k").get_var("m").lt(),
            lambda gl: (
                gl.push("idx").get_var("cidx").get_var("k").get_mem().def_local(),
                gl.push("ev").get_var("_root").prop("g_events").get_var("idx").get_mem().def_local(),
                gl.push("isHero").get_var("ev").prop("role").push("protagonist").eq().def_local(),
                gl.push("evSpk", "").def_local(),
                gl.get_var("isHero").not_().if_true(
                    lambda np0: np0.push("evSpk").get_var("ev").push("speaker_").get_var("_root").prop("g_uiLang").add().get_mem().set_var()
                ),
                gl.push("evGid").get_var("ev").prop("conv_gid").def_local(),
                gl.get_var("evGid").push(None).eq().if_true(lambda u: u.push("evGid", "").set_var()),
                gl.push("evTitle").get_var("ev").prop("conv_title").def_local(),
                gl.get_var("evTitle").push(None).eq().if_true(lambda u: u.push("evTitle", "").set_var()),
                gl.push("needNew", False).def_local(),
                gl.get_var("curGrp").push(None).eq().if_true(lambda t: t.push("needNew", True).set_var()),
                gl.get_var("evGid").push("").eq().not_().if_true(
                    lambda xg: xg.get_var("curGrp").push(None).eq().not_().if_true(
                        lambda xg2: xg2.get_var("curGrp").prop("gid").get_var("evGid").eq().not_().if_true(
                            lambda t: t.push("needNew", True).set_var()
                        )
                    ),
                    lambda legacy_chk: (
                        legacy_chk.get_var("ev").prop("seq").get_var("prevSeq").sub().push(60).gt().if_true(lambda t: t.push("needNew", True).set_var()),
                        legacy_chk.get_var("needNew").not_().if_true(
                            lambda chk: chk.get_var("isHero").not_().if_true(
                                lambda nh: nh.get_var("curGrp").prop("hasHero").not_().if_true(
                                    lambda nh2: nh2.get_var("evSpk").push("").eq().not_().if_true(
                                        lambda chk2: chk2.get_var("curGrp").prop("npc").push("").eq().not_().if_true(
                                            lambda chk3: chk3.get_var("evSpk").get_var("curGrp").prop("npc").eq().not_().if_true(
                                                lambda t: t.push("needNew", True).set_var()
                                            )
                                        )
                                    )
                                )
                            )
                        ),
                    ),
                ),
                gl.get_var("needNew").if_true(
                    lambda nw: (
                        nw.push("arr").init_array(0).def_local(),
                        nw.get_var("idx").push(1).get_var("arr").call_meth("push").pop(),
                        nw.push("curGrp").push("gid").get_var("evGid").push("title").get_var("evTitle").push("npc", "").push("hasHero").get_var("isHero").push("time").get_var("ev").prop("time").push("indices").get_var("arr").init_object(6).set_var(),
                        nw.get_var("curGrp").push(1).get_var("groups").call_meth("push").pop(),
                    ),
                    lambda ap: (
                        ap.get_var("idx").push(1).get_var("curGrp").prop("indices").call_meth("push").pop(),
                        ap.get_var("isHero").if_true(lambda hh: hh.get_var("curGrp").push("hasHero", True).set_mem()),
                    ),
                ),
                gl.get_var("curGrp").prop("npc").push("").eq().if_true(
                    lambda np: np.get_var("evSpk").push("").eq().not_().if_true(
                        lambda npc1: npc1.get_var("curGrp").push("npc").get_var("evSpk").set_mem()
                    )
                ),
                gl.push("prevSeq").get_var("ev").prop("seq").set_var(),
                gl.push("k").get_var("k").push(1).add().set_var(),
            ),
        )
        # Finalize titles ("Диалог с <NPC>"), count sections, filter by g_convSection, reverse newest first
        sb.push("heroCnt", 0).def_local()
        sb.push("npcCnt", 0).def_local()
        sb.push("filtered").init_array(0).def_local()
        sb.push("g", 0).def_local()
        sb.push("gn").get_var("groups").prop("length").def_local()
        sb.while_loop(
            lambda c: c.get_var("g").get_var("gn").lt(),
            lambda fg: (
                fg.push("gr").get_var("groups").get_var("g").get_mem().def_local(),
                fg.push("nm").get_var("gr").prop("npc").def_local(),
                fg.get_var("nm").push("").eq().if_true(lambda d: d.push("nm", "NPC").set_var()),
                fg.push("nm", "", 1, " (NPC)", 1).get_var("nm").call_meth("split").call_meth("join").set_var(),
                fg.get_var("gr").prop("title").push("").eq().if_true(
                    lambda gen_t: (
                        gen_t.push("pfx", "Диалог с ").def_local(),
                        gen_t.get_var("_root").prop("g_uiLang").push("en").eq().if_true(lambda x: x.push("pfx", "Dialogue with ").set_var()),
                        gen_t.get_var("_root").prop("g_uiLang").push("cs").eq().if_true(lambda x: x.push("pfx", "Rozhovor s ").set_var()),
                        gen_t.get_var("_root").prop("g_uiLang").push("pl").eq().if_true(lambda x: x.push("pfx", "Rozmowa z ").set_var()),
                        gen_t.get_var("gr").push("title").get_var("pfx").get_var("nm").add().set_mem(),
                    )
                ),
                fg.get_var("gr").prop("hasHero").if_true(
                    lambda hc: (
                        hc.push("heroCnt").get_var("heroCnt").push(1).add().set_var(),
                        hc.get_var("_root").prop("g_convSection").push("hero").eq().if_true(
                            lambda ph: ph.get_var("gr").push(1).get_var("filtered").call_meth("push").pop()
                        ),
                    ),
                    lambda nc: (
                        nc.push("npcCnt").get_var("npcCnt").push(1).add().set_var(),
                        nc.get_var("_root").prop("g_convSection").push("npc").eq().if_true(
                            lambda pn: pn.get_var("gr").push(1).get_var("filtered").call_meth("push").pop()
                        ),
                    ),
                ),
                fg.push("g").get_var("g").push(1).add().set_var(),
            ),
        )
        sb.get_var("_root").push("g_convHeroCount").get_var("heroCnt").set_mem()
        sb.get_var("_root").push("g_convNpcCount").get_var("npcCnt").set_mem()
        sb.push(0).get_var("filtered").call_meth("reverse").pop()
        sb.get_var("_root").push("g_convGroups").get_var("filtered").set_mem()

    b.define_function("rebuildConvGroups", [], fn_rebuild_conv_groups)

    # Global helper: rebuildViewList() — builds g_viewIndices based on g_activeTab & g_filterRole
    def fn_rebuild_view_list(sb: AS2Builder) -> None:
        sb.call_func("rebuildConvGroups", 0).pop()
        sb.push("out").init_array(0).def_local()
        sb.push("i", 0).def_local()
        sb.push("n").get_var("_root").prop("g_events").prop("length").def_local()
        sb.push("cNpc", 0).def_local()
        sb.push("cHero", 0).def_local()
        sb.push("cAmb", 0).def_local()
        sb.push("cSaved", 0).def_local()
        sb.push("tab").get_var("_root").prop("g_activeTab").def_local()
        sb.push("flt").get_var("_root").prop("g_filterRole").def_local()
        sb.push("sqRaw").get_var("_root").prop("g_searchQuery").def_local()
        sb.push("sq").push("").def_local()
        sb.get_var("sqRaw").push("").eq().not_().if_true(
            lambda lq: lq.push("sq").push(0).get_var("sqRaw").call_meth("toLowerCase").set_var()
        )
        sb.push("sm").get_var("_root").prop("g_searchMode").def_local()

        def cond_i_lt_n(cb: AS2Builder) -> None:
            cb.get_var("i").get_var("n").lt()

        def body_loop(lb: AS2Builder) -> None:
            lb.push("ev").get_var("_root").prop("g_events").get_var("i").get_mem().def_local()
            lb.push("ok", False).def_local()

            # Role match: flt == "all" or ev.role == flt
            lb.push("roleOk", False).def_local()
            lb.get_var("flt").push("all").eq().if_true(
                lambda t: t.push("roleOk", True).set_var(),
                lambda e: e.get_var("ev").prop("role").get_var("flt").eq().if_true(
                    lambda t2: t2.push("roleOk", True).set_var()
                ),
            )

            # Search match: sq == "" or hay.toLowerCase().indexOf(sq) >= 0
            lb.get_var("roleOk").if_true(
                lambda sr: sr.get_var("sq").push("").eq().not_().if_true(
                    lambda chk: (
                        chk.push("hay", "").def_local(),
                        chk.get_var("sm").push("speaker").eq().if_true(
                            lambda sp: sp.push("hay").get_var("ev").prop("speaker_ru").push(" ").add().get_var("ev").prop("speaker_en").add().push(" ").add().get_var("ev").prop("speaker_cs").add().push(" ").add().get_var("ev").prop("speaker_pl").add().set_var(),
                            lambda sp_else: sp_else.get_var("sm").push("datetime").eq().if_true(
                                lambda dt: dt.push("hay").get_var("ev").prop("time").push(" ").add().get_var("ev").prop("game_time").add().set_var(),
                                lambda al: al.push("hay").get_var("ev").prop("speaker_ru").push(" ").add().get_var("ev").prop("speaker_en").add().push(" ").add().get_var("ev").prop("time").add().push(" ").add().get_var("ev").prop("game_time").add().push(" ").add().get_var("ev").prop("key").add().push(" ").add().get_var("ev").prop("texts").prop("ru").add().push(" ").add().get_var("ev").prop("texts").prop("cs").add().push(" ").add().get_var("ev").prop("texts").prop("en").add().set_var(),
                            ),
                        ),
                        chk.get_var("sq").push(1).push(0).get_var("hay").call_meth("toLowerCase").call_meth("indexOf").push(0).lt().if_true(
                            lambda no: no.push("roleOk", False).set_var()
                        ),
                    )
                )
            )

            # Tab 1: World Feed -> all events matching role
            lb.get_var("tab").push(1).eq().if_true(
                lambda t: t.get_var("roleOk").if_true(lambda t2: t2.push("ok", True).set_var())
            )
            # Tab 2: Conversations -> source_kind == "conversation" and roleOk
            lb.get_var("tab").push(2).eq().if_true(
                lambda t: t.get_var("ev").prop("source_kind").push("conversation").eq().if_true(
                    lambda t1: t1.get_var("roleOk").if_true(lambda t2: t2.push("ok", True).set_var())
                )
            )
            # Tab 3: Dictionary -> ev.saved == true and roleOk
            lb.get_var("tab").push(3).eq().if_true(
                lambda t: t.get_var("ev").prop("saved").if_true(
                    lambda t1: t1.get_var("roleOk").if_true(lambda t2: t2.push("ok", True).set_var())
                )
            )
            # Tab 4: Settings -> keep roleOk list in background
            lb.get_var("tab").push(4).eq().if_true(
                lambda t: t.get_var("roleOk").if_true(lambda t2: t2.push("ok", True).set_var())
            )

            lb.get_var("ev").prop("role").push("npc").eq().if_true(
                lambda c1: c1.push("cNpc").get_var("cNpc").push(1).add().set_var()
            )
            lb.get_var("ev").prop("role").push("protagonist").eq().if_true(
                lambda c2: c2.push("cHero").get_var("cHero").push(1).add().set_var()
            )
            lb.get_var("ev").prop("role").push("ambient").eq().if_true(
                lambda c3: c3.push("cAmb").get_var("cAmb").push(1).add().set_var()
            )
            lb.get_var("ev").prop("saved").if_true(
                lambda c4: c4.push("cSaved").get_var("cSaved").push(1).add().set_var()
            )
            lb.get_var("ok").if_true(
                lambda t: t.get_var("i").push(1).get_var("out").call_meth("push").pop()
            )
            lb.push("i").get_var("i").push(1).add().set_var()

        sb.while_loop(cond_i_lt_n, body_loop)
        sb.get_var("_root").push("g_cntAll").get_var("n").set_mem()
        sb.get_var("_root").push("g_cntNpc").get_var("cNpc").set_mem()
        sb.get_var("_root").push("g_cntHero").get_var("cHero").set_mem()
        sb.get_var("_root").push("g_cntAmb").get_var("cAmb").set_mem()
        sb.get_var("_root").push("g_savedCount").get_var("cSaved").set_mem()
        sb.get_var("tab").push(2).eq().if_true(
            lambda t2: t2.get_var("_root").prop("g_convOpen").if_true(
                lambda co: co.get_var("_root").prop("g_selectedConvIdx").get_var("_root").prop("g_convGroups").prop("length").lt().if_true(
                    lambda okc: okc.push("out").get_var("_root").prop("g_convGroups").get_var("_root").prop("g_selectedConvIdx").get_mem().prop("indices").set_var()
                )
            )
        )
        sb.get_var("_root").push("g_sortNewestFirst").get_mem().not_().if_true(
            lambda rv: rv.push(0).get_var("out").call_meth("reverse").pop()
        )
        sb.get_var("_root").push("g_viewIndices").get_var("out").set_mem()

        # If g_listOffset >= out.length, reset g_listOffset = 0
        sb.get_var("_root").prop("g_listOffset").get_var("out").prop("length").lt().not_().if_true(
            lambda t: t.get_var("_root").push("g_listOffset", 0).set_mem()
        )
        # If out.length > 0 and g_selectedIdx is not in out, select out[0]
        sb.get_var("out").prop("length").push(0).gt().if_true(
            lambda t: (
                t.push("found", False).def_local(),
                t.push("j", 0).def_local(),
                t.while_loop(
                    lambda c: c.get_var("j").get_var("out").prop("length").lt(),
                    lambda w: (
                        w.get_var("out").get_var("j").get_mem().get_var("_root").prop("g_selectedIdx").eq().if_true(
                            lambda f: f.push("found", True).set_var()
                        ),
                        w.push("j").get_var("j").push(1).add().set_var(),
                    ),
                ),
                t.get_var("found").not_().if_true(
                    lambda s: s.get_var("_root").push("g_selectedIdx").get_var("out").push(0).get_mem().set_mem()
                ),
            )
        )

    b.define_function("rebuildViewList", [], fn_rebuild_view_list)

    # Global helper: setGlobal(name, val) so functions can update root globals regardless of local scope
    b.define_function(
        "setGlobal",
        ["gName", "gVal"],
        lambda sb: sb.get_var("_root").get_var("gName").get_var("gVal").set_mem(),
    )

    # Helper function: drawBox(mc, x, y, w, h, fillCol, fillAlpha, lineThick, lineCol, lineAlpha)
    def fn_draw_box(sb: AS2Builder) -> None:
        # mc.moveTo(x, y); mc.beginFill(fillCol, fillAlpha); mc.lineStyle(lineThick, lineCol, lineAlpha);
        sb.get_var("fillAlpha").get_var("fillCol").push(2).get_var("mc").call_meth("beginFill").pop()
        sb.get_var("lineAlpha").get_var("lineCol").get_var("lineThick").push(3).get_var("mc").call_meth("lineStyle").pop()
        sb.get_var("y").get_var("x").push(2).get_var("mc").call_meth("moveTo").pop()
        sb.get_var("y").get_var("x").get_var("w").add().push(2).get_var("mc").call_meth("lineTo").pop()
        sb.get_var("y").get_var("h").add().get_var("x").get_var("w").add().push(2).get_var("mc").call_meth("lineTo").pop()
        sb.get_var("y").get_var("h").add().get_var("x").push(2).get_var("mc").call_meth("lineTo").pop()
        sb.get_var("y").get_var("x").push(2).get_var("mc").call_meth("lineTo").pop()
        sb.push(0).get_var("mc").call_meth("endFill").pop()

    b.define_function(
        "drawBox",
        ["mc", "x", "y", "w", "h", "fillCol", "fillAlpha", "lineThick", "lineCol", "lineAlpha"],
        fn_draw_box,
    )

    # Helper function: addText(parent, name, depth, x, y, w, h, sz, colHex, align, txt, selectable)
    def fn_add_text(sb: AS2Builder) -> None:
        sb.push("spriteName", "mc_label").def_local()
        sb.get_var("selectable").if_true(
            lambda t: t.push("spriteName", "mc_textField").set_var()
        )
        # Store holder in local var 'holder': push var name first, then attachMovie return value, then def_local (0x3C)
        sb.push("holder").get_var("depth").get_var("name").get_var("spriteName").push(3).get_var("parent").call_meth("attachMovie").def_local()
        sb.get_var("holder").push("_x").get_var("x").set_mem()
        sb.get_var("holder").push("_y").get_var("y").set_mem()
        sb.get_var("holder").prop("tField").push("noTranslate", True).set_mem()
        sb.get_var("holder").prop("tField").push("html", True).set_mem()
        sb.get_var("holder").prop("tField").push("_width").get_var("w").set_mem()
        sb.get_var("holder").prop("tField").push("_height").get_var("h").set_mem()
        # htmlStr = "<p align='" + align + "'><font face='JournalFont' size='" + sz + "' color='" + colHex + "'>" + txt + "</font></p>"
        sb.get_var("holder").prop("tField").push("htmlText")
        sb.push("<p align='").get_var("align").add().push("'><font face='JournalFont' size='").add().get_var("sz").add().push("' color='").add().get_var("colHex").add().push("'>").add().get_var("txt").add().push("</font></p>").add()
        sb.set_mem()
        sb.get_var("holder").prop("tField").ret()

    b.define_function(
        "addText",
        ["parent", "name", "depth", "x", "y", "w", "h", "sz", "colHex", "align", "txt", "selectable"],
        fn_add_text,
    )

    # Helper function: addButton(parent, name, depth, x, y, w, h, label, sz, fillCol, borderCol, textCol, actType, actVal, enabled)
    def fn_add_button(sb: AS2Builder) -> None:
        sb.push("btn").get_var("depth").get_var("name").push(2).get_var("parent").call_meth("createEmptyMovieClip").def_local()
        sb.get_var("btn").push("_x").get_var("x").set_mem()
        sb.get_var("btn").push("_y").get_var("y").set_mem()
        # drawBox(btn, 0, 0, w, h, fillCol, 95, 1, borderCol, 100)
        sb.push(100).get_var("borderCol").push(1, 95).get_var("fillCol").get_var("h").get_var("w").push(0, 0).get_var("btn").call_func("drawBox", 10).pop()
        # padY = (h - sz - 6) / 2
        sb.push("padY").get_var("h").get_var("sz").sub().push(6).sub().push(2).div().def_local()
        # addText(btn, "lbl", 1, 4, padY, w - 8, h - padY, sz, textCol, "center", label, false)
        sb.push(False).get_var("label").push("center").get_var("textCol").get_var("sz").get_var("h").get_var("padY").sub().get_var("w").push(8).sub().get_var("padY").push(4, 1, "lbl").get_var("btn").call_func("addText", 12).pop()
        sb.get_var("btn").push("actType").get_var("actType").set_mem()
        sb.get_var("btn").push("actVal").get_var("actVal").set_mem()
        sb.get_var("btn").push("tabEnabled", False).set_mem()
        sb.get_var("btn").push("focusEnabled", False).set_mem()

        def on_enabled(eb: AS2Builder) -> None:
            def fn_on_release(rb: AS2Builder) -> None:
                rb.get_var("this").prop("actVal").get_var("this").prop("actType").call_func("handleAction", 2).pop()

            eb.get_var("btn").push("onRelease")
            eb.define_function("", [], fn_on_release)
            eb.set_mem()

        def on_disabled(db: AS2Builder) -> None:
            db.get_var("btn").push("useHandCursor", False).set_mem()

        sb.get_var("enabled").if_true(on_enabled, on_disabled)
        sb.get_var("btn").ret()

    b.define_function(
        "addButton",
        ["parent", "name", "depth", "x", "y", "w", "h", "label", "sz", "fillCol", "borderCol", "textCol", "actType", "actVal", "enabled"],
        fn_add_button,
    )

    # Helper function: notifyLua(eventName, arg1, arg2)
    def fn_notify_lua(sb: AS2Builder) -> None:
        sb.get_var("arg2").push(None).eq().if_true(
            lambda t: t.get_var("arg1").push(None).eq().if_true(
                lambda t1: t1.get_var("eventName").push(1).get_var("flash").prop("external").prop("ExternalInterface").call_meth("call").pop(),
                lambda e1: e1.get_var("arg1").get_var("eventName").push(2).get_var("flash").prop("external").prop("ExternalInterface").call_meth("call").pop(),
            ),
            lambda e: e.get_var("arg2").get_var("arg1").get_var("eventName").push(3).get_var("flash").prop("external").prop("ExternalInterface").call_meth("call").pop(),
        )

    b.define_function("notifyLua", ["eventName", "arg1", "arg2"], fn_notify_lua)

    # Action dispatcher: handleAction(actType, actVal)
    def fn_handle_action(sb: AS2Builder) -> None:
        # 1. close
        sb.get_var("actType").push("close").eq().if_true(
            lambda t: (
                t.push(None, None, "onCloseJournal").call_func("notifyLua", 3).pop(),
                t.push("1", "close", "onJournalAction").call_func("notifyLua", 3).pop(),
            )
        )
        # 2. ui_lang
        sb.get_var("actType").push("ui_lang").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_uiLang").get_var("actVal").set_mem(),
                t.get_var("actVal").push("ui_lang", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        # 3. tab
        sb.get_var("actType").push("tab").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_activeTab").get_var("actVal").set_mem(),
                t.get_var("_root").push("g_convOpen", False).set_mem(),
                t.get_var("_root").push("g_listOffset", 0).set_mem(),
                t.get_var("_root").push("g_convLineOffset", 0).set_mem(),
                t.call_func("rebuildViewList", 0).pop(),
                t.get_var("actVal").push(2).eq().if_true(
                    lambda t2: t2.get_var("_root").prop("g_convGroups").prop("length").push(0).gt().if_true(
                        lambda s0: (
                            s0.get_var("_root").push("g_selectedConvIdx", 0).set_mem(),
                            s0.get_var("_root").prop("g_convGroups").push(0).get_mem().prop("indices").push(0).get_mem().push("select_event").call_func("handleAction", 2).pop(),
                        )
                    )
                ),
                t.get_var("actVal").push("tab", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        # 3b. select_conv / conv_sec / conv_line_prev / conv_line_next
        sb.get_var("actType").push("select_conv").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_selectedConvIdx").get_var("actVal").set_mem(),
                t.get_var("_root").push("g_convOpen", True).set_mem(),
                t.get_var("_root").push("g_convLineOffset", 0).set_mem(),
                t.get_var("_root").prop("g_convGroups").get_var("actVal").get_mem().prop("indices").prop("length").push(0).gt().if_true(
                    lambda sel: sel.get_var("_root").prop("g_convGroups").get_var("actVal").get_mem().prop("indices").push(0).get_mem().push("select_event").call_func("handleAction", 2).pop(),
                    lambda rnd: rnd.call_func("renderJournal", 0).pop(),
                ),
            )
        )
        sb.get_var("actType").push("conv_sec").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_convSection").get_var("actVal").set_mem(),
                t.get_var("_root").push("g_listOffset", 0).set_mem(),
                t.get_var("_root").push("g_selectedConvIdx", 0).set_mem(),
                t.get_var("_root").push("g_convLineOffset", 0).set_mem(),
                t.call_func("rebuildConvGroups", 0).pop(),
                t.get_var("_root").prop("g_convGroups").prop("length").push(0).gt().if_true(
                    lambda sel: sel.get_var("_root").prop("g_convGroups").push(0).get_mem().prop("indices").push(0).get_mem().push("select_event").call_func("handleAction", 2).pop(),
                    lambda rnd: rnd.call_func("renderJournal", 0).pop(),
                ),
            )
        )
        sb.get_var("actType").push("conv_line_prev").eq().if_true(
            lambda t: (
                t.get_var("_root").prop("g_convLineOffset").push(0).gt().if_true(
                    lambda p: (
                        p.push("no").get_var("_root").prop("g_convLineOffset").push(6).sub().def_local(),
                        p.get_var("no").push(0).lt().if_true(lambda z: z.push("no", 0).set_var()),
                        p.get_var("_root").push("g_convLineOffset").get_var("no").set_mem(),
                    )
                ),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("conv_line_next").eq().if_true(
            lambda t: (
                t.get_var("_root").prop("g_selectedConvIdx").get_var("_root").prop("g_convGroups").prop("length").lt().if_true(
                    lambda p: (
                        p.push("clen").get_var("_root").prop("g_convGroups").get_var("_root").prop("g_selectedConvIdx").get_mem().prop("indices").prop("length").def_local(),
                        p.get_var("_root").prop("g_convLineOffset").push(6).add().get_var("clen").lt().if_true(
                            lambda nx: nx.get_var("_root").push("g_convLineOffset").get_var("_root").prop("g_convLineOffset").push(6).add().set_mem()
                        ),
                    )
                ),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        # 4. primary_lang
        sb.get_var("actType").push("primary_lang").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_primaryLang").get_var("actVal").set_mem(),
                t.get_var("actVal").push("primary_lang", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        # 5. primary_voice_mode
        sb.get_var("actType").push("primary_voice_mode").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_primaryVoiceMode").get_var("actVal").set_mem(),
                t.get_var("actVal").push("primary_voice_mode", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        # 6. lane1_lang
        sb.get_var("actType").push("lane1_lang").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_lane1Lang").get_var("actVal").set_mem(),
                t.get_var("actVal").push("lane1_lang", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        # 7. lane2_lang
        sb.get_var("actType").push("lane2_lang").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_lane2Lang").get_var("actVal").set_mem(),
                t.get_var("actVal").push("lane2_lang", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        # 8. select_event
        sb.get_var("actType").push("select_event").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_selectedIdx").get_var("actVal").set_mem(),
                t.get_var("_root").push("g_abMode", 0).set_mem(),
                t.get_var("_root").push("g_abStartMs", 0).set_mem(),
                t.push("selEv").get_var("_root").prop("g_events").get_var("actVal").get_mem().def_local(),
                t.get_var("_root").push("g_abEndMs").get_var("selEv").prop("cs_dur_ms").set_mem(),
                t.get_var("_root").push("g_playDurMs").get_var("selEv").prop("cs_dur_ms").set_mem(),
                t.get_var("_root").push("g_playPosMs", 0).set_mem(),
                t.get_var("_root").push("g_playLeadInMs", 0).set_mem(),
                t.get_var("_root").push("g_playState", "stopped").set_mem(),
                t.get_var("actVal").push("select_event", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.get_var("selEv").prop("seq").push("preload_seq", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.get_var("_root").push("g_preloadedSeq").get_var("selEv").prop("seq").set_mem(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        # 9. filter_role
        sb.get_var("actType").push("filter_role").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_filterRole").get_var("actVal").set_mem(),
                t.get_var("_root").push("g_listOffset", 0).set_mem(),
                t.call_func("rebuildViewList", 0).pop(),
                t.get_var("actVal").push("filter_role", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        # 9b. cycle_search_mode ("all" -> "speaker" -> "datetime" -> "all") & clear_search
        sb.get_var("actType").push("cycle_search_mode").eq().if_true(
            lambda t: (
                t.get_var("_root").prop("g_searchMode").push("all").eq().if_true(
                    lambda m1: m1.get_var("_root").push("g_searchMode", "speaker").set_mem(),
                    lambda e1: e1.get_var("_root").prop("g_searchMode").push("speaker").eq().if_true(
                        lambda m2: m2.get_var("_root").push("g_searchMode", "datetime").set_mem(),
                        lambda m3: m3.get_var("_root").push("g_searchMode", "all").set_mem(),
                    ),
                ),
                t.get_var("_root").push("g_listOffset", 0).set_mem(),
                t.call_func("rebuildViewList", 0).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("clear_search").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_searchQuery", "").set_mem(),
                t.get_var("_root").push("g_listOffset", 0).set_mem(),
                t.call_func("rebuildViewList", 0).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        # 10. play_voice (sends selected event's seq to Lua bridge for arbitrary-line PAK playback)
        sb.get_var("actType").push("play_voice").eq().if_true(
            lambda t: (
                t.push("curEv").get_var("_root").prop("g_events").get_var("_root").prop("g_selectedIdx").get_mem().def_local(),
                t.push("curSeq").get_var("curEv").prop("seq").def_local(),
                t.get_var("_root").push("g_lastTickMs").get_timer().set_mem(),
                t.get_var("curSeq").get_var("_root").prop("g_preloadedSeq").eq().if_true(
                    lambda pr: pr.get_var("_root").push("g_playLeadInMs", 110).set_mem(),
                    lambda np: np.get_var("_root").push("g_playLeadInMs", 320).set_mem(),
                ),
                t.get_var("_root").push("g_preloadedSeq").get_var("curSeq").set_mem(),
                t.get_var("_root").push("g_playState", "playing").set_mem(),
                t.get_var("_root").push("g_playPosMs", 0).set_mem(),
                t.get_var("actVal").push("cs").eq().if_true(
                    lambda tc: (
                        tc.get_var("_root").push("g_playLang", "cs").set_mem(),
                        tc.get_var("_root").push("g_playDurMs").get_var("curEv").prop("cs_dur_ms").set_mem(),
                        tc.get_var("_root").push("g_lastPlayed").push("▶ ИГРАЕТ CS #").get_var("curSeq").add().set_mem(),
                        tc.push(None).get_var("curSeq").push("onPlayCzech").call_func("notifyLua", 3).pop(),
                        tc.get_var("curSeq").push(":cs").add().push("play_seq", "onJournalAction").call_func("notifyLua", 3).pop(),
                    )
                ),
                t.get_var("actVal").push("en").eq().if_true(
                    lambda te: (
                        te.get_var("_root").push("g_playLang", "en").set_mem(),
                        te.get_var("_root").push("g_playDurMs").get_var("curEv").prop("en_dur_ms").set_mem(),
                        te.get_var("_root").push("g_lastPlayed").push("▶ ИГРАЕТ EN #").get_var("curSeq").add().set_mem(),
                        te.push(None).get_var("curSeq").push("onPlayEnglish").call_func("notifyLua", 3).pop(),
                        te.get_var("curSeq").push(":en").add().push("play_seq", "onJournalAction").call_func("notifyLua", 3).pop(),
                    ),
                    lambda e2: e2.get_var("actVal").push("cs").eq().not_().if_true(
                        lambda toth: (
                            toth.get_var("_root").push("g_playLang").get_var("actVal").set_mem(),
                            toth.get_var("_root").push("g_playDurMs").get_var("curEv").prop("cs_dur_ms").set_mem(),
                            toth.get_var("_root").push("g_lastPlayed").push("▶ ИГРАЕТ ").get_var("actVal").add().push(" #").add().get_var("curSeq").add().set_mem(),
                            toth.get_var("curSeq").push(":").add().get_var("actVal").add().push("play_seq", "onJournalAction").call_func("notifyLua", 3).pop(),
                        )
                    ),
                ),
                t.get_var("_root").prop("g_abMode").push(0).eq().if_true(
                    lambda ab0: ab0.get_var("_root").push("g_abEndMs").get_var("_root").prop("g_playDurMs").set_mem()
                ),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        # 10b. pause_voice (toggle pause/resume, or play from start when stopped/ended)
        sb.get_var("actType").push("pause_voice").eq().if_true(
            lambda t: (
                t.get_var("_root").prop("g_playState").push("playing").eq().if_true(
                    lambda tp: (
                        tp.get_var("_root").push("g_playState", "paused").set_mem(),
                        tp.get_var("_root").push("g_lastPlayed", "⏸ Пауза").set_mem(),
                        tp.push("1", "pause_voice", "onJournalAction").call_func("notifyLua", 3).pop(),
                        tp.call_func("renderJournal", 0).pop(),
                    ),
                    lambda e1: e1.get_var("_root").prop("g_playState").push("paused").eq().if_true(
                        lambda tr: (
                            tr.get_var("_root").push("g_playState", "playing").set_mem(),
                            tr.get_var("_root").push("g_lastTickMs").get_timer().set_mem(),
                            tr.get_var("_root").push("g_playLeadInMs", 0).set_mem(),
                            tr.get_var("_root").push("g_lastPlayed", "▶ Воспроизведение").set_mem(),
                            tr.push("1", "pause_voice", "onJournalAction").call_func("notifyLua", 3).pop(),
                            tr.call_func("renderJournal", 0).pop(),
                        ),
                        lambda st: st.get_var("_root").prop("g_playLang").push("play_voice").call_func("handleAction", 2).pop(),
                    ),
                ),
            )
        )
        # 10c. repeat_voice (restart current clip from 0)
        sb.get_var("actType").push("repeat_voice").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_playState", "playing").set_mem(),
                t.get_var("_root").push("g_playPosMs", 0).set_mem(),
                t.get_var("_root").push("g_playLeadInMs", 80).set_mem(),
                t.get_var("_root").push("g_lastTickMs").get_timer().set_mem(),
                t.get_var("_root").push("g_lastPlayed", "↻ Повтор сначала").set_mem(),
                t.push("1", "repeat_voice", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        # 10c2. toggle_loop (persistent Loop ON / OFF toggle)
        sb.get_var("actType").push("toggle_loop").eq().if_true(
            lambda t: (
                t.get_var("_root").prop("g_loopMode").push(0).eq().if_true(
                    lambda lon: (
                        lon.get_var("_root").push("g_loopMode", 1).set_mem(),
                        lon.push(1, "toggle_loop", "onJournalAction").call_func("notifyLua", 3).pop(),
                        lon.get_var("_root").prop("g_playState").push("ended").eq().if_true(
                            lambda p1: p1.get_var("_root").prop("g_playLang").push("play_voice").call_func("handleAction", 2).pop(),
                            lambda chk: chk.get_var("_root").prop("g_playState").push("stopped").eq().if_true(
                                lambda p2: p2.get_var("_root").prop("g_playLang").push("play_voice").call_func("handleAction", 2).pop(),
                                lambda rd: rd.call_func("renderJournal", 0).pop(),
                            ),
                        ),
                    ),
                    lambda loff: (
                        loff.get_var("_root").push("g_loopMode", 0).set_mem(),
                        loff.push(0, "toggle_loop", "onJournalAction").call_func("notifyLua", 3).pop(),
                        loff.call_func("renderJournal", 0).pop(),
                    ),
                ),
            )
        )
        # 10d. seek_ratio (actVal = float ratio 0..0.98)
        # Moves playhead to selected position; starts audio ONLY if already playing!
        sb.get_var("actType").push("seek_ratio").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_playPosMs").get_var("actVal").get_var("_root").prop("g_playDurMs").mul().set_mem(),
                t.get_var("_root").prop("g_playState").push("playing").eq().not_().if_true(
                    lambda np: (
                        np.get_var("_root").prop("g_playState").push("ended").eq().if_true(
                            lambda e: e.get_var("_root").push("g_playState", "paused").set_mem()
                        ),
                        np.get_var("_root").push("g_lastPlayed", "⏸ Выбрана позиция (Пробел — играть)").set_mem(),
                    )
                ),
                t.get_var("actVal").push("seek_ratio", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.call_func("updatePlayerBar", 0).pop(),
            )
        )
        # 11. stop_voice
        sb.get_var("actType").push("stop_voice").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_playState", "stopped").set_mem(),
                t.get_var("_root").push("g_playPosMs", 0).set_mem(),
                t.get_var("_root").push("g_playLeadInMs", 0).set_mem(),
                t.get_var("_root").push("g_lastPlayed", "■ Остановлено").set_mem(),
                t.push("1", "stop", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        # 11b. list_prev / list_next (scroll left chronological event list by 5)
        sb.get_var("actType").push("list_prev").eq().if_true(
            lambda t: (
                t.get_var("_root").prop("g_listOffset").push(0).gt().if_true(
                    lambda tp: (
                        tp.push("no").get_var("_root").prop("g_listOffset").push(5).sub().def_local(),
                        tp.get_var("no").push(0).lt().if_true(lambda z: z.push("no", 0).set_var()),
                        tp.get_var("_root").push("g_listOffset").get_var("no").set_mem(),
                    )
                ),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("list_next").eq().if_true(
            lambda t: (
                t.push("lstLen").get_var("_root").prop("g_viewIndices").prop("length").def_local(),
                t.get_var("_root").prop("g_activeTab").push(2).eq().if_true(
                    lambda t2: t2.get_var("_root").prop("g_convOpen").not_().if_true(
                        lambda c2: c2.push("lstLen").get_var("_root").prop("g_convGroups").prop("length").set_var()
                    )
                ),
                t.get_var("_root").prop("g_listOffset").push(5).add().get_var("lstLen").lt().if_true(
                    lambda tn: tn.get_var("_root").push("g_listOffset").get_var("_root").prop("g_listOffset").push(5).add().set_mem()
                ),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("toggle_sort").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_sortNewestFirst").get_var("_root").prop("g_sortNewestFirst").not_().set_mem(),
                t.get_var("_root").push("g_listOffset", 0).set_mem(),
                t.call_func("rebuildViewList", 0).pop(),
                t.call_func("rebuildConvGroups", 0).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        # 12. prev_event / next_event
        sb.get_var("actType").push("prev_event").eq().if_true(
            lambda t: t.get_var("_root").prop("g_selectedIdx").push(0).gt().if_true(
                lambda tp: tp.get_var("_root").prop("g_selectedIdx").push(1).sub().push("select_event").call_func("handleAction", 2).pop()
            )
        )
        sb.get_var("actType").push("next_event").eq().if_true(
            lambda t: t.get_var("_root").prop("g_selectedIdx").push(len(events) - 1).lt().if_true(
                lambda tn: tn.get_var("_root").prop("g_selectedIdx").push(1).add().push("select_event").call_func("handleAction", 2).pop()
            )
        )
        # 13. toggle_ab / set_ab_a / set_ab_b
        sb.get_var("actType").push("set_ab_a").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_abStartMs").get_var("_root").prop("g_playPosMs").set_mem(),
                t.get_var("_root").prop("g_abEndMs").get_var("_root").prop("g_abStartMs").push(250).add().lt().if_true(
                    lambda fix: fix.get_var("_root").push("g_abEndMs").get_var("_root").prop("g_playDurMs").set_mem()
                ),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("set_ab_b").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_abEndMs").get_var("_root").prop("g_playPosMs").set_mem(),
                t.get_var("_root").prop("g_abEndMs").get_var("_root").prop("g_abStartMs").push(250).add().lt().if_true(
                    lambda fix: fix.get_var("_root").push("g_abEndMs").get_var("_root").prop("g_abStartMs").push(250).add().set_mem()
                ),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("toggle_ab").eq().if_true(
            lambda t: (
                t.get_var("_root").prop("g_abMode").push(0).eq().if_true(
                    lambda t1: (
                        t1.get_var("_root").push("g_abMode", 1).set_mem(),
                        t1.get_var("_root").prop("g_abEndMs").push(1).lt().if_true(
                            lambda fx: fx.get_var("_root").push("g_abEndMs").get_var("_root").prop("g_playDurMs").set_mem()
                        ),
                        t1.push("rA").get_var("_root").prop("g_abStartMs").get_var("_root").prop("g_playDurMs").div().def_local(),
                        t1.get_var("rA").push("seek_ratio").call_func("handleAction", 2).pop(),
                    ),
                    lambda e1: e1.get_var("_root").push("g_abMode", 0).set_mem(),
                ),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        # 14. save_word / copy_text / cycle_speed (1.0x -> 0.75x -> 0.5x -> 1.25x -> 1.0x) / export_vocab / open_export_dir
        sb.get_var("actType").push("cycle_speed").eq().if_true(
            lambda t: (
                t.get_var("_root").prop("g_speedIdx").push(1).eq().if_true(
                    lambda s0: (
                        s0.get_var("_root").push("g_speedIdx", 0).set_mem(),
                        s0.get_var("_root").push("g_speedRate", 0.75).set_mem(),
                        s0.get_var("_root").push("g_speedLbl", "0.75x").set_mem(),
                    ),
                    lambda e1: e1.get_var("_root").prop("g_speedIdx").push(0).eq().if_true(
                        lambda s3: (
                            s3.get_var("_root").push("g_speedIdx", 3).set_mem(),
                            s3.get_var("_root").push("g_speedRate", 0.5).set_mem(),
                            s3.get_var("_root").push("g_speedLbl", "0.5x").set_mem(),
                        ),
                        lambda e2: e2.get_var("_root").prop("g_speedIdx").push(3).eq().if_true(
                            lambda s2: (
                                s2.get_var("_root").push("g_speedIdx", 2).set_mem(),
                                s2.get_var("_root").push("g_speedRate", 1.25).set_mem(),
                                s2.get_var("_root").push("g_speedLbl", "1.25x").set_mem(),
                            ),
                            lambda s1: (
                                s1.get_var("_root").push("g_speedIdx", 1).set_mem(),
                                s1.get_var("_root").push("g_speedRate", 1.0).set_mem(),
                                s1.get_var("_root").push("g_speedLbl", "1.0x").set_mem(),
                            ),
                        ),
                    ),
                ),
                t.get_var("_root").prop("g_speedRate").push("set_speed", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.get_var("_root").prop("g_playState").push("ended").eq().if_true(
                    lambda rp: rp.get_var("_root").prop("g_playLang").push("play_voice").call_func("handleAction", 2).pop(),
                    lambda nr: nr.call_func("renderJournal", 0).pop(),
                ),
            )
        )
        sb.get_var("actType").push("cycle_status").eq().if_true(
            lambda t: (
                t.push("curEv").get_var("_root").prop("g_events").get_var("_root").prop("g_selectedIdx").get_mem().def_local(),
                t.get_var("curEv").prop("study_status").push("new").eq().if_true(
                    lambda s1: s1.get_var("curEv").push("study_status", "learning").set_mem(),
                    lambda e1: e1.get_var("curEv").prop("study_status").push("learning").eq().if_true(
                        lambda s2: s2.get_var("curEv").push("study_status", "learned").set_mem(),
                        lambda s0: s0.get_var("curEv").push("study_status", "new").set_mem(),
                    ),
                ),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("export_vocab").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_lastPlayed", "✓ Словарь экспортирован в storage/exports/").set_mem(),
                t.push("1", "export_vocab", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("open_export_dir").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_lastPlayed", "✓ Открыта папка storage/exports/").set_mem(),
                t.push("1", "open_export_dir", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("install_voice").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_dlLang").get_var("actVal").set_mem(),
                t.get_var("_root").push("g_lastPlayed").push("⬇ Консоль Steam открыта · Команда download_depot скопирована (Ctrl+V и Enter) для ").get_var("actVal").add().set_mem(),
                t.get_var("actVal").push("install_voice", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("rescan_packs").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_lastPlayed", "↻ Папка Localization/ проверена").set_mem(),
                t.push("1", "rescan_packs", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("cancel_dl_voice").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_dlLang", "").set_mem(),
                t.get_var("_root").push("g_lastPlayed", "■ Ожидание загрузки в Steam остановлено").set_mem(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("clear_dl_cache").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_dlLang", "").set_mem(),
                t.get_var("_root").push("g_lastPlayed", "✓ Кэш Language Journal очищен").set_mem(),
                t.push("1", "clear_dl_cache", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("install_desktop").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_lastPlayed", "✓ Установка Desktop (ярлыки на рабочий стол и в Пуск)...").set_mem(),
                t.push("1", "install_desktop", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("select_profile").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_profileId").get_var("actVal").set_mem(),
                t.push("pi", 0).def_local(),
                t.while_loop(
                    lambda c: c.get_var("pi").get_var("_root").prop("g_profilesList").prop("length").lt(),
                    lambda lp: (
                        lp.push("pr").get_var("_root").prop("g_profilesList").get_var("pi").get_mem().def_local(),
                        lp.get_var("pr").prop("id").get_var("actVal").eq().if_true(
                            lambda hit: (
                                hit.get_var("_root").push("g_profileName").get_var("pr").prop("name").set_mem(),
                                hit.get_var("_root").push("g_profileCount").get_var("pr").prop("count").set_mem(),
                            )
                        ),
                        lp.push("pi").get_var("pi").push(1).add().set_var(),
                    ),
                ),
                t.get_var("_root").push("g_lastPlayed").push("✓ Профиль: ").get_var("_root").prop("g_profileName").add().set_mem(),
                t.get_var("actVal").push("select_profile", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("cycle_profile").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_lastPlayed", "◀ ▶ Переключение профиля...").set_mem(),
                t.push("1", "cycle_profile", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("new_profile").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_lastPlayed", "+ Создание нового профиля прохождения...").set_mem(),
                t.push("1", "new_profile", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("delete_profile").eq().if_true(
            lambda t: (
                t.get_var("_root").prop("g_profileId").push("default").eq().if_true(
                    lambda blk: blk.get_var("_root").push("g_lastPlayed", "✕ Нельзя удалить базовый профиль Default!").set_mem(),
                    lambda chk: chk.get_var("_root").prop("g_profilesList").prop("length").push(2).lt().if_true(
                        lambda blk2: blk2.get_var("_root").push("g_lastPlayed", "✕ Нельзя удалить последний профиль!").set_mem(),
                        lambda ask: (
                            ask.get_var("_root").push("g_confirmDeleteProfile").get_var("_root").prop("g_profileId").set_mem(),
                            ask.get_var("_root").push("g_lastPlayed").push("⚠ Удалить профиль «").get_var("_root").prop("g_profileName").add().push("»? Нажмите 'Подтвердить' или 'Отмена'.").add().set_mem(),
                        ),
                    ),
                ),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("cancel_delete_profile").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_confirmDeleteProfile", "").set_mem(),
                t.get_var("_root").push("g_lastPlayed", "Отмена удаления профиля").set_mem(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("confirm_delete_profile").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_confirmDeleteProfile", "").set_mem(),
                t.get_var("actVal").push("default").eq().if_true(
                    lambda blk: blk.get_var("_root").push("g_lastPlayed", "✕ Нельзя удалить базовый профиль Default!").set_mem(),
                    lambda ok: (
                        ok.get_var("_root").push("g_lastPlayed", "✓ Удаление профиля...").set_mem(),
                        ok.get_var("actVal").push("confirm_delete_profile", "onJournalAction").call_func("notifyLua", 3).pop(),
                    ),
                ),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("clear_dialogs").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_confirmClearProfile").get_var("_root").prop("g_profileId").set_mem(),
                t.get_var("_root").push("g_lastPlayed").push("⚠ Очистить все реплики профиля «").get_var("_root").prop("g_profileName").add().push("»? Нажмите 'Подтвердить' или 'Отмена'.").add().set_mem(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("cancel_clear_dialogs").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_confirmClearProfile", "").set_mem(),
                t.get_var("_root").push("g_lastPlayed", "Отмена очистки диалогов").set_mem(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("confirm_clear_dialogs").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_confirmClearProfile", "").set_mem(),
                t.get_var("_root").push("g_lastPlayed", "✓ Очистка диалогов профиля...").set_mem(),
                t.get_var("actVal").push("confirm_clear_dialogs", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("profile_scroll_up").eq().if_true(
            lambda t: (
                t.get_var("_root").prop("g_profileOffset").push(0).gt().if_true(
                    lambda d: d.get_var("_root").push("g_profileOffset").get_var("_root").prop("g_profileOffset").push(1).sub().set_mem()
                ),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("profile_scroll_down").eq().if_true(
            lambda t: (
                t.get_var("_root").prop("g_profileOffset").push(8).add().get_var("_root").prop("g_profilesList").prop("length").lt().if_true(
                    lambda d: d.get_var("_root").push("g_profileOffset").get_var("_root").prop("g_profileOffset").push(1).add().set_mem()
                ),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("toggle_ambient").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_recordAmbient").get_var("_root").prop("g_recordAmbient").not_().set_mem(),
                t.get_var("_root").prop("g_recordAmbient").if_true(
                    lambda on: on.get_var("_root").push("g_lastPlayed", "✓ Запись фоновых звуков (Ambient): ВКЛ").set_mem(),
                    lambda off: off.get_var("_root").push("g_lastPlayed", "■ Запись фоновых звуков (Ambient): ВЫКЛ").set_mem(),
                ),
                t.push("1", "toggle_ambient", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("remove_voice").eq().if_true(
            lambda t: (
                t.get_var("actVal").get_var("_root").prop("g_activeGameVoice").eq().if_true(
                    lambda blk: blk.get_var("_root").push("g_lastPlayed", "✕ Нельзя удалить основной язык игры! Сначала переключите в Steam.").set_mem(),
                    lambda ask: (
                        ask.get_var("_root").push("g_confirmRemoveLang").get_var("actVal").set_mem(),
                        ask.get_var("_root").push("g_lastPlayed").push("⚠ Удалить озвучку ").get_var("actVal").add().push("? Придётся качать заново! Нажмите 'Подтвердить' или 'Отмена'.").add().set_mem(),
                    ),
                ),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("cancel_remove_voice").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_confirmRemoveLang", "").set_mem(),
                t.get_var("_root").push("g_lastPlayed", "Отмена удаления озвучки").set_mem(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("confirm_remove_voice").eq().if_true(
            lambda t: (
                t.get_var("_root").push("g_confirmRemoveLang", "").set_mem(),
                t.get_var("actVal").get_var("_root").prop("g_activeGameVoice").eq().if_true(
                    lambda blk: blk.get_var("_root").push("g_lastPlayed", "✕ Нельзя удалить основной язык игры! Сначала переключите в Steam.").set_mem(),
                    lambda ok: (
                        ok.get_var("_root").prop("g_voiceInstalled").get_var("actVal").push(False).set_mem(),
                        ok.get_var("_root").prop("g_voiceKind").get_var("actVal").push("missing").set_mem(),
                        ok.get_var("_root").prop("g_voiceDetail").get_var("actVal").push("").set_mem(),
                        ok.get_var("_root").push("g_lastPlayed").push("✓ Озвучка удалена (").get_var("actVal").add().push(")").add().set_mem(),
                        ok.get_var("actVal").push("remove_voice", "onJournalAction").call_func("notifyLua", 3).pop(),
                    ),
                ),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("save_word").eq().if_true(
            lambda t: (
                t.push("curEv").get_var("_root").prop("g_events").get_var("_root").prop("g_selectedIdx").get_mem().def_local(),
                t.push("newSt", "learning").def_local(),
                t.get_var("curEv").prop("saved").if_true(
                    lambda rem: (
                        rem.get_var("curEv").push("saved", False).set_mem(),
                        rem.push("newSt", "remove").set_var(),
                        rem.get_var("_root").push("g_savedCount").get_var("_root").prop("g_savedCount").push(1).sub().set_mem(),
                        rem.get_var("_root").push("g_flySparkFrames", 0).set_mem(),
                    ),
                    lambda addw: (
                        addw.get_var("curEv").push("saved", True).set_mem(),
                        addw.push("newSt", "learning").set_var(),
                        addw.get_var("_root").push("g_savedCount").get_var("_root").prop("g_savedCount").push(1).add().set_mem(),
                        addw.get_var("_root").push("g_flySparkX0", 1310).set_mem(),
                        addw.get_var("actVal").push("card1").eq().if_true(
                            lambda y1: y1.get_var("_root").push("g_flySparkY0", 164).set_mem(),
                            lambda e1: e1.get_var("actVal").push("lane2").eq().if_true(
                                lambda y3: y3.get_var("_root").push("g_flySparkY0", 687).set_mem(),
                                lambda y2: y2.get_var("_root").push("g_flySparkY0", 451).set_mem(),
                            ),
                        ),
                        addw.get_var("_root").push("g_flySparkTotal", 32).set_mem(),
                        addw.get_var("_root").push("g_flySparkFrames", 32).set_mem(),
                    ),
                ),
                t.push("aSec").get_var("_root").prop("g_abStartMs").push(100).div().push(1).get_var("Math").call_meth("floor").push(10).div().def_local(),
                t.push("bSec").get_var("_root").prop("g_abEndMs").push(100).div().push(1).get_var("Math").call_meth("floor").push(10).div().def_local(),
                t.push("savePayload").get_var("curEv").prop("seq").push(":").add().get_var("newSt").add().push(":").add().get_var("aSec").add().push(":").add().get_var("bSec").add().def_local(),
                t.call_func("rebuildViewList", 0).pop(),
                t.get_var("savePayload").push("save_word", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        sb.get_var("actType").push("copy_text").eq().if_true(
            lambda t: (
                t.push("curEv").get_var("_root").prop("g_events").get_var("_root").prop("g_selectedIdx").get_mem().def_local(),
                t.push("copyPayload").get_var("curEv").prop("seq").push(":").add().get_var("_root").prop("g_primaryLang").add().push(":").add().get_var("_root").prop("g_lane1Lang").add().push(":").add().get_var("_root").prop("g_lane2Lang").add().def_local(),
                t.get_var("_root").push("g_lastPlayed", "✓ Карточка скопирована в буфер обмена Windows (Ctrl+V)").set_mem(),
                t.get_var("copyPayload").push("copy_text", "onJournalAction").call_func("notifyLua", 3).pop(),
                t.call_func("renderJournal", 0).pop(),
            )
        )
        # 15. scroll_up / scroll_down on a lane text field (actVal = "tf_lane0" | "tf_lane1" | "tf_lane2")
        sb.get_var("actType").push("scroll_up").eq().if_true(
            lambda t: (
                t.push("tf").get_var("_root").prop("g_rootMC").get_var("actVal").get_mem().def_local(),
                t.get_var("tf").prop("scroll").push(1).gt().if_true(
                    lambda ts: ts.get_var("tf").push("scroll").get_var("tf").prop("scroll").push(2).sub().set_mem()
                ),
                t.get_var("actVal").push("scroll_up", "onJournalAction").call_func("notifyLua", 3).pop(),
            )
        )
        sb.get_var("actType").push("scroll_down").eq().if_true(
            lambda t: (
                t.push("tf").get_var("_root").prop("g_rootMC").get_var("actVal").get_mem().def_local(),
                t.get_var("tf").push("scroll").get_var("tf").prop("scroll").push(2).add().set_mem(),
                t.get_var("actVal").push("scroll_down", "onJournalAction").call_func("notifyLua", 3).pop(),
            )
        )

    b.define_function("handleAction", ["actType", "actVal"], fn_handle_action)

    # Helper function to render a language selector row:
    # drawLangSelector(parent, baseDepth, xStart, yPos, currentLang, actType)
    def fn_draw_lang_selector(sb: AS2Builder) -> None:
        for idx, (lcode, lshort, _xml, lnative, _vst) in enumerate(LANG_CONFIG):
            bx = idx * 72
            btn_w = 68
            lbl = f"{lshort} {lnative[:3]}" if lcode != "ja" else "JA 日本語"
            sb.push("isSel").get_var("currentLang").push(lcode).eq().def_local()
            sb.push("bgC", 0x262018).def_local()
            sb.push("bdC", 0x5E4E35).def_local()
            sb.push("txC", "#C8BCA4").def_local()
            sb.get_var("isSel").if_true(
                lambda t: (
                    t.push("bgC", 0x7A5C24).set_var(),
                    t.push("bdC", 0xF5D97E).set_var(),
                    t.push("txC", "#FFF6D6").set_var(),
                )
            )
            sb.push("btnName", "lsel_").get_var("actType").add().push(f"_{lcode}").add().def_local()
            sb.push(True, lcode).get_var("actType").get_var("txC").get_var("bdC").get_var("bgC").push(14, lbl, 28, btn_w).get_var("yPos").get_var("xStart").push(bx).add().get_var("baseDepth").push(idx).add().get_var("btnName").get_var("parent").call_func("addButton", 15).pop()

    b.define_function(
        "drawLangSelector",
        ["parent", "baseDepth", "xStart", "yPos", "currentLang", "actType"],
        fn_draw_lang_selector,
    )

    # Helper function to render voice button for a given language code:
    # drawVoiceControl(parent, depth, xPos, yPos, wBtn, langCode, ui)
    def fn_draw_voice_control(sb: AS2Builder) -> None:
        sb.push("vName", "vbtn_").get_var("depth").add().def_local()
        sb.push("hasV").get_var("_root").prop("g_voiceInstalled").get_var("langCode").get_mem().def_local()
        sb.get_var("hasV").if_true(
            lambda ok: (
                ok.push("pKey").push("play_").get_var("langCode").add().def_local(),
                ok.push("pTx", "#E8FFF8").def_local(),
                ok.push("pBd", 0x4DB89C).def_local(),
                ok.push("pBg", 0x1C4238).def_local(),
                ok.get_var("langCode").push("cs").eq().if_true(
                    lambda c1: (c1.push("pTx", "#E8FFE8").set_var(), c1.push("pBd", 0x5CB85C).set_var(), c1.push("pBg", 0x234D23).set_var())
                ),
                ok.get_var("langCode").push("en").eq().if_true(
                    lambda c2: (c2.push("pTx", "#E6F4FF").set_var(), c2.push("pBd", 0x4DA3FF).set_var(), c2.push("pBg", 0x1D3F66).set_var())
                ),
                ok.push(True).get_var("langCode").push("play_voice").get_var("pTx").get_var("pBd").get_var("pBg").push(15).get_var("ui").get_var("pKey").get_mem().push(30).get_var("wBtn").get_var("yPos").get_var("xPos").get_var("depth").get_var("vName").get_var("parent").call_func("addButton", 15).pop(),
            ),
            lambda no: (
                no.push("noLbl").get_var("ui").push("no_voice_").get_var("langCode").add().get_mem().def_local(),
                no.push(False, "", "noop", "#9E8F78", 0x4A3F30, 0x211C16, 14).get_var("noLbl").push(30).get_var("wBtn").get_var("yPos").get_var("xPos").get_var("depth").get_var("vName").get_var("parent").call_func("addButton", 15).pop(),
            ),
        )

    b.define_function(
        "drawVoiceControl",
        ["parent", "depth", "xPos", "yPos", "wBtn", "langCode", "ui"],
        fn_draw_voice_control,
    )

    # Helper: updatePlayerBar() — updates timeline fill, knob position, and timer text without full re-render
    def fn_update_player_bar(sb: AS2Builder) -> None:
        sb.push("r").get_var("_root").prop("g_rootMC").def_local()
        sb.push("dur").get_var("_root").prop("g_playDurMs").def_local()
        sb.get_var("dur").push(1).lt().if_true(lambda t: t.push("dur", 1000).set_var())
        sb.push("ratio").get_var("_root").prop("g_playPosMs").get_var("dur").div().def_local()
        sb.get_var("ratio").push(0).lt().if_true(lambda t: t.push("ratio", 0).set_var())
        sb.get_var("ratio").push(1).gt().if_true(lambda t: t.push("ratio", 1).set_var())
        sb.get_var("r").prop("seekFill").push("_xscale").get_var("ratio").push(100).mul().set_mem()
        sb.get_var("r").prop("seekKnob").push("_x").push(82).get_var("ratio").push(1742).mul().add().set_mem()
        # Timer text: pos_s / dur_s
        sb.push("posT").get_var("_root").prop("g_playPosMs").push(100).div().call_func("Math.floor", 1) if False else None
        sb.push("posSec").get_var("_root").prop("g_playPosMs").push(1000).div().def_local()
        sb.push("durSec").get_var("dur").push(1000).div().def_local()
        sb.push("pTenths").get_var("posSec").push(10).mul().push(0.5).add().def_local()
        sb.push("dTenths").get_var("durSec").push(10).mul().push(0.5).add().def_local()
        # Format integer tenths in pure AS2: int(x) = x - (x % 1) or Math.round
        sb.get_var("pTenths").push(1).get_var("Math").call_meth("round").push(10).div().push("pVal").set_var() if False else None
        sb.push("pVal").get_var("pTenths").push(1).get_var("Math").call_meth("floor").push(10).div().def_local()
        sb.push("dVal").get_var("dTenths").push(1).get_var("Math").call_meth("floor").push(10).div().def_local()
        sb.push("tStr").get_var("_root").prop("g_lastPlayed").push(" · ").add().get_var("pVal").add().push("s / ").add().get_var("dVal").add().push("s | В словаре: ").add().get_var("_root").prop("g_savedCount").add().def_local()
        sb.get_var("r").prop("pLast").prop("tField").push("htmlText").push("<p align='left'><font face='JournalFont' size='14' color='#F5D97E'>").get_var("tStr").add().push("</font></p>").add().set_mem()

    b.define_function("updatePlayerBar", [], fn_update_player_bar)

    # Helper: updateSparkClip() — creates/updates the flying golden badge toward III. Словарь
    def fn_update_spark_clip(sb: AS2Builder) -> None:
        sb.push("r").get_var("_root").prop("g_rootMC").def_local()
        sb.get_var("_root").prop("g_flySparkFrames").push(0).gt().if_true(
            lambda vis: (
                vis.push("sp").get_var("r").prop("mc_flySpark").def_local(),
                vis.get_var("sp").push(None).eq().if_true(
                    lambda mk: (
                        mk.push("sp").push(950, "mc_flySpark", 2).get_var("r").call_meth("createEmptyMovieClip").set_var(),
                        mk.push(80, 0xFFF8B0, 2, 35, 0xFFE066, 38, 136, -6, -6).get_var("sp").call_func("drawBox", 10).pop(),
                        mk.push(100, 0xFFF49A, 2, 98, 0xA87A14, 26, 124, 0, 0).get_var("sp").call_func("drawBox", 10).pop(),
                        mk.push(False, "★ +1", "center", "#FFFCE0", 14, 22, 116, 2, 4, 2, "spTxt").get_var("sp").call_func("addText", 12).pop(),
                    )
                ),
                vis.push("tot").get_var("_root").prop("g_flySparkTotal").def_local(),
                vis.get_var("tot").push(1).lt().if_true(lambda fx: fx.push("tot", 32).set_var()),
                vis.push("u").push(1.0).get_var("_root").prop("g_flySparkFrames").get_var("tot").div().sub().def_local(),
                vis.get_var("u").push(0).lt().if_true(lambda u0: u0.push("u", 0).set_var()),
                vis.get_var("u").push(1.0).gt().if_true(lambda u1: u1.push("u", 1.0).set_var()),
                vis.push("arc").get_var("u").push(1.0).get_var("u").sub().mul().def_local(),
                vis.push("cx").get_var("_root").prop("g_flySparkX0").push(860).get_var("_root").prop("g_flySparkX0").sub().get_var("u").mul().add().push(140).get_var("arc").mul().sub().def_local(),
                vis.push("cy").get_var("_root").prop("g_flySparkY0").push(52).get_var("_root").prop("g_flySparkY0").sub().get_var("u").mul().add().push(140).get_var("arc").mul().sub().def_local(),
                vis.get_var("sp").push("_x").get_var("cx").set_mem(),
                vis.get_var("sp").push("_y").get_var("cy").set_mem(),
                vis.get_var("sp").push("_visible", True).set_mem(),
            ),
            lambda hide: hide.get_var("r").prop("mc_flySpark").push(None).eq().not_().if_true(
                lambda h2: h2.get_var("r").prop("mc_flySpark").push("_visible", False).set_mem()
            ),
        )

    b.define_function("updateSparkClip", [], fn_update_spark_clip)

    # Debounced Spacebar / external TogglePause handler
    def fn_toggle_pause(sb: AS2Builder) -> None:
        sb.push("nowMs").get_timer().def_local()
        sb.push("diff").get_var("nowMs").get_var("_root").prop("g_lastSpaceMs").sub().def_local()
        sb.get_var("diff").push(0).lt().if_true(lambda d: d.push("diff", 1000).set_var())
        sb.get_var("diff").push(150).lt().not_().if_true(
            lambda go: (
                go.get_var("_root").push("g_lastSpaceMs").get_var("nowMs").set_mem(),
                go.get_var("_root").prop("g_playState").push("playing").eq().if_true(
                    lambda p1: p1.push("1", "pause_voice").call_func("handleAction", 2).pop(),
                    lambda e1: e1.get_var("_root").prop("g_playState").push("paused").eq().if_true(
                        lambda p2: p2.push("1", "pause_voice").call_func("handleAction", 2).pop(),
                        lambda p3: p3.get_var("_root").prop("g_playLang").push("play_voice").call_func("handleAction", 2).pop(),
                    ),
                ),
            )
        )

    b.define_function("fc_togglePause", [], fn_toggle_pause)

    # Master render function: renderJournal()
    def fn_render_journal(sb: AS2Builder) -> None:
        # Defer removal of previous g_rootMC to next onEnterFrame to avoid Scaleform GFx use-after-free inside onRelease
        sb.get_var("_root").prop("g_rootMC").push(None).eq().not_().if_true(
            lambda prev: (
                prev.get_var("_root").prop("g_rootMC").push("_visible", False).set_mem(),
                prev.get_var("_root").prop("g_gcClip").push(None).eq().not_().if_true(
                    lambda oldgc: oldgc.push(0).get_var("_root").prop("g_gcClip").call_meth("removeMovieClip").pop()
                ),
                prev.get_var("_root").push("g_gcClip").get_var("_root").prop("g_rootMC").set_mem(),
            )
        )
        sb.get_var("_root").push("g_renderSlot").push(1).get_var("_root").prop("g_renderSlot").sub().set_mem()
        sb.push("rDepth").push(10).get_var("_root").prop("g_renderSlot").add().def_local()
        sb.push("rName").push("journalRoot_").get_var("_root").prop("g_renderSlot").add().def_local()
        sb.push("r").get_var("rDepth").get_var("rName").push(2).get_var("_root").call_meth("createEmptyMovieClip").def_local()
        sb.get_var("_root").push("g_rootMC").get_var("r").set_mem()

        # Current UI dictionary and selected event
        sb.push("ui").get_var("g_uiStrings").get_var("g_uiLang").get_mem().def_local()
        sb.push("ev").get_var("g_events").get_var("g_selectedIdx").get_mem().def_local()

        # 1. Fullscreen dark backdrop (absorbs clicks so background menu doesn't get clicked)
        sb.push("bg").push(1, "bgModal", 2).get_var("r").call_meth("createEmptyMovieClip").def_local()
        sb.push(0, 0x000000, 0, 88, 0x080706, 1080, 1920, 0, 0).get_var("bg").call_func("drawBox", 10).pop()
        sb.get_var("bg").push("useHandCursor", False).set_mem()
        sb.get_var("bg").push("onPress").define_function("", [], lambda _: None).set_mem()

        # 2. Main Journal Window Frame (x=50, y=32, w=1820, h=1016)
        sb.push(100, 0xA6894C, 2, 98, 0x16130F, 1016, 1820, 32, 50).get_var("r").call_func("drawBox", 10).pop()
        # Top header bar (x=54, y=36, w=1812, h=58)
        sb.push(100, 0x6E5830, 1, 100, 0x221C14, 58, 1812, 36, 54).get_var("r").call_func("drawBox", 10).pop()

        # Title (single-line fit)
        sb.push(False).get_var("ui").prop("title").push("left", "#F2D680", 16, 36, 290, 50, 68, 5, "hdrTitle").get_var("r").call_func("addText", 12).pop()

        # 5 Section Tabs (x=366..1182)
        tabs = [
            (1, "tab1", 366, 146),
            (2, "tab2", 518, 128),
            (3, "tab3", 652, 148),
            (4, "tab4", 806, 152),
            (5, "tab5", 964, 218),
        ]
        for tid, tkey, tx, tw in tabs:
            sb.push("tSel").get_var("g_activeTab").push(tid).eq().def_local()
            sb.push("tBg", 0x2A2319).def_local()
            sb.push("tBd", 0x6B5838).def_local()
            sb.push("tTx", "#D4C6AA").def_local()
            sb.get_var("tSel").if_true(
                lambda t: (
                    t.push("tBg", 0x7A5C24).set_var(),
                    t.push("tBd", 0xF5D97E).set_var(),
                    t.push("tTx", "#FFF8DC").set_var(),
                )
            )
            if tid == 3:
                sb.push("tLbl").get_var("ui").prop(tkey).push(" (").add().get_var("_root").prop("g_savedCount").add().push(")").add().def_local()
                sb.get_var("_root").prop("g_tab3PulseFrames").push(0).gt().if_true(
                    lambda pl: (
                        pl.push("tBg", 0xB88A28).set_var(),
                        pl.push("tBd", 0xFFF49A).set_var(),
                        pl.push("tTx", "#FFFFFF").set_var(),
                    )
                )
            else:
                sb.push("tLbl").get_var("ui").prop(tkey).def_local()
            sb.push(True, tid, "tab").get_var("tTx").get_var("tBd").get_var("tBg").push(15).get_var("tLbl").push(36, tw, 47, tx, 20 + tid, f"tab_{tid}").get_var("r").call_func("addButton", 15).pop()

        # UI Language Selector (x=1195..1615)
        sb.push(False).get_var("ui").prop("ui_label").push("right", "#C8B898", 15, 32, 95, 52, 1190, 30, "uiLangLbl").get_var("r").call_func("addText", 12).pop()
        for uidx, (ucode, ushort) in enumerate([("ru", "RU"), ("en", "EN"), ("cs", "CS"), ("pl", "PL")]):
            ux = 1292 + uidx * 54
            sb.push("uSel").get_var("g_uiLang").push(ucode).eq().def_local()
            sb.push("uBg", 0x262018).def_local()
            sb.push("uBd", 0x5E4E35).def_local()
            sb.push("uTx", "#C8BCA4").def_local()
            sb.get_var("uSel").if_true(
                lambda t: (
                    t.push("uBg", 0x3D5A78).set_var(),
                    t.push("uBd", 0x8CC4FF).set_var(),
                    t.push("uTx", "#FFFFFF").set_var(),
                )
            )
            sb.push(True, ucode, "ui_lang").get_var("uTx").get_var("uBd").get_var("uBg").push(14, ushort, 32, 48, 49, ux, 35 + uidx, f"uil_{ucode}").get_var("r").call_func("addButton", 15).pop()

        # Close button (x=1630, y=47, w=220, h=36)
        sb.push(True, "1", "close", "#FFD8D8", 0xC85A5A, 0x582020, 15).get_var("ui").prop("close").push(36, 220, 47, 1630, 45, "btnClose").get_var("r").call_func("addButton", 15).pop()

        # 3. Sub-header / Context & Quick Mode Bar (y=100, h=46)
        def render_subheader_tabs123(sh: AS2Builder) -> None:
            sh.push(100, 0x4A3C24, 1, 95, 0x1C1812, 46, 540, 100, 66).get_var("r").call_func("drawBox", 10).pop()
            sh.push(100, 0x4A3C24, 1, 95, 0x1C1812, 46, 1230, 100, 620).get_var("r").call_func("drawBox", 10).pop()

            # Left sub-header: Dynamic Filter buttons
            filters = [
                ("all", "f_all_base", "g_cntAll", 74, 118),
                ("npc", "f_npc_base", "g_cntNpc", 198, 124),
                ("protagonist", "f_hero_base", "g_cntHero", 328, 128),
                ("ambient", "f_amb_base", "g_cntAmb", 462, 136),
            ]
            for fidx, (fval, fkey, cnt_var, fx, fw) in enumerate(filters):
                sh.push("fSel").get_var("g_filterRole").push(fval).eq().def_local()
                sh.push("fBg", 0x262018).def_local()
                sh.push("fBd", 0x5A4A30).def_local()
                sh.push("fTx", "#C4B69C").def_local()
                sh.get_var("fSel").if_true(
                    lambda t: (
                        t.push("fBg", 0x5C4822).set_var(),
                        t.push("fBd", 0xE2C470).set_var(),
                        t.push("fTx", "#FFF4D0").set_var(),
                    )
                )
                sh.push("fLbl").get_var("ui").prop(fkey).push(" (").add().get_var("_root").prop(cnt_var).add().push(")").add().def_local()
                sh.push(True, fval, "filter_role").get_var("fTx").get_var("fBd").get_var("fBg").push(14).get_var("fLbl").push(30, fw, 108, fx, 50 + fidx, f"flt_{fidx}").get_var("r").call_func("addButton", 15).pop()

            # Right sub-header: Selected Event Metadata + Search mode
            sh.push("mSpkKey").push("speaker_").get_var("g_uiLang").add().def_local()
            sh.push("metaStr").get_var("ui").prop("rec_lbl").get_var("ev").prop("seq").add().push(" · ").add().get_var("ev").prop("time").add().push(" · ").add().get_var("ev").get_var("mSpkKey").get_mem().add().def_local()
            sh.get_var("ev").prop("game_time").push("").eq().not_().if_true(
                lambda gm: gm.push("metaStr").get_var("metaStr").push(" · ").add().get_var("ev").prop("game_time").add().set_var()
            )
            sh.push(False).get_var("metaStr").push("left", "#E2D2B0", 14, 32, 720, 111, 634, 60, "metaTxt").get_var("r").call_func("addText", 12).pop()

            sh.push("smLbl", "Фильтр: Все").def_local()
            sh.get_var("_root").prop("g_searchMode").push("speaker").eq().if_true(
                lambda sm1: sm1.push("smLbl", "Фильтр: Имя").set_var(),
                lambda sm_else: sm_else.get_var("_root").prop("g_searchMode").push("datetime").eq().if_true(
                    lambda sm2: sm2.push("smLbl", "Фильтр: Дата·ч").set_var()
                ),
            )
            sh.push(True, "1", "cycle_search_mode", "#FFE699", 0x8C7343, 0x262018, 13).get_var("smLbl").push(30, 180, 108, 1612, 62, "btnSearchMode").get_var("r").call_func("addButton", 15).pop()
            sh.push(True, "1", "clear_search", "#FFD0B8", 0x805040, 0x2E1D18, 14, "×", 30, 40, 108, 1798, 63, "btnSearchClear").get_var("r").call_func("addButton", 15).pop()

            quick_modes = [
                (0, "mode_short", 1360, 130),
                (3, "mode_long", 1496, 130),
                (len(events) - 1, "mode_scroll", 1632, 208),
            ]
            for qidx, (ev_idx, qkey, qx, qw) in enumerate(quick_modes):
                sh.push("qSel").get_var("g_selectedIdx").push(ev_idx).eq().def_local()
                sh.push("qBg", 0x28221A).def_local()
                sh.push("qBd", 0x685636).def_local()
                sh.push("qTx", "#D0C2A8").def_local()
                sh.get_var("qSel").if_true(
                    lambda t: (
                        t.push("qBg", 0x6E5220).set_var(),
                        t.push("qBd", 0xF5D97E).set_var(),
                        t.push("qTx", "#FFF8DC").set_var(),
                    )
                )
                sh.push(True, ev_idx, "select_event").get_var("qTx").get_var("qBd").get_var("qBg").push(13).get_var("ui").prop(qkey).push(30, qw, 108, qx, 65 + qidx, f"qm_{qidx}").get_var("r").call_func("addButton", 15).pop()

        def render_subheader_tabs45(sh: AS2Builder) -> None:
            sh.push(100, 0x4A3C24, 1, 95, 0x1C1812, 46, 1784, 100, 66).get_var("r").call_func("drawBox", 10).pop()
            sh.get_var("g_activeTab").push(4).eq().if_true(
                lambda t4: (
                    t4.push("pHdr").push("Активный профиль: ").get_var("_root").prop("g_profileName").add().push(" (").add().get_var("_root").prop("g_profileCount").add().push(" реплик)").add().def_local(),
                    t4.push(False).get_var("pHdr").push("left", "#F5D97E", 15, 32, 1740, 111, 82, 60, "metaTxt").get_var("r").call_func("addText", 12).pop(),
                ),
                lambda t5: (
                    t5.push(False, "Языковые пакеты озвучки, загрузка через Steam и управление кэшем", "left", "#E2D2B0", 15, 32, 1740, 111, 82, 60, "metaTxt").get_var("r").call_func("addText", 12).pop(),
                ),
            )

        sb.get_var("g_activeTab").push(4).lt().if_true(render_subheader_tabs123, render_subheader_tabs45)

        # 4. Left / Full Panel: Event List / Tab View (y=154, h=752)
        sb.get_var("g_activeTab").push(4).eq().if_true(
            lambda fp: fp.push(100, 0x5A482A, 1, 96, 0x1A1611, 752, 1784, 154, 66).get_var("r").call_func("drawBox", 10).pop(),
            lambda lp: lp.push(100, 0x5A482A, 1, 96, 0x1A1611, 752, 540, 154, 66).get_var("r").call_func("drawBox", 10).pop(),
        )
        sb.get_var("g_activeTab").push(2).eq().not_().if_true(
            lambda lh: (
                lh.push("lhdrKey").push("list_hdr_").get_var("g_activeTab").add().def_local(),
                lh.push(False).get_var("ui").get_var("lhdrKey").get_mem().push("left", "#F2D680", 15, 28, 1200, 162, 82, 75, "listHdr").get_var("r").call_func("addText", 12).pop(),
            )
        )

        def render_left_settings(lsb: AS2Builder) -> None:
            # Tab 4: Interactive localized Localization/* PAK inventory + Steam download/delete controls
            for idx, (lcode, lshort, _xml, lnative, _vst) in enumerate(LANG_CONFIG):
                ry = 194 + idx * 71
                d_base = 500 + idx * 5
                lsb.push(100, 0x4A3C24, 1, 95, 0x221D15, 64, 520, ry, 76).get_var("r").call_func("drawBox", 10).pop()
                lsb.push("isV").get_var("_root").prop("g_voiceInstalled").push(lcode).get_mem().def_local()
                lsb.push("vKind").get_var("_root").prop("g_voiceKind").push(lcode).get_mem().def_local()
                lsb.push("vDet").get_var("_root").prop("g_voiceDetail").push(lcode).get_mem().def_local()
                lsb.push("vCol", "#D4B878").def_local()
                lsb.push("vStatusTxt").get_var("ui").prop("set_v_missing").def_local()
                lsb.get_var("vKind").push("installed").eq().if_true(
                    lambda vi: (
                        vi.push("vCol", "#A6E278").set_var(),
                        vi.push("vStatusTxt").get_var("ui").prop("set_v_installed").get_var("vDet").add().set_var(),
                    )
                )
                lsb.get_var("vKind").push("none").eq().if_true(
                    lambda vn: (
                        vn.push("vCol", "#9E8F78").set_var(),
                        vn.push("vStatusTxt").get_var("ui").prop("set_v_none").set_var(),
                    )
                )
                lsb.push("rowTxt").push(f"[{lshort}] {lnative} · ").get_var("ui").prop("set_text_ok").add().push("<br/><font color='").add().get_var("vCol").add().push("'>").add().get_var("ui").prop("set_voice_lbl").add().get_var("vStatusTxt").add().push("</font>").add().def_local()
                lsb.push(False).get_var("rowTxt").push("left", "#E5D8C0", 14, 56, 302, ry + 8, 86, d_base, f"setRow_{lcode}").get_var("r").call_func("addText", 12).pop()

                if lcode in ("cs", "en", "fr", "de", "ja", "es"):
                    lsb.get_var("isV").if_true(
                        lambda ok, ry=ry, d_base=d_base, lcode=lcode: (
                            ok.push(lcode).get_var("_root").prop("g_activeGameVoice").eq().if_true(
                                lambda pri: pri.push(False, "", "noop", "#FFE8A8", 0x8C7238, 0x332914, 12).get_var("ui").prop("btn_primary_lock").push(32, 194, ry + 19, 394, d_base + 1, f"setBtn_{lcode}").get_var("r").call_func("addButton", 15).pop(),
                                lambda rem: rem.get_var("_root").prop("g_confirmRemoveLang").push(lcode).eq().if_true(
                                    lambda cfm: (
                                        cfm.push(True, lcode, "confirm_remove_voice", "#FFE8E8", 0xFF6666, 0x6E1818, 12).get_var("ui").prop("btn_confirm_del").push(32, 112, ry + 19, 394, d_base + 1, f"setBtn_{lcode}").get_var("r").call_func("addButton", 15).pop(),
                                        cfm.push(True, "1", "cancel_remove_voice", "#E5D8C0", 0x7A6438, 0x2A2319, 12).get_var("ui").prop("btn_cancel_del").push(32, 76, ry + 19, 512, d_base + 2, f"setRem_{lcode}").get_var("r").call_func("addButton", 15).pop(),
                                    ),
                                    lambda nor: (
                                        nor.push(False, "", "noop", "#A6E278", 0x4E6B36, 0x1D2E18, 12).get_var("ui").prop("btn_installed_full").push(32, 152, ry + 19, 394, d_base + 1, f"setBtn_{lcode}").get_var("r").call_func("addButton", 15).pop(),
                                        nor.push(True, lcode, "remove_voice", "#FFD8D8", 0xA85454, 0x442020, 17, "✕", 32, 36, ry + 19, 552, d_base + 2, f"setRem_{lcode}").get_var("r").call_func("addButton", 15).pop(),
                                    ),
                                ),
                            )
                        ),
                        lambda dl, ry=ry, d_base=d_base, lcode=lcode: (
                            (
                                dl.get_var("_root").prop("g_dlLang").push(lcode).eq().if_true(
                                    lambda wt: (
                                        wt.push("dlTxt").get_var("ui").prop("dl_waiting").def_local(),
                                        wt.get_var("_root").prop("g_dlPct").push(0).gt().if_true(
                                            lambda dp: dp.push("dlTxt").push("⬇ ").get_var("_root").prop("g_dlPct").add().push("% (").add().get_var("_root").prop("g_dlGib").add().push(")").add().set_var()
                                        ),
                                        wt.push("fillW").get_var("_root").prop("g_dlPct").push(192).mul().push(100).div().push(1).get_var("Math").call_meth("floor").def_local(),
                                        wt.get_var("fillW").push(6).lt().if_true(lambda f0: f0.push("fillW", 6).set_var()),
                                        wt.get_var("fillW").push(192).gt().if_true(lambda f1: f1.push("fillW", 192).set_var()),
                                        wt.push(True, lcode, "install_voice", "#A8E8FF", 0x4DA3FF, 0x17304A, 11).get_var("dlTxt").push(28, 134, ry + 17, 394, d_base + 1, f"setBtn_{lcode}").get_var("r").call_func("addButton", 15).pop(),
                                        wt.push(True, lcode, "install_voice", "#E8FFF8", 0x5CB85C, 0x1D3F26, 14, "↻", 28, 26, ry + 17, 532, d_base + 2, f"setDlRst_{lcode}").get_var("r").call_func("addButton", 15).pop(),
                                        wt.push(True, "1", "cancel_dl_voice", "#FFD8D8", 0xA85454, 0x442020, 13, "■", 28, 26, ry + 17, 562, d_base + 3, f"setDlStop_{lcode}").get_var("r").call_func("addButton", 15).pop(),
                                        wt.push(100, 0x4DA3FF, 1, 90, 0x122233, 6, 194, ry + 48, 394).get_var("r").call_func("drawBox", 10).pop(),
                                        wt.push(0, 0, 0, 100, 0x5CE0D0, 4).get_var("fillW").push(ry + 49, 395).get_var("r").call_func("drawBox", 10).pop(),
                                    ),
                                    lambda idle: idle.push(True, lcode, "install_voice", "#E8FFF8", 0x4DA3FF, 0x1D3F66, 13).get_var("ui").prop("btn_dl_voice").push(32, 194, ry + 19, 394, d_base + 1, f"setBtn_{lcode}").get_var("r").call_func("addButton", 15).pop(),
                                )
                            ) if lcode in ("fr", "de", "ja", "es") else None
                        ),
                    )

            lsb.push(True, "1", "rescan_packs", "#F5D97E", 0x7A6438, 0x2A2319, 13).get_var("ui").prop("btn_rescan").push(36, 250, 854, 78, 542, "btnRescan").get_var("r").call_func("addButton", 15).pop()
            lsb.push(True, "1", "clear_dl_cache", "#FFD8D8", 0xA85454, 0x442020, 13).get_var("ui").prop("btn_clear_cache").push(36, 250, 854, 344, 543, "btnClearDl").get_var("r").call_func("addButton", 15).pop()

        def render_left_profiles(lsb: AS2Builder) -> None:
            # Tab 4: Full-width Profiles & Playthroughs list (1-to-1 like Desktop Tab IV)
            lsb.push("pList").get_var("_root").prop("g_profilesList").def_local()
            lsb.push("pLen").get_var("pList").prop("length").def_local()
            lsb.get_var("pLen").push(0).eq().if_true(
                lambda fb: (
                    fb.push("pList").init_array(0).set_var(),
                    fb.push("id").get_var("_root").prop("g_profileId").push("name").get_var("_root").prop("g_profileName").push("count").get_var("_root").prop("g_profileCount").push("vocab", 0).init_object(4).push(1).get_var("pList").call_meth("push").pop(),
                    fb.push("pLen", 1).set_var(),
                )
            )
            lsb.push("pOff").get_var("_root").prop("g_profileOffset").def_local()
            for pslot in range(8):
                py = 198 + pslot * 78
                lsb.push("pidx").get_var("pOff").push(pslot).add().def_local()
                lsb.get_var("pidx").get_var("pLen").lt().if_true(
                    lambda t, pslot=pslot, py=py: (
                        t.push("pr").get_var("pList").get_var("pidx").get_mem().def_local(),
                        t.push("pSel").get_var("pr").prop("id").get_var("_root").prop("g_profileId").eq().def_local(),
                        t.push("pBg", 0x241F18).def_local(),
                        t.push("pBd", 0x52432B).def_local(),
                        t.push("pTx", "#E5D6B8").def_local(),
                        t.push("pMark", "").def_local(),
                        t.get_var("pSel").if_true(
                            lambda ts: (
                                ts.push("pBg", 0x4E3D1C).set_var(),
                                ts.push("pBd", 0xF5D97E).set_var(),
                                ts.push("pTx", "#FFF8E4").set_var(),
                                ts.push("pMark", "★ ").set_var(),
                            )
                        ),
                        t.push("pLbl").get_var("pMark").get_var("pr").prop("name").add().push(" (").add().get_var("pr").prop("count").add().push(" реплик, ").add().get_var("pr").prop("vocab").add().push(" карточек)").add().def_local(),
                        t.push(True).get_var("pr").prop("id").push("select_profile").get_var("pTx").get_var("pBd").get_var("pBg").push(16).get_var("pLbl").push(68, 1690, py, 86, 520 + pslot, f"profRow_{pslot}").get_var("r").call_func("addButton", 15).pop(),
                    )
                )

            lsb.get_var("pLen").push(8).gt().if_true(
                lambda sc: (
                    sc.push(True, "1", "profile_scroll_up", "#F5D97E", 0x8C7240, 0x2E2518, 16, "▲", 68, 44, 198, 1788, 535, "profScUp").get_var("r").call_func("addButton", 15).pop(),
                    sc.push(True, "1", "profile_scroll_down", "#F5D97E", 0x8C7240, 0x2E2518, 16, "▼", 68, 44, 744, 1788, 536, "profScDn").get_var("r").call_func("addButton", 15).pop(),
                )
            )

            lsb.push("ambLbl", "Фон: ВЫКЛ").def_local()
            lsb.push("ambTx", "#C8B898").def_local()
            lsb.push("ambBd", 0x685636).def_local()
            lsb.push("ambBg", 0x241F18).def_local()
            lsb.get_var("_root").prop("g_recordAmbient").if_true(
                lambda on: (
                    on.push("ambLbl", "Фон: ВКЛ").set_var(),
                    on.push("ambTx", "#D8F4D8").set_var(),
                    on.push("ambBd", 0x5CB85C).set_var(),
                    on.push("ambBg", 0x1D3F26).set_var(),
                )
            )
            lsb.push(True, "1", "cycle_profile", "#F5D97E", 0x7A6438, 0x2A2319, 14).get_var("ui").prop("btn_cycle_profile").push(42, 210, 844, 86, 539, "btnCycleProf").get_var("r").call_func("addButton", 15).pop()
            lsb.push(True, "1", "new_profile", "#D8F4D8", 0x5CB85C, 0x1D3F26, 14).get_var("ui").prop("btn_new_profile").push(42, 220, 844, 308, 541, "btnNewProf").get_var("r").call_func("addButton", 15).pop()

            # Clear dialogs (2-step confirmation)
            lsb.get_var("_root").prop("g_confirmClearProfile").push("").eq().not_().if_true(
                lambda cc: (
                    cc.push(True).get_var("_root").prop("g_confirmClearProfile").push("confirm_clear_dialogs", "#FFE8E8", 0xFF6666, 0x6E1818, 13, "✓ Подтвердить очистку", 42, 196, 844, 540, 542, "btnConfirmClr").get_var("r").call_func("addButton", 15).pop(),
                    cc.push(True, "1", "cancel_clear_dialogs", "#E5D8C0", 0x7A6438, 0x2A2319, 13, "Отмена", 42, 92, 844, 742, 543, "btnCancelClr").get_var("r").call_func("addButton", 15).pop(),
                ),
                lambda nc: nc.push(True, "1", "clear_dialogs", "#FFE699", 0x8C7343, 0x2E2618, 14, "Очистить диалоги", 42, 240, 844, 540, 542, "btnClearProf").get_var("r").call_func("addButton", 15).pop(),
            )

            # Delete profile (2-step confirmation)
            lsb.get_var("_root").prop("g_confirmDeleteProfile").push("").eq().not_().if_true(
                lambda cd: (
                    cd.push(True).get_var("_root").prop("g_confirmDeleteProfile").push("confirm_delete_profile", "#FFE8E8", 0xFF6666, 0x6E1818, 13, "✓ Удалить профиль", 42, 196, 844, 850, 544, "btnConfirmDel").get_var("r").call_func("addButton", 15).pop(),
                    cd.push(True, "1", "cancel_delete_profile", "#E5D8C0", 0x7A6438, 0x2A2319, 13, "Отмена", 42, 92, 844, 1052, 545, "btnCancelDel").get_var("r").call_func("addButton", 15).pop(),
                ),
                lambda nd: nd.push(True, "1", "delete_profile", "#FFD8D8", 0xA85454, 0x442020, 14, "Удалить профиль", 42, 240, 844, 850, 544, "btnDelProf").get_var("r").call_func("addButton", 15).pop(),
            )

            lsb.push(True, "1", "toggle_ambient").get_var("ambTx").get_var("ambBd").get_var("ambBg").push(14).get_var("ambLbl").push(42, 220, 844, 1612, 546, "btnAmbient").get_var("r").call_func("addButton", 15).pop()

        def render_left_conv_list(lsb: AS2Builder) -> None:
            for sidx, (scode, slbl_base, cnt_var) in enumerate([
                ("hero", "Диалоги с Генри", "g_convHeroCount"),
                ("npc", "Сценки NPC", "g_convNpcCount"),
            ]):
                sx = 78 + sidx * 262
                lsb.push("sSel").get_var("_root").prop("g_convSection").push(scode).eq().def_local()
                lsb.push("sBg", 0x241F18).def_local()
                lsb.push("sBd", 0x52432B).def_local()
                lsb.push("sTx", "#D8CBB4").def_local()
                lsb.get_var("sSel").if_true(
                    lambda ts: (
                        ts.push("sBg", 0x4E3D1C).set_var(),
                        ts.push("sBd", 0xF5D97E).set_var(),
                        ts.push("sTx", "#FFF8E4").set_var(),
                    )
                )
                lsb.push("sLbl").push(slbl_base + " (").get_var("_root").prop(cnt_var).add().push(")").add().def_local()
                lsb.push(True, scode, "conv_sec").get_var("sTx").get_var("sBd").get_var("sBg").push(12).get_var("sLbl").push(30, 254, 158, sx, 85 + sidx, f"csec_{scode}").get_var("r").call_func("addButton", 15).pop()

            for slot in range(5):
                ey = 196 + slot * 130
                lsb.push("cidx").get_var("g_listOffset").push(slot).add().def_local()
                lsb.get_var("cidx").get_var("_root").prop("g_convGroups").prop("length").lt().if_true(
                    lambda t, slot=slot, ey=ey: (
                        t.push("gr").get_var("_root").prop("g_convGroups").get_var("cidx").get_mem().def_local(),
                        t.push("cSel").get_var("g_selectedConvIdx").get_var("cidx").eq().def_local(),
                        t.push("cBg", 0x241F18).def_local(),
                        t.push("cBd", 0x52432B).def_local(),
                        t.push("cTx", "#F2E2BA").def_local(),
                        t.get_var("cSel").if_true(
                            lambda ts: (
                                ts.push("cBg", 0x4E3D1C).set_var(),
                                ts.push("cBd", 0xF5D97E).set_var(),
                                ts.push("cTx", "#FFF8E4").set_var(),
                            )
                        ),
                        t.push("cLbl").get_var("gr").prop("title").push("<br/><font color='#B8A686'>[").add().get_var("gr").prop("time").add().push("] · ").add().get_var("gr").prop("indices").prop("length").add().push(" реплик</font>").add().def_local(),
                        t.push(True).get_var("cidx").push("select_conv").get_var("cTx").get_var("cBd").get_var("cBg").push(15).get_var("cLbl").push(120, 516, ey, 78, 90 + slot, f"cvbtn_{slot}").get_var("r").call_func("addButton", 15).pop(),
                    )
                )
            lsb.push("srtLbl", "↑ Сначала").def_local()
            lsb.get_var("_root").prop("g_sortNewestFirst").if_true(lambda s: s.push("srtLbl", "↓ Новые").set_var())
            lsb.push(True, "1", "list_prev", "#F5D97E", 0x7A6438, 0x2A2319, 13).get_var("ui").prop("list_prev").push(36, 156, 854, 78, 97, "lstPrev").get_var("r").call_func("addButton", 15).pop()
            lsb.push(True, "1", "toggle_sort", "#FFE8A8", 0x8C7238, 0x332914, 13).get_var("srtLbl").push(36, 206, 854, 240, 99, "lstSort").get_var("r").call_func("addButton", 15).pop()
            lsb.push(True, "1", "list_next", "#F5D97E", 0x7A6438, 0x2A2319, 13).get_var("ui").prop("list_next").push(36, 142, 854, 452, 98, "lstNext").get_var("r").call_func("addButton", 15).pop()

        def render_left_events_list(lsb: AS2Builder) -> None:
            lsb.get_var("g_activeTab").push(2).eq().if_true(
                lambda t2: t2.get_var("_root").prop("g_convOpen").if_true(
                    lambda bk: bk.push(True, "1", "close_conv", "#FFE8A8", 0x8C7238, 0x332914, 13, "← Все беседы", 28, 152, 160, 442, 77, "btnCloseConv").get_var("r").call_func("addButton", 15).pop()
                )
            )
            for slot in range(5):
                ey = 196 + slot * 130
                lsb.push("vidx").get_var("g_listOffset").push(slot).add().def_local()
                lsb.get_var("vidx").get_var("_root").prop("g_viewIndices").prop("length").lt().if_true(
                    lambda t, slot=slot, ey=ey: (
                        t.push("eidx").get_var("_root").prop("g_viewIndices").get_var("vidx").get_mem().def_local(),
                        t.push("cev").get_var("g_events").get_var("eidx").get_mem().def_local(),
                        t.push("eSel").get_var("g_selectedIdx").get_var("eidx").eq().def_local(),
                        t.push("eBg", 0x241F18).def_local(),
                        t.push("eBd", 0x52432B).def_local(),
                        t.push("eTx", "#D8CBB4").def_local(),
                        t.get_var("eSel").if_true(
                            lambda ts: (
                                ts.push("eBg", 0x4E3D1C).set_var(),
                                ts.push("eBd", 0xF5D97E).set_var(),
                                ts.push("eTx", "#FFF8E4").set_var(),
                            )
                        ),
                        t.push("spkKey").push("speaker_").get_var("g_uiLang").add().def_local(),
                        t.push("gtPart", "").def_local(),
                        t.get_var("cev").prop("game_time").push("").eq().not_().if_true(
                            lambda g1: g1.push("gtPart").push(" · ").get_var("cev").prop("game_time").add().set_var()
                        ),
                        t.push("numPfx", "#").get_var("cev").prop("seq").add().def_local(),
                        t.get_var("g_activeTab").push(2).eq().if_true(
                            lambda t2: t2.get_var("_root").prop("g_convOpen").if_true(
                                lambda ordn: ordn.push("numPfx").get_var("vidx").push(1).add().push(". #").add().get_var("cev").prop("seq").add().set_var()
                            )
                        ),
                        t.push("cardLbl").get_var("numPfx").push(" [").add().get_var("cev").prop("time").add().get_var("gtPart").add().push("] ").add().get_var("cev").get_var("spkKey").get_mem().add().push("<br/>").add().get_var("cev").prop("texts").get_var("g_primaryLang").get_mem().add().def_local(),
                        t.push(True).get_var("eidx").push("select_event").get_var("eTx").get_var("eBd").get_var("eBg").push(14).get_var("cardLbl").push(120, 516, ey, 78, 90 + slot, f"evbtn_{slot}").get_var("r").call_func("addButton", 15).pop(),
                    )
                )
            # Pagination buttons at bottom of left panel (y=854)
            lsb.push("srtLbl", "↑ Сначала").def_local()
            lsb.get_var("_root").prop("g_sortNewestFirst").if_true(lambda s: s.push("srtLbl", "↓ Новые").set_var())
            lsb.push(True, "1", "list_prev", "#F5D97E", 0x7A6438, 0x2A2319, 13).get_var("ui").prop("list_prev").push(36, 156, 854, 78, 97, "lstPrev").get_var("r").call_func("addButton", 15).pop()
            lsb.push(True, "1", "toggle_sort", "#FFE8A8", 0x8C7238, 0x332914, 13).get_var("srtLbl").push(36, 206, 854, 240, 99, "lstSort").get_var("r").call_func("addButton", 15).pop()
            lsb.push(True, "1", "list_next", "#F5D97E", 0x7A6438, 0x2A2319, 13).get_var("ui").prop("list_next").push(36, 142, 854, 452, 98, "lstNext").get_var("r").call_func("addButton", 15).pop()

        def render_left_events(lsb: AS2Builder) -> None:
            lsb.get_var("g_activeTab").push(2).eq().if_true(
                render_left_conv_list,
                render_left_events_list,
            )

        sb.get_var("g_activeTab").push(5).eq().if_true(
            render_left_settings,
            lambda n5: n5.get_var("g_activeTab").push(4).eq().if_true(render_left_profiles, render_left_events),
        )

        # Shared Saved button appearance for cards
        sb.push("svLbl").get_var("ui").prop("btn_save").def_local()
        sb.push("svBg", 0x332914).def_local()
        sb.push("svBd", 0x8C7238).def_local()
        sb.push("svTx", "#FFE8A8").def_local()
        sb.get_var("ev").prop("saved").if_true(
            lambda ts: (
                ts.push("svLbl").get_var("ui").prop("btn_saved").set_var(),
                ts.push("svBg", 0x7A5C18).set_var(),
                ts.push("svBd", 0xFFE878).set_var(),
                ts.push("svTx", "#FFF8D0").set_var(),
            )
        )

        # 5A. Tab 2 Desktop-style Right Panel: numbered dialogue lines (top) + 2 translation lanes side-by-side (bottom)
        def render_right_conv_view(rsb: AS2Builder) -> None:
            # Top box: numbered lines of selected conversation (x=620, y=154, w=1230, h=400)
            rsb.push(100, 0xC8A458, 2, 98, 0x201A12, 400, 1230, 154, 620).get_var("r").call_func("drawBox", 10).pop()
            rsb.push(100, 0x6E562B, 1, 100, 0x2C2317, 36, 1222, 158, 624).get_var("r").call_func("drawBox", 10).pop()
            rsb.push(False, "РЕПЛИКИ БЕСЕДЫ", "left", "#F5D97E", 15, 26, 400, 163, 636, 110, "cvLinesHdr").get_var("r").call_func("addText", 12).pop()
            rsb.push(True, "1", "conv_line_prev", "#F5D97E", 0x8C7240, 0x2E2518, 13, "▲ Выше", 28, 94, 162, 1644, 111, "cvLnUp").get_var("r").call_func("addButton", 15).pop()
            rsb.push(True, "1", "conv_line_next", "#F5D97E", 0x8C7240, 0x2E2518, 13, "▼ Ниже", 28, 94, 162, 1744, 112, "cvLnDn").get_var("r").call_func("addButton", 15).pop()

            rsb.push("curInds").init_array(0).def_local()
            rsb.get_var("_root").prop("g_selectedConvIdx").get_var("_root").prop("g_convGroups").prop("length").lt().if_true(
                lambda ok: ok.push("curInds").get_var("_root").prop("g_convGroups").get_var("_root").prop("g_selectedConvIdx").get_mem().prop("indices").set_var()
            )
            for lslot in range(6):
                ly = 200 + lslot * 58
                rsb.push("lpos").get_var("_root").prop("g_convLineOffset").push(lslot).add().def_local()
                rsb.get_var("lpos").get_var("curInds").prop("length").lt().if_true(
                    lambda ln, lslot=lslot, ly=ly: (
                        ln.push("eidx").get_var("curInds").get_var("lpos").get_mem().def_local(),
                        ln.push("lev").get_var("g_events").get_var("eidx").get_mem().def_local(),
                        ln.push("lSel").get_var("g_selectedIdx").get_var("eidx").eq().def_local(),
                        ln.push("lBg", 0x16120C).def_local(),
                        ln.push("lBd", 0x453824).def_local(),
                        ln.push("lTx", "#EFE2C4").def_local(),
                        ln.get_var("lSel").if_true(
                            lambda ts: (
                                ts.push("lBg", 0x4E3D1C).set_var(),
                                ts.push("lBd", 0xF5D97E).set_var(),
                                ts.push("lTx", "#FFFFFF").set_var(),
                            )
                        ),
                        ln.push("spkK").push("speaker_").get_var("g_uiLang").add().def_local(),
                        ln.push("lineTxt").get_var("lpos").push(1).add().push(". [").add().get_var("lev").prop("time").add().push("] ").add().get_var("lev").get_var("spkK").get_mem().add().push(": ").add().get_var("lev").prop("texts").get_var("g_primaryLang").get_mem().add().def_local(),
                        ln.push(True).get_var("eidx").push("select_event").get_var("lTx").get_var("lBd").get_var("lBg").push(14).get_var("lineTxt").push(52, 1202, ly, 634, 120 + lslot, f"cvln_{lslot}").get_var("r").call_func("addButton", 15).pop(),
                    )
                )

            # Bottom 2 parallel translation panels side-by-side (y=564..904, h=340)
            for sidx, (bx, bw, hdr_prop, lang_var, act_lang, act_save, act_copy, border_col, hdr_col, txt_col, base_d) in enumerate([
                (620, 608, "lane1_hdr", "g_lane1Lang", "lane1_lang", "lane1", "lane1", 0x6E8898, "#A8D8FF", "#EBF6FF", 200),
                (1242, 608, "lane2_hdr", "g_lane2Lang", "lane2_lang", "lane2", "lane2", 0x788C6E, "#B8F0B8", "#EEFFEE", 300),
            ]):
                rsb.push(100, border_col, 1, 98, 0x1B1813, 340, bw, 564, bx).get_var("r").call_func("drawBox", 10).pop()
                rsb.push(100, 0x3A3F45, 1, 100, 0x22262A, 38, bw - 8, 568, bx + 4).get_var("r").call_func("drawBox", 10).pop()
                rsb.push("curL").get_var(lang_var).def_local()
                rsb.push("lMeta").get_var("g_langMeta").get_var("curL").get_mem().def_local()
                rsb.push("lHdr").get_var("lMeta").prop("code").push(" ").add().get_var("lMeta").prop("native").add().def_local()
                rsb.push(False).get_var("lHdr").push("left", hdr_col, 15, 26, 220, 574, bx + 14, base_d, f"cvHdr{sidx}").get_var("r").call_func("addText", 12).pop()
                rsb.push(True, act_save, "save_word").get_var("svTx").get_var("svBd").get_var("svBg").push(12).get_var("svLbl").push(28, 108, 573, bx + 250, base_d + 2, f"cvSv{sidx}").get_var("r").call_func("addButton", 15).pop()
                rsb.get_var("ui").get_var("curL").push(230, 572, bx + 366, base_d + 5).get_var("r").call_func("drawVoiceControl", 7).pop()
                # Compact 8-language selector row inside 608px width (8 * 72 = 576px)
                for li, (lc, ls, _xn, _nat, _vs) in enumerate(LANG_CONFIG):
                    lx = bx + 14 + li * 72
                    rsb.push("lsel").get_var("curL").push(lc).eq().def_local()
                    rsb.push("lbg", 0x262018).def_local()
                    rsb.push("lbd", 0x5E4E35).def_local()
                    rsb.push("ltx", "#C8BCA4").def_local()
                    rsb.get_var("lsel").if_true(
                        lambda ts: (
                            ts.push("lbg", 0x6A501F).set_var(),
                            ts.push("lbd", 0xF5D97E).set_var(),
                            ts.push("ltx", "#FFFFFF").set_var(),
                        )
                    )
                    rsb.push(True, lc, act_lang).get_var("ltx").get_var("lbd").get_var("lbg").push(11, ls, 24, 68, 614, lx, base_d + 10 + li, f"cvL_{sidx}_{lc}").get_var("r").call_func("addButton", 15).pop()
                rsb.push(100, border_col, 1, 100, 0x121417, 246, bw - 28, 646, bx + 14).get_var("r").call_func("drawBox", 10).pop()
                rsb.push("cvtf").push(True).get_var("ev").prop("texts").get_var("curL").get_mem().push("left", txt_col, 18, 234, bw - 48, 652, bx + 22, base_d + 30, f"mc_cvlane{sidx}").get_var("r").call_func("addText", 12).def_local()

        # 5B. Standard Right Panel (Tabs I, III, IV): Three Simultaneous Independent Language Cards
        def render_right_three_cards(sb: AS2Builder) -> None:
            # ----------------------------------------------------------------------
            # CARD 1 (TOP, PRIORITY): ОСНОВНОЙ ТЕКСТ (primaryTextLanguage) (y=154..432, h=278)
            # ----------------------------------------------------------------------
            sb.push(100, 0xC8A458, 2, 98, 0x201A12, 278, 1230, 154, 620).get_var("r").call_func("drawBox", 10).pop()
            sb.push(100, 0x6E562B, 1, 100, 0x2C2317, 40, 1222, 158, 624).get_var("r").call_func("drawBox", 10).pop()
            sb.push(False).get_var("ui").prop("primary_hdr").push("left", "#F5D97E", 16, 28, 430, 165, 636, 110, "c1Hdr").get_var("r").call_func("addText", 12).pop()

            # PrimaryVoiceMode selector on right of Card 1 header (x=1080..1360)
            sb.push(False).get_var("ui").prop("voice_lbl").push("right", "#C8B898", 14, 24, 65, 166, 1055, 112, "c1VLbl").get_var("r").call_func("addText", 12).pop()
            for vidx, (vmode, vlbl) in enumerate([("auto", "Авто"), ("cs", "CS"), ("en", "EN")]):
                vx = 1126 + vidx * 56
                sb.push("vSel").get_var("g_primaryVoiceMode").push(vmode).eq().def_local()
                sb.push("vBg", 0x262018).def_local()
                sb.push("vBd", 0x5E4E35).def_local()
                sb.push("vTx", "#C8BCA4").def_local()
                sb.get_var("vSel").if_true(
                    lambda t: (
                        t.push("vBg", 0x4E6B36).set_var(),
                        t.push("vBd", 0xA6E278).set_var(),
                        t.push("vTx", "#FFFFFF").set_var(),
                    )
                )
                sb.push(True, vmode, "primary_voice_mode").get_var("vTx").get_var("vBd").get_var("vBg").push(13, vlbl, 26, 52, 165, vx, 115 + vidx, f"pvm_{vmode}").get_var("r").call_func("addButton", 15).pop()

            # Saved button appearance shared across Cards 1, 2, 3
            sb.push("svLbl").get_var("ui").prop("btn_save").def_local()
            sb.push("svBg", 0x332914).def_local()
            sb.push("svBd", 0x8C7238).def_local()
            sb.push("svTx", "#FFE8A8").def_local()
            sb.get_var("ev").prop("saved").if_true(
            lambda ts: (
                ts.push("svLbl").get_var("ui").prop("btn_saved").set_var(),
                ts.push("svBg", 0x7A5C18).set_var(),
                ts.push("svBd", 0xFFE878).set_var(),
                ts.push("svTx", "#FFF8D0").set_var(),
            )
            )

            # Card 1 Save & Copy buttons + Primary Play / Voice Availability button
            sb.push(True, "card1", "save_word").get_var("svTx").get_var("svBd").get_var("svBg").push(13).get_var("svLbl").push(28, 122, 164, 1306, 118, "c1Save").get_var("r").call_func("addButton", 15).pop()
            sb.push(True, "card1", "copy_text", "#E8DEC8", 0x7A6840, 0x2E261A, 13).get_var("ui").prop("btn_copy").push(28, 116, 164, 1434, 119, "c1Copy").get_var("r").call_func("addButton", 15).pop()

            # Primary Play / Voice Availability button (x=1560, y=163, w=274)
            sb.push("effPrimaryVoice").get_var("g_primaryLang").def_local()
            sb.get_var("g_primaryVoiceMode").push("auto").eq().not_().if_true(
            lambda t: t.push("effPrimaryVoice").get_var("g_primaryVoiceMode").set_var()
            )
            sb.get_var("ui").get_var("effPrimaryVoice").push(274, 163, 1560, 120).get_var("r").call_func("drawVoiceControl", 7).pop()

            # Primary Language Selector Row (x=634, y=204)
            sb.push("primary_lang").get_var("g_primaryLang").push(204, 634, 130).get_var("r").call_func("drawLangSelector", 6).pop()

            # Primary Active Badge (x=1220, y=206)
            sb.push("pMeta").get_var("g_langMeta").get_var("g_primaryLang").get_mem().def_local()
            sb.push("pBadge").push("Выбран язык: ").get_var("pMeta").prop("code").add().push(" (").add().get_var("pMeta").prop("native").add().push(") · ").add().get_var("ui").prop("text_only").add().def_local()
            sb.push(False).get_var("pBadge").push("left", "#D8C8A8", 14, 26, 600, 208, 1220, 145, "c1Badge").get_var("r").call_func("addText", 12).pop()

            # Primary Text Area Box (x=634, y=238, w=1154, h=182)
            sb.push(100, 0x5E4C2E, 1, 100, 0x14110C, 182, 1154, 238, 634).get_var("r").call_func("drawBox", 10).pop()
            sb.push("tf0").push(True).get_var("ev").prop("texts").get_var("g_primaryLang").get_mem().push("left", "#FFF8E6", 24, 168, 1134, 245, 644, 150, "mc_lane0").get_var("r").call_func("addText", 12).def_local()
            sb.get_var("r").push("tf_lane0").get_var("tf0").set_mem()

            # Primary Scroll Buttons [▲] and [▼] (x=1794, y=238..420)
            sb.push(True, "tf_lane0", "scroll_up", "#F5D97E", 0x8C7240, 0x2E2518, 16, "▲", 86, 44, 238, 1794, 155, "scUp0").get_var("r").call_func("addButton", 15).pop()
            sb.push(True, "tf_lane0", "scroll_down", "#F5D97E", 0x8C7240, 0x2E2518, 16, "▼", 86, 44, 334, 1794, 156, "scDn0").get_var("r").call_func("addButton", 15).pop()

            # ----------------------------------------------------------------------
            # CARD 2 (MIDDLE): УЧЕБНЫЙ РЯД 1 (studyLanes[1]) (y=442..668, h=226)
            # ----------------------------------------------------------------------
            sb.push(100, 0x6E8898, 1, 98, 0x1B1813, 226, 1230, 442, 620).get_var("r").call_func("drawBox", 10).pop()
            sb.push(100, 0x4A5D6A, 1, 100, 0x22262A, 38, 1222, 446, 624).get_var("r").call_func("drawBox", 10).pop()
            sb.push(False).get_var("ui").prop("lane1_hdr").push("left", "#A8D8FF", 15, 26, 450, 452, 636, 200, "c2Hdr").get_var("r").call_func("addText", 12).pop()

            # Card 2 Save & Copy buttons + Voice button
            sb.push(True, "lane1", "save_word").get_var("svTx").get_var("svBd").get_var("svBg").push(13).get_var("svLbl").push(28, 122, 451, 1306, 202, "c2Save").get_var("r").call_func("addButton", 15).pop()
            sb.push(True, "lane1", "copy_text", "#D8E4F0", 0x5A6E82, 0x222A33, 13).get_var("ui").prop("btn_copy").push(28, 116, 451, 1434, 203, "c2Copy").get_var("r").call_func("addButton", 15).pop()
            sb.get_var("ui").get_var("g_lane1Lang").push(274, 450, 1560, 205).get_var("r").call_func("drawVoiceControl", 7).pop()

            # Card 2 Language Selector Row (x=634, y=490)
            sb.push("lane1_lang").get_var("g_lane1Lang").push(490, 634, 210).get_var("r").call_func("drawLangSelector", 6).pop()

            # Card 2 Status Badge
            sb.push("l1Meta").get_var("g_langMeta").get_var("g_lane1Lang").get_mem().def_local()
            sb.push("l1Badge").push("Ряд 1: ").get_var("l1Meta").prop("code").add().push(" (").add().get_var("l1Meta").prop("native").add().push(") · PAK: ").add().get_var("ev").prop("cs_pak").add().def_local()
            sb.push(False).get_var("l1Badge").push("left", "#B8C8D8", 13, 24, 600, 494, 1220, 225, "c2Badge").get_var("r").call_func("addText", 12).pop()

            # Card 2 Text Area Box (x=634, y=524, w=1154, h=134)
            sb.push(100, 0x4A5D6A, 1, 100, 0x121417, 134, 1154, 524, 634).get_var("r").call_func("drawBox", 10).pop()
            sb.push("tf1").push(True).get_var("ev").prop("texts").get_var("g_lane1Lang").get_mem().push("left", "#EBF6FF", 20, 122, 1134, 530, 644, 230, "mc_lane1").get_var("r").call_func("addText", 12).def_local()
            sb.get_var("r").push("tf_lane1").get_var("tf1").set_mem()

            # Card 2 Scroll Buttons [▲] and [▼]
            sb.push(True, "tf_lane1", "scroll_up", "#A8D8FF", 0x4A6D8C, 0x1D2833, 15, "▲", 63, 44, 524, 1794, 235, "scUp1").get_var("r").call_func("addButton", 15).pop()
            sb.push(True, "tf_lane1", "scroll_down", "#A8D8FF", 0x4A6D8C, 0x1D2833, 15, "▼", 63, 44, 595, 1794, 236, "scDn1").get_var("r").call_func("addButton", 15).pop()

            # ----------------------------------------------------------------------
            # CARD 3 (BOTTOM): УЧЕБНЫЙ РЯД 2 (studyLanes[2]) (y=678..904, h=226)
            # ----------------------------------------------------------------------
            sb.push(100, 0x788C6E, 1, 98, 0x1B1813, 226, 1230, 678, 620).get_var("r").call_func("drawBox", 10).pop()
            sb.push(100, 0x526648, 1, 100, 0x20281E, 38, 1222, 682, 624).get_var("r").call_func("drawBox", 10).pop()
            sb.push(False).get_var("ui").prop("lane2_hdr").push("left", "#B8F0B8", 15, 26, 450, 688, 636, 300, "c3Hdr").get_var("r").call_func("addText", 12).pop()

            # Card 3 Save & Copy buttons + Voice button
            sb.push(True, "lane2", "save_word").get_var("svTx").get_var("svBd").get_var("svBg").push(13).get_var("svLbl").push(28, 122, 687, 1306, 302, "c3Save").get_var("r").call_func("addButton", 15).pop()
            sb.push(True, "lane2", "copy_text", "#D8F0D8", 0x5A825A, 0x223322, 13).get_var("ui").prop("btn_copy").push(28, 116, 687, 1434, 303, "c3Copy").get_var("r").call_func("addButton", 15).pop()
            sb.get_var("ui").get_var("g_lane2Lang").push(274, 686, 1560, 305).get_var("r").call_func("drawVoiceControl", 7).pop()

            # Card 3 Language Selector Row (x=634, y=726)
            sb.push("lane2_lang").get_var("g_lane2Lang").push(726, 634, 310).get_var("r").call_func("drawLangSelector", 6).pop()

            # Card 3 Status Badge
            sb.push("l2Meta").get_var("g_langMeta").get_var("g_lane2Lang").get_mem().def_local()
            sb.push("l2Badge").push("Ряд 2: ").get_var("l2Meta").prop("code").add().push(" (").add().get_var("l2Meta").prop("native").add().push(") · PAK: ").add().get_var("ev").prop("en_pak").add().def_local()
            sb.push(False).get_var("l2Badge").push("left", "#B8D8B8", 13, 24, 600, 730, 1220, 325, "c3Badge").get_var("r").call_func("addText", 12).pop()

            # Card 3 Text Area Box (x=634, y=760, w=1154, h=134)
            sb.push(100, 0x526648, 1, 100, 0x121712, 134, 1154, 760, 634).get_var("r").call_func("drawBox", 10).pop()
            sb.push("tf2").push(True).get_var("ev").prop("texts").get_var("g_lane2Lang").get_mem().push("left", "#EEFFEE", 20, 122, 1134, 766, 644, 330, "mc_lane2").get_var("r").call_func("addText", 12).def_local()
            sb.get_var("r").push("tf_lane2").get_var("tf2").set_mem()

            # Card 3 Scroll Buttons [▲] and [▼]
            sb.push(True, "tf_lane2", "scroll_up", "#B8F0B8", 0x528252, 0x1E301E, 15, "▲", 63, 44, 760, 1794, 335, "scUp2").get_var("r").call_func("addButton", 15).pop()
            sb.push(True, "tf_lane2", "scroll_down", "#B8F0B8", 0x528252, 0x1E301E, 15, "▼", 63, 44, 831, 1794, 336, "scDn2").get_var("r").call_func("addButton", 15).pop()

        def render_right_settings_info(rsb: AS2Builder) -> None:
            rsb.push(100, 0x6E562B, 1, 98, 0x1B1712, 752, 1230, 154, 620).get_var("r").call_func("drawBox", 10).pop()
            rsb.push(False, "УПРАВЛЕНИЕ ЯЗЫКОВЫМИ ПАКЕТАМИ И КЭШЕМ", "left", "#F2D680", 16, 30, 1180, 168, 642, 110, "setInfoHdr").get_var("r").call_func("addText", 12).pop()
            rsb.push(False).get_var("ui").prop("set_note").push("left", "#D8CBB4", 15, 680, 1180, 210, 642, 111, "setInfoBody").get_var("r").call_func("addText", 12).pop()

        sb.get_var("g_activeTab").push(2).eq().if_true(
            render_right_conv_view,
            lambda r_other: r_other.get_var("g_activeTab").push(4).eq().if_true(
                lambda _t4: None,
                lambda r_not4: r_not4.get_var("g_activeTab").push(5).eq().if_true(
                    render_right_settings_info,
                    render_right_three_cards,
                ),
            ),
        )

        # ----------------------------------------------------------------------
        # 6. Bottom Audio Player & Status Bar (x=66, y=914, w=1784, h=122)
        # ----------------------------------------------------------------------
        sb.push(100, 0x8C7240, 1, 98, 0x1E1912, 122, 1784, 914, 66).get_var("r").call_func("drawBox", 10).pop()

        # Transport buttons row (y=922)
        sb.push(True, "1", "prev_event", "#E5D6B8", 0x7A6438, 0x2E2618, 13, "◀", 32, 42, 922, 82, 401, "pPrev").get_var("r").call_func("addButton", 15).pop()
        sb.push("b1Lang").get_var("_root").prop("g_lane1Lang").def_local()
        sb.push("b1Key").push("play_").get_var("b1Lang").add().def_local()
        sb.push("b1Lbl").get_var("ui").get_var("b1Key").get_mem().def_local()
        sb.get_var("b1Lbl").not_().if_true(lambda f: f.push("b1Lbl").push("▶ ").get_var("b1Lang").add().set_var())
        sb.push("b1En").get_var("_root").prop("g_voiceInstalled").get_var("b1Lang").get_mem().push(True).eq().def_local()
        sb.get_var("b1En").get_var("b1Lang").push("play_voice").push("#E8FFE8", 0x5CB85C, 0x234D23, 12).get_var("b1Lbl").push(32, 164, 922, 130, 402, "pPlayCs").get_var("r").call_func("addButton", 15).pop()

        sb.push("b2Lang").get_var("_root").prop("g_lane2Lang").def_local()
        sb.push("b2Key").push("play_").get_var("b2Lang").add().def_local()
        sb.push("b2Lbl").get_var("ui").get_var("b2Key").get_mem().def_local()
        sb.get_var("b2Lbl").not_().if_true(lambda f: f.push("b2Lbl").push("▶ ").get_var("b2Lang").add().set_var())
        sb.push("b2En").get_var("_root").prop("g_voiceInstalled").get_var("b2Lang").get_mem().push(True).eq().def_local()
        sb.get_var("b2En").get_var("b2Lang").push("play_voice").push("#E6F4FF", 0x4DA3FF, 0x1D3F66, 12).get_var("b2Lbl").push(32, 164, 922, 300, 403, "pPlayEn").get_var("r").call_func("addButton", 15).pop()

        sb.push("pauseLbl").get_var("ui").prop("pause_btn").def_local()
        sb.get_var("_root").prop("g_playState").push("paused").eq().if_true(lambda t: t.push("pauseLbl").get_var("ui").prop("resume_btn").set_var())
        sb.push(True, "1", "pause_voice", "#FFF2CC", 0xC8A44C, 0x42351A, 12).get_var("pauseLbl").push(32, 96, 922, 470, 404, "pPause").get_var("r").call_func("addButton", 15).pop()
        sb.push(True, "1", "stop_voice", "#FFD8D8", 0xA85454, 0x442020, 12).get_var("ui").prop("stop_btn").push(32, 72, 922, 572, 405, "pStop").get_var("r").call_func("addButton", 15).pop()

        # Persistent Loop toggle button: [↻ Повтор: Выкл] / [↻ Повтор: ВКЛ]
        sb.push("lpLbl").get_var("ui").prop("loop_off").def_local()
        sb.push("lpBg", 0x1E3642).def_local()
        sb.push("lpBd", 0x5498B8).def_local()
        sb.push("lpTx", "#D8F4FF").def_local()
        sb.get_var("_root").prop("g_loopMode").push(1).eq().if_true(
            lambda t: (
                t.push("lpLbl").get_var("ui").prop("loop_on").set_var(),
                t.push("lpBg", 0x1E523E).set_var(),
                t.push("lpBd", 0x66F0C0).set_var(),
                t.push("lpTx", "#E8FFF8").set_var(),
            )
        )
        sb.push(True, "1", "toggle_loop").get_var("lpTx").get_var("lpBd").get_var("lpBg").push(12).get_var("lpLbl").push(32, 132, 922, 650, 406, "pRepeat").get_var("r").call_func("addButton", 15).pop()

        # A-B range buttons: [A: 0.0s] [B: 4.0s] [A-B: Выкл/ВКЛ]
        sb.push("aSec").get_var("_root").prop("g_abStartMs").push(100).div().push(1).get_var("Math").call_meth("floor").push(10).div().def_local()
        sb.push("bSec").get_var("_root").prop("g_abEndMs").push(100).div().push(1).get_var("Math").call_meth("floor").push(10).div().def_local()
        sb.push("aLbl").push("A: ").get_var("aSec").add().push("s").add().def_local()
        sb.push("bLbl").push("B: ").get_var("bSec").add().push("s").add().def_local()
        sb.push(True, "1", "set_ab_a", "#A8F0E8", 0x4C9890, 0x1A3835, 12).get_var("aLbl").push(32, 78, 922, 788, 407, "pSetA").get_var("r").call_func("addButton", 15).pop()
        sb.push(True, "1", "set_ab_b", "#A8F0E8", 0x4C9890, 0x1A3835, 12).get_var("bLbl").push(32, 78, 922, 872, 408, "pSetB").get_var("r").call_func("addButton", 15).pop()

        sb.push("abLbl").get_var("ui").prop("ab_loop_off").def_local()
        sb.push("abBg", 0x2E2618).def_local()
        sb.push("abBd", 0x7A6438).def_local()
        sb.get_var("_root").prop("g_abMode").push(1).eq().if_true(
            lambda t: (
                t.push("abLbl").get_var("ui").prop("ab_loop_on").set_var(),
                t.push("abBg", 0x1F4A44).set_var(),
                t.push("abBd", 0x5CE0D0).set_var(),
            )
        )
        sb.push(True, "1", "toggle_ab", "#E0FFF8").get_var("abBd").get_var("abBg").push(12).get_var("abLbl").push(32, 98, 922, 956, 409, "pAb").get_var("r").call_func("addButton", 15).pop()

        # Speed button: [1.0x] / [0.75x] / [0.5x] / [1.25x]
        sb.push(True, "1", "cycle_speed", "#FFE8B8", 0x8C7238, 0x332814, 12).get_var("_root").prop("g_speedLbl").push(32, 58, 922, 1060, 410, "pSpeed").get_var("r").call_func("addButton", 15).pop()

        sb.push(True, "1", "next_event", "#E5D6B8", 0x7A6438, 0x2E2618, 13, "▶", 32, 42, 922, 1124, 411, "pNext").get_var("r").call_func("addButton", 15).pop()

        # Audio Last Triggered + Live Timer Indicator (x=1176..1606)
        sb.push(False).get_var("_root").prop("g_lastPlayed").push("left", "#F5D97E", 13, 28, 430, 925, 1176, 412, "pLast").get_var("r").call_func("addText", 12).pop()

        # Vertical divider '|' + Export & Open Folder buttons at far right of player bar
        sb.push(100, 0x8C7240, 0, 100, 0x8C7240, 36, 2, 920, 1614).get_var("r").call_func("drawBox", 10).pop()
        sb.push(True, "1", "export_vocab", "#D8F0D8", 0x5A825A, 0x223322, 12).get_var("ui").prop("export_btn").push(32, 98, 922, 1624, 414, "pExport").get_var("r").call_func("addButton", 15).pop()
        sb.push("odBtn").push(True, "1", "open_export_dir", "#FFF0C0", 0xA6894C, 0x2A2318, 12).get_var("ui").prop("open_dir_btn").push(32, 104, 922, 1728, 415, "pOpenDir").get_var("r").call_func("addButton", 15).def_local()
        sb.push(100, 0xFFEFA8, 1, 100, 0xF5D97E, 3, 8, 9, 11).get_var("odBtn").call_func("drawBox", 10).pop()
        sb.push(100, 0xFFF0A8, 1, 100, 0xD8A838, 11, 15, 11, 11).get_var("odBtn").call_func("drawBox", 10).pop()

        # Interactive Seekable Timeline Track (x=82, y=960, w=1750, h=16)
        sb.push("seekBg").push(416, "seekBg", 2).get_var("r").call_meth("createEmptyMovieClip").def_local()
        sb.push(100, 0x5A482A, 1, 100, 0x120F0B, 16, 1750, 960, 82).get_var("seekBg").call_func("drawBox", 10).pop()

        # Highlighted A-B range band on timeline
        sb.push("durRef").get_var("_root").prop("g_playDurMs").def_local()
        sb.get_var("durRef").push(1).lt().if_true(lambda z: z.push("durRef", 2000).set_var())
        sb.push("ax").push(82).get_var("_root").prop("g_abStartMs").get_var("durRef").div().push(1750).mul().add().def_local()
        sb.push("bx").push(82).get_var("_root").prop("g_abEndMs").get_var("durRef").div().push(1750).mul().add().def_local()
        sb.push("abW").get_var("bx").get_var("ax").sub().def_local()
        sb.get_var("abW").push(4).lt().if_true(lambda w: w.push("abW", 4).set_var())
        sb.push("abBand").push(417, "abBand", 2).get_var("r").call_meth("createEmptyMovieClip").def_local()
        sb.push(100, 0x5CE0D0, 1, 35, 0x2C7A70, 16).get_var("abW").push(960).get_var("ax").get_var("abBand").call_func("drawBox", 10).pop()

        sb.push("seekFill").push(418, "seekFill", 2).get_var("r").call_meth("createEmptyMovieClip").def_local()
        sb.get_var("seekFill").push("_x", 82).set_mem()
        sb.get_var("seekFill").push("_y", 962).set_mem()
        sb.push(100, 0xF5D97E, 0, 85, 0xC89838, 12, 1750, 0, 0).get_var("seekFill").call_func("drawBox", 10).pop()
        sb.get_var("r").push("seekFill").get_var("seekFill").set_mem()

        # Second ruler tick marks & labels (8 ticks across 1750px: 0%, 12.5%, ..., 100%)
        for tidx in range(9):
            tx = 82 + int(round(1750 * tidx / 8))
            # Vertical tick mark (2px wide, 6px tall at y=977)
            sb.push(100, 0xA6894C, 1, 100, 0xA6894C, 6, 2, 977, tx).get_var("r").call_func("drawBox", 10).pop()
            # Time label in seconds: round(durRef * tidx / 8 / 100) / 10
            sb.push("tSec").get_var("durRef").push(tidx).mul().push(800).div().push(1).get_var("Math").call_meth("floor").push(10).div().def_local()
            sb.push("tTxt").get_var("tSec").push("s").add().def_local()
            lx = tx - 20 if tidx > 0 else tx
            al = "center" if 0 < tidx < 8 else ("left" if tidx == 0 else "right")
            if tidx == 8:
                lx = tx - 48
            sb.push(False).get_var("tTxt").push(al, "#B8A888", 11, 20, 48, 983, lx, 420 + tidx, f"tkLbl_{tidx}").get_var("r").call_func("addText", 12).pop()

        sb.push("seekKnob").push(430, "seekKnob", 2).get_var("r").call_meth("createEmptyMovieClip").def_local()
        sb.get_var("seekKnob").push("_x", 82).set_mem()
        sb.get_var("seekKnob").push("_y", 958).set_mem()
        sb.push(100, 0xFFF4D0, 1, 100, 0xF5D97E, 20, 10, 0, 0).get_var("seekKnob").call_func("drawBox", 10).pop()
        sb.get_var("r").push("seekKnob").get_var("seekKnob").set_mem()

        # Clickable overlay for seeking to any position along the 1750px track
        sb.push("seekHit").push(431, "seekHit", 2).get_var("r").call_meth("createEmptyMovieClip").def_local()
        sb.get_var("seekHit").push("_x", 82).set_mem()
        sb.get_var("seekHit").push("_y", 956).set_mem()
        sb.push(0, 0x000000, 0, 1, 0xFFFFFF, 24, 1750, 0, 0).get_var("seekHit").call_func("drawBox", 10).pop()

        def fn_seek_click(skb: AS2Builder) -> None:
            skb.push("rx").get_var("_root").prop("_xmouse").push(82).sub().push(1750).div().def_local()
            skb.get_var("rx").push(0).lt().if_true(lambda z: z.push("rx", 0).set_var())
            skb.get_var("rx").push(0.98).gt().if_true(lambda m: m.push("rx", 0.98).set_var())
            skb.get_var("rx").push("seek_ratio").call_func("handleAction", 2).pop()

        sb.get_var("seekHit").push("onRelease").define_function("", [], fn_seek_click).set_mem()
        sb.call_func("updatePlayerBar", 0).pop()
        sb.call_func("updateSparkClip", 0).pop()

        # Bottom Status Line (x=82, y=1004)
        sb.push(False).get_var("ui").prop("status_ready").push("left", "#C4B69C", 13, 24, 1750, 1004, 82, 432, "pStatus").get_var("r").call_func("addText", 12).pop()

    b.define_function("renderJournal", [], fn_render_journal)

    # Lua-callable external functions (declared in LanguageJournal.xml)
    b.define_function(
        "fc_openJournal",
        [],
        lambda sb: (
            sb.get_var("_root").push("g_lastTickMs").get_timer().set_mem(),
            sb.push("curEv").get_var("_root").prop("g_events").get_var("_root").prop("g_selectedIdx").get_mem().def_local(),
            sb.get_var("curEv").prop("seq").push("preload_seq", "onJournalAction").call_func("notifyLua", 3).pop(),
            sb.get_var("_root").push("g_preloadedSeq").get_var("curEv").prop("seq").set_mem(),
            sb.call_func("renderJournal", 0).pop(),
        ),
    )
    b.define_function(
        "fc_setPrimaryLang",
        ["lang"],
        lambda sb: sb.get_var("lang").push("primary_lang").call_func("handleAction", 2).pop(),
    )
    b.define_function(
        "fc_setLane1Lang",
        ["lang"],
        lambda sb: sb.get_var("lang").push("lane1_lang").call_func("handleAction", 2).pop(),
    )
    b.define_function(
        "fc_setLane2Lang",
        ["lang"],
        lambda sb: sb.get_var("lang").push("lane2_lang").call_func("handleAction", 2).pop(),
    )
    b.define_function(
        "fc_setUiLang",
        ["lang"],
        lambda sb: sb.get_var("lang").push("ui_lang").call_func("handleAction", 2).pop(),
    )
    b.define_function(
        "fc_selectEvent",
        ["idx"],
        lambda sb: sb.get_var("idx").push("select_event").call_func("handleAction", 2).pop(),
    )
    b.define_function(
        "fc_getSelectedSeq",
        [],
        lambda sb: sb.get_var("_root").prop("g_events").get_var("_root").prop("g_selectedIdx").get_mem().prop("seq").ret(),
    )
    b.define_function(
        "fc_setVoiceInstalled",
        ["lang", "flag"],
        lambda sb: (
            sb.get_var("_root").prop("g_voiceInstalled").get_var("lang").get_var("flag").set_mem(),
            sb.call_func("renderJournal", 0).pop(),
        ),
    )

    def fn_set_dl_progress(sb: AS2Builder) -> None:
        sb.get_var("lang").push("none").eq().if_true(
            lambda clr: (
                clr.get_var("_root").push("g_dlLang", "").set_mem(),
                clr.get_var("_root").push("g_dlPct", 0.0).set_mem(),
                clr.get_var("_root").push("g_dlGib", "").set_mem(),
            ),
            lambda setp: (
                setp.get_var("_root").push("g_dlLang").get_var("lang").set_mem(),
                setp.get_var("_root").push("g_dlPct").get_var("pct").set_mem(),
                setp.get_var("_root").push("g_dlGib").get_var("gib").set_mem(),
            ),
        )
        # Update installed voice flags from comma-separated instList (e.g. "cs,de,en")
        for vc in ("cs", "en", "fr", "de", "ja", "es"):
            sb.push(vc).push(1).get_var("instList").call_meth("indexOf").push(0).lt().not_().if_true(
                lambda ok, vc=vc: (
                    ok.get_var("_root").prop("g_voiceInstalled").push(vc, True).set_mem(),
                    ok.get_var("_root").prop("g_voiceKind").push(vc, "installed").set_mem(),
                )
            )
        sb.get_var("activeLang").if_true(
            lambda act: act.get_var("_root").push("g_activeGameVoice").get_var("activeLang").set_mem()
        )
        sb.get_var("_root").prop("g_activeTab").push(5).eq().if_true(
            lambda rd: rd.call_func("renderJournal", 0).pop()
        )

    b.define_function("fc_setDownloadProgress", ["lang", "pct", "gib", "instList", "activeLang"], fn_set_dl_progress)

    def fn_set_profile_state(sb: AS2Builder) -> None:
        sb.get_var("_root").push("g_profileId").get_var("pid").set_mem()
        sb.get_var("_root").push("g_profileName").get_var("pname").set_mem()
        sb.get_var("_root").push("g_profileCount").get_var("cnt").set_mem()
        sb.get_var("_root").prop("g_activeTab").push(4).eq().if_true(
            lambda rd: rd.call_func("renderJournal", 0).pop()
        )

    b.define_function("fc_setProfileState", ["pid", "pname", "cnt"], fn_set_profile_state)

    def fn_set_profiles_pack(sb: AS2Builder) -> None:
        sb.push("arr").init_array(0).def_local()
        sb.get_var("packed").push("").eq().not_().if_true(
            lambda ok: (
                ok.push("rows", "\x1e", 1).get_var("packed").call_meth("split").def_local(),
                ok.push("i", 0).def_local(),
                ok.while_loop(
                    lambda c: c.get_var("i").get_var("rows").prop("length").lt(),
                    lambda lp: (
                        lp.push("cols", "\x1f", 1).get_var("rows").get_var("i").get_mem().call_meth("split").def_local(),
                        lp.get_var("cols").prop("length").push(3).lt().not_().if_true(
                            lambda ad: (
                                ad.push("id").get_var("cols").push(0).get_mem().push("name").get_var("cols").push(1).get_mem().push("count").get_var("cols").push(2).get_mem().push("vocab").get_var("cols").push(3).get_mem().init_object(4).push(1).get_var("arr").call_meth("push").pop(),
                            )
                        ),
                        lp.push("i").get_var("i").push(1).add().set_var(),
                    ),
                ),
            )
        )
        sb.get_var("_root").push("g_profilesList").get_var("arr").set_mem()
        sb.get_var("_root").prop("g_activeTab").push(4).eq().if_true(
            lambda rd: rd.call_func("renderJournal", 0).pop()
        )

    b.define_function("fc_setProfilesPack", ["packed"], fn_set_profiles_pack)

    def fn_poll_disk_status(sb: AS2Builder) -> None:
        sb.push("lv").new_object(0, "LoadVars").def_local()
        sb.get_var("_root").push("g_lv").get_var("lv").set_mem()

        def fn_on_lv(lvb: AS2Builder) -> None:
            lvb.get_var("ok").if_true(
                lambda y: (
                    y.push("OK:").get_var("this").prop("profile_id").add().push(":").add().get_var("this").prop("profile_name").add().push(":").add().get_var("this").prop("profile_count").add().push("lv_diag", "onJournalAction").call_func("notifyLua", 3).pop(),
                    y.get_var("this").prop("ambient_on").push("1").eq().if_true(
                        lambda a1: a1.get_var("_root").push("g_recordAmbient", True).set_mem(),
                        lambda a0: a0.get_var("_root").push("g_recordAmbient", False).set_mem(),
                    ),
                    y.get_var("this").prop("active").get_var("this").prop("installed").get_var("this").prop("gib").get_var("this").prop("pct").push(0).add().get_var("this").prop("lang").call_func("fc_setDownloadProgress", 5).pop(),
                    y.get_var("this").prop("profiles").if_true(
                        lambda sp: sp.get_var("this").prop("profiles").get_var("_root").prop("g_lastProfilesPack").eq().not_().if_true(
                            lambda chg: (
                                chg.get_var("_root").push("g_lastProfilesPack").get_var("this").prop("profiles").set_mem(),
                                chg.get_var("this").prop("profiles").call_func("fc_setProfilesPack", 1).pop(),
                            )
                        )
                    ),
                    y.push("stKey").get_var("this").prop("profile_id").push("|").add().get_var("this").prop("profile_count").add().push("|").add().get_var("this").prop("ambient_on").add().def_local(),
                    y.get_var("stKey").get_var("_root").prop("g_lastLvStateKey").eq().not_().if_true(
                        lambda stc: (
                            stc.get_var("_root").push("g_lastLvStateKey").get_var("stKey").set_mem(),
                            stc.get_var("this").prop("profile_count").push(0).add().get_var("this").prop("profile_name").get_var("this").prop("profile_id").call_func("fc_setProfileState", 3).pop(),
                        )
                    ),
                ),
                lambda n: n.push("FAIL", "lv_diag", "onJournalAction").call_func("notifyLua", 3).pop(),
            )

        sb.get_var("lv").push("onLoad").define_function("", ["ok"], fn_on_lv).set_mem()
        sb.push("lj_dl_status.txt", 1).get_var("lv").call_meth("load").pop()

        sb.push("xv").new_object(0, "XML").def_local()
        sb.get_var("xv").push("ignoreWhite", True).set_mem()
        sb.get_var("_root").push("g_xv").get_var("xv").set_mem()

        def fn_on_xv(xvb: AS2Builder) -> None:
            xvb.get_var("ok").if_true(
                lambda y: (
                    y.push("rn").get_var("this").prop("firstChild").def_local(),
                    y.get_var("rn").if_true(
                        lambda has_rn: (
                            has_rn.push("ra").get_var("rn").prop("attributes").def_local(),
                            has_rn.push("ck").get_var("ra").prop("profile_id").push("|").add().get_var("ra").prop("playthrough_id").add().push("|").add().get_var("ra").prop("history_generation").add().def_local(),
                            has_rn.get_var("ck").get_var("_root").prop("g_lastXmlCtxKey").eq().not_().if_true(
                                lambda rst: (
                                    rst.get_var("_root").push("g_lastXmlCtxKey").get_var("ck").set_mem(),
                                    rst.get_var("_root").push("g_maxXmlSeq", 0).set_mem(),
                                    rst.call_func("fc_resetLiveEvents", 0).pop(),
                                )
                            ),
                            has_rn.push("nd").get_var("rn").prop("firstChild").def_local(),
                            has_rn.while_loop(
                                lambda c: c.get_var("nd").push(None).eq().not_(),
                                lambda lp: (
                                    lp.push("a").get_var("nd").prop("attributes").def_local(),
                                    lp.push("sq").get_var("a").prop("seq").push(0).add().def_local(),
                                    lp.get_var("sq").get_var("_root").prop("g_maxXmlSeq").gt().if_true(
                                        lambda add_ev: (
                                            add_ev.get_var("a").prop("en_dur").push(0).add(),
                                            add_ev.get_var("a").prop("cs_dur").push(0).add(),
                                            add_ev.get_var("a").prop("es"),
                                            add_ev.get_var("a").prop("ja"),
                                            add_ev.get_var("a").prop("de"),
                                            add_ev.get_var("a").prop("fr"),
                                            add_ev.get_var("a").prop("pl"),
                                            add_ev.get_var("a").prop("en"),
                                            add_ev.get_var("a").prop("cs"),
                                            add_ev.get_var("a").prop("ru"),
                                            add_ev.get_var("a").prop("key"),
                                            add_ev.get_var("a").prop("conf"),
                                            add_ev.get_var("a").prop("src"),
                                            add_ev.get_var("a").prop("role"),
                                            add_ev.get_var("a").prop("spk_pl"),
                                            add_ev.get_var("a").prop("spk_cs"),
                                            add_ev.get_var("a").prop("spk_en"),
                                            add_ev.get_var("a").prop("spk_ru"),
                                            add_ev.get_var("a").prop("game_time"),
                                            add_ev.get_var("a").prop("time"),
                                            add_ev.get_var("sq"),
                                            add_ev.call_func("fc_appendLiveEvent", 21).pop(),
                                            add_ev.get_var("_root").prop("g_events").push(0).get_mem().push("conv_gid").get_var("a").prop("conv_gid").set_mem(),
                                            add_ev.get_var("_root").prop("g_events").push(0).get_mem().push("conv_title").get_var("a").prop("conv_title").set_mem(),
                                            add_ev.get_var("_root").prop("g_events").push(0).get_mem().push("conv_kind").get_var("a").prop("conv_kind").set_mem(),
                                            add_ev.get_var("_root").prop("g_events").push(0).get_mem().push("itype").get_var("a").prop("itype").set_mem(),
                                            add_ev.get_var("_root").push("g_maxXmlSeq").get_var("sq").set_mem(),
                                        )
                                    ),
                                    lp.push("nd").get_var("nd").prop("nextSibling").set_var(),
                                ),
                            ),
                        )
                    ),
                )
            )

        sb.get_var("xv").push("onLoad").define_function("", ["ok"], fn_on_xv).set_mem()
        sb.push("lj_live_events.xml", 1).get_var("xv").call_meth("load").pop()

    b.define_function("fc_pollDiskStatus", [], fn_poll_disk_status)

    def fn_reset_live_events(sb: AS2Builder) -> None:
        sb.get_var("_root").push("g_events").init_array(0).set_mem()
        sb.get_var("_root").push("g_selectedIdx", 0).set_mem()
        sb.get_var("_root").push("g_listOffset", 0).set_mem()
        sb.get_var("_root").push("g_convOpen", False).set_mem()
        sb.call_func("rebuildViewList", 0).pop()
        sb.call_func("renderJournal", 0).pop()

    b.define_function("fc_resetLiveEvents", [], fn_reset_live_events)

    def fn_append_live_event(sb: AS2Builder) -> None:
        # Deduplicate by seq against existing _root.g_events
        sb.push("dup", False).def_local()
        sb.push("i", 0).def_local()
        sb.push("n").get_var("_root").prop("g_events").prop("length").def_local()

        def cond_dup(cb: AS2Builder) -> None:
            cb.get_var("i").get_var("n").lt()

        def body_dup(lb: AS2Builder) -> None:
            lb.get_var("_root").prop("g_events").get_var("i").get_mem().prop("seq").get_var("seq").eq().if_true(
                lambda hit: hit.push("dup", True).set_var()
            )
            lb.push("i").get_var("i").push(1).add().set_var()

        sb.while_loop(cond_dup, body_dup)
        sb.get_var("dup").if_true(lambda d: d.push(False).ret())

        sb.push("txObj")
        for lc, pvar in (
            ("ru", "tRu"), ("cs", "tCs"), ("en", "tEn"), ("pl", "tPl"),
            ("fr", "tFr"), ("de", "tDe"), ("ja", "tJa"), ("es", "tEs"),
        ):
            sb.push(lc).get_var(pvar)
        sb.init_object(8).def_local()

        sb.push("csVal", 4000).def_local()
        sb.get_var("csDurMs").push(1).mul().push(0).gt().if_true(
            lambda d: d.push("csVal").get_var("csDurMs").push(1).mul().set_var()
        )
        sb.push("enVal", 4000).def_local()
        sb.get_var("enDurMs").push(1).mul().push(0).gt().if_true(
            lambda d: d.push("enVal").get_var("enDurMs").push(1).mul().set_var()
        )
        sb.push("evObj")
        for fn, vn in (
            ("seq", "seq"), ("time", "timeStr"), ("game_time", "gameTime"),
            ("speaker_ru", "spkRu"), ("speaker_en", "spkEn"),
            ("speaker_cs", "spkCs"), ("speaker_pl", "spkPl"),
            ("role", "role"), ("source_kind", "srcKind"),
            ("confidence", "conf"), ("key", "keyStr"),
        ):
            sb.push(fn).get_var(vn)
        sb.push("cs_pak", "czech-part0.pak")
        sb.push("en_pak", "english-part0.pak")
        sb.push("cs_dur_ms").get_var("csVal")
        sb.push("en_dur_ms").get_var("enVal")
        sb.push("saved", False)
        sb.push("study_status", "new")
        sb.push("texts").get_var("txObj")
        sb.init_object(18).def_local()

        sb.get_var("evObj").push(1).get_var("_root").prop("g_events").call_meth("unshift").pop()
        sb.get_var("n").push(0).gt().if_true(
            lambda shf: shf.get_var("_root").push("g_selectedIdx").get_var("_root").prop("g_selectedIdx").push(1).add().set_mem()
        )
        sb.call_func("rebuildViewList", 0).pop()
        sb.get_var("_root").prop("g_activeTab").push(4).eq().not_().if_true(
            lambda rd: rd.call_func("renderJournal", 0).pop()
        )
        sb.push(True).ret()

    b.define_function(
        "fc_appendLiveEvent",
        [
            "seq", "timeStr", "gameTime", "spkRu", "spkEn", "spkCs", "spkPl",
            "role", "srcKind", "conf", "keyStr",
            "tRu", "tCs", "tEn", "tPl", "tFr", "tDe", "tJa", "tEs",
            "csDurMs", "enDurMs",
        ],
        fn_append_live_event,
    )

    def fn_append_live_event_pack(sb: AS2Builder) -> None:
        sb.push("mArr", "\x1f", 1).get_var("metaTab").call_meth("split").def_local()
        sb.push("sArr", "\x1f", 1).get_var("spkTab").call_meth("split").def_local()
        sb.push("tArr", "\x1f", 1).get_var("txTab").call_meth("split").def_local()
        sb.get_var("mArr").push(7).get_mem()
        sb.get_var("mArr").push(6).get_mem()
        for idx in (7, 6, 5, 4, 3, 2, 1, 0):
            sb.get_var("tArr").push(idx).get_mem()
        for idx in (5, 4, 3, 2):
            sb.get_var("mArr").push(idx).get_mem()
        for idx in (3, 2, 1, 0):
            sb.get_var("sArr").push(idx).get_mem()
        sb.get_var("mArr").push(1).get_mem()
        sb.get_var("mArr").push(0).get_mem()
        sb.get_var("seq")
        sb.call_func("fc_appendLiveEvent", 21).ret()

    b.define_function("fc_appendLiveEventPack", ["seq", "metaTab", "spkTab", "txTab"], fn_append_live_event_pack)

    # Mouse wheel listener: left panel scrolls event/conversation list, right panel scrolls text fields
    def fn_on_wheel(sb: AS2Builder) -> None:
        sb.get_var("_root").prop("_xmouse").push(610).lt().if_true(
            lambda left: left.get_var("delta").push(0).gt().if_true(
                lambda up: up.get_var("_root").prop("g_listOffset").push(0).gt().if_true(
                    lambda d: (
                        d.get_var("_root").push("g_listOffset").get_var("_root").prop("g_listOffset").push(1).sub().set_mem(),
                        d.call_func("renderJournal", 0).pop(),
                    )
                ),
                lambda dn: (
                    dn.push("maxOff").get_var("_root").prop("g_viewIndices").prop("length").push(5).sub().def_local(),
                    dn.get_var("maxOff").push(0).lt().if_true(lambda z: z.push("maxOff", 0).set_var()),
                    dn.get_var("_root").prop("g_listOffset").get_var("maxOff").lt().if_true(
                        lambda inc: (
                            inc.get_var("_root").push("g_listOffset").get_var("_root").prop("g_listOffset").push(1).add().set_mem(),
                            inc.call_func("renderJournal", 0).pop(),
                        )
                    ),
                ),
            ),
            lambda right: right.get_var("delta").push(0).gt().if_true(
                lambda t: (
                    t.push("tf_lane0", "scroll_up").call_func("handleAction", 2).pop(),
                    t.push("tf_lane1", "scroll_up").call_func("handleAction", 2).pop(),
                    t.push("tf_lane2", "scroll_up").call_func("handleAction", 2).pop(),
                ),
                lambda e: (
                    e.push("tf_lane0", "scroll_down").call_func("handleAction", 2).pop(),
                    e.push("tf_lane1", "scroll_down").call_func("handleAction", 2).pop(),
                    e.push("tf_lane2", "scroll_down").call_func("handleAction", 2).pop(),
                ),
            ),
        )

    b.push("g_wheelListener", "onMouseWheel")
    b.define_function("", ["delta"], fn_on_wheel)
    b.init_object(1).set_var()
    b.get_var("g_wheelListener").push(1).get_var("Mouse").call_meth("addListener").pop()

    # Live wall-clock playback progress, Spacebar polling, fly-spark animation, and A-B / Loop handling
    def fn_enter_frame(ef: AS2Builder) -> None:
        # 0. Safely dispose previous g_rootMC outside button onRelease stack
        ef.get_var("_root").prop("g_gcClip").push(None).eq().not_().if_true(
            lambda gc: (
                gc.push(0).get_var("_root").prop("g_gcClip").call_meth("removeMovieClip").pop(),
                gc.get_var("_root").push("g_gcClip", None).set_mem(),
            )
        )
        # 1. Edge-triggered Spacebar polling inside Scaleform
        ef.push("spDown").push(32, 1).get_var("Key").call_meth("isDown").def_local()
        ef.get_var("spDown").if_true(
            lambda t: t.get_var("_root").prop("g_spaceWasDown").not_().if_true(
                lambda edge: (
                    edge.get_var("_root").push("g_spaceWasDown", True).set_mem(),
                    edge.call_func("fc_togglePause", 0).pop(),
                )
            ),
            lambda f: f.get_var("_root").push("g_spaceWasDown", False).set_mem(),
        )

        # 2. Animated fly-spark toward III. Словарь + tab highlight pulse
        ef.get_var("_root").prop("g_flySparkFrames").push(0).gt().if_true(
            lambda sp: (
                sp.get_var("_root").push("g_flySparkFrames").get_var("_root").prop("g_flySparkFrames").push(1).sub().set_mem(),
                sp.get_var("_root").prop("g_flySparkFrames").push(1).lt().if_true(
                    lambda done: (
                        done.get_var("_root").push("g_flySparkFrames", 0).set_mem(),
                        done.call_func("updateSparkClip", 0).pop(),
                        done.get_var("_root").push("g_tab3PulseFrames", 24).set_mem(),
                        done.call_func("renderJournal", 0).pop(),
                    ),
                    lambda step: step.call_func("updateSparkClip", 0).pop(),
                ),
            ),
            lambda np: np.get_var("_root").prop("g_tab3PulseFrames").push(0).gt().if_true(
                lambda pf: (
                    pf.get_var("_root").push("g_tab3PulseFrames").get_var("_root").prop("g_tab3PulseFrames").push(1).sub().set_mem(),
                    pf.get_var("_root").prop("g_tab3PulseFrames").push(0).eq().if_true(
                        lambda rd: rd.call_func("renderJournal", 0).pop()
                    ),
                )
            ),
        )

        # 3. Real wall-clock dt for exact audio-playhead synchronization
        ef.push("nowMs").get_timer().def_local()
        ef.push("dt").get_var("nowMs").get_var("_root").prop("g_lastTickMs").sub().def_local()
        ef.get_var("_root").push("g_lastTickMs").get_var("nowMs").set_mem()
        ef.get_var("dt").push(0).lt().if_true(lambda z: z.push("dt", 0).set_var())
        ef.get_var("dt").push(120).gt().if_true(lambda c: c.push("dt", 120).set_var())

        ef.get_var("_root").prop("g_playState").push("playing").eq().if_true(
            lambda t: (
                t.push("advMs", 0).def_local(),
                t.get_var("_root").prop("g_playLeadInMs").push(0).gt().if_true(
                    lambda li: (
                        li.get_var("_root").push("g_playLeadInMs").get_var("_root").prop("g_playLeadInMs").get_var("dt").sub().set_mem(),
                        li.get_var("_root").prop("g_playLeadInMs").push(0).lt().if_true(
                            lambda ov: (
                                ov.push("advMs").push(0).get_var("_root").prop("g_playLeadInMs").sub().set_var(),
                                ov.get_var("_root").push("g_playLeadInMs", 0).set_mem(),
                            )
                        ),
                    ),
                    lambda nli: nli.push("advMs").get_var("dt").set_var(),
                ),
                t.get_var("advMs").push(0).gt().if_true(
                    lambda ad: (
                        ad.push("stepMs").get_var("advMs").get_var("_root").prop("g_speedRate").mul().def_local(),
                        ad.get_var("_root").push("g_playPosMs").get_var("_root").prop("g_playPosMs").get_var("stepMs").add().set_mem(),
                        ad.get_var("_root").prop("g_abMode").push(1).eq().if_true(
                            lambda ab_on: ab_on.get_var("_root").prop("g_playPosMs").get_var("_root").prop("g_abEndMs").lt().not_().if_true(
                                lambda lp: (
                                    lp.push("rA").get_var("_root").prop("g_abStartMs").get_var("_root").prop("g_playDurMs").div().def_local(),
                                    lp.get_var("rA").push("seek_ratio").call_func("handleAction", 2).pop(),
                                )
                            ),
                            lambda ab_off: ab_off.get_var("_root").prop("g_playPosMs").get_var("_root").prop("g_playDurMs").lt().not_().if_true(
                                lambda end_blk: end_blk.get_var("_root").prop("g_loopMode").push(1).eq().if_true(
                                    lambda lp_on: (
                                        lp_on.get_var("_root").push("g_playPosMs", 0).set_mem(),
                                        lp_on.get_var("_root").push("g_playLeadInMs", 80).set_mem(),
                                        lp_on.get_var("_root").push("g_lastPlayed", "↻ Повтор (Loop)").set_mem(),
                                        lp_on.push("1", "repeat_voice", "onJournalAction").call_func("notifyLua", 3).pop(),
                                    ),
                                    lambda lp_off: (
                                        lp_off.get_var("_root").push("g_playState", "ended").set_mem(),
                                        lp_off.get_var("_root").push("g_playPosMs").get_var("_root").prop("g_playDurMs").set_mem(),
                                        lp_off.get_var("_root").push("g_lastPlayed", "✓ Воспроизведение завершено").set_mem(),
                                    ),
                                )
                            ),
                        ),
                        ad.call_func("updatePlayerBar", 0).pop(),
                    )
                ),
            )
        )
        ef.push("pNow").get_timer().def_local()
        ef.get_var("pNow").get_var("_root").prop("g_lastPollMs").sub().push(1500).lt().not_().if_true(
            lambda pl: (
                pl.get_var("_root").push("g_lastPollMs").get_var("pNow").set_mem(),
                pl.push("1", "poll_status", "onJournalAction").call_func("notifyLua", 3).pop(),
            )
        )

    b.get_var("_root").push("onEnterFrame").define_function("", [], fn_enter_frame).set_mem()

    # Spacebar (Key 32) listener for Play / Pause toggle (debounced with fc_togglePause)
    def fn_on_key_down(kb: AS2Builder) -> None:
        kb.push(0).get_var("Key").call_meth("getCode").push(32).eq().if_true(
            lambda t: t.call_func("fc_togglePause", 0).pop()
        )

    b.push("g_keyListener", "onKeyDown")
    b.define_function("", [], fn_on_key_down)
    b.init_object(1).set_var()
    b.get_var("g_keyListener").push(1).get_var("Key").call_meth("addListener").pop()

    # Initial list build, render & preload first clip on movie load
    b.call_func("rebuildViewList", 0).pop()
    b.call_func("renderJournal", 0).pop()
    b.get_var("_root").prop("g_events").push(0).get_mem().prop("seq").push("preload_seq", "onJournalAction").call_func("notifyLua", 3).pop()
    b.get_var("_root").push("g_preloadedSeq").get_var("_root").prop("g_events").push(0).get_mem().prop("seq").set_mem()

    return b.to_do_action_payload()


def build_language_journal_gfx(data: dict) -> tuple[bytes, int]:
    """Compile the complete Libs/UI/LanguageJournal.gfx CFX file."""
    do_action_payload = build_journal_do_action(data)

    # Collect every character referenced in the ConstantPool + ASCII + Cyrillic + Latin diacritics + CJK
    all_chars = set()
    for ev in data["events"]:
        for t in ev["texts"].values():
            all_chars.update(t)
        for k in ("speaker_ru", "speaker_en", "speaker_cs", "speaker_pl", "key", "cs_pak", "en_pak"):
            all_chars.update(str(ev[k]))
    # Also scan strings inside do_action_payload constant pool
    if do_action_payload[0] == 0x88:
        plen = struct.unpack_from("<H", do_action_payload, 1)[0]
        cnt = struct.unpack_from("<H", do_action_payload, 3)[0]
        for s in do_action_payload[5 : 3 + plen].split(b"\x00")[:cnt]:
            all_chars.update(s.decode("utf-8", "replace"))
    for cp in range(0x20, 0x7F):
        all_chars.add(chr(cp))
    for cp in range(0xA0, 0x180):
        all_chars.add(chr(cp))
    for cp in range(0x0400, 0x0460):
        all_chars.add(chr(cp))
    for cp in range(0x3040, 0x3100):
        all_chars.add(chr(cp))
    all_chars.update("—–…·•«»„“”’▶⏸■◀▼▲★☆✓✕↻↗❐⬇№！？（）「」『』、。・日本語简体繁體中文한국어")

    font_payload = build_define_font3(1, "JournalFont", all_chars)

    # Tag 1000: Scaleform GFxExporterInfo tag (matches ApseQuestLogDiary.gfx / GameOver.gfx)
    exporter_name = b"LanguageJournal"
    tag_1000_payload = b"o\x03\x10\x00\x00\x00\x0e\x00\x00" + bytes([len(exporter_name)]) + exporter_name + b"\x00\x00"

    # Character IDs:
    # 1: DefineFont3 ("JournalFont")
    # 2: DefineEditText (non-selectable label prototype)
    # 3: DefineSprite ("mc_label")
    # 4: DefineEditText (selectable multiline text field prototype)
    # 5: DefineSprite ("mc_textField")
    edit_label = build_define_edit_text(2, 1, 400, 60, selectable=False)
    sprite_label = build_text_sprite(3, 2)
    export_label = struct.pack("<HH", 1, 3) + b"mc_label\x00"

    edit_tf = build_define_edit_text(4, 1, 1140, 200, selectable=True)
    sprite_tf = build_text_sprite(5, 4)
    export_tf = struct.pack("<HH", 1, 5) + b"mc_textField\x00"

    tags = b"".join(
        [
            swf_tag(1000, tag_1000_payload),
            swf_tag(69, b"\x00\x00\x00\x00"),  # FileAttributes
            swf_tag(9, b"\x12\x10\x0C"),       # SetBackgroundColor
            swf_tag(75, font_payload),         # DefineFont3 (ID 1)
            swf_tag(37, edit_label),           # DefineEditText (ID 2)
            swf_tag(39, sprite_label),         # DefineSprite (ID 3)
            swf_tag(56, export_label),         # ExportAssets ("mc_label")
            swf_tag(37, edit_tf),              # DefineEditText (ID 4)
            swf_tag(39, sprite_tf),            # DefineSprite (ID 5)
            swf_tag(56, export_tf),            # ExportAssets ("mc_textField")
            swf_tag(12, do_action_payload),    # DoAction
            swf_tag(1, b""),                   # ShowFrame
            swf_tag(0, b""),                   # End
        ]
    )

    rect = encode_rect(0, 1920 * 20, 0, 1080 * 20)
    frame_header = struct.pack("<HH", 60 << 8, 1)  # 60.0 fps, 1 frame
    body = rect + frame_header + tags
    uncompressed_len = 8 + len(body)
    cfx_bytes = b"CFX\x08" + struct.pack("<I", uncompressed_len) + zlib.compress(body, 9)
    return cfx_bytes, len(all_chars)


def build_language_journal_xml() -> str:
    return """<UIElements name="Menus">

  <UIElement name="LanguageJournal" mouseevents="1" keyevents="1" cursor="1" controller_input="1" events_exclusive="1">

    <GFx file="LanguageJournal.gfx" layer="46">
      <Constraints>
        <Align mode="fullscreen" scale="1" />
      </Constraints>
    </GFx>

    <functions>
      <function name="OpenJournal" funcname="fc_openJournal" />
      <function name="SetPrimaryLang" funcname="fc_setPrimaryLang">
        <param name="Lang" desc="Primary text language code" type="string" />
      </function>
      <function name="SetLane1Lang" funcname="fc_setLane1Lang">
        <param name="Lang" desc="Study lane 1 language code" type="string" />
      </function>
      <function name="SetLane2Lang" funcname="fc_setLane2Lang">
        <param name="Lang" desc="Study lane 2 language code" type="string" />
      </function>
      <function name="SetUiLang" funcname="fc_setUiLang">
        <param name="Lang" desc="UI language code" type="string" />
      </function>
      <function name="SelectEvent" funcname="fc_selectEvent">
        <param name="Index" desc="Event index" type="int" />
      </function>
      <function name="GetSelectedSeq" funcname="fc_getSelectedSeq" />
      <function name="TogglePause" funcname="fc_togglePause" />
      <function name="SetVoiceInstalled" funcname="fc_setVoiceInstalled">
        <param name="Lang" desc="Language code" type="string" />
        <param name="Flag" desc="Installed flag" type="bool" />
      </function>
      <function name="SetDownloadProgress" funcname="fc_setDownloadProgress">
        <param name="Lang" desc="Downloading language code or none" type="string" />
        <param name="Pct" desc="Download percent 0..100" type="float" />
        <param name="Gib" desc="Downloaded size text" type="string" />
        <param name="InstalledList" desc="Comma-separated installed voice codes" type="string" />
        <param name="ActiveVoice" desc="Active in-game voice language code" type="string" />
      </function>
      <function name="AppendLiveEvent" funcname="fc_appendLiveEvent">
        <param name="Seq" desc="Event sequence" type="int" />
        <param name="TimeStr" desc="World datetime" type="string" />
        <param name="GameTime" desc="Game time label" type="string" />
        <param name="SpkRu" desc="Speaker RU" type="string" />
        <param name="SpkEn" desc="Speaker EN" type="string" />
        <param name="SpkCs" desc="Speaker CS" type="string" />
        <param name="SpkPl" desc="Speaker PL" type="string" />
        <param name="Role" desc="Role" type="string" />
        <param name="SrcKind" desc="Source kind" type="string" />
        <param name="Conf" desc="Grouping confidence" type="string" />
        <param name="KeyStr" desc="Localization key" type="string" />
        <param name="TRu" desc="Text RU" type="string" />
        <param name="TCs" desc="Text CS" type="string" />
        <param name="TEn" desc="Text EN" type="string" />
        <param name="TPl" desc="Text PL" type="string" />
        <param name="TFr" desc="Text FR" type="string" />
        <param name="TDe" desc="Text DE" type="string" />
        <param name="TJa" desc="Text JA" type="string" />
        <param name="TEs" desc="Text ES" type="string" />
      </function>
      <function name="SetProfileState" funcname="fc_setProfileState">
        <param name="ProfileId" desc="Active profile ID" type="string" />
        <param name="ProfileName" desc="Active profile name" type="string" />
        <param name="ProfileCount" desc="Events count" type="int" />
      </function>
      <function name="AppendLiveEventPack" funcname="fc_appendLiveEventPack">
        <param name="Seq" desc="Event sequence" type="int" />
        <param name="MetaTab" desc="Packed metadata" type="string" />
        <param name="SpkTab" desc="Packed speakers" type="string" />
        <param name="TxTab" desc="Packed translations" type="string" />
      </function>
      <function name="ResetLiveEvents" funcname="fc_resetLiveEvents" />
      <function name="PollDiskStatus" funcname="fc_pollDiskStatus" />
      <function name="SetProfilesPack" funcname="fc_setProfilesPack">
        <param name="Packed" desc="Packed profiles list" type="string" />
      </function>
    </functions>

    <events>
      <event name="OnPlayCzech" fscommand="onPlayCzech" desc="Play Czech original audio">
        <param name="Seq" desc="Event sequence" type="int" />
      </event>
      <event name="OnPlayEnglish" fscommand="onPlayEnglish" desc="Play English original audio">
        <param name="Seq" desc="Event sequence" type="int" />
      </event>
      <event name="OnCloseJournal" fscommand="onCloseJournal" desc="Close Language Journal" />
      <event name="OnJournalAction" fscommand="onJournalAction" desc="General UI action telemetry">
        <param name="Action" desc="Action type" type="string" />
        <param name="Value" desc="Action value" type="string" />
      </event>
    </events>

    <arrays>
    </arrays>

    <MovieClips>
    </MovieClips>

  </UIElement>

</UIElements>
"""


def build_lua_script() -> str:
    return """-- KCD2 Language Journal — Phase P1 Native Scaleform Screen Controller (v1.0-p1)
-- Opens the full-screen LanguageJournal UIElement (Libs/UI/LanguageJournal.gfx, layer 46)
-- with 3 simultaneous independent language lanes, independent selectors, and original audio hooks.

LJUIProbe = {
  journalVisible = false,
  version = "1.4-final"
}

local function log(message)
  System.LogAlways("[LJ_P1_UI] " .. tostring(message))
end

local function emitPlaybackMarker(language, seq)
  local seqNum = tonumber(seq)
  if seqNum and math.floor(seqNum) == 99 then
    System.LogAlways("[LJBRIDGE_PLAY_MULTI] seqs=1,2,4,6,7,8,10,11 lang=" .. tostring(language))
  elseif seqNum and seqNum >= 1 then
    System.LogAlways("[LJBRIDGE_PLAY] seq=" .. tostring(math.floor(seqNum)) .. " lang=" .. tostring(language))
  else
    log("PLAY_SKIPPED_INVALID_SEQ seq=" .. tostring(seq) .. " lang=" .. tostring(language))
    return
  end
  System.LogAlways("[LJBRIDGE_TEST] FLUSH")
end

local function isDesktopOverlayMode()
  LJ_UI_MODE = nil
  loadLuaFromDisk("Scripts/lj_ui_mode.lua")
  if type(LJ_UI_MODE) ~= "string" and Script.LoadScript then
    pcall(function()
      Script.LoadScript("Scripts/lj_ui_mode.lua", true)
    end)
  end
  return tostring(LJ_UI_MODE or "") == "desktop_overlay"
end

function LJUIProbe.ShowDialog()
  if isDesktopOverlayMode() then
    log("SHOW_SKIPPED_DESKTOP_OVERLAY")
    if LJUIProbe.journalVisible then
      LJUIProbe.CloseDialog()
    end
    return
  end
  log("JOURNAL_OPEN_REQUEST")
  -- Ensure legacy ApseModalDialog is hidden so it never overlaps
  pcall(function()
    UIAction.HideElement("ApseModalDialog", -1)
  end)

  local showOk, showResult = pcall(function()
    return UIAction.ShowElement("LanguageJournal", -1)
  end)
  log("SHOW_ELEMENT_LANGUAGE_JOURNAL " .. tostring(showResult))

  local callOk, callResult = pcall(function()
    return UIAction.CallFunction("LanguageJournal", -1, "OpenJournal")
  end)
  log("CALL_OPEN_JOURNAL " .. tostring(callResult))
  LJUIProbe.journalVisible = showOk and showResult == true
  if LJUIProbe.journalVisible then
    pcall(function()
      System.ExecuteCommand("bind 'space' lj_journal_space")
    end)
    LJUIProbe.PollDownloadStatus()
  end
end

LJUIProbe._lastStatusRaw = ""
LJUIProbe._lastProfileId = ""
LJUIProbe._lastContextKey = ""
LJUIProbe._pollActive = false
LJUIProbe._maxLiveSeq = 0

LJUIProbe._diskLogged = {}
LJUIProbe._diskDiagDone = false

local function loadLuaFromDisk(relName)
  if not LJUIProbe._diskDiagDone then
    LJUIProbe._diskDiagDone = true
    log("DISK_DIAG io=" .. tostring(io ~= nil) .. " open=" .. tostring(io and io.open ~= nil) .. " ls=" .. tostring((loadstring or load) ~= nil))
  end
  if io and io.open then
    local prefixes = { "../../Mods/lj_uiprobe/Data/", "Mods/lj_uiprobe/Data/", "../../Data/", "Data/", "" }
    for _, pref in ipairs(prefixes) do
      local fh = io.open(pref .. relName, "rb")
      if fh then
        local body = fh:read("*a")
        fh:close()
        if body and body ~= "" then
          local loader = loadstring or load
          if loader then
            local fn = loader(body)
            if fn then
              local okRun = pcall(fn)
              if okRun then
                if not LJUIProbe._diskLogged[relName] then
                  LJUIProbe._diskLogged[relName] = true
                  log("LOAD_LUA_DISK " .. relName .. " -> " .. pref)
                end
                return true
              end
            end
          end
        end
      end
    end
  end
  pcall(function()
    Script.ReloadScript(relName)
  end)
  return false
end

function LJUIProbe.PollDownloadStatus()
  if not LJUIProbe.journalVisible then
    LJUIProbe._pollActive = false
    return
  end
  pcall(function()
    UIAction.CallFunction("LanguageJournal", -1, "PollDiskStatus")
  end)
  pcall(function()
    LJ_DL_STATUS = nil
    loadLuaFromDisk("Scripts/lj_dl_status.lua")
    if type(LJ_DL_STATUS) ~= "table" and Script.LoadScript then
      Script.LoadScript("Scripts/lj_dl_status.lua", true)
    end
    if type(LJ_DL_STATUS) == "table" then
      local sLang = tostring(LJ_DL_STATUS.lang or "none")
      local sPct = tonumber(LJ_DL_STATUS.pct or 0) or 0
      local sGib = tostring(LJ_DL_STATUS.gib or "")
      local sInst = tostring(LJ_DL_STATUS.installed or "")
      local sAct = tostring(LJ_DL_STATUS.active or "")
      local pId = tostring(LJ_DL_STATUS.profile_id or "default")
      local ptId = tostring(LJ_DL_STATUS.playthrough_id or "")
      local hGen = tostring(LJ_DL_STATUS.history_generation or 0)
      local ctxKey = pId .. "|" .. ptId .. "|" .. hGen
      local pName = tostring(LJ_DL_STATUS.profile_name or "Default")
      local pCnt = tonumber(LJ_DL_STATUS.profile_count or 0) or 0
      local raw = sLang .. "|" .. tostring(sPct) .. "|" .. sGib .. "|" .. sInst .. "|" .. sAct .. "|" .. ctxKey .. "|" .. tostring(pCnt)
      if raw ~= LJUIProbe._lastStatusRaw then
        LJUIProbe._lastStatusRaw = raw
        UIAction.CallFunction("LanguageJournal", -1, "SetDownloadProgress", sLang, sPct, sGib, sInst, sAct)
        if LJUIProbe._lastContextKey ~= "" and LJUIProbe._lastContextKey ~= ctxKey then
          LJUIProbe._maxLiveSeq = 0
          UIAction.CallFunction("LanguageJournal", -1, "ResetLiveEvents")
        end
        LJUIProbe._lastProfileId = pId
        LJUIProbe._lastContextKey = ctxKey
        UIAction.CallFunction("LanguageJournal", -1, "SetProfileState", pId, pName, pCnt)
      end
    end
  end)
  pcall(function()
    LJ_LIVE_EVENTS = nil
    loadLuaFromDisk("Scripts/lj_live_events.lua")
    if type(LJ_LIVE_EVENTS) ~= "table" and Script.LoadScript then
      Script.LoadScript("Scripts/lj_live_events.lua", true)
    end
    if type(LJ_LIVE_EVENTS) == "table" then
      for _, ev in ipairs(LJ_LIVE_EVENTS) do
        local sq = tonumber(ev.seq or 0) or 0
        if sq > LJUIProbe._maxLiveSeq then
          local sep = string.char(31)
          local metaTab = tostring(ev.time or "") .. sep .. tostring(ev.game_time or "") .. sep .. tostring(ev.role or "npc") .. sep .. tostring(ev.source_kind or "conversation") .. sep .. tostring(ev.confidence or "inferred") .. sep .. tostring(ev.key or "") .. sep .. tostring(ev.cs_dur_ms or 0) .. sep .. tostring(ev.en_dur_ms or 0)
          local spkTab = tostring(ev.speaker_ru or "") .. sep .. tostring(ev.speaker_en or "") .. sep .. tostring(ev.speaker_cs or "") .. sep .. tostring(ev.speaker_pl or "")
          local txTab = tostring(ev.ru or "") .. sep .. tostring(ev.cs or "") .. sep .. tostring(ev.en or "") .. sep .. tostring(ev.pl or "") .. sep .. tostring(ev.fr or "") .. sep .. tostring(ev.de or "") .. sep .. tostring(ev.ja or "") .. sep .. tostring(ev.es or "")
          local okL, resL = pcall(function()
            return UIAction.CallFunction("LanguageJournal", -1, "AppendLiveEventPack", sq, metaTab, spkTab, txTab)
          end)
          if okL then
            LJUIProbe._maxLiveSeq = sq
          end
          log("APPEND_LIVE seq=" .. tostring(sq) .. " ok=" .. tostring(okL) .. " res=" .. tostring(resL))
        end
      end
    end
  end)
end

function LJUIProbe.StartProgressPoll()
  LJUIProbe.PollDownloadStatus()
end

function LJUIProbe.CloseDialog()
  log("JOURNAL_CLOSE_REQUEST")
  LJUIProbe.journalVisible = false
  pcall(function()
    UIAction.HideElement("LanguageJournal", -1)
  end)
  pcall(function()
    UIAction.HideElement("ApseModalDialog", -1)
  end)
end

function LJUIProbe.ToggleDialog()
  if isDesktopOverlayMode() then
    log("TOGGLE_SKIPPED_DESKTOP_OVERLAY")
    if LJUIProbe.journalVisible then
      LJUIProbe.CloseDialog()
    end
    return
  end
  if LJUIProbe.journalVisible then
    LJUIProbe.CloseDialog()
  else
    LJUIProbe.ShowDialog()
  end
end

function LJUIProbe.SpaceToggle()
  if not LJUIProbe.journalVisible then
    return
  end
  pcall(function()
    UIAction.CallFunction("LanguageJournal", -1, "TogglePause")
  end)
end

local function getSelectedSeqFromUI()
  local ok, res = pcall(function()
    return UIAction.CallFunction("LanguageJournal", -1, "GetSelectedSeq")
  end)
  if ok and tonumber(res) then
    return tonumber(res)
  end
  return nil
end

function LJUIProbe:OnPlayCzech(elementName, instanceId, eventName, argTable)
  local seq = (type(argTable) == "table" and (argTable.Seq or argTable[0] or argTable[1])) or getSelectedSeqFromUI()
  log("EVENT_PLAY_CZECH seq=" .. tostring(seq))
  emitPlaybackMarker("czech", seq)
end

function LJUIProbe:OnPlayEnglish(elementName, instanceId, eventName, argTable)
  local seq = (type(argTable) == "table" and (argTable.Seq or argTable[0] or argTable[1])) or getSelectedSeqFromUI()
  log("EVENT_PLAY_ENGLISH seq=" .. tostring(seq))
  emitPlaybackMarker("english", seq)
end

function LJUIProbe:OnCloseJournal(elementName, instanceId, eventName, argTable)
  log("EVENT_CLOSE_JOURNAL")
  LJUIProbe.CloseDialog()
end

function LJUIProbe:OnJournalAction(elementName, instanceId, eventName, argTable)
  local act = (type(argTable) == "table" and (argTable.Action or argTable[0] or argTable[1])) or "unknown"
  local val = (type(argTable) == "table" and (argTable.Value or argTable[1] or argTable[2])) or ""
  log("ACTION=" .. tostring(act) .. " VALUE=" .. tostring(val))
  if act == "stop" then
    System.LogAlways("[LJBRIDGE_STOP]")
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "pause_voice" then
    System.LogAlways("[LJBRIDGE_PAUSE]")
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "repeat_voice" then
    System.LogAlways("[LJBRIDGE_REPEAT]")
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "seek_ratio" then
    System.LogAlways("[LJBRIDGE_SEEK] ratio=" .. tostring(val))
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "set_speed" then
    System.LogAlways("[LJBRIDGE_SPEED] rate=" .. tostring(val))
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "save_word" then
    local sSeq, sStatus, sA, sB = string.match(tostring(val), "^(%d+):(%a+):([%d%.]+):([%d%.]+)$")
    if sSeq then
      System.LogAlways("[LJBRIDGE_SAVE_WORD] seq=" .. sSeq .. " status=" .. sStatus .. " a=" .. sA .. " b=" .. sB)
    else
      System.LogAlways("[LJBRIDGE_SAVE_WORD] seq=" .. tostring(val) .. " status=learning a=0 b=0")
    end
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "copy_text" then
    System.LogAlways("[LJBRIDGE_COPY] payload=" .. tostring(val))
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "export_vocab" then
    System.LogAlways("[LJBRIDGE_EXPORT_VOCAB]")
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "open_export_dir" then
    System.LogAlways("[LJBRIDGE_OPEN_EXPORT_DIR]")
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "preload_seq" then
    System.LogAlways("[LJBRIDGE_PRELOAD] seq=" .. tostring(val))
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "install_voice" then
    System.LogAlways("[LJBRIDGE_INSTALL_VOICE] lang=" .. tostring(val))
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "remove_voice" then
    System.LogAlways("[LJBRIDGE_REMOVE_VOICE] lang=" .. tostring(val))
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "poll_status" then
    LJUIProbe.PollDownloadStatus()
  elseif act == "rescan_packs" then
    System.LogAlways("[LJBRIDGE_RESCAN_PACKS]")
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
    LJUIProbe.PollDownloadStatus()
  elseif act == "clear_dl_cache" then
    System.LogAlways("[LJBRIDGE_CLEAR_DL_CACHE]")
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "install_desktop" then
    System.LogAlways("[LJBRIDGE_INSTALL_DESKTOP]")
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "lv_diag" then
    LJUIProbe._lvDiagCount = (LJUIProbe._lvDiagCount or 0) + 1
    if LJUIProbe._lvDiagCount <= 8 then
      log("LV_DIAG " .. tostring(val))
    end
  elseif act == "select_profile" then
    System.LogAlways("[LJBRIDGE_SELECT_PROFILE] id=" .. tostring(val))
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "cycle_profile" then
    System.LogAlways("[LJBRIDGE_CYCLE_PROFILE]")
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "new_profile" then
    System.LogAlways("[LJBRIDGE_NEW_PROFILE]")
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "confirm_delete_profile" then
    System.LogAlways("[LJBRIDGE_DELETE_PROFILE] id=" .. tostring(val))
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "confirm_clear_dialogs" then
    System.LogAlways("[LJBRIDGE_CLEAR_DIALOGS] id=" .. tostring(val))
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "toggle_ambient" then
    System.LogAlways("[LJBRIDGE_TOGGLE_AMBIENT]")
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "play_seq" then
    local sSeq, sLang = string.match(tostring(val), "^(%d+):([%a]+)$")
    local langMap = { fr = "french", de = "german", ja = "japanese", es = "spanish" }
    if sSeq and sLang and langMap[sLang] then
      System.LogAlways("[LJBRIDGE_PLAY] seq=" .. sSeq .. " lang=" .. langMap[sLang])
      System.LogAlways("[LJBRIDGE_TEST] FLUSH")
    end
  end
end

function LJUIProbe.SetPrimary(lang)
  pcall(function()
    UIAction.CallFunction("LanguageJournal", -1, "SetPrimaryLang", tostring(lang))
  end)
end

function LJUIProbe.SetLane1(lang)
  pcall(function()
    UIAction.CallFunction("LanguageJournal", -1, "SetLane1Lang", tostring(lang))
  end)
end

function LJUIProbe.SetLane2(lang)
  pcall(function()
    UIAction.CallFunction("LanguageJournal", -1, "SetLane2Lang", tostring(lang))
  end)
end

function LJUIProbe.SetUi(lang)
  pcall(function()
    UIAction.CallFunction("LanguageJournal", -1, "SetUiLang", tostring(lang))
  end)
end

System.AddCCommand("lj_journal_toggle", "LJUIProbe.ToggleDialog()", "Toggle KCD2 Language Journal P1 screen")
System.AddCCommand("lj_journal_space", "LJUIProbe.SpaceToggle()", "Toggle play/pause in KCD2 Language Journal")
System.AddCCommand("lj_dialog_probe", "LJUIProbe.ShowDialog()", "Open KCD2 Language Journal P1 screen")
System.AddCCommand("lj_dialog_close", "LJUIProbe.CloseDialog()", "Close KCD2 Language Journal P1 screen")
System.AddCCommand("lj_ui_probe", "LJUIProbe.ShowDialog()", "Open KCD2 Language Journal P1 screen")

local r1Ok, r1Res = pcall(function()
  return UIAction.RegisterElementListener(LJUIProbe, "LanguageJournal", -1, "OnPlayCzech", "OnPlayCzech")
end)
log("REGISTER_PLAY_CZECH " .. tostring(r1Res))

local r2Ok, r2Res = pcall(function()
  return UIAction.RegisterElementListener(LJUIProbe, "LanguageJournal", -1, "OnPlayEnglish", "OnPlayEnglish")
end)
log("REGISTER_PLAY_ENGLISH " .. tostring(r2Res))

local r3Ok, r3Res = pcall(function()
  return UIAction.RegisterElementListener(LJUIProbe, "LanguageJournal", -1, "OnCloseJournal", "OnCloseJournal")
end)
log("REGISTER_CLOSE_JOURNAL " .. tostring(r3Res))

local r4Ok, r4Res = pcall(function()
  return UIAction.RegisterElementListener(LJUIProbe, "LanguageJournal", -1, "OnJournalAction", "OnJournalAction")
end)
log("REGISTER_JOURNAL_ACTION " .. tostring(r4Res))

local bindOk, bindResult = pcall(function()
  return System.ExecuteCommand("bind 'home' lj_journal_toggle")
end)
log("HOME_BIND " .. tostring(bindResult))

local spBindOk, spBindResult = pcall(function()
  return System.ExecuteCommand("bind 'space' lj_journal_space")
end)
log("SPACE_BIND " .. tostring(spBindResult))
log("BOOTSTRAP_READY v1.4-final")
"""


def build_manifest() -> str:
    return """<?xml version="1.0" encoding="utf-8"?>
<kcd_mod>
  <info>
    <name>KCD2 Language Journal UI Probe</name>
    <modid>lj_uiprobe</modid>
    <description>Phase P1 native Scaleform Language Journal screen with 3 independent language lanes and original voice hooks.</description>
    <author>KCD2 Language Journal</author>
    <version>1.0</version>
  </info>
</kcd_mod>
"""


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    data = load_real_project_data(GAME_DEFAULT)
    gfx_bytes, glyph_count = build_language_journal_gfx(data)
    xml_text = build_language_journal_xml()
    lua_text = build_lua_script()
    manifest_text = build_manifest()

    # Write source tree in source_p1/
    xml_path = OUT_DIR / "Libs" / "UI" / "UIElements" / "LanguageJournal.xml"
    gfx_path = OUT_DIR / "Libs" / "UI" / "LanguageJournal.gfx"
    lua_path = OUT_DIR / "Scripts" / "Mods" / "lj_uiprobe.lua"

    for p in (xml_path, gfx_path, lua_path):
        p.parent.mkdir(parents=True, exist_ok=True)

    xml_path.write_text(xml_text, encoding="utf-8", newline="\n")
    gfx_path.write_bytes(gfx_bytes)
    lua_path.write_text(lua_text, encoding="utf-8", newline="\n")
    OUT_MANIFEST.write_text(manifest_text, encoding="utf-8", newline="\n")

    entries = [
        ("Libs/UI/LanguageJournal.gfx", gfx_path.read_bytes()),
        ("Libs/UI/UIElements/LanguageJournal.xml", xml_path.read_bytes()),
        ("Scripts/Mods/lj_uiprobe.lua", lua_path.read_bytes()),
    ]

    with ZipFile(OUT_PAK, "w") as archive:
        for arcname, payload in entries:
            info = ZipInfo(arcname, (2026, 11, 22, 1, 30, 0))
            info.compress_type = ZIP_STORED
            archive.writestr(info, payload)

    # Verify PAK contents and lack of extra fields
    with ZipFile(OUT_PAK) as archive:
        expected_names = [e[0] for e in entries]
        if archive.namelist() != expected_names:
            raise RuntimeError(f"Unexpected PAK entries: {archive.namelist()!r}")
        for arcname, payload in entries:
            if archive.read(arcname) != payload or archive.getinfo(arcname).extra:
                raise RuntimeError(f"PAK verification failed for {arcname}")

    # Install into game Mods/lj_uiprobe after backing up pre_v10_p1 (unless --no-install)
    pak_hash = sha256_file(OUT_PAK)
    manifest_hash = sha256_file(OUT_MANIFEST)
    import sys
    if "--no-install" in sys.argv[1:]:
        install_status = "skipped_no_install"
        installed_pak_hash = ""
    else:
        game_mod_dir = GAME_DEFAULT / "Mods" / "lj_uiprobe"
        game_pak = game_mod_dir / "Data" / "lj_uiprobe.pak"
        game_manifest = game_mod_dir / "mod.manifest"
        backup_dir = ROOT / "backups" / "pre_v10_p1"
        backup_dir.mkdir(parents=True, exist_ok=True)

        if game_pak.is_file() and not (backup_dir / "lj_uiprobe.pak").exists():
            shutil.copy2(game_pak, backup_dir / "lj_uiprobe.pak")
        if game_manifest.is_file() and not (backup_dir / "mod.manifest").exists():
            shutil.copy2(game_manifest, backup_dir / "mod.manifest")

        game_pak.parent.mkdir(parents=True, exist_ok=True)
        install_status = "installed"
        try:
            shutil.copy2(OUT_PAK, game_pak)
            shutil.copy2(OUT_MANIFEST, game_manifest)
            installed_pak_hash = sha256_file(game_pak)
            installed_manifest_hash = sha256_file(game_manifest)
            if pak_hash != installed_pak_hash or manifest_hash != installed_manifest_hash:
                raise RuntimeError("Installed mod hash mismatch")
        except PermissionError:
            install_status = "skipped_game_running_locked"
            installed_pak_hash = sha256_file(game_pak) if game_pak.is_file() else ""

    print(
        json.dumps(
            {
                "pak": str(OUT_PAK),
                "pak_bytes": OUT_PAK.stat().st_size,
                "pak_sha256": pak_hash,
                "install_status": install_status,
                "installed_pak_sha256": installed_pak_hash,
                "manifest_sha256": manifest_hash,
                "gfx_bytes": len(gfx_bytes),
                "embedded_glyphs": glyph_count,
                "events_embedded": len(data["events"]),
            },
            indent=2,
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()

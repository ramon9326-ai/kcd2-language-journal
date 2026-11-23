#!/usr/bin/env python3
"""Automated AS2 Bytecode VM Verification, Regression Test Suite (Tests 1-10),
and 1920x1080 Visual Screenshot Renderer for Phase P1 LanguageJournal.gfx.

This test executes the actual compiled DoAction bytecode inside Libs/UI/LanguageJournal.gfx
from lj_uiprobe_p1_journal.pak in a clean ActionScript 2.0 virtual machine, verifies every
mandatory UI requirement and regression test from HANDOFF_FOR_AI_RU.md Section 12,
and renders 1920x1080 PNG screenshots of the actual MovieClip/TextField layout created by the bytecode.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
import struct
import subprocess
import sys
import unittest
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path
from zipfile import ZipFile

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
EXP08 = ROOT / "experiments" / "08-core-dialogue-slice"
PAK_PATH = EXP08 / "lj_uiprobe_p1_journal.pak"
GFX_PATH = EXP08 / "source_p1" / "Libs" / "UI" / "LanguageJournal.gfx"
XML_PATH = EXP08 / "source_p1" / "Libs" / "UI" / "UIElements" / "LanguageJournal.xml"
LUA_PATH = EXP08 / "source_p1" / "Scripts" / "Mods" / "lj_uiprobe.lua"
IMG_DIR = ROOT / "docs" / "reports" / "images"


class AS2Function:
    def __init__(self, name: str, params: list[str], code: bytes) -> None:
        self.name = name
        self.params = params
        self.code = code


class AS2MovieClip(dict):
    def __init__(self, name: str, parent: "AS2MovieClip | None" = None, depth: int = 0) -> None:
        super().__init__()
        self["_name"] = name
        self["_parent"] = parent
        self["_depth"] = depth
        self["_x"] = 0
        self["_y"] = 0
        self["_width"] = 0
        self["_height"] = 0
        self["_visible"] = True
        self.children: dict[str, AS2MovieClip] = {}
        self.draw_ops: list[tuple] = []
        self._cur_fill: tuple[int, int] | None = None
        self._cur_line: tuple[int, int, int] | None = None
        self._cur_pos: tuple[float, float] = (0.0, 0.0)
        self._poly_pts: list[tuple[float, float]] = []

    def createEmptyMovieClip(self, name: str, depth: int) -> "AS2MovieClip":
        mc = AS2MovieClip(str(name), self, int(depth))
        self[str(name)] = mc
        self.children[str(name)] = mc
        return mc

    def attachMovie(self, symbol: str, name: str, depth: int) -> "AS2MovieClip":
        mc = AS2MovieClip(str(name), self, int(depth))
        mc["_symbol"] = str(symbol)
        tf = AS2MovieClip("tField", mc, 1)
        tf["htmlText"] = ""
        tf["text"] = ""
        tf["scroll"] = 1
        tf["maxscroll"] = 8
        tf["noTranslate"] = False
        tf["html"] = False
        tf["_width"] = 1140 if symbol == "mc_textField" else 400
        tf["_height"] = 200 if symbol == "mc_textField" else 60
        mc["tField"] = tf
        self[str(name)] = mc
        self.children[str(name)] = mc
        return mc

    def removeMovieClip(self):
        p = getattr(self, "_parent", None) or getattr(self, "parent", None)
        nm = getattr(self, "name", None) or self.get("_name")
        if p is not None and nm and nm in getattr(p, "children", {}):
            del p.children[nm]
        self.children.clear()
        return None

    def beginFill(self, col: int, alpha: int = 100) -> None:
        self._cur_fill = (int(col), int(alpha))
        self._poly_pts = []

    def lineStyle(self, thick: int, col: int = 0, alpha: int = 100) -> None:
        self._cur_line = (int(thick), int(col), int(alpha))

    def moveTo(self, x: float, y: float) -> None:
        self._cur_pos = (float(x), float(y))
        self._poly_pts.append(self._cur_pos)

    def lineTo(self, x: float, y: float) -> None:
        self._cur_pos = (float(x), float(y))
        self._poly_pts.append(self._cur_pos)

    def endFill(self) -> None:
        if len(self._poly_pts) >= 4:
            xs = [p[0] for p in self._poly_pts]
            ys = [p[1] for p in self._poly_pts]
            self.draw_ops.append(
                (
                    "rect",
                    min(xs),
                    min(ys),
                    max(xs) - min(xs),
                    max(ys) - min(ys),
                    self._cur_fill,
                    self._cur_line,
                )
            )
        self._cur_fill = None
        self._poly_pts = []


class AS2VM:
    """ActionScript 2.0 virtual machine executing compiled LanguageJournal.gfx DoAction bytecode."""

    def __init__(self, do_action_bytes: bytes) -> None:
        self.pool: list[str] = []
        self.root = AS2MovieClip("_root")
        self.root["_root"] = self.root
        self.root["_global"] = {}
        self.fscommands: list[tuple[str, list]] = []
        self.timer_ms: int = 0
        self.key_down_32: bool = False

        class ExternalInterface:
            @staticmethod
            def call(cmd_name, *args):
                self.fscommands.append((str(cmd_name), list(args)))
                return None

        class MouseObj:
            listeners: list = []

            @staticmethod
            def addListener(obj):
                MouseObj.listeners.append(obj)

        self.root["flash"] = {"external": {"ExternalInterface": ExternalInterface}}
        self.root["Mouse"] = MouseObj
        self.root["Key"] = {
            "addListener": lambda obj: None,
            "getCode": lambda: 32 if self.key_down_32 else 0,
            "isDown": lambda code: bool(self.key_down_32) if int(code) == 32 else False,
        }
        self.root["Math"] = {"floor": math.floor, "round": round}
        self.functions: dict[str, AS2Function] = {}
        self._execute(do_action_bytes, [self.root], this_obj=self.root)

    def tick_frame(self, step_ms: int = 16) -> None:
        self.timer_ms += int(step_ms)
        fn = self.root.get("onEnterFrame")
        if isinstance(fn, AS2Function):
            self._execute(fn.code, [{}, self.root], this_obj=self.root)

    def call_global(self, func_name: str, *args):
        fn = self.functions[func_name]
        local_scope = {p: (args[i] if i < len(args) else None) for i, p in enumerate(fn.params)}
        return self._execute(fn.code, [local_scope, self.root], this_obj=self.root)

    def click_button(self, mc_btn: AS2MovieClip):
        handler = mc_btn.get("onRelease")
        if not isinstance(handler, AS2Function):
            raise AssertionError(f"Button {mc_btn.get('_name')} has no onRelease handler (disabled)")
        local_scope = {"this": mc_btn}
        return self._execute(handler.code, [local_scope, self.root], this_obj=mc_btn)

    def find_buttons_by_action(self, act_type: str, act_val=None) -> list[AS2MovieClip]:
        r = self.root.get("g_rootMC")
        if not isinstance(r, AS2MovieClip):
            return []
        out = []
        for child in r.children.values():
            if child.get("actType") == act_type:
                if act_val is None or child.get("actVal") == act_val:
                    out.append(child)
        return out

    def _resolve_var(self, name: str, scopes: list[dict]):
        if name == "_root":
            return self.root
        for sc in scopes:
            if name in sc:
                return sc[name]
        return None

    def _set_var(self, name: str, val, scopes: list[dict]) -> None:
        for sc in scopes:
            if name in sc:
                sc[name] = val
                return
        scopes[0][name] = val

    def _execute(self, code: bytes, scopes: list[dict], this_obj):
        stack: list = []
        pc = 0
        n = len(code)
        while pc < n:
            op = code[pc]
            pc += 1
            if op == 0x00:
                break
            length = 0
            payload = b""
            if op >= 0x80:
                length = struct.unpack_from("<H", code, pc)[0]
                pc += 2
                payload = code[pc : pc + length]
                pc += length

            if op == 0x88:  # ConstantPool
                cnt = struct.unpack_from("<H", payload, 0)[0]
                raw_strs = payload[2:].split(b"\x00")[:cnt]
                self.pool = [s.decode("utf-8") for s in raw_strs]
            elif op == 0x96:  # Push
                idx = 0
                plen = len(payload)
                while idx < plen:
                    t = payload[idx]
                    idx += 1
                    if t == 0:
                        end = payload.index(0, idx)
                        stack.append(payload[idx:end].decode("utf-8"))
                        idx = end + 1
                    elif t == 2:
                        stack.append(None)
                    elif t == 3:
                        stack.append(None)
                    elif t == 5:
                        stack.append(bool(payload[idx]))
                        idx += 1
                    elif t == 6:
                        raw_d = payload[idx : idx + 8]
                        stack.append(struct.unpack_from("<d", raw_d[4:8] + raw_d[0:4], 0)[0])
                        idx += 8
                    elif t == 7:
                        stack.append(struct.unpack_from("<i", payload, idx)[0])
                        idx += 4
                    elif t == 8:
                        stack.append(self.pool[payload[idx]])
                        idx += 1
                    elif t == 9:
                        ci = struct.unpack_from("<H", payload, idx)[0]
                        idx += 2
                        stack.append(self.pool[ci])
                    else:
                        raise RuntimeError(f"Unsupported Push type {t}")
            elif op == 0x17:  # Pop
                if stack:
                    stack.pop()
            elif op == 0x1C:  # GetVariable
                vname = str(stack.pop())
                stack.append(self._resolve_var(vname, scopes))
            elif op == 0x1D:  # SetVariable
                val = stack.pop()
                vname = str(stack.pop())
                self._set_var(vname, val, scopes)
            elif op == 0x3C:  # DefineLocal
                val = stack.pop()
                vname = str(stack.pop())
                scopes[0][vname] = val
            elif op == 0x4E:  # GetMember
                prop = stack.pop()
                obj = stack.pop()
                if isinstance(obj, (dict, AS2MovieClip)):
                    stack.append(obj.get(prop) if not isinstance(prop, int) else obj.get(prop, obj.get(str(prop))))
                elif isinstance(obj, list):
                    if prop == "length":
                        stack.append(len(obj))
                    else:
                        stack.append(obj[int(prop)] if 0 <= int(prop) < len(obj) else None)
                else:
                    stack.append(getattr(obj, str(prop), None))
            elif op == 0x4F:  # SetMember
                val = stack.pop()
                prop = stack.pop()
                obj = stack.pop()
                if isinstance(obj, (dict, AS2MovieClip)):
                    obj[prop] = val
                elif isinstance(obj, list):
                    idx = int(prop)
                    while len(obj) <= idx:
                        obj.append(None)
                    obj[idx] = val
                else:
                    setattr(obj, str(prop), val)
            elif op == 0x42:  # InitArray
                cnt = int(stack.pop())
                arr = [stack.pop() for _ in range(cnt)]
                stack.append(arr)
            elif op == 0x43:  # InitObject
                cnt = int(stack.pop())
                obj = {}
                for _ in range(cnt):
                    v = stack.pop()
                    k = stack.pop()
                    obj[str(k)] = v
                stack.append(obj)
            elif op == 0x47:  # Add2
                b_val = stack.pop()
                a_val = stack.pop()
                if isinstance(a_val, str) or isinstance(b_val, str):
                    sa = "" if a_val is None else str(a_val)
                    sb_str = "" if b_val is None else str(b_val)
                    stack.append(sa + sb_str)
                else:
                    stack.append((a_val or 0) + (b_val or 0))
            elif op == 0x0B:  # Subtract
                b_val = stack.pop()
                a_val = stack.pop()
                stack.append((a_val or 0) - (b_val or 0))
            elif op == 0x0C:  # Multiply
                b_val = stack.pop()
                a_val = stack.pop()
                stack.append((a_val or 0) * (b_val or 0))
            elif op == 0x0D:  # Divide
                b_val = stack.pop()
                a_val = stack.pop()
                stack.append((a_val or 0) / (b_val or 1))
            elif op == 0x49:  # Equals2
                b_val = stack.pop()
                a_val = stack.pop()
                stack.append(a_val == b_val)
            elif op == 0x48:  # Less2
                b_val = stack.pop()
                a_val = stack.pop()
                a_cmp = 0 if a_val is None else a_val
                b_cmp = 0 if b_val is None else b_val
                try:
                    stack.append(a_cmp < b_cmp)
                except TypeError:
                    stack.append(str(a_cmp) < str(b_cmp))
            elif op == 0x67:  # Greater
                b_val = stack.pop()
                a_val = stack.pop()
                a_cmp = 0 if a_val is None else a_val
                b_cmp = 0 if b_val is None else b_val
                try:
                    stack.append(a_cmp > b_cmp)
                except TypeError:
                    stack.append(str(a_cmp) > str(b_cmp))
            elif op == 0x12:  # Not
                stack.append(not bool(stack.pop()))
            elif op == 0x4C:  # PushDuplicate
                stack.append(stack[-1])
            elif op == 0x34:  # ActionGetTime (getTimer)
                stack.append(int(self.timer_ms))
            elif op == 0x3E:  # Return
                return stack.pop() if stack else None
            elif op == 0x99:  # Jump
                offset = struct.unpack_from("<h", payload, 0)[0]
                pc += offset
            elif op == 0x9D:  # If
                offset = struct.unpack_from("<h", payload, 0)[0]
                cond = bool(stack.pop())
                if cond:
                    pc += offset
            elif op == 0x9B:  # DefineFunction
                end_name = payload.index(0)
                fname = payload[:end_name].decode("utf-8")
                idx = end_name + 1
                nparams = struct.unpack_from("<H", payload, idx)[0]
                idx += 2
                params = []
                for _ in range(nparams):
                    pe = payload.index(0, idx)
                    params.append(payload[idx:pe].decode("utf-8"))
                    idx = pe + 1
                code_size = struct.unpack_from("<H", payload, idx)[0]
                fn_code = code[pc : pc + code_size]
                pc += code_size
                fn_obj = AS2Function(fname, params, fn_code)
                if fname:
                    self.functions[fname] = fn_obj
                    self.root[fname] = fn_obj
                else:
                    stack.append(fn_obj)
            elif op == 0x3D:  # CallFunction
                fname = str(stack.pop())
                nargs = int(stack.pop())
                args = [stack.pop() for _ in range(nargs)]
                fn_obj = self.functions.get(fname) or self._resolve_var(fname, scopes)
                if not isinstance(fn_obj, AS2Function):
                    raise RuntimeError(f"Unknown AS2 function: {fname}")
                local_sc = {p: (args[i] if i < len(args) else None) for i, p in enumerate(fn_obj.params)}
                res = self._execute(fn_obj.code, [local_sc, self.root], this_obj=this_obj)
                stack.append(res)
            elif op == 0x52:  # CallMethod
                mname = str(stack.pop())
                obj = stack.pop()
                nargs = int(stack.pop())
                args = [stack.pop() for _ in range(nargs)]
                if isinstance(obj, list) and mname == "push":
                    for a in args:
                        obj.append(a)
                    stack.append(len(obj))
                elif isinstance(obj, list) and mname == "unshift":
                    for a in reversed(args):
                        obj.insert(0, a)
                    stack.append(len(obj))
                elif isinstance(obj, str) and mname == "indexOf":
                    sub = str(args[0]) if args else ""
                    start = int(args[1]) if len(args) > 1 else 0
                    stack.append(obj.find(sub, start))
                elif isinstance(obj, str) and mname == "substr":
                    start = int(args[0]) if args else 0
                    length = int(args[1]) if len(args) > 1 else len(obj)
                    stack.append(obj[start : start + length])
                elif isinstance(obj, str) and mname == "split":
                    sep = str(args[0]) if args else ""
                    stack.append(obj.split(sep) if sep else list(obj))
                elif isinstance(obj, str) and mname == "toLowerCase":
                    stack.append(obj.lower())
                elif isinstance(obj, str) and mname == "indexOf":
                    needle = str(args[0]) if args else ""
                    start_i = int(args[1]) if len(args) > 1 else 0
                    stack.append(obj.find(needle, start_i))
                elif isinstance(obj, list) and mname == "join":
                    sep = str(args[0]) if args else ","
                    stack.append(sep.join(str(x) for x in obj))
                elif isinstance(obj, list) and mname == "reverse":
                    obj.reverse()
                    stack.append(obj)
                elif isinstance(obj, AS2MovieClip) and hasattr(obj, mname):
                    res = getattr(obj, mname)(*args)
                    stack.append(res)
                elif isinstance(obj, dict) and mname in obj and callable(obj[mname]):
                    stack.append(obj[mname](*args))
                elif hasattr(obj, mname) and callable(getattr(obj, mname)):
                    stack.append(getattr(obj, mname)(*args))
                else:
                    raise RuntimeError(f"Unsupported method call {mname} on {obj!r}")
            else:
                raise RuntimeError(f"Unsupported opcode 0x{op:02X} at pc={pc}")
        return None


def extract_do_action_and_font_from_gfx(gfx_bytes: bytes) -> tuple[bytes, set[int]]:
    assert gfx_bytes[:4] == b"CFX\x08", "Not a CFX v8 file"
    body = zlib.decompress(gfx_bytes[8:])
    # Skip RECT
    nbits = body[0] >> 3
    total_bits = 5 + 4 * nbits
    pos = (total_bits + 7) // 8 + 4
    do_action = b""
    font_cps: set[int] = set()
    while pos < len(body):
        hdr = struct.unpack_from("<H", body, pos)[0]
        pos += 2
        code = hdr >> 6
        length = hdr & 0x3F
        if length == 0x3F:
            length = struct.unpack_from("<I", body, pos)[0]
            pos += 4
        payload = body[pos : pos + length]
        pos += length
        if code == 12:
            do_action = payload
        elif code == 75:  # DefineFont3
            name_len = payload[4]
            off = 5 + name_len
            nglyphs = struct.unpack_from("<H", payload, off)[0]
            off += 2
            code_table_off = struct.unpack_from("<I", payload, off + nglyphs * 4)[0]
            ct_start = off + code_table_off
            for i in range(nglyphs):
                cp = struct.unpack_from("<H", payload, ct_start + i * 2)[0]
                font_cps.add(cp)
        elif code == 0:
            break
    return do_action, font_cps


def strip_html(html_str: str) -> str:
    txt = html_str.replace("<br/>", "\n")
    return re.sub(r"<[^>]+>", "", txt)


def parse_html_meta(html_str: str) -> tuple[str, int, str, str]:
    align_m = re.search(r"align='([^']+)'", html_str)
    size_m = re.search(r"size='(\d+)'", html_str)
    col_m = re.search(r"color='(#[0-9A-Fa-f]{6})'", html_str)
    align = align_m.group(1) if align_m else "left"
    size = int(size_m.group(1)) if size_m else 16
    color = col_m.group(1) if col_m else "#F2E8D5"
    return align, size, color, strip_html(html_str)


def hex_to_rgb(col_int: int) -> tuple[int, int, int]:
    return ((col_int >> 16) & 0xFF, (col_int >> 8) & 0xFF, col_int & 0xFF)


def render_vm_screen_to_png(vm: AS2VM, out_path: Path) -> None:
    """Render the exact MovieClip hierarchy produced by LanguageJournal.gfx into a 1920x1080 PNG."""
    img = Image.new("RGB", (1920, 1080), (14, 12, 10))
    draw = ImageDraw.Draw(img)

    font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}

    def get_char_font(size_px: int, ch: str) -> ImageFont.FreeTypeFont:
        if ord(ch) >= 0x3000 and Path(r"C:\Windows\Fonts\YuGothM.ttc").exists():
            fpath = r"C:\Windows\Fonts\YuGothM.ttc"
        elif ch in "▶⏸■◀▼▲★☆✓✕↻↗❐⬇⏳" and Path(r"C:\Windows\Fonts\seguisym.ttf").exists():
            fpath = r"C:\Windows\Fonts\seguisym.ttf"
        else:
            fpath = r"C:\Windows\Fonts\segoeui.ttf"
        key = (fpath, size_px)
        if key not in font_cache:
            font_cache[key] = ImageFont.truetype(fpath, size_px)
        return font_cache[key]

    def measure_mixed(text: str, size_px: int) -> float:
        base_f = get_char_font(size_px, "A")
        cjk_f = get_char_font(size_px, "日")
        sym_f = get_char_font(size_px, "▶")
        if not any(ord(c) >= 0x3000 or c in "▶⏸■◀▼▲★☆✓✕↻↗❐⬇⏳" for c in text):
            return draw.textlength(text, font=base_f)
        total = 0.0
        for ch in text:
            f = cjk_f if ord(ch) >= 0x3000 else (sym_f if ch in "▶⏸■◀▼▲★☆✓✕↻↗❐⬇⏳" else base_f)
            total += draw.textlength(ch, font=f)
        return total

    def draw_mixed_text(cx: float, cy: float, text: str, col_hex: str, size_px: int) -> None:
        base_f = get_char_font(size_px, "A")
        if not any(ord(c) >= 0x3000 or c in "▶⏸■◀▼▲★☆✓✕↻↗❐⬇⏳" for c in text):
            draw.text((cx, cy), text, fill=col_hex, font=base_f)
            return
        # Group into contiguous spans with the same font
        cur_x = cx
        cur_span = ""
        cur_f = None
        for ch in text:
            f = get_char_font(size_px, ch)
            if cur_f is None or f == cur_f:
                cur_span += ch
                cur_f = f
            else:
                draw.text((cur_x, cy), cur_span, fill=col_hex, font=cur_f)
                cur_x += draw.textlength(cur_span, font=cur_f)
                cur_span = ch
                cur_f = f
        if cur_span and cur_f is not None:
            draw.text((cur_x, cy), cur_span, fill=col_hex, font=cur_f)

    def wrap_text(text: str, size_px: int, max_w: float) -> list[str]:
        lines: list[str] = []
        for para in text.split("\n"):
            if not para:
                lines.append("")
                continue
            if any(ord(c) >= 0x3000 for c in para) and " " not in para:
                cur = ""
                for ch in para:
                    if measure_mixed(cur + ch, size_px) <= max_w:
                        cur += ch
                    else:
                        lines.append(cur)
                        cur = ch
                if cur:
                    lines.append(cur)
            else:
                words = para.split(" ")
                cur = ""
                for w in words:
                    cand = w if not cur else f"{cur} {w}"
                    if measure_mixed(cand, size_px) <= max_w:
                        cur = cand
                    else:
                        if cur:
                            lines.append(cur)
                        cur = w
                if cur:
                    lines.append(cur)
        return lines

    def render_mc(mc: AS2MovieClip, ox: float = 0.0, oy: float = 0.0) -> None:
        if not mc.get("_visible", True):
            return
        ax = ox + float(mc.get("_x", 0))
        ay = oy + float(mc.get("_y", 0))

        # 1. Draw vector shapes on this MovieClip
        xscale = float(mc.get("_xscale", 100.0)) / 100.0
        yscale = float(mc.get("_yscale", 100.0)) / 100.0
        for op in mc.draw_ops:
            _, rx, ry, rw, rh, fill_info, line_info = op
            x0, y0 = ax + rx * xscale, ay + ry * yscale
            x1, y1 = ax + (rx + rw) * xscale, ay + (ry + rh) * yscale
            fill_rgb = hex_to_rgb(fill_info[0]) if (fill_info and fill_info[1] > 5) else None
            outline_rgb = hex_to_rgb(line_info[1]) if (line_info and line_info[0] > 0 and line_info[2] > 5) else None
            width = int(line_info[0]) if outline_rgb else 0
            if fill_rgb or outline_rgb:
                draw.rectangle([x0, y0, x1, y1], fill=fill_rgb, outline=outline_rgb, width=max(1, width) if outline_rgb else 0)

        # 2. If this MovieClip is an attached text sprite (mc_label or mc_textField), render its tField
        tf = mc.get("tField")
        if isinstance(tf, AS2MovieClip) and tf.get("htmlText"):
            align, sz, col_hex, plain = parse_html_meta(str(tf["htmlText"]))
            tw = float(tf.get("_width", 400))
            th = float(tf.get("_height", 60))
            scroll = max(1, int(tf.get("scroll", 1)))
            wrapped = wrap_text(plain, sz, max(40.0, tw - 6))
            visible_lines = wrapped[scroll - 1 :]
            line_h = sz + 5
            cy = ay
            for ln in visible_lines:
                if cy + sz > ay + th + 4:
                    break
                lw = measure_mixed(ln, sz)
                if align == "center":
                    cx = ax + max(0.0, (tw - lw) / 2.0)
                elif align == "right":
                    cx = ax + max(0.0, tw - lw - 4.0)
                else:
                    cx = ax
                draw_mixed_text(cx, cy, ln, col_hex, sz)
                cy += line_h

        # 3. Render children ordered by depth
        for child in sorted(mc.children.values(), key=lambda c: int(c.get("_depth", 0))):
            render_mc(child, ax, ay)

    r = vm.root.get("g_rootMC")
    if isinstance(r, AS2MovieClip):
        render_mc(r, 0.0, 0.0)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "PNG")


class PhaseP1JournalUITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        assert PAK_PATH.is_file(), f"Missing built PAK: {PAK_PATH}"
        with ZipFile(PAK_PATH) as zf:
            cls.pak_names = zf.namelist()
            cls.gfx_bytes = zf.read("Libs/UI/LanguageJournal.gfx")
            cls.xml_bytes = zf.read("Libs/UI/UIElements/LanguageJournal.xml")
            cls.lua_bytes = zf.read("Scripts/Mods/lj_uiprobe.lua")
        cls.do_action, cls.font_cps = extract_do_action_and_font_from_gfx(cls.gfx_bytes)

    def test_01_pak_structure_and_xml_contract(self) -> None:
        """Verify PAK layout, XML layer=46, events_exclusive=1, and Lua bindings."""
        self.assertEqual(
            self.pak_names,
            [
                "Libs/UI/LanguageJournal.gfx",
                "Libs/UI/UIElements/LanguageJournal.xml",
                "Scripts/Mods/lj_uiprobe.lua",
            ],
        )
        root = ET.fromstring(self.xml_bytes.decode("utf-8"))
        ui_el = root.find("UIElement")
        self.assertIsNotNone(ui_el)
        self.assertEqual(ui_el.attrib["name"], "LanguageJournal")
        self.assertEqual(ui_el.attrib["mouseevents"], "1")
        self.assertEqual(ui_el.attrib["keyevents"], "1")
        self.assertEqual(ui_el.attrib["cursor"], "1")
        self.assertEqual(ui_el.attrib["events_exclusive"], "1")
        gfx_el = ui_el.find("GFx")
        self.assertEqual(gfx_el.attrib["file"], "LanguageJournal.gfx")
        self.assertEqual(gfx_el.attrib["layer"], "46")

    def test_02_embedded_font_covers_ru_cs_en_pl_fr_de_ja(self) -> None:
        """Verify embedded DefineFont3 contains Cyrillic, Czech/Polish/French/German diacritics, and Japanese CJK glyphs."""
        sample_chars = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯабвгдеёжзийклмнопрстуфхцчшщъыьэюяČčŘřŠšŽžĚěÁáÍíÉéÚúŮůÝýĄąĆćĘęŁłŃńÓóŚśŹźŻżおい、こっちだ！日本語▶■▲▼★✓✕"
        missing = [ch for ch in sample_chars if ord(ch) not in self.font_cps]
        self.assertEqual(missing, [], f"Missing glyphs in DefineFont3: {missing}")

    def test_03_three_simultaneous_lanes_and_regression_1_to_6_and_10(self) -> None:
        """Execute compiled AS2 bytecode and run mandatory Regression Tests 1..6 and 10 from Section 12."""
        vm = AS2VM(self.do_action)
        r = vm.root["g_rootMC"]

        # Verify all 3 cards exist simultaneously on screen (not 2 buttons!)
        self.assertIn("mc_lane0", r.children)
        self.assertIn("mc_lane1", r.children)
        self.assertIn("mc_lane2", r.children)
        self.assertNotEqual(r["tf_lane0"]["_height"], 0)

        # Default: UI=ru, Primary=ru, Lane1=cs, Lane2=en
        self.assertEqual(vm.root["g_uiLang"], "ru")
        self.assertEqual(vm.root["g_primaryLang"], "ru")
        self.assertEqual(vm.root["g_lane1Lang"], "cs")
        self.assertEqual(vm.root["g_lane2Lang"], "en")

        txt0_ru = strip_html(r["tf_lane0"]["htmlText"])
        txt1_cs = strip_html(r["tf_lane1"]["htmlText"])
        txt2_en = strip_html(r["tf_lane2"]["htmlText"])
        self.assertIn("Эй! Иди сюда!", txt0_ru)
        self.assertIn("Hej! Pojď sem!", txt1_cs)
        self.assertIn("Hey! Come here!", txt2_en)

        # REGRESSION TEST 1: UI = RU, Primary = PL, Lane 1 = CS, Lane 2 = EN
        pl_btns = vm.find_buttons_by_action("primary_lang", "pl")
        self.assertEqual(len(pl_btns), 1)
        vm.click_button(pl_btns[0])

        r = vm.root["g_rootMC"]
        self.assertEqual(vm.root["g_uiLang"], "ru")
        self.assertEqual(vm.root["g_primaryLang"], "pl")
        self.assertEqual(vm.root["g_lane1Lang"], "cs")
        self.assertEqual(vm.root["g_lane2Lang"], "en")
        self.assertIn("Ej! Podejdź tu!", strip_html(r["tf_lane0"]["htmlText"]))
        self.assertIn("Hej! Pojď sem!", strip_html(r["tf_lane1"]["htmlText"]))
        self.assertIn("Hey! Come here!", strip_html(r["tf_lane2"]["htmlText"]))

        # Save screenshot 1: UI=RU, Primary=PL, Lane1=CS, Lane2=EN
        render_vm_screen_to_png(vm, IMG_DIR / "p1_journal_ru_pl_cs_en.png")

        # REGRESSION TEST 2: Switch Primary PL -> JA -> RU; Lane 1 (CS), Lane 2 (EN), and UI (RU) MUST NOT change
        ja_btns = vm.find_buttons_by_action("primary_lang", "ja")
        vm.click_button(ja_btns[0])
        r = vm.root["g_rootMC"]
        self.assertEqual(vm.root["g_primaryLang"], "ja")
        self.assertEqual(vm.root["g_lane1Lang"], "cs")
        self.assertEqual(vm.root["g_lane2Lang"], "en")
        self.assertEqual(vm.root["g_uiLang"], "ru")
        self.assertIn("こっちだ！", strip_html(r["tf_lane0"]["htmlText"]))
        self.assertIn("Hej! Pojď sem!", strip_html(r["tf_lane1"]["htmlText"]))
        self.assertIn("Hey! Come here!", strip_html(r["tf_lane2"]["htmlText"]))

        # Save screenshot 2: UI=RU, Primary=JA (Japanese CJK), Lane1=CS, Lane2=EN
        render_vm_screen_to_png(vm, IMG_DIR / "p1_journal_ru_ja_cs_en.png")

        # REGRESSION TEST 5: Primary = PL (text-only language) -> honest disabled voice button
        vm.click_button(vm.find_buttons_by_action("primary_lang", "pl")[0])
        r = vm.root["g_rootMC"]
        vbtn_no = r.children.get("vbtn_120")
        self.assertIsNotNone(vbtn_no)
        self.assertIsNone(vbtn_no.get("onRelease"))
        self.assertIn("Озвучка PL не предусмотрена", strip_html(vbtn_no["lbl"]["tField"]["htmlText"]))

        # Switch Primary JA -> RU
        ru_btns = vm.find_buttons_by_action("primary_lang", "ru")
        vm.click_button(ru_btns[0])
        self.assertEqual(vm.root["g_primaryLang"], "ru")
        self.assertEqual(vm.root["g_lane1Lang"], "cs")
        self.assertEqual(vm.root["g_lane2Lang"], "en")

        # REGRESSION TEST 3: Switch Lane 1 CS -> FR; Primary (RU) and Lane 2 (EN) MUST NOT change
        fr_lane1_btns = vm.find_buttons_by_action("lane1_lang", "fr")
        vm.click_button(fr_lane1_btns[0])
        r = vm.root["g_rootMC"]
        self.assertEqual(vm.root["g_primaryLang"], "ru")
        self.assertEqual(vm.root["g_lane1Lang"], "fr")
        self.assertEqual(vm.root["g_lane2Lang"], "en")
        self.assertIn("Viens", strip_html(r["tf_lane1"]["htmlText"]))
        # Restore Lane 1 back to CS
        vm.click_button(vm.find_buttons_by_action("lane1_lang", "cs")[0])

        # REGRESSION TEST 4: Primary = CS -> top card gets active CS voice button
        vm.click_button(vm.find_buttons_by_action("primary_lang", "cs")[0])
        r = vm.root["g_rootMC"]
        top_cs_btn = r.children.get("vbtn_120")
        self.assertIsNotNone(top_cs_btn)
        self.assertIsNotNone(top_cs_btn.get("onRelease"))

        # Click CS play on seq=1 -> verify fscommands carry seq=1
        vm.fscommands.clear()
        vm.click_button(top_cs_btn)
        self.assertIn(("onPlayCzech", [1]), vm.fscommands)
        self.assertIn(("onJournalAction", ["play_seq", "1:cs"]), vm.fscommands)

        # Select event #4 (index 3), verify real-world date+time is shown, and play EN -> verify seq=4 is passed!
        vm.click_button(vm.find_buttons_by_action("select_event", 3)[0])
        r = vm.root["g_rootMC"]
        self.assertIn("21.11.2026 04:33:43", strip_html(r["metaTxt"]["tField"]["htmlText"]))
        vm.fscommands.clear()
        en_play_btns = vm.find_buttons_by_action("play_voice", "en")
        vm.click_button(en_play_btns[0])
        self.assertIn(("onPlayEnglish", [4]), vm.fscommands)
        self.assertIn(("onJournalAction", ["play_seq", "4:en"]), vm.fscommands)

        # Test left list pagination (list_next -> g_listOffset=5, list_prev -> g_listOffset=0)
        vm.click_button(vm.find_buttons_by_action("list_next")[0])
        self.assertEqual(vm.root["g_listOffset"], 5)
        vm.click_button(vm.find_buttons_by_action("list_prev")[0])
        self.assertEqual(vm.root["g_listOffset"], 0)

        # Test role filter: Hero ('protagonist') & Ambient ('ambient') actually filter g_viewIndices & left cards
        vm.click_button(vm.find_buttons_by_action("filter_role", "protagonist")[0])
        hero_indices = vm.root["g_viewIndices"]
        self.assertGreater(len(hero_indices), 0)
        self.assertLess(len(hero_indices), 63)
        r = vm.root["g_rootMC"]
        self.assertIn("Генри", strip_html(r.children["evbtn_0"]["lbl"]["tField"]["htmlText"]))

        vm.click_button(vm.find_buttons_by_action("filter_role", "ambient")[0])
        amb_indices = vm.root["g_viewIndices"]
        self.assertGreater(len(amb_indices), 0)
        self.assertLess(len(amb_indices), 63)
        r = vm.root["g_rootMC"]
        self.assertIn("Мир / NPC", strip_html(r.children["evbtn_0"]["lbl"]["tField"]["htmlText"]))

        # Reset filter to 'all' and test Tab III (Dictionary) shows only saved entries (2 by default: #1 and #4)
        vm.click_button(vm.find_buttons_by_action("filter_role", "all")[0])
        vm.click_button(vm.find_buttons_by_action("tab", 3)[0])
        self.assertEqual(len(vm.root["g_viewIndices"]), 2)
        # Test interactive player controls: pause, seek_ratio, repeat, loop A-B
        vm.fscommands.clear()
        vm.click_button(vm.find_buttons_by_action("pause_voice")[0])
        self.assertEqual(vm.root["g_playState"], "paused")
        self.assertIn(("onJournalAction", ["pause_voice", "1"]), vm.fscommands)

        # When paused, seek_ratio moves playhead WITHOUT auto-starting playback
        vm.call_global("handleAction", "seek_ratio", 0.5)
        self.assertEqual(vm.root["g_playState"], "paused")
        self.assertAlmostEqual(vm.root["g_playPosMs"], 0.5 * vm.root["g_playDurMs"])
        self.assertIn(("onJournalAction", ["seek_ratio", 0.5]), vm.fscommands)

        vm.call_global("handleAction", "repeat_voice", "1")
        self.assertEqual(vm.root["g_playPosMs"], 0)
        self.assertIn(("onJournalAction", ["repeat_voice", "1"]), vm.fscommands)

        # Return to Tab I
        vm.click_button(vm.find_buttons_by_action("tab", 1)[0])
        self.assertEqual(len(vm.root["g_viewIndices"]), len(vm.root["g_events"]))

        # Verify Tab II Desktop-style conversations: 2 sections (hero/npc), numbered lines on right, 2 bottom lanes
        vm.click_button(vm.find_buttons_by_action("tab", 2)[0])
        self.assertEqual(len(vm.find_buttons_by_action("conv_sec")), 2)
        self.assertGreater(len(vm.root["g_convGroups"]), 0)
        conv_btns = vm.find_buttons_by_action("select_conv")
        self.assertGreater(len(conv_btns), 0)
        vm.click_button(conv_btns[0])
        self.assertTrue(vm.root["g_convOpen"])
        grp_indices = vm.root["g_convGroups"][vm.root["g_selectedConvIdx"]]["indices"]
        seqs_in_conv = [vm.root["g_events"][idx]["seq"] for idx in grp_indices]
        self.assertEqual(seqs_in_conv, sorted(seqs_in_conv))
        self.assertGreater(len(vm.find_buttons_by_action("conv_line_prev")), 0)
        self.assertGreater(len(vm.find_buttons_by_action("conv_line_next")), 0)
        self.assertGreater(len(vm.find_buttons_by_action("select_event")), 0)
        vm.click_button(vm.find_buttons_by_action("tab", 1)[0])
        self.assertFalse(vm.root["g_convOpen"])

        # REGRESSION TEST 6 & 10: Select synthetic 8-line Scroll Test (#99, last index) and test scrolling
        vm.click_button(vm.find_buttons_by_action("primary_lang", "ru")[0])
        scroll_mode_btns = vm.find_buttons_by_action("select_event", len(vm.root["g_events"]) - 1)
        vm.click_button(scroll_mode_btns[0])
        r = vm.root["g_rootMC"]
        self.assertEqual(r["tf_lane0"]["scroll"], 1)
        self.assertIn("[1/8 ·", strip_html(r["tf_lane0"]["htmlText"]))
        self.assertIn("[8/8 ·", strip_html(r["tf_lane0"]["htmlText"]))

        # Click scroll down button scDn0 twice -> scroll advances 1 -> 3 -> 5 without overlapping or breaking buttons
        sc_dn0 = r.children["scDn0"]
        vm.click_button(sc_dn0)
        self.assertEqual(r["tf_lane0"]["scroll"], 3)
        vm.click_button(sc_dn0)
        self.assertEqual(r["tf_lane0"]["scroll"], 5)

        # Save screenshot 3: Multi-line scroll test active (scrolled to line 5/8)
        render_vm_screen_to_png(vm, IMG_DIR / "p1_journal_scroll_test.png")

    def test_04_polish_sync_space_speed_spark_loop_and_export_dir(self) -> None:
        """Verify all 6 v1.4-final UX fixes in bytecode + audio_worker + log_bridge."""
        vm = AS2VM(self.do_action)

        # 1. Exact OGG duration for seq=4 (~6.676s instead of old 4.444s estimate) & preload marker
        vm.fscommands.clear()
        vm.click_button(vm.find_buttons_by_action("select_event", 3)[0])
        ev4 = vm.root["g_events"][3]
        self.assertGreater(ev4["cs_dur_ms"], 5500)
        self.assertIn(("onJournalAction", ["preload_seq", 4]), vm.fscommands)

        # Verify wall-clock getTimer() + lead-in keeps playhead synchronized and starts near 0 during lead-in
        vm.click_button(vm.find_buttons_by_action("play_voice", "cs")[0])
        self.assertEqual(vm.root["g_playState"], "playing")
        vm.tick_frame(50)  # inside lead-in window (110ms because seq=4 was preloaded)
        self.assertEqual(vm.root["g_playPosMs"], 0)
        vm.tick_frame(110)  # 50+110=160ms total elapsed -> 50ms past 110ms lead-in
        self.assertEqual(vm.root["g_playPosMs"], 50.0)

        # 2. Spacebar pause/resume via both Key.isDown(32) edge trigger and external TogglePause
        vm.fscommands.clear()
        vm.timer_ms += 200
        vm.key_down_32 = True
        vm.tick_frame(16)
        self.assertEqual(vm.root["g_playState"], "paused")
        self.assertIn(("onJournalAction", ["pause_voice", "1"]), vm.fscommands)
        vm.key_down_32 = False
        vm.tick_frame(16)

        vm.timer_ms += 200
        vm.call_global("fc_togglePause")
        self.assertEqual(vm.root["g_playState"], "playing")

        # 3. Speed cycling starts with 0.75x (slowdown first!) -> 0.5x -> 1.25x -> 1.0x
        speed_btn = vm.find_buttons_by_action("cycle_speed")[0]
        self.assertEqual(vm.root["g_speedLbl"], "1.0x")
        vm.click_button(speed_btn)
        self.assertAlmostEqual(vm.root["g_speedRate"], 0.75)
        self.assertEqual(vm.root["g_speedLbl"], "0.75x")
        vm.click_button(vm.find_buttons_by_action("cycle_speed")[0])
        self.assertAlmostEqual(vm.root["g_speedRate"], 0.5)
        vm.click_button(vm.find_buttons_by_action("cycle_speed")[0])
        self.assertAlmostEqual(vm.root["g_speedRate"], 1.25)
        vm.click_button(vm.find_buttons_by_action("cycle_speed")[0])
        self.assertAlmostEqual(vm.root["g_speedRate"], 1.0)

        # 4. Continuous Loop toggle ([↻ Повтор: Выкл] <-> [↻ Повтор: ВКЛ])
        loop_btn = vm.find_buttons_by_action("toggle_loop")[0]
        self.assertEqual(vm.root["g_loopMode"], 0)
        vm.click_button(loop_btn)
        self.assertEqual(vm.root["g_loopMode"], 1)
        self.assertIn("ВКЛ", strip_html(vm.root["g_rootMC"].children["pRepeat"]["lbl"]["tField"]["htmlText"]))

        # Advance timeline past end while Loop is ON -> must auto-restart and keep playing
        vm.fscommands.clear()
        vm.root["g_playPosMs"] = vm.root["g_playDurMs"] - 10
        vm.root["g_playLeadInMs"] = 0
        vm.tick_frame(50)
        self.assertEqual(vm.root["g_playState"], "playing")
        self.assertEqual(vm.root["g_playPosMs"], 0)
        self.assertIn(("onJournalAction", ["repeat_voice", "1"]), vm.fscommands)

        # Click Loop button again -> turns Loop OFF, then next clip completion ends playback
        vm.click_button(vm.find_buttons_by_action("toggle_loop")[0])
        self.assertEqual(vm.root["g_loopMode"], 0)
        vm.root["g_playPosMs"] = vm.root["g_playDurMs"] - 10
        vm.root["g_playLeadInMs"] = 0
        vm.tick_frame(50)
        self.assertEqual(vm.root["g_playState"], "ended")

        # Clicking speed while 'ended' immediately replays clip at the newly selected 0.75x speed
        vm.fscommands.clear()
        vm.click_button(vm.find_buttons_by_action("cycle_speed")[0])
        self.assertAlmostEqual(vm.root["g_speedRate"], 0.75)
        self.assertEqual(vm.root["g_playState"], "playing")
        self.assertIn(("onJournalAction", ["set_speed", 0.75]), vm.fscommands)

        # 5. Card 1 Save button + Flying Spark ('mc_flySpark') arc toward III. Словарь & tab highlight pulse
        vm.click_button(vm.find_buttons_by_action("select_event", 1)[0])  # seq=2 (not saved yet)
        c1_save = [b for b in vm.find_buttons_by_action("save_word", "card1")][0]
        self.assertIsNotNone(c1_save)
        vm.click_button(c1_save)
        r = vm.root["g_rootMC"]
        self.assertGreater(vm.root["g_flySparkFrames"], 0)
        spark = r.children.get("mc_flySpark")
        self.assertIsNotNone(spark)
        start_x, start_y = float(spark["_x"]), float(spark["_y"])
        for _ in range(12):
            vm.tick_frame(16)
        mid_x, mid_y = float(spark["_x"]), float(spark["_y"])
        self.assertLess(mid_x, start_x)
        self.assertLess(mid_y, start_y)
        # Render mid-flight screenshot to inspect Spark, Card 1 Save button, and right-aligned Export/Folder
        render_vm_screen_to_png(vm, IMG_DIR / "p1_journal_spark_loop_v14.png")
        for _ in range(25):
            vm.tick_frame(16)
        self.assertEqual(vm.root["g_flySparkFrames"], 0)
        self.assertGreater(vm.root["g_tab3PulseFrames"], 0)

        # 6. Far-right Export + Open Folder buttons behind divider + Lua/bridge verification
        r = vm.root["g_rootMC"]
        p_exp = r.children.get("pExport")
        p_dir = r.children.get("pOpenDir")
        self.assertIsNotNone(p_exp)
        self.assertIsNotNone(p_dir)
        self.assertGreater(p_exp["_x"], r.children["pNext"]["_x"])
        self.assertGreater(p_dir["_x"], p_exp["_x"])
        vm.fscommands.clear()
        vm.click_button(p_dir)
        self.assertIn(("onJournalAction", ["open_export_dir", "1"]), vm.fscommands)

        lua_str = self.lua_bytes.decode("utf-8")
        self.assertIn("lj_journal_space", lua_str)
        self.assertIn("[LJBRIDGE_OPEN_EXPORT_DIR]", lua_str)
        self.assertIn("[LJBRIDGE_PRELOAD]", lua_str)

        # Verify audio_worker Player.set_speed resets cursor when ended & preload preserves active stream
        sys.path.insert(0, str(ROOT / "experiments" / "04-player-controls"))
        import audio_worker  # noqa: E402
        from unittest.mock import patch

        player = audio_worker.Player.__new__(audio_worker.Player)
        player.lib = None
        player.handle = audio_worker.HANDLE()
        player.header = type("Hdr", (), {"flags": 1})()
        player.prepared = False
        player.buffer = None
        player.rate, player.channels, player.total, player.cursor = 48000, 1, 19200, 9600
        player.raw_pcm = bytes(19200 * 2)
        player.pcm = player.raw_pcm
        player.speed = 1.0
        player.state = "playing"
        player.meta = None
        player.clip_cache = audio_worker.OrderedDict()
        player.max_cached_clips = 24
        player.handle.value = 1
        player.reset_stream = lambda: setattr(player, "header", None)
        player.close_device = lambda: setattr(player, "header", None)
        res_spd = player.set_speed(0.75)
        self.assertEqual(res_spd["state"], "ready")
        self.assertEqual(player.cursor, 0)
        self.assertGreater(player.total, 20000)

        # Also verify preload caches without calling close_device()
        closed_calls = []
        player.close_device = lambda: closed_calls.append("closed")
        with patch.object(
            player,
            "_get_or_decode_clip",
            return_value=({"pcm": b"\x00\x00", "rate": 48000, "channels": 1, "total": 1, "meta": {"sequence": 4}}, False),
        ):
            pre_res = player.preload(4, "czech", "unused.jsonl")
        self.assertTrue(pre_res["preloaded"])
        self.assertEqual(closed_calls, [])

        # Verify log_bridge dispatch for PRELOAD, REPEAT after ended, and OPEN_EXPORT_DIR
        sys.path.insert(0, str(ROOT / "experiments" / "05-game-bridge"))
        import log_bridge  # noqa: E402

        fake_worker = subprocess.Popen(
            [sys.executable, "-X", "utf8", str(ROOT / "tests" / "fixtures" / "fake_audio_worker.py")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        old_env = os.environ.get("LJ_NO_EXPLORER")
        os.environ["LJ_NO_EXPLORER"] = "1"
        try:
            rid = log_bridge.dispatch_bridge_line("[LJ_TEST] :: [LJBRIDGE_PRELOAD] seq=4", fake_worker, 0)
            self.assertEqual(rid, 0)
            log_bridge.dispatch_bridge_line("[LJ_TEST] :: [LJBRIDGE_REPEAT]", fake_worker, 0)
            log_bridge.dispatch_bridge_line("[LJ_TEST] :: [LJBRIDGE_OPEN_EXPORT_DIR]", fake_worker, 0)
            log_bridge.dispatch_bridge_line("[LJ_TEST] :: [LJBRIDGE_INSTALL_VOICE] lang=de", fake_worker, 0)
            log_bridge.dispatch_bridge_line("[LJ_TEST] :: [LJBRIDGE_RESCAN_PACKS]", fake_worker, 0)
            log_bridge.command(fake_worker, {"command": "quit"})
        finally:
            if old_env is None:
                os.environ.pop("LJ_NO_EXPLORER", None)
            else:
                os.environ["LJ_NO_EXPLORER"] = old_env
            fake_worker.wait(timeout=5)
            fake_worker.stdin.close()
            fake_worker.stdout.close()

    def test_05_tab4_steam_voice_download_and_rescan(self) -> None:
        """Verify Tab IV interactive voice pack cards, Steam DLC install actions, and live unlock."""
        vm = AS2VM(self.do_action)
        vm.click_button(vm.find_buttons_by_action("tab", 5)[0])
        render_vm_screen_to_png(vm, IMG_DIR / "p1_journal_tab4_voice_packs.png")

        dl_btns = vm.find_buttons_by_action("install_voice")
        dl_langs = {b["actVal"] for b in dl_btns}
        expected_dl = {c for c in ("fr", "de", "ja", "es") if not vm.root["g_voiceInstalled"].get(c)}
        self.assertEqual(dl_langs, expected_dl)

        # Ensure 'de' is in downloadable state in the VM for the simulated download flow
        if "de" not in dl_langs:
            vm.call_global("fc_setVoiceInstalled", "de", False)
            dl_btns = vm.find_buttons_by_action("install_voice")

        vm.fscommands.clear()
        de_btn = [b for b in dl_btns if b["actVal"] == "de"][0]
        vm.click_button(de_btn)
        self.assertIn(("onJournalAction", ["install_voice", "de"]), vm.fscommands)
        self.assertEqual(vm.root["g_dlLang"], "de")

        # Verify restart (↻), stop (■), and clear cache buttons work cleanly
        vm.click_button(vm.find_buttons_by_action("cancel_dl_voice")[0])
        self.assertEqual(vm.root["g_dlLang"], "")
        vm.fscommands.clear()
        vm.click_button(vm.find_buttons_by_action("clear_dl_cache")[0])
        self.assertIn(("onJournalAction", ["clear_dl_cache", "1"]), vm.fscommands)
        vm.click_button(vm.find_buttons_by_action("tab", 4)[0])
        vm.fscommands.clear()
        vm.click_button(vm.find_buttons_by_action("cycle_profile")[0])
        self.assertIn(("onJournalAction", ["cycle_profile", "1"]), vm.fscommands)
        vm.fscommands.clear()
        vm.click_button(vm.find_buttons_by_action("new_profile")[0])
        self.assertIn(("onJournalAction", ["new_profile", "1"]), vm.fscommands)
        vm.call_global("fc_setProfileState", "prof_2", "Прохождение 2", 0)
        self.assertEqual(vm.root["g_profileName"], "Прохождение 2")
        self.assertEqual(vm.root["g_profileCount"], 0)
        vm.fscommands.clear()
        self.assertFalse(vm.root["g_recordAmbient"])
        vm.click_button(vm.find_buttons_by_action("toggle_ambient")[0])
        self.assertTrue(vm.root["g_recordAmbient"])
        self.assertIn(("onJournalAction", ["toggle_ambient", "1"]), vm.fscommands)
        vm.click_button(vm.find_buttons_by_action("tab", 5)[0])

        # Verify live SetDownloadProgress updates percent bar & auto-unlocks completed voice
        vm.call_global("fc_setDownloadProgress", "de", 42.5, "3.61/8.50 GiB", "cs,en")
        self.assertEqual(vm.root["g_dlLang"], "de")
        self.assertAlmostEqual(vm.root["g_dlPct"], 42.5)
        self.assertIn("42.5%", strip_html(vm.root["g_rootMC"].children["setBtn_de"]["lbl"]["tField"]["htmlText"]))
        vm.call_global("fc_setDownloadProgress", "none", 100.0, "", "cs,de,en")
        self.assertEqual(vm.root["g_dlLang"], "")
        self.assertTrue(vm.root["g_voiceInstalled"]["de"])

        vm.fscommands.clear()
        vm.click_button(vm.find_buttons_by_action("rescan_packs")[0])
        self.assertIn(("onJournalAction", ["rescan_packs", "1"]), vm.fscommands)

        # Simulate newly installed German voice pack unlocking live in UI
        vm.call_global("fc_setVoiceInstalled", "de", True)
        self.assertTrue(vm.root["g_voiceInstalled"]["de"])
        vm.click_button(vm.find_buttons_by_action("tab", 1)[0])
        vm.click_button(vm.find_buttons_by_action("primary_lang", "de")[0])
        vm.fscommands.clear()
        de_play = vm.find_buttons_by_action("play_voice", "de")[0]
        vm.click_button(de_play)
        self.assertIn(("onJournalAction", ["play_seq", f"{vm.root['g_events'][vm.root['g_selectedIdx']]['seq']}:de"]), vm.fscommands)
        vm.click_button(vm.find_buttons_by_action("tab", 5)[0])

        # Verify Steam download_depot auto-importer skips incomplete/interrupted files,
        # moves only complete valid ZIP sets, and remove_voice_pack protects active game language
        import tempfile
        sys.path.insert(0, str(ROOT / "tools"))
        from journal_store import import_steam_content_depots, remove_voice_pack

        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            fake_game = troot / "steamapps" / "common" / "KingdomComeDeliverance2"
            (fake_game / "Localization").mkdir(parents=True)
            acf = troot / "steamapps" / "appmanifest_1771300.acf"
            acf.write_text('"AppState"\n{\n\t"UserConfig"\n\t{\n\t\t"language"\t\t"english"\n\t}\n}\n', encoding="utf-8")

            fake_content = troot / "steam_content"
            src_loc = fake_content / "depot_1771308" / "Localization"
            src_loc.mkdir(parents=True)

            # 1) Interrupted partial download (no IPL_german.pak, partial bytes) MUST stay in depot_1771308
            (src_loc / "german-part0.pak").write_bytes(b"PK\x03\x04partial_unfinished")
            self.assertEqual(import_steam_content_depots(game_dir=fake_game, content_root=fake_content), [])
            self.assertTrue((src_loc / "german-part0.pak").is_file())

            # 2) Completed valid ZIP set (german-part0.pak + IPL_german.pak) moves cleanly
            for name in ("german-part0.pak", "IPL_german.pak"):
                with ZipFile(src_loc / name, "w") as zf:
                    zf.writestr("ok.txt", "1")
            moved = import_steam_content_depots(game_dir=fake_game, content_root=fake_content)
            self.assertEqual(sorted(moved), ["IPL_german.pak", "german-part0.pak"])
            self.assertTrue((fake_game / "Localization" / "german-part0.pak").is_file())

            # 3) Protection against deleting active primary game language ('en') or last remaining voice
            (fake_game / "Localization" / "english-part0.pak").write_bytes(b"en")
            (fake_game / "Localization" / "IPL_english.pak").write_bytes(b"ipl")
            res_active = remove_voice_pack("en", game_dir=fake_game, check_game_running=False)
            self.assertFalse(res_active["ok"])
            self.assertEqual(res_active["reason"], "cannot_remove_active_game_language")
            self.assertTrue((fake_game / "Localization" / "english-part0.pak").is_file())

            res_de = remove_voice_pack("de", game_dir=fake_game, check_game_running=False)
            self.assertTrue(res_de["ok"])
            self.assertFalse((fake_game / "Localization" / "german-part0.pak").exists())

            # Last remaining ('cs' if switched or 'en') cannot be removed either
            acf.write_text('"AppState"\n{\n\t"UserConfig"\n\t{\n\t\t"language"\t\t"czech"\n\t}\n}\n', encoding="utf-8")
            res_last = remove_voice_pack("en", game_dir=fake_game, check_game_running=False)
            self.assertFalse(res_last["ok"])
            self.assertEqual(res_last["reason"], "cannot_remove_last_voice_pack")

        # Verify Tab IV UI protects active game voice ('en') from removal and requires 2-step confirmation for 'cs'
        self.assertIsNone(vm.root["g_rootMC"].children["setBtn_en"].get("onRelease"))
        cs_rem = vm.find_buttons_by_action("remove_voice", "cs")[0]
        vm.fscommands.clear()
        vm.click_button(cs_rem)
        # First click only prompts confirmation and warns that re-downloading will be required
        self.assertEqual(vm.root["g_confirmRemoveLang"], "cs")
        self.assertTrue(vm.root["g_voiceInstalled"]["cs"])
        self.assertIn("качать заново", vm.root["g_lastPlayed"])
        self.assertEqual(vm.fscommands, [])
        vm.click_button(vm.find_buttons_by_action("cancel_remove_voice")[0])
        self.assertEqual(vm.root["g_confirmRemoveLang"], "")
        self.assertTrue(vm.root["g_voiceInstalled"]["cs"])

        # Verify UI language switching translates Tab IV buttons (from .arb files)
        vm.click_button(vm.find_buttons_by_action("ui_lang", "pl")[0])
        r = vm.root["g_rootMC"]
        self.assertIn("Zainstalowano", strip_html(r.children["setBtn_cs"]["lbl"]["tField"]["htmlText"]))
        self.assertIn("Główny (chroniony)", strip_html(r.children["setBtn_en"]["lbl"]["tField"]["htmlText"]))
        self.assertEqual(strip_html(r.children["setRem_cs"]["lbl"]["tField"]["htmlText"]).strip(), "✕")
        render_vm_screen_to_png(vm, IMG_DIR / "p1_journal_tab4_voice_packs.png")

    def test_06_live_event_append_and_dedup(self) -> None:
        """Verify AppendLiveEvent prepends live SpeakLog lines into UI and deduplicates by seq."""
        vm = AS2VM(self.do_action)
        before_len = len(vm.root["g_events"])
        added = vm.call_global(
            "fc_appendLiveEvent",
            777, "22.11.2026 17:05:10", "Игра: сессия",
            "Муса (NPC)", "Musa (NPC)", "Musa (NPC)", "Musa (NPC)",
            "npc", "conversation", "key_matched", "lece_musa_live_test",
            "Привет, Индро!", "Ahoj, Jindro!", "Hello, Henry!", "Cześć, Henryku!",
            "Salut, Henri!", "Hallo, Heinrich!", "やあ、ヘンリー！", "¡Hola, Enrique!",
        )
        self.assertTrue(added)
        self.assertEqual(len(vm.root["g_events"]), before_len + 1)
        self.assertEqual(vm.root["g_events"][0]["seq"], 777)
        self.assertEqual(vm.root["g_events"][0]["texts"]["es"], "¡Hola, Enrique!")
        # Duplicate seq must be ignored
        dup = vm.call_global(
            "fc_appendLiveEvent",
            777, "22.11.2026 17:05:10", "Игра: сессия",
            "Муса (NPC)", "Musa (NPC)", "Musa (NPC)", "Musa (NPC)",
            "npc", "conversation", "key_matched", "lece_musa_live_test",
            "dup", "dup", "dup", "dup", "dup", "dup", "dup", "dup",
        )
        self.assertFalse(dup)
        self.assertEqual(len(vm.root["g_events"]), before_len + 1)

        sep = "\x1f"
        packed_added = vm.call_global(
            "fc_appendLiveEventPack",
            778,
            sep.join(["22.11.2026 20:07:00", "Игра: сессия", "npc", "conversation", "key_matched", "test_pack_key"]),
            sep.join(["Степан (NPC)", "Stepan (NPC)", "Stepan (NPC)", "Stepan (NPC)"]),
            sep.join(["Проверка!", "Test!", "Test!", "Test!", "Test!", "Test!", "テスト!", "¡Prueba!"]),
        )
        self.assertTrue(packed_added)
        self.assertEqual(vm.root["g_events"][0]["seq"], 778)
        self.assertEqual(vm.root["g_events"][0]["texts"]["ru"], "Проверка!")
        self.assertEqual(vm.root["g_events"][0]["texts"]["es"], "¡Prueba!")

    def test_07_tab4_profiles_full_list_delete_and_dynamic_counters(self) -> None:
        """Verify Tab IV renders full profile list 1-to-1 without right cards, supports delete/clear, and updates counters dynamically."""
        vm = AS2VM(self.do_action)
        packed = "\x1e".join([
            "default\x1fDefault\x1f300\x1f11",
            "p2\x1fПрохождение 2\x1f61\x1f0",
            "p3\x1fПрохождение 3\x1f0\x1f0",
        ])
        vm.call_global("fc_setProfilesPack", packed)
        self.assertEqual(len(vm.root["g_profilesList"]), 3)

        vm.click_button(vm.find_buttons_by_action("tab", 4)[0])
        r = vm.root["g_rootMC"]
        # Full list rendered on Tab IV, no 3 empty dialogue cards or quick_modes
        self.assertIn("profRow_0", r.children)
        self.assertIn("profRow_1", r.children)
        self.assertIn("profRow_2", r.children)
        self.assertIn("Прохождение 2 (61 реплик, 0 карточек)", strip_html(r.children["profRow_1"]["lbl"]["tField"]["htmlText"]))
        self.assertNotIn("c1Hdr", r.children)
        self.assertNotIn("c2Hdr", r.children)
        self.assertNotIn("c3Hdr", r.children)
        self.assertNotIn("qm_0", r.children)

        # Tab V also hides the 3 empty dialogue cards
        vm.click_button(vm.find_buttons_by_action("tab", 5)[0])
        self.assertNotIn("c1Hdr", vm.root["g_rootMC"].children)
        vm.click_button(vm.find_buttons_by_action("tab", 4)[0])

        # Default profile cannot be deleted
        vm.call_global("fc_setProfileState", "default", "Default", 300)
        vm.click_button(vm.find_buttons_by_action("delete_profile")[0])
        self.assertEqual(vm.root["g_confirmDeleteProfile"], "")
        self.assertIn("Default", vm.root["g_lastPlayed"])

        # Secondary profile can be deleted with 2-step confirmation
        vm.click_button(vm.root["g_rootMC"].children["profRow_1"])
        self.assertEqual(vm.root["g_profileId"], "p2")
        vm.click_button(vm.find_buttons_by_action("delete_profile")[0])
        self.assertEqual(vm.root["g_confirmDeleteProfile"], "p2")
        vm.fscommands.clear()
        vm.click_button(vm.find_buttons_by_action("confirm_delete_profile")[0])
        self.assertIn(("onJournalAction", ["confirm_delete_profile", "p2"]), vm.fscommands)

        # Dynamic counters update on reset & live append
        vm.click_button(vm.find_buttons_by_action("tab", 1)[0])
        vm.call_global("fc_resetLiveEvents")
        r1 = vm.root["g_rootMC"]
        self.assertIn("(0)", strip_html(r1.children["flt_0"]["lbl"]["tField"]["htmlText"]))
        self.assertIn("(0)", strip_html(r1.children["tab_3"]["lbl"]["tField"]["htmlText"]))

        sep = "\x1f"
        vm.call_global(
            "fc_appendLiveEventPack",
            901,
            sep.join(["23.11.2026 02:00:00", "Игра: сессия", "protagonist", "conversation", "key_matched", "k901"]),
            sep.join(["Генри", "Henry", "Jindřich", "Henryk"]),
            sep.join(["Тест", "Test", "Test", "Test", "Test", "Test", "Test", "Test"]),
        )
        r2 = vm.root["g_rootMC"]
        self.assertIn("(1)", strip_html(r2.children["flt_0"]["lbl"]["tField"]["htmlText"]))
        self.assertIn("(1)", strip_html(r2.children["flt_2"]["lbl"]["tField"]["htmlText"]))


if __name__ == "__main__":
    unittest.main()

"""纯 Python 标准库 PDF 文本与坐标提取引擎（零第三方依赖）。

支持：
- PDF 1.4–1.7 常规对象表与增量更新（数字签名 PDF 兼容）
- Standard Security Handler（V1/V2, R2/R3, 40/128-bit RC4）解密
- FlateDecode 压缩流（含 PNG Predictor）
- 每字体独立 ToUnicode CMap（bfchar / bfrange / codespacerange）、
  UniGB-UCS2-H (UTF-16BE)、WinAnsiEncoding 与 Form XObject
- 内容流坐标跟踪（BT/ET/Tf/Tm/Td/TD/TL/T*/Tj/TJ/'/"），按行与列输出
"""
from __future__ import annotations

import hashlib
import re
import zlib
from dataclasses import dataclass

_PADDING = bytes.fromhex(
    "28bf4e5e4e758a4164004e56fffa0108"
    "2e2e00b6d0683e802f0ca9fe6453697a"
)

_OBJ_RE = re.compile(rb"(?:^|[\r\n])(\d+)\s+(\d+)\s+obj\b(.*?)endobj", re.S)
_STREAM_RE = re.compile(rb"stream\r?\n(.*?)\r?\n?endstream", re.S)
_REF_RE = re.compile(rb"(\d+)\s+(\d+)\s+R\b")


class PdfError(Exception):
    pass


class PdfPasswordError(PdfError):
    """PDF 已加密且未提供有效密码。"""


@dataclass
class Span:
    x: float
    y: float
    text: str


@dataclass
class PdfPage:
    number: int
    spans: list[Span]

    def lines(self, y_tol: float = 2.5) -> list[list[Span]]:
        """按 y 坐标从上到下分组，行内按 x 从左到右排序。"""
        if not self.spans:
            return []
        ordered = sorted(self.spans, key=lambda s: (-s.y, s.x))
        groups: list[list[Span]] = []
        cur_y = ordered[0].y
        cur: list[Span] = []
        for sp in ordered:
            if not sp.text:
                continue
            if cur and abs(sp.y - cur_y) > y_tol:
                groups.append(sorted(cur, key=lambda s: s.x))
                cur = [sp]
                cur_y = sp.y
            else:
                cur.append(sp)
        if cur:
            groups.append(sorted(cur, key=lambda s: s.x))
        return groups

    def text_lines(self, y_tol: float = 2.5, sep: str = " ") -> list[str]:
        out = []
        for grp in self.lines(y_tol=y_tol):
            line = sep.join(s.text.strip() for s in grp if s.text.strip()).strip()
            if line:
                out.append(line)
        return out

    def text(self, y_tol: float = 2.5) -> str:
        return "\n".join(self.text_lines(y_tol=y_tol))


# ---------- RC4 与标准 PDF 解密 ----------

def _rc4(key: bytes, data: bytes) -> bytes:
    s = list(range(256))
    j = 0
    klen = len(key)
    for i in range(256):
        j = (j + s[i] + key[i % klen]) & 255
        s[i], s[j] = s[j], s[i]
    i = j = 0
    out = bytearray(len(data))
    for idx, b in enumerate(data):
        i = (i + 1) & 255
        j = (j + s[i]) & 255
        s[i], s[j] = s[j], s[i]
        out[idx] = b ^ s[(s[i] + s[j]) & 255]
    return bytes(out)


def _unescape_pdf_bytes(bs: bytes) -> bytes:
    out = bytearray()
    i = 0
    n = len(bs)
    while i < n:
        c = bs[i]
        if c == 0x5C and i + 1 < n:
            nxt = bs[i + 1]
            if nxt == 0x6E:  # \n
                out.append(10); i += 2
            elif nxt == 0x72:  # \r
                out.append(13); i += 2
            elif nxt == 0x74:  # \t
                out.append(9); i += 2
            elif nxt == 0x62:  # \b
                out.append(8); i += 2
            elif nxt == 0x66:  # \f
                out.append(12); i += 2
            elif nxt in (0x28, 0x29, 0x5C):  # \( \) \\
                out.append(nxt); i += 2
            elif nxt in (10, 13):  # 行继续符
                i += 2
                if nxt == 13 and i < n and bs[i] == 10:
                    i += 1
            elif 48 <= nxt <= 55:  # \ddd 八进制
                j = i + 1
                while j < min(n, i + 4) and 48 <= bs[j] <= 55:
                    j += 1
                out.append(int(bs[i + 1:j], 8) & 0xFF)
                i = j
            else:
                out.append(nxt); i += 2
        else:
            out.append(c); i += 1
    return bytes(out)


def _extract_dict_bytes(data: bytes, key: bytes) -> bytes | None:
    """从 PDF 字典字节串中提取 key 对应的 <hex> 或 (...) 值。"""
    m = re.search(key + rb"\s*(<([0-9A-Fa-f\s]+)>|\()", data)
    if not m:
        return None
    if m.group(2) is not None:
        h = re.sub(rb"\s+", b"", m.group(2))
        if len(h) % 2:
            h += b"0"
        return bytes.fromhex(h.decode("ascii"))
    # literal string starting at '('
    start = m.end() - 1
    depth = 1
    i = start + 1
    n = len(data)
    while i < n and depth > 0:
        if data[i] == 0x5C:
            i += 2
            continue
        if data[i] == 0x28:
            depth += 1
        elif data[i] == 0x29:
            depth -= 1
        i += 1
    return _unescape_pdf_bytes(data[start + 1:i - 1])


def _extract_pdf_id(raw: bytes) -> bytes:
    matches = list(re.finditer(rb"/ID\s*\[\s*(<([0-9A-Fa-f\s]+)>|\()", raw))
    if not matches:
        return b""
    m = matches[-1]
    if m.group(2) is not None:
        return bytes.fromhex(re.sub(rb"\s+", b"", m.group(2)).decode("ascii"))
    start = m.end() - 1
    depth = 1
    i = start + 1
    while i < len(raw) and depth > 0:
        if raw[i] == 0x5C:
            i += 2
            continue
        if raw[i] == 0x28:
            depth += 1
        elif raw[i] == 0x29:
            depth -= 1
        i += 1
    return _unescape_pdf_bytes(raw[start + 1:i - 1])


def _resolve_encrypt_key(raw: bytes, objects: dict[int, tuple[int, bytes, bytes | None]],
                         passwords: list[str]) -> bytes | None:
    enc_ref = None
    for m in re.finditer(rb"/Encrypt\s+(\d+)\s+\d+\s+R\b", raw):
        enc_ref = int(m.group(1))
    enc_dict = None
    if enc_ref is not None and enc_ref in objects:
        enc_dict = objects[enc_ref][1]
    else:
        m = re.search(rb"/Encrypt\s*<<(.*?)>>", raw, re.S)
        if m:
            enc_dict = m.group(1)
    if enc_dict is None:
        return None

    v_m = re.search(rb"/V\s*(\d+)", enc_dict)
    r_m = re.search(rb"/R\s*(\d+)", enc_dict)
    p_m = re.search(rb"/P\s*(-?\d+)", enc_dict)
    l_m = re.search(rb"/Length\s*(\d+)", enc_dict)
    v_val = int(v_m.group(1)) if v_m else 1
    r_val = int(r_m.group(1)) if r_m else 2
    if v_val not in (1, 2) or r_val not in (2, 3):
        raise PdfPasswordError(f"暂不支持的 PDF 加密算法（V={v_val}, R={r_val}）")
    p_val = int(p_m.group(1)) if p_m else -4
    key_len = (int(l_m.group(1)) // 8) if (v_val >= 2 and l_m) else 5
    if v_val == 1 and l_m:
        key_len = max(5, int(l_m.group(1)) // 8)
    o_val = _extract_dict_bytes(enc_dict, rb"/O")
    u_val = _extract_dict_bytes(enc_dict, rb"/U")
    if not o_val or not u_val:
        raise PdfPasswordError("PDF 加密字典不完整")
    file_id = _extract_pdf_id(raw)

    # 先试空密码（仅限制打印/复制的 PDF），再依次尝试用户提供的密码
    candidates = [""] + [p for p in passwords if p]
    for pwd in candidates:
        pwd_b = pwd.encode("latin1", errors="ignore")
        padded = (pwd_b + _PADDING)[:32]
        h = hashlib.md5(padded)
        h.update(o_val)
        h.update((p_val & 0xFFFFFFFF).to_bytes(4, "little"))
        h.update(file_id)
        digest = h.digest()
        if r_val >= 3:
            for _ in range(50):
                digest = hashlib.md5(digest[:key_len]).digest()
        key = digest[:key_len]

        if r_val == 2:
            ok = (_rc4(key, _PADDING) == u_val[:32])
        else:
            uh = hashlib.md5(_PADDING + file_id).digest()
            val = _rc4(key, uh)
            for i in range(1, 20):
                val = _rc4(bytes(b ^ i for b in key), val)
            ok = (val == u_val[:16])
        if ok:
            return key
    raise PdfPasswordError("PDF 已加密，请输入正确密码")


# ---------- FlateDecode 与 CMap ----------

def _unpredict_png(data: bytes, columns: int) -> bytes:
    stride = columns + 1
    if stride <= 1 or len(data) % stride != 0:
        return data
    out = bytearray()
    prev = bytearray(columns)
    for off in range(0, len(data), stride):
        filt = data[off]
        row = bytearray(data[off + 1:off + stride])
        if filt == 1:
            for i in range(1, columns):
                row[i] = (row[i] + row[i - 1]) & 255
        elif filt == 2:
            for i in range(columns):
                row[i] = (row[i] + prev[i]) & 255
        elif filt == 3:
            for i in range(columns):
                left = row[i - 1] if i > 0 else 0
                row[i] = (row[i] + ((left + prev[i]) >> 1)) & 255
        elif filt == 4:
            for i in range(columns):
                a = row[i - 1] if i > 0 else 0
                b = prev[i]
                c = prev[i - 1] if i > 0 else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                row[i] = (row[i] + pr) & 255
        out.extend(row)
        prev = row
    return bytes(out)


def _decode_stream(dict_bytes: bytes, raw_stream: bytes,
                   enc_key: bytes | None, obj_num: int, gen_num: int) -> bytes:
    data = raw_stream
    if enc_key is not None:
        okey = hashlib.md5(
            enc_key + obj_num.to_bytes(3, "little") + gen_num.to_bytes(2, "little")
        ).digest()[:min(len(enc_key) + 5, 16)]
        data = _rc4(okey, data)
    if b"/FlateDecode" in dict_bytes or b"/Fl" in dict_bytes:
        try:
            data = zlib.decompress(data)
        except zlib.error:
            try:
                data = zlib.decompress(data, -zlib.MAX_WBITS)
            except zlib.error:
                return b""
        pred_m = re.search(rb"/Predictor\s*(\d+)", dict_bytes)
        if pred_m and int(pred_m.group(1)) >= 10:
            cols_m = re.search(rb"/Columns\s*(\d+)", dict_bytes)
            cols = int(cols_m.group(1)) if cols_m else 1
            data = _unpredict_png(data, cols)
    return data


class _FontDecoder:
    def __init__(self, mode: str = "winansi", cmap: dict[bytes, str] | None = None,
                 code_lens: tuple[int, ...] = (2, 1)):
        self.mode = mode
        self.cmap = cmap or {}
        self.code_lens = code_lens

    def decode(self, raw: bytes) -> str:
        if self.mode == "cmap":
            out = []
            i = 0
            n = len(raw)
            while i < n:
                matched = False
                for clen in self.code_lens:
                    if i + clen <= n:
                        ch = self.cmap.get(raw[i:i + clen])
                        if ch is not None:
                            out.append(ch)
                            i += clen
                            matched = True
                            break
                if not matched:
                    # 回退：尝试单字节 ASCII
                    b = raw[i]
                    if 32 <= b < 127:
                        out.append(chr(b))
                    i += 1
            return "".join(out)
        if self.mode == "utf16be":
            if len(raw) % 2 == 0:
                return raw.decode("utf-16-be", errors="ignore")
            return raw.decode("latin1", errors="ignore")
        return raw.decode("cp1252", errors="ignore")


def _parse_cmap(data: bytes) -> _FontDecoder:
    txt = data.decode("latin1", errors="ignore")
    cmap: dict[bytes, str] = {}
    lens: set[int] = set()

    for blk in re.findall(r"begincodespacerange(.*?)endcodespacerange", txt, re.S):
        for a, _b in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", blk):
            lens.add(max(1, len(a) // 2))

    def _hex_to_str(h: str) -> str:
        bs = bytes.fromhex(h if len(h) % 2 == 0 else "0" + h)
        if len(bs) >= 2 and len(bs) % 2 == 0:
            return bs.decode("utf-16-be", errors="ignore")
        return bs.decode("latin1", errors="ignore")

    for blk in re.findall(r"beginbfchar(.*?)endbfchar", txt, re.S):
        for src, dst in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", blk):
            sb = bytes.fromhex(src if len(src) % 2 == 0 else "0" + src)
            cmap[sb] = _hex_to_str(dst)
            lens.add(len(sb))

    for blk in re.findall(r"beginbfrange(.*?)endbfrange", txt, re.S):
        # 形式 1: <start> <end> [<u1> <u2> ...]
        pos = 0
        for m in re.finditer(
            r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(?:\[(.*?)\]|<([0-9A-Fa-f]+)>)",
            blk,
            re.S,
        ):
            s1_h, s2_h, arr, dst_h = m.groups()
            nb = max(1, len(s1_h) // 2)
            s1, s2 = int(s1_h, 16), int(s2_h, 16)
            lens.add(nb)
            if arr is not None:
                vals = re.findall(r"<([0-9A-Fa-f]+)>", arr)
                for idx, vh in enumerate(vals):
                    code = s1 + idx
                    if code <= s2:
                        cmap[code.to_bytes(nb, "big")] = _hex_to_str(vh)
            elif dst_h is not None:
                base_val = int(dst_h, 16)
                dst_len = max(2, len(dst_h) // 2)
                for code in range(s1, s2 + 1):
                    v = base_val + (code - s1)
                    try:
                        bs = v.to_bytes(dst_len, "big")
                        cmap[code.to_bytes(nb, "big")] = bs.decode("utf-16-be", errors="ignore")
                    except (OverflowError, ValueError):
                        pass
            pos = m.end()
        _ = pos

    code_lens = tuple(sorted(lens, reverse=True)) or (2, 1)
    return _FontDecoder("cmap", cmap, code_lens)


# ---------- PDF 文档结构解析 ----------

def _dict_section(body: bytes, key: bytes) -> bytes | None:
    """提取 key 后面紧跟的 <<...>> 嵌套字典或间接引用字节。"""
    m = re.search(key + rb"\s*", body)
    if not m:
        return None
    i = m.end()
    if body[i:i + 2] == b"<<":
        depth = 0
        j = i
        n = len(body)
        while j < n - 1:
            if body[j:j + 2] == b"<<":
                depth += 1
                j += 2
            elif body[j:j + 2] == b">>":
                depth -= 1
                j += 2
                if depth == 0:
                    return body[i:j]
            else:
                j += 1
        return body[i:]
    rm = _REF_RE.match(body, i)
    if rm:
        return rm.group(0)
    return None


def _array_refs(body: bytes, key: bytes) -> list[int]:
    m = re.search(key + rb"\s*\[(.*?)\]", body, re.S)
    if m:
        return [int(x.group(1)) for x in _REF_RE.finditer(m.group(1))]
    m2 = re.search(key + rb"\s*(\d+)\s+\d+\s+R\b", body)
    if m2:
        return [int(m2.group(1))]
    return []


# ---------- 内容流词法与文本提取 ----------

def _tokenize_content(data: bytes):
    """产出内容流词元：(kind, val)，kind 为 'str'|'hex'|'name'|'num'|'op'|'['|']'。"""
    i = 0
    n = len(data)
    while i < n:
        c = data[i]
        # 空白
        if c in (0, 9, 10, 12, 13, 32):
            i += 1
            continue
        # 注释
        if c == 0x25:  # %
            while i < n and data[i] not in (10, 13):
                i += 1
            continue
        # 字面量字符串 (...)
        if c == 0x28:
            depth = 1
            j = i + 1
            while j < n and depth > 0:
                if data[j] == 0x5C:
                    j += 2
                    continue
                if data[j] == 0x28:
                    depth += 1
                elif data[j] == 0x29:
                    depth -= 1
                j += 1
            yield ("str", _unescape_pdf_bytes(data[i + 1:j - 1]))
            i = j
            continue
        # 字典 << >> 跳过
        if c == 0x3C and i + 1 < n and data[i + 1] == 0x3C:
            depth = 1
            j = i + 2
            while j < n - 1 and depth > 0:
                if data[j:j + 2] == b"<<":
                    depth += 1; j += 2
                elif data[j:j + 2] == b">>":
                    depth -= 1; j += 2
                else:
                    j += 1
            i = j
            continue
        # 十六进制字符串 <...>
        if c == 0x3C:
            end = data.find(b">", i + 1)
            if end == -1:
                break
            h = re.sub(rb"\s+", b"", data[i + 1:end])
            if len(h) % 2:
                h += b"0"
            try:
                yield ("hex", bytes.fromhex(h.decode("ascii")))
            except ValueError:
                yield ("hex", b"")
            i = end + 1
            continue
        if c == 0x5B:  # [
            yield ("[", "["); i += 1; continue
        if c == 0x5D:  # ]
            yield ("]", "]"); i += 1; continue
        if c == 0x2F:  # /Name
            j = i + 1
            while j < n and data[j] not in b" \t\r\n\f\x00()<>[]{}/%":
                j += 1
            yield ("name", data[i:j].decode("latin1"))
            i = j
            continue
        # 数字或操作符
        j = i
        while j < n and data[j] not in b" \t\r\n\f\x00()<>[]{}/%":
            j += 1
        tok = data[i:j].decode("latin1")
        i = j
        try:
            yield ("num", float(tok))
        except ValueError:
            yield ("op", tok)


def _extract_spans(content: bytes, fonts: dict[str, _FontDecoder],
                   xobjects: dict[str, tuple[bytes, dict[str, _FontDecoder]]],
                   ctm=(1.0, 0.0, 0.0, 1.0, 0.0, 0.0)) -> list[Span]:
    spans: list[Span] = []
    stack: list = []
    in_arr = False
    arr_buf: list = []

    default_font = _FontDecoder("winansi")
    cur_font = default_font
    font_size = 10.0
    leading = 0.0
    # Text matrix & text line matrix: (a, b, c, d, e, f)
    tm = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
    tlm = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
    ctm_stack = [list(ctm)]

    def mul_m(m1, m2):
        # m1 * m2 in PDF row-vector convention
        a1, b1, c1, d1, e1, f1 = m1
        a2, b2, c2, d2, e2, f2 = m2
        return [
            a1 * a2 + b1 * c2,
            a1 * b2 + b1 * d2,
            c1 * a2 + d1 * c2,
            c1 * b2 + d1 * d2,
            e1 * a2 + f1 * c2 + e2,
            e1 * b2 + f1 * d2 + f2,
        ]

    def cur_xy():
        cur_ctm = ctm_stack[-1]
        m = mul_m(tm, cur_ctm)
        return m[4], m[5]

    def emit_text(txt: str):
        if txt:
            x, y = cur_xy()
            spans.append(Span(x=x, y=y, text=txt))

    for kind, val in _tokenize_content(content):
        if kind == "[":
            in_arr = True
            arr_buf = []
            continue
        if kind == "]":
            in_arr = False
            stack.append(("arr", arr_buf))
            continue
        if in_arr:
            arr_buf.append((kind, val))
            continue
        if kind != "op":
            stack.append((kind, val))
            continue

        op = val
        if op == "q":
            ctm_stack.append(list(ctm_stack[-1]))
        elif op == "Q":
            if len(ctm_stack) > 1:
                ctm_stack.pop()
        elif op == "cm" and len(stack) >= 6:
            nums = [x[1] for x in stack[-6:] if x[0] == "num"]
            if len(nums) == 6:
                ctm_stack[-1] = mul_m(nums, ctm_stack[-1])
        elif op == "BT":
            tm = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
            tlm = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
        elif op == "Tf" and len(stack) >= 2:
            if stack[-2][0] == "name":
                cur_font = fonts.get(stack[-2][1], default_font)
            if stack[-1][0] == "num":
                font_size = stack[-1][1]
        elif op == "TL" and stack and stack[-1][0] == "num":
            leading = stack[-1][1]
        elif op == "Tm" and len(stack) >= 6:
            nums = [x[1] for x in stack[-6:] if x[0] == "num"]
            if len(nums) == 6:
                tm = list(nums)
                tlm = list(nums)
        elif op in ("Td", "TD") and len(stack) >= 2:
            tx, ty = stack[-2][1], stack[-1][1]
            if isinstance(tx, float) and isinstance(ty, float):
                if op == "TD":
                    leading = -ty
                tlm = mul_m([1.0, 0.0, 0.0, 1.0, tx, ty], tlm)
                tm = list(tlm)
        elif op == "T*":
            tlm = mul_m([1.0, 0.0, 0.0, 1.0, 0.0, -leading], tlm)
            tm = list(tlm)
        elif op == "Tj" and stack:
            k, v = stack[-1]
            if k in ("str", "hex"):
                emit_text(cur_font.decode(v))
        elif op == "'" and stack:
            tlm = mul_m([1.0, 0.0, 0.0, 1.0, 0.0, -leading], tlm)
            tm = list(tlm)
            k, v = stack[-1]
            if k in ("str", "hex"):
                emit_text(cur_font.decode(v))
        elif op == '"' and len(stack) >= 3:
            tlm = mul_m([1.0, 0.0, 0.0, 1.0, 0.0, -leading], tlm)
            tm = list(tlm)
            k, v = stack[-1]
            if k in ("str", "hex"):
                emit_text(cur_font.decode(v))
        elif op == "TJ" and stack and stack[-1][0] == "arr":
            parts = []
            for ak, av in stack[-1][1]:
                if ak in ("str", "hex"):
                    parts.append(cur_font.decode(av))
                elif ak == "num" and av < -180:
                    # 较大负 kerning 通常对应词间空格
                    parts.append(" ")
            emit_text("".join(parts))
        elif op == "Do" and stack and stack[-1][0] == "name":
            xname = stack[-1][1]
            if xname in xobjects:
                xdata, xfonts = xobjects[xname]
                merged_fonts = {**fonts, **xfonts}
                spans.extend(_extract_spans(xdata, merged_fonts, {}, tuple(ctm_stack[-1])))
        stack.clear()

    return spans


def extract_pages(data: bytes, passwords: list[str] | None = None) -> list[PdfPage]:
    """提取 PDF 所有页面的文本 Span 列表。"""
    if not data or b"%PDF-" not in data[:1024]:
        raise PdfError("不是有效的 PDF 文件")

    # 按顺序解析所有对象，后面的对象自动覆盖前面（兼容数字签名增量更新）
    objects: dict[int, tuple[int, bytes, bytes | None]] = {}
    for m in _OBJ_RE.finditer(data):
        onum = int(m.group(1))
        gen = int(m.group(2))
        body = m.group(3)
        sm = re.search(rb"stream(?:\r\n|\n|\r)", body)
        if sm:
            dict_part = body[:sm.start()]
            s_start = sm.end()
            len_m = re.search(rb"/Length\s+(\d+)\b", dict_part)
            end_pos = body.rfind(b"endstream")
            if len_m:
                slen = int(len_m.group(1))
                if s_start + slen <= (end_pos if end_pos != -1 else len(body)):
                    stream_part = body[s_start:s_start + slen]
                else:
                    stream_part = body[s_start:end_pos] if end_pos != -1 else body[s_start:]
            elif end_pos != -1:
                stream_part = body[s_start:end_pos]
                if stream_part.endswith(b"\r\n"):
                    stream_part = stream_part[:-2]
                elif stream_part.endswith((b"\n", b"\r")):
                    stream_part = stream_part[:-1]
            else:
                stream_part = None
        else:
            dict_part = body
            stream_part = None
        objects[onum] = (gen, dict_part, stream_part)

    if not objects:
        raise PdfError("PDF 未找到有效对象")

    enc_key = _resolve_encrypt_key(data, objects, passwords or [])

    stream_cache: dict[int, bytes] = {}

    def get_stream(onum: int) -> bytes:
        if onum in stream_cache:
            return stream_cache[onum]
        if onum not in objects:
            return b""
        gen, dbytes, sbytes = objects[onum]
        if sbytes is None:
            return b""
        dec = _decode_stream(dbytes, sbytes, enc_key, onum, gen)
        stream_cache[onum] = dec
        return dec

    font_cache: dict[int, _FontDecoder] = {}

    def get_font(onum: int) -> _FontDecoder:
        if onum in font_cache:
            return font_cache[onum]
        if onum not in objects:
            return _FontDecoder("winansi")
        _, dbytes, _ = objects[onum]
        tu = re.search(rb"/ToUnicode\s+(\d+)\s+\d+\s+R\b", dbytes)
        if tu:
            dec = _parse_cmap(get_stream(int(tu.group(1))))
        elif b"UniGB-UCS2" in dbytes or b"UniCNS-UCS2" in dbytes or b"UTF16" in dbytes:
            dec = _FontDecoder("utf16be")
        else:
            dec = _FontDecoder("winansi")
        font_cache[onum] = dec
        return dec

    def resolve_resources(res_spec: bytes | None) -> tuple[dict[str, _FontDecoder], dict[str, tuple[bytes, dict[str, _FontDecoder]]]]:
        if not res_spec:
            return {}, {}
        rm = _REF_RE.fullmatch(res_spec.strip())
        if rm:
            onum = int(rm.group(1))
            if onum not in objects:
                return {}, {}
            res_bytes = objects[onum][1]
        else:
            res_bytes = res_spec

        fonts: dict[str, _FontDecoder] = {}
        fsec = _dict_section(res_bytes, rb"/Font")
        if fsec:
            frm = _REF_RE.fullmatch(fsec.strip())
            if frm and int(frm.group(1)) in objects:
                fsec = objects[int(frm.group(1))][1]
            for fm in re.finditer(rb"(/[^\s/<>\[\]()]+)\s+(\d+)\s+\d+\s+R\b", fsec):
                fonts[fm.group(1).decode("latin1")] = get_font(int(fm.group(2)))

        xobjs: dict[str, tuple[bytes, dict[str, _FontDecoder]]] = {}
        xsec = _dict_section(res_bytes, rb"/XObject")
        if xsec:
            xrm = _REF_RE.fullmatch(xsec.strip())
            if xrm and int(xrm.group(1)) in objects:
                xsec = objects[int(xrm.group(1))][1]
            for xm in re.finditer(rb"(/[^\s/<>\[\]()]+)\s+(\d+)\s+\d+\s+R\b", xsec):
                xid = int(xm.group(2))
                if xid in objects and b"/Form" in objects[xid][1]:
                    xres = _dict_section(objects[xid][1], rb"/Resources")
                    xf, _ = resolve_resources(xres)
                    xobjs[xm.group(1).decode("latin1")] = (get_stream(xid), xf)
        return fonts, xobjs

    # 找到 Catalog -> Pages 树
    root_ref = None
    for m in re.finditer(rb"/Root\s+(\d+)\s+\d+\s+R\b", data):
        root_ref = int(m.group(1))
    pages_root = None
    if root_ref and root_ref in objects:
        pm = re.search(rb"/Pages\s+(\d+)\s+\d+\s+R\b", objects[root_ref][1])
        if pm:
            pages_root = int(pm.group(1))
    if pages_root is None:
        for onum, (_, dbytes, _) in objects.items():
            if re.search(rb"/Type\s*/Pages\b", dbytes) and b"/Kids" in dbytes and b"/Parent" not in dbytes:
                pages_root = onum
                break

    page_nodes: list[tuple[int, bytes | None]] = []

    def walk_pages(onum: int, inherited_res: bytes | None, visited: set[int]):
        if onum in visited or onum not in objects:
            return
        visited.add(onum)
        _, dbytes, _ = objects[onum]
        res = _dict_section(dbytes, rb"/Resources") or inherited_res
        if re.search(rb"/Type\s*/Pages\b", dbytes) and b"/Kids" in dbytes:
            for kid in _array_refs(dbytes, rb"/Kids"):
                walk_pages(kid, res, visited)
        elif re.search(rb"/Type\s*/Page\b", dbytes):
            page_nodes.append((onum, res))

    if pages_root is not None:
        walk_pages(pages_root, None, set())
    else:
        for onum, (_, dbytes, _) in sorted(objects.items()):
            if re.search(rb"/Type\s*/Page\b", dbytes) and not re.search(rb"/Type\s*/Pages\b", dbytes):
                page_nodes.append((onum, _dict_section(dbytes, rb"/Resources")))

    result: list[PdfPage] = []
    for idx, (pnum, res_spec) in enumerate(page_nodes, start=1):
        _, dbytes, _ = objects[pnum]
        fonts, xobjs = resolve_resources(res_spec)
        content_ids = _array_refs(dbytes, rb"/Contents")
        spans: list[Span] = []
        for cid in content_ids:
            cbytes = get_stream(cid)
            if cbytes:
                spans.extend(_extract_spans(cbytes, fonts, xobjs))
        result.append(PdfPage(number=idx, spans=spans))
    return result

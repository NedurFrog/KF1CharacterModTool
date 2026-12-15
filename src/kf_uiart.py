"""
kf_uiart.py - read Killing Floor's own menu art (buttons, borders, cursor) from the
player's KF install and hand it to the UI as PNG data URLs. Nothing is bundled.

  Textures\\KF_InterfaceArt_tex.utx  Menu.Button, button_Highlight, Med_border, Item_box_bar ...
  Textures\\InterfaceArt_tex.utx     Cursors.Pointer
"""
import base64
import os
import struct
import zlib

from kf_utx import _package_tables, _skip_props, _Reader

KF_UI = ["Button", "button_Highlight", "button_pressed", "button_Disabled",
         "Med_border", "Thick_border", "Thin_border", "Innerborder",
         "Item_box_bar", "Item_box_bar_Highlighted", "Item_box_box", "Item_box_box_Highlighted",
         "scrollbar", "UpMark", "DownMark", "Checkbox", "checkbox_highlight", "checkbox_dark", "Tabdark"]


def mip0(path, tex_name):
    """(fourcc, width, height, data) of the top mip of a DXT texture in a .utx."""
    b = open(path, "rb").read()
    names, exps = _package_tables(b)
    hit = next((e for e in exps if e[0] == "Texture" and e[1].lower() == tex_name.lower() and e[2]), None)
    if not hit:
        return None
    props, p = _skip_props(b, hit[3], names)
    fourcc = {3: "DXT1", 7: "DXT3", 8: "DXT5"}.get(props.get("Format"))
    if not fourcc:
        return None
    r = _Reader(b, p)
    r.ci()                                   # mip count
    r.i32()
    n = r.ci()
    data = b[r.p:r.p + n]
    r.p += n
    w, h = r.i32(), r.i32()
    return fourcc, w, h, data


def _c565(c):
    return ((c >> 11) & 31) * 255 // 31, ((c >> 5) & 63) * 255 // 63, (c & 31) * 255 // 31


def decode_dxt(fourcc, w, h, data):
    out = bytearray(w * h * 4)
    bw, bh = max(1, (w + 3) // 4), max(1, (h + 3) // 4)
    step = 8 if fourcc == "DXT1" else 16
    pos = 0
    for by in range(bh):
        for bx in range(bw):
            alpha = None
            if fourcc == "DXT5":
                a0, a1 = data[pos], data[pos + 1]
                bits = int.from_bytes(data[pos + 2:pos + 8], "little")
                if a0 > a1:
                    pal = [a0, a1] + [((7 - i) * a0 + i * a1) // 7 for i in range(1, 7)]
                else:
                    pal = [a0, a1] + [((5 - i) * a0 + i * a1) // 5 for i in range(1, 5)] + [0, 255]
                alpha = [pal[(bits >> (3 * i)) & 7] for i in range(16)]
                cpos = pos + 8
            elif fourcc == "DXT3":
                bits = int.from_bytes(data[pos:pos + 8], "little")
                alpha = [((bits >> (4 * i)) & 15) * 17 for i in range(16)]
                cpos = pos + 8
            else:
                cpos = pos
            c0, c1, idx = struct.unpack_from("<HHI", data, cpos)
            r0, r1 = _c565(c0), _c565(c1)
            if c0 > c1 or fourcc != "DXT1":
                cols = [r0 + (255,), r1 + (255,),
                        tuple((2 * a + b) // 3 for a, b in zip(r0, r1)) + (255,),
                        tuple((a + 2 * b) // 3 for a, b in zip(r0, r1)) + (255,)]
            else:
                cols = [r0 + (255,), r1 + (255,), tuple((a + b) // 2 for a, b in zip(r0, r1)) + (255,), (0, 0, 0, 0)]
            for i in range(16):
                x, y = bx * 4 + (i & 3), by * 4 + (i >> 2)
                if x >= w or y >= h:
                    continue
                c = cols[(idx >> (2 * i)) & 3]
                o = (y * w + x) * 4
                out[o:o + 4] = bytes((c[0], c[1], c[2], alpha[i] if alpha else c[3]))
            pos += step
    return bytes(out)


def scale_rgba(w, h, rgba, nw, nh):
    """Bilinear resize (used to make the 1.5x cursor)."""
    out = bytearray(nw * nh * 4)
    for y in range(nh):
        fy = min(h - 1.0, max(0.0, (y + 0.5) * h / nh - 0.5)); y0 = int(fy); y1 = min(h - 1, y0 + 1); ty = fy - y0
        for x in range(nw):
            fx = min(w - 1.0, max(0.0, (x + 0.5) * w / nw - 0.5)); x0 = int(fx); x1 = min(w - 1, x0 + 1); tx = fx - x0
            o = (y * nw + x) * 4
            for c in range(4):
                a = rgba[(y0 * w + x0) * 4 + c] * (1 - tx) + rgba[(y0 * w + x1) * 4 + c] * tx
                b = rgba[(y1 * w + x0) * 4 + c] * (1 - tx) + rgba[(y1 * w + x1) * 4 + c] * tx
                out[o + c] = int(a * (1 - ty) + b * ty + 0.5)
    return bytes(out)


def png(w, h, rgba):
    raw = b"".join(b"\0" + rgba[y * w * 4:(y + 1) * w * 4] for y in range(h))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def data_url(w, h, rgba):
    return "data:image/png;base64," + base64.b64encode(png(w, h, rgba)).decode()


def load_ui_art(kf_dir):
    """{name: data URL}; empty when the textures can't be read (UI falls back to plain CSS)."""
    art = {}
    tex = os.path.join(kf_dir or "", "Textures")
    kfui = os.path.join(tex, "KF_InterfaceArt_tex.utx")
    if os.path.isfile(kfui):
        for n in KF_UI:
            try:
                m = mip0(kfui, n)
                if m:
                    f, w, h, d = m
                    art[n] = data_url(w, h, decode_dxt(f, w, h, d))
            except Exception:  # noqa: BLE001
                pass
    cur = os.path.join(tex, "InterfaceArt_tex.utx")
    if os.path.isfile(cur):
        try:
            m = mip0(cur, "Pointer")
            if m:
                f, w, h, d = m
                rgba = decode_dxt(f, w, h, d)
                art["cursor_small"] = data_url(w, h, rgba)                       # over buttons
                art["cursor"] = data_url(w * 3 // 2, h * 3 // 2, scale_rgba(w, h, rgba, w * 3 // 2, h * 3 // 2))
        except Exception:  # noqa: BLE001
            pass
        # combo box arrow like the game draws it: a small grey button (EditBox look) with the
        # triangle in grey on top; LeftMark while the list is open
        try:
            S = 26
            for key, mark, bg, edge in (("ComboBtn", "DownMark", (90, 89, 90), (156, 153, 156)),
                                        ("ComboBtnHover", "DownMark", (112, 110, 112), (190, 187, 190)),
                                        ("ComboBtnOpen", "LeftMark", (90, 89, 90), (156, 153, 156))):
                m = mip0(cur, mark)
                if not m:
                    continue
                f, w, h, d = m
                tri = scale_rgba(w, h, decode_dxt(f, w, h, d), S - 4, S - 4)
                out = bytearray()
                for y in range(S):
                    for x in range(S):
                        r, g, b = edge if x in (0, S - 1) or y in (0, S - 1) else bg
                        a = 255
                        tx, ty = x - 2, y - 2
                        if 0 <= tx < S - 4 and 0 <= ty < S - 4:
                            i = (ty * (S - 4) + tx) * 4
                            tr, tg, tb, ta = tri[i], tri[i + 1], tri[i + 2], tri[i + 3]
                            if ta:
                                lum = int(0.3 * tr + 0.59 * tg + 0.11 * tb)
                                lum = min(255, int(lum * 1.15)) if lum > 60 else lum   # beige outline -> light grey
                                k2 = ta / 255
                                r = int(lum * k2 + r * (1 - k2)); g = int(lum * k2 + g * (1 - k2)); b = int(lum * k2 + b * (1 - k2))
                        out += bytes((r, g, b, a))
                art[key] = data_url(S, S, bytes(out))
        except Exception:  # noqa: BLE001
            pass
        for n in ("SliderGripBlurry", "SliderBarDisabled", "SliderFillBlurry", "EditBoxBlurry", "EditBoxWatched"):
            try:                                   # in-game slider and combo box
                m = mip0(cur, n)
                if m:
                    f, w, h, d = m
                    art[n] = data_url(w, h, decode_dxt(f, w, h, d))
            except Exception:  # noqa: BLE001
                pass
    return art

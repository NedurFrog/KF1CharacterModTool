"""
kf_utx.py - write a Killing Floor 1 texture package (.utx) directly from .dds files.

Matches what the KF SDK produces (checked against Perlica_T.utx):
  * Texture  = Format/UBits/VBits/USize/VSize/UClamp/VClamp properties + every mip
               level of the .dds, copied byte-for-byte
  * Shader   = Diffuse, SelfIllumination, SelfIlluminationMask (links to textures)
"""
import os
import struct
import time
import uuid

PKG_TAG = 0x9E2A83C1
PKG_VERSION = 128
PKG_LICENSEE = 29
NAME_FLAGS_OBJ = 0x00070010
NAME_FLAGS_CORE = 0x04070010
NAME_FLAGS_SPECIAL = 0x04070410
OBJ_FLAGS = 0x000F0004

# Unreal ETextureFormat values
TEXF = {"DXT1": 3, "DXT3": 7, "DXT5": 8}
BLOCK_BYTES = {"DXT1": 8, "DXT3": 16, "DXT5": 16}


class DDSError(Exception):
    pass


def compact(v):
    out = bytearray()
    neg = v < 0
    v = abs(v)
    b0 = (0x80 if neg else 0) | (v & 0x3F)
    v >>= 6
    if v:
        b0 |= 0x40
    out.append(b0)
    while v:
        b = v & 0x7F
        v >>= 7
        if v:
            b |= 0x80
        out.append(b)
    return bytes(out)


def read_dds(data, label="texture"):
    """Return dict(fourcc, width, height, mips=[bytes per level]). Raises DDSError."""
    if len(data) < 128 or data[:4] != b"DDS ":
        raise DDSError("%s is not a .dds file" % label)
    hsize, flags, height, width, pitch, depth, mipcount = struct.unpack_from("<7I", data, 4)
    fourcc = data[84:88].decode("latin-1")
    if fourcc == "DX10":
        raise DDSError("%s uses the new DX10 .dds header - save it as legacy DXT1/DXT3/DXT5" % label)
    if fourcc not in TEXF:
        raise DDSError("%s is not DXT1/DXT3/DXT5 compressed (found %r)" % (label, fourcc.strip("\0") or "uncompressed"))
    for n, v in (("width", width), ("height", height)):
        if v & (v - 1):
            raise DDSError("%s %s %d is not a power of two" % (label, n, v))
    if not (flags & 0x20000) or mipcount == 0:
        mipcount = 1
    mips, pos, w, h = [], 128, width, height
    for _ in range(mipcount):
        size = max(1, (w + 3) // 4) * max(1, (h + 3) // 4) * BLOCK_BYTES[fourcc]
        if pos + size > len(data):
            raise DDSError("%s is truncated" % label)
        mips.append((data[pos:pos + size], w, h))
        pos += size
        w, h = max(1, w // 2), max(1, h // 2)
    return {"fourcc": fourcc, "width": width, "height": height, "mips": mips}


def _bits(v):
    return v.bit_length() - 1


# enum values used by the Material classes (Engine.Shader / Engine.Combiner)
OUTPUT_BLENDING = ["OB_Normal", "OB_Masked", "OB_Modulate", "OB_Translucent", "OB_Invisible", "OB_Brighten", "OB_Darken"]
COMBINE_OPS = ["CO_Use_Color_From_Material1", "CO_Use_Color_From_Material2", "CO_Multiply", "CO_Add", "CO_Subtract",
               "CO_AlphaBlend_With_Mask", "CO_Add_With_Mask_Modulation", "CO_Use_Color_From_Mask"]
ALPHA_OPS = ["AO_Use_Mask", "AO_Multiply", "AO_Add", "AO_Use_Alpha_From_Material1", "AO_Use_Alpha_From_Material2"]
TEXTURE_FLAGS = ("bAlphaTexture", "bMasked", "bTwoSided")


def build_utx(textures, materials=()):
    """textures:  list of (name, dds_bytes) or (name, dds_bytes, {flag: bool}) - flags from TEXTURE_FLAGS
    materials: list of {"class": "Shader"|"Combiner", "name": str,
                        "props": [(prop, kind, value)]}   kind: "obj" (a texture/material name in this
                        package, or None), "byte" (int), "bool"
    Returns .utx bytes. Raises DDSError for bad .dds input."""
    # backwards compatible: (name, diffuse, selfillum, mask) shader tuples
    materials = [m if isinstance(m, dict) else
                 {"class": "Shader", "name": m[0], "props": [("Diffuse", "obj", m[1]), ("SelfIllumination", "obj", m[2]),
                                                               ("SelfIlluminationMask", "obj", m[3])]}
                 for m in materials]
    names, idx = [], {}

    def nm(s, flags=NAME_FLAGS_OBJ):
        k = s.lower()
        if k not in idx:
            idx[k] = len(names)
            names.append((s, flags))
        return idx[k]

    nm("None", NAME_FLAGS_SPECIAL)
    for p in ("InternalTime", "Format", "UBits", "VBits", "USize", "VSize", "UClamp", "VClamp") + TEXTURE_FLAGS:
        nm(p)
    for m in materials:
        for p, _, _ in m["props"]:
            nm(p)
    # references to Killing Floor objects: {"pkg", "group", "name", "cls", "clspkg"} -> import chain
    ext = []
    for m in materials:
        for p, kind, v in m["props"]:
            if kind == "obj" and isinstance(v, dict) and v not in ext:
                ext.append(v)
    for e in ext:
        for s in (e["pkg"], e.get("group"), e["name"]):
            if s:
                nm(s)
        nm(e["cls"], NAME_FLAGS_CORE); nm(e["clspkg"], NAME_FLAGS_CORE)
    classes = ["Texture"] + sorted({m["class"] for m in materials})
    for s in ("Core", "Engine") + tuple(classes):
        nm(s, NAME_FLAGS_CORE)
    nm("Package", NAME_FLAGS_SPECIAL)
    nm("Class", NAME_FLAGS_SPECIAL)

    imports = [("Core", "Package", 0, "Engine")] + [("Core", "Class", -1, c) for c in classes]
    cls_ref = {c: -(i + 2) for i, c in enumerate(classes)}
    ext_ref = []
    for e in ext:
        imports.append(("Core", "Package", 0, e["pkg"]))
        outer = -len(imports)
        if e.get("group"):
            imports.append(("Core", "Package", outer, e["group"]))
            outer = -len(imports)
        imports.append((e["clspkg"], e["cls"], outer, e["name"]))
        ext_ref.append((e, -len(imports)))

    exp_index = {}
    exports = []
    for t in textures:
        n, d = t[0], t[1]
        flags = t[2] if len(t) > 2 and t[2] else {}
        exports.append(("Texture", n, (read_dds(d, n), flags)))
        exp_index[n.lower()] = len(exports)
    for m in materials:                                   # names first, so materials can point at each other
        exp_index[m["name"].lower()] = len(exports) + 1 + materials.index(m)
    for m in materials:
        for p, kind, v in m["props"]:
            if kind == "obj" and v and not isinstance(v, dict) and v.lower() not in exp_index:
                raise DDSError("%s %s needs %s, which is not in the package" % (m["class"], m["name"], v))
        exports.append((m["class"], m["name"], m["props"]))
    seen = set()
    for _, n, _ in exports:
        if n.lower() in seen:
            raise DDSError("two objects are both named %s" % n)
        seen.add(n.lower())
        nm(n)

    def prop(name, typ, payload, index=0, bool_value=False):
        if typ == 3:                       # bool: value in the array bit, explicit size byte 0 (as UnrealEd writes it)
            return compact(idx[name.lower()]) + bytes([0x53 | (0x80 if bool_value else 0), 0])
        size = len(payload)
        si = {1: 0, 2: 1, 4: 2, 12: 3, 16: 4}.get(size)
        extra = b""
        if si is None:
            si, extra = 5, bytes([size])
        info = typ | (si << 4) | (0x80 if index else 0)
        return compact(idx[name.lower()]) + bytes([info]) + extra + (bytes([index]) if index else b"") + payload

    out = bytearray(64)
    name_off = len(out)
    for s, flags in names:
        raw = s.encode("latin-1") + b"\0"
        out += compact(len(raw)) + raw + struct.pack("<I", flags)

    stamp = struct.pack("<d", time.perf_counter())       # editor's InternalTime (any value)
    serial = []
    for kind, n, payload in exports:
        start = len(out)
        body = bytearray()
        if kind == "Texture":
            dds, flags = payload
            w, h = dds["width"], dds["height"]
            body += prop("InternalTime", 2, stamp[:4]) + prop("InternalTime", 2, stamp[4:], 1)
            for f in TEXTURE_FLAGS:
                if flags.get(f):
                    body += prop(f, 3, b"", bool_value=True)
            body += prop("Format", 1, bytes([TEXF[dds["fourcc"]]]))
            body += prop("UBits", 1, bytes([_bits(w)])) + prop("VBits", 1, bytes([_bits(h)]))
            for p, v in (("USize", w), ("VSize", h), ("UClamp", w), ("VClamp", h)):
                body += prop(p, 2, struct.pack("<i", v))
            body += compact(idx["none"])
            body += compact(len(dds["mips"]))
            for data, mw, mh in dds["mips"]:
                cnt = compact(len(data))
                end_pos = start + len(body) + 4 + len(cnt) + len(data)
                body += struct.pack("<i", end_pos) + cnt + data
                body += struct.pack("<ii", mw, mh) + bytes([_bits(mw), _bits(mh)])
        else:
            for p, k, v in payload:
                if k == "obj":
                    if isinstance(v, dict):
                        body += prop(p, 5, compact(next(r for e, r in ext_ref if e == v)))
                    elif v:
                        body += prop(p, 5, compact(exp_index[v.lower()]))
                elif k == "byte":
                    if v:
                        body += prop(p, 1, bytes([int(v)]))
                elif k == "bool":
                    if v:
                        body += prop(p, 3, b"", bool_value=True)
            body += compact(idx["none"])
        out += body
        serial.append((start, len(body)))

    import_off = len(out)
    for cpkg, ccls, outer, n in imports:
        out += compact(idx[cpkg.lower()]) + compact(idx[ccls.lower()])
        out += struct.pack("<i", outer) + compact(idx[n.lower()])

    export_off = len(out)
    for (kind, n, _), (off, size) in zip(exports, serial):
        out += compact(cls_ref[kind]) + compact(0) + struct.pack("<i", 0) + compact(idx[n.lower()])
        out += struct.pack("<I", OBJ_FLAGS) + compact(size) + compact(off)

    header = struct.pack("<IHHI", PKG_TAG + 1, PKG_VERSION, PKG_LICENSEE, 1)
    header += struct.pack("<6i", len(names), name_off, len(exports), export_off, len(imports), import_off)
    header += uuid.uuid4().bytes + struct.pack("<iii", 1, len(exports), len(names))
    out[0:64] = header
    return bytes(out)


def _complete_mips(fourcc, width, height, mips):
    """The mips up to the first one whose data is not the size its dimensions need (some packages
    store an empty last mip; a header that counts it makes the .dds unreadable)."""
    block = 8 if fourcc == "DXT1" else 16
    out, w, h = [], width, height
    for m in mips:
        if len(m) != max(1, (w + 3) // 4) * max(1, (h + 3) // 4) * block:
            break
        out.append(m)
        w, h = max(1, w // 2), max(1, h // 2)
    return out or mips[:1]


def dds_bytes(fourcc, width, height, mips):
    """Mip data (list of bytes) as a legacy .dds, in memory."""
    mips = _complete_mips(fourcc, width, height, mips)
    flags = 0x1 | 0x2 | 0x4 | 0x1000 | 0x80000 | (0x20000 if len(mips) > 1 else 0)
    caps = 0x1000 | ((0x8 | 0x400000) if len(mips) > 1 else 0)
    hdr = struct.pack("<4s7I", b"DDS ", 124, flags, height, width, len(mips[0]), 0, len(mips))
    hdr += bytes(44)
    hdr += struct.pack("<2I4s5I", 32, 0x4, fourcc.encode(), 0, 0, 0, 0, 0)
    hdr += struct.pack("<5I", caps, 0, 0, 0, 0)
    return hdr + b"".join(mips)


def write_dds(path, fourcc, width, height, mips):
    """Write mip data (list of bytes) as a legacy .dds file."""
    mips = _complete_mips(fourcc, width, height, mips)
    flags = 0x1 | 0x2 | 0x4 | 0x1000 | 0x80000 | (0x20000 if len(mips) > 1 else 0)
    caps = 0x1000 | ((0x8 | 0x400000) if len(mips) > 1 else 0)
    hdr = struct.pack("<4s7I", b"DDS ", 124, flags, height, width, len(mips[0]), 0, len(mips))
    hdr += bytes(44)
    hdr += struct.pack("<2I4s5I", 32, 0x4, fourcc.encode(), 0, 0, 0, 0, 0)
    hdr += struct.pack("<5I", caps, 0, 0, 0, 0)
    assert len(hdr) == 128
    with open(path, "wb") as fh:
        fh.write(hdr + b"".join(mips))


# ----------------------------------------------------------------------------
# reading textures back out of a .utx (for portraits in the character menu)
# ----------------------------------------------------------------------------
class _Reader:
    def __init__(self, b, p=0):
        self.b, self.p = b, p

    def u8(self):
        v = self.b[self.p]; self.p += 1; return v

    def i32(self):
        v = struct.unpack_from("<i", self.b, self.p)[0]; self.p += 4; return v

    def ci(self):
        b0 = self.u8(); neg = b0 & 0x80; v = b0 & 0x3F
        if b0 & 0x40:
            sh = 6
            while True:
                b = self.u8(); v |= (b & 0x7F) << sh; sh += 7
                if not b & 0x80:
                    break
        return -v if neg else v


def _package_tables(b):
    r = _Reader(b, 12)
    ncount, noff, ecount, eoff, icount, ioff = [r.i32() for _ in range(6)]
    r.p = noff
    names = []
    for _ in range(ncount):
        l = r.ci(); names.append(b[r.p:r.p + l - 1].decode("latin-1")); r.p += l + 4
    r.p = ioff
    imps = []
    for _ in range(icount):
        cpkg, cls = r.ci(), r.ci(); outer = r.i32(); name = r.ci()
        imps.append((names[cls], names[name]))
    r.p = eoff
    exps = []
    for _ in range(ecount):
        cls, sup = r.ci(), r.ci(); outer = r.i32(); name = r.ci(); r.i32(); size = r.ci()
        off = r.ci() if size > 0 else 0
        cname = imps[-cls - 1][1] if cls < 0 else ("Class" if cls == 0 else names[exps[cls - 1][1]] if False else "?")
        exps.append((cname, names[name], size, off))
    return names, exps


def list_textures(path):
    """Names of Texture objects in a .utx."""
    b = open(path, "rb").read()
    _, exps = _package_tables(b)
    return [n for c, n, s, o in exps if c == "Texture" and s]


_TYPES = {1: 1, 2: 4, 4: 4, 5: None, 6: None, 13: None}


def _skip_props(b, p, names):
    r = _Reader(b, p)
    props = {}
    while True:
        n = names[r.ci()]
        if n == "None":
            return props, r.p
        info = r.u8(); t = info & 0xF; si = (info >> 4) & 7; arr = info & 0x80
        if t == 10:
            r.ci()
        size = {0: 1, 1: 2, 2: 4, 3: 12, 4: 16}.get(si)
        if si == 5: size = r.u8()
        elif si == 6: size = struct.unpack_from("<H", b, r.p)[0]; r.p += 2
        elif si == 7: size = r.i32()
        if arr and t != 3:
            x = r.u8()
            if x & 0x80:
                r.p += 1 if (x & 0xC0) == 0x80 else 3
        raw = b[r.p:r.p + size]; r.p += size
        if t == 1:
            props[n] = raw[0]
        elif t == 2:
            props[n] = struct.unpack("<i", raw)[0]


def extract_texture_dds(path, tex_name):
    """Rebuild a .dds (DXT1/3/5) for one texture of a .utx; None if not found/unsupported."""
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
    n = r.ci()
    mips, size = [], None
    for _ in range(n):
        r.i32(); l = r.ci(); data = b[r.p:r.p + l]; r.p += l
        w, h = r.i32(), r.i32(); r.p += 2
        size = size or (w, h)
        mips.append(data)
    return dds_bytes(fourcc, size[0], size[1], mips)


def package_imports(path):
    """[(class, outer, name)] of a package's import table (outer < 0 = another import)."""
    b = open(path, "rb").read()
    r = _Reader(b, 12)
    ncount, noff, ecount, eoff, icount, ioff = [r.i32() for _ in range(6)]
    r.p = noff
    names = []
    for _ in range(ncount):
        l = r.ci(); names.append(b[r.p:r.p + l - 1].decode("latin-1")); r.p += l + 4
    r.p = ioff
    out = []
    for _ in range(icount):
        r.ci(); cls = r.ci(); outer = r.i32(); name = r.ci()
        out.append((names[cls], outer, names[name]))
    return out


MATERIAL_CLASSES = {"Shader", "Texture", "Combiner", "FinalBlend", "TexModifier", "TexPanner", "TexScaler",
                    "TexRotator", "TexOscillator", "TexEnvMap", "Modifier", "ColorModifier", "OpacityModifier"}


def mesh_materials(ukx_path):
    """Materials a mesh package links to: [(class, name, texture_package)]."""
    imps = package_imports(ukx_path)

    def top(i):
        while i < 0 and imps[-i - 1][1] < 0:
            i = imps[-i - 1][1]
        return imps[-i - 1][2] if i < 0 else None
    out = []
    for cls, outer, name in imps:
        if cls in MATERIAL_CLASSES and outer < 0:
            out.append((cls, name, top(outer)))
    # materials the mesh package carries itself (some mods keep their textures in the .ukx)
    own = os.path.splitext(os.path.basename(ukx_path))[0]
    names, exps = _package_tables(open(ukx_path, "rb").read())
    for cname, name, size, off in exps:
        if cname in MATERIAL_CLASSES:
            out.append((cname, name, own))
    return out


def object_refs(path, obj_name):
    """{property: referenced object name} for one export (e.g. a Shader's Diffuse)."""
    b = open(path, "rb").read()
    r = _Reader(b, 12)
    ncount, noff, ecount, eoff, icount, ioff = [r.i32() for _ in range(6)]
    names, exps = _package_tables(b)
    hit = next((e for e in exps if e[1].lower() == obj_name.lower() and e[2]), None)
    if not hit:
        return {}
    imps = package_imports(path)
    rr = _Reader(b, hit[3])
    out = {}
    while True:
        n = names[rr.ci()]
        if n == "None":
            return out
        info = rr.u8(); t = info & 0xF; si = (info >> 4) & 7; arr = info & 0x80
        if t == 10:
            rr.ci()
        size = {0: 1, 1: 2, 2: 4, 3: 12, 4: 16}.get(si)
        if si == 5: size = rr.u8()
        elif si == 6: size = struct.unpack_from("<H", b, rr.p)[0]; rr.p += 2
        elif si == 7: size = rr.i32()
        if arr and t != 3:
            x = rr.u8()
            if x & 0x80:
                rr.p += 1 if (x & 0xC0) == 0x80 else 3
        start = rr.p
        if t == 5:
            v = _Reader(b, start).ci()
            if v > 0:
                out[n] = exps[v - 1][1]
            elif v < 0:
                out[n] = imps[-v - 1][2]
        rr.p = start + size


def object_props(path, obj_name, data=None):
    """{property: value} of one export. Object refs become 'Pkg.Name' (this package's own
    objects use its file name), bytes/ints/bools stay numbers. Returns (class, props) or (None, {})."""
    b = data if data is not None else open(path, "rb").read()
    names, exps = _package_tables(b)
    hit = next((e for e in exps if e[1].lower() == obj_name.lower() and e[2]), None)
    if not hit:
        return None, {}
    imps = package_imports(path)
    own = os.path.splitext(os.path.basename(path))[0]

    def top(i):
        while imps[i][1] < 0:
            i = -imps[i][1] - 1
        return imps[i][2]

    rr = _Reader(b, hit[3])
    out = {}
    while True:
        n = names[rr.ci()]
        if n == "None":
            return hit[0], out
        info = rr.u8(); t = info & 0xF; si = (info >> 4) & 7; arr = info & 0x80
        if t == 10:
            rr.ci()
        size = {0: 1, 1: 2, 2: 4, 3: 12, 4: 16}.get(si)
        if si == 5: size = rr.u8()
        elif si == 6: size = struct.unpack_from("<H", b, rr.p)[0]; rr.p += 2
        elif si == 7: size = rr.i32()
        if arr and t != 3:
            x = rr.u8()
            if x & 0x80:
                rr.p += 1 if (x & 0xC0) == 0x80 else 3
        start = rr.p
        if t == 3:
            out[n] = bool(arr)
        elif t == 5:
            v = _Reader(b, start).ci()
            if v > 0:
                out[n] = own + "." + exps[v - 1][1]
            elif v < 0:
                pkg = top(-v - 1) if imps[-v - 1][1] < 0 else own
                out[n] = pkg + "." + imps[-v - 1][2]
            else:
                out[n] = None
        elif t == 1:
            out[n] = b[start]
        elif t == 2:
            out[n] = struct.unpack_from("<i", b, start)[0]
        rr.p = start + size

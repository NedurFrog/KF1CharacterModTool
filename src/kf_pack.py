"""
kf_pack.py - character packs: several characters in one <Pack>_A.ukx and one <Pack>_T.utx.

Texture pack (.utx): PATCHED, never rebuilt. Each character's objects live in a group named after it
(BACharacterPack01_T.AsagiMutsuki.AsagiMutsuki_Shader); the .u scripts and .upl lines point at those
full paths, so every other character's objects are copied byte for byte (only their file offsets
and, when objects before them were removed, their export numbers are moved). The edited
character's group is replaced, a new character's group is added, a deleted one's is removed.

Mesh pack (.ukx): rebuilt by UCC from every mesh in it - the others read out of the pack exactly
(points, wedges, faces, influences, bones) with their own scale, origin and materials - plus the
edited / new one. Both files are backed up first and put back if anything fails or the result
does not check out.
"""
import os
import shutil
import struct
import time

import kf_charmod as cm
import kf_guid
import kf_paths
from ue2pkg import load as load_pkg, R


class PackError(Exception):
    pass


def compact(v):
    out = bytearray(); neg = v < 0; v = abs(v)
    b0 = (0x80 if neg else 0) | (v & 0x3F); v >>= 6
    if v:
        b0 |= 0x40
    out.append(b0)
    while v:
        b = v & 0x7F; v >>= 7
        if v:
            b |= 0x80
        out.append(b)
    return bytes(out)


# ----------------------------------------------------------------------------
# a package in memory
# ----------------------------------------------------------------------------
class Pkg:
    def __init__(self, path=None, data=None):
        if data is not None:
            tmp = path
            b = data
            import tempfile
            fd, tmp = tempfile.mkstemp(); os.close(fd)
            try:
                open(tmp, "wb").write(b)
                b, h, names, imps, exps = load_pkg(tmp)
            finally:
                os.remove(tmp)
        else:
            b, h, names, imps, exps = load_pkg(path)
        self.b, self.h = b, h
        self.names = [list(n) for n in names]                # [str, flags]
        self.imports = imps                                   # dict cpkg, cls, outer, name
        self.exports = exps                                   # dict cls, sup, outer, name, flags, size, off
        for e in exps:
            e["data"] = b[e["off"]:e["off"] + e["size"]] if e["size"] else b""
            e["new"] = False

    # names
    def name(self, i):
        return self.names[i][0]

    def name_index(self, s, flags=0x70010):
        for i, (n, _) in enumerate(self.names):
            if n.lower() == s.lower():
                return i
        self.names.append([s, flags])
        return len(self.names) - 1

    # object references: >0 export (1-based), <0 import
    def obj_name(self, ref):
        if ref > 0:
            return self.name(self.exports[ref - 1]["name"])
        if ref < 0:
            return self.name(self.imports[-ref - 1]["name"])
        return None

    def path(self, ref):
        parts = []
        while ref:
            if ref > 0:
                e = self.exports[ref - 1]; parts.append(self.name(e["name"])); ref = e["outer"]
            else:
                e = self.imports[-ref - 1]; parts.append(self.name(e["name"])); ref = e["outer"]
        return ".".join(reversed(parts))

    def class_name(self, e):
        c = e["cls"]
        return "Class" if c == 0 else self.obj_name(c)


# ----------------------------------------------------------------------------
# object data: re-encoded with new name / object numbers and file position
# ----------------------------------------------------------------------------
FIXED = {0: 1, 1: 2, 2: 4, 3: 12, 4: 16}


def _size_bytes(n):
    for si, s in FIXED.items():
        if s == n:
            return si, b""
    if n < 256:
        return 5, bytes([n])
    if n < 65536:
        return 6, struct.pack("<H", n)
    return 7, struct.pack("<i", n)


def reencode(src_pkg, data, new_off, name_map, obj_map, is_texture):
    """One object's bytes for its new place: tag names, Name values and object references renumbered;
    a texture's mip offsets (absolute file positions) moved to new_off."""
    r = R(data)
    out = bytearray()
    none = None
    while True:
        n = r.ci()
        out += compact(name_map(n))
        if src_pkg.name(n) == "None":
            break
        info = r.u8(); t = info & 0xF; si = (info >> 4) & 7; arr = info & 0x80
        struct_name = None
        if t == 10:
            struct_name = r.ci()
        if si in FIXED:
            size = FIXED[si]
        elif si == 5:
            size = r.u8()
        elif si == 6:
            size = r.u16()
        else:
            size = r.i32()
        idx_raw = b""
        if arr and t != 3:
            b0 = r.u8()
            if b0 < 0x80:
                idx_raw = bytes([b0])
            elif (b0 & 0xC0) == 0x80:
                idx_raw = bytes([b0, r.u8()])
            else:
                idx_raw = bytes([b0]) + r.bytes(3)
        value = r.bytes(size) if t != 3 else r.bytes(size)
        if t in (5, 8):                                      # object / class reference
            v = R(value).ci()
            value = compact(obj_map(v))
        elif t == 6:                                         # a Name
            v = R(value).ci()
            value = compact(name_map(v))
        elif t in (9, 10, 14, 15):
            # arrays / structs / maps may hold names or references inside: only safe unchanged
            probe = (value, struct_name)
            if not _identity(name_map, obj_map):
                raise PackError("an object uses a property type (%d) this tool cannot move safely" % t)
            del probe
        if t == 3:                                           # bool: size field kept as written
            out += bytes([info])
            if si == 5:
                out += bytes([size])
            elif si == 6:
                out += struct.pack("<H", size)
            elif si == 7:
                out += struct.pack("<i", size)
            out += value
            continue
        nsi, extra = _size_bytes(len(value))
        out += bytes([t | (nsi << 4) | (arr if t != 3 else 0)])
        if struct_name is not None:
            out += compact(name_map(struct_name))
        out += extra + idx_raw + value
    if is_texture:                                           # mips: lazy arrays with absolute end offsets
        count = r.ci()
        out += compact(count)
        for _ in range(count):
            r.i32()
            ln = r.ci(); mip = r.bytes(ln)
            cnt = compact(ln)
            out += struct.pack("<i", new_off + len(out) + 4 + len(cnt) + ln) + cnt + mip
            out += r.bytes(10)                               # USize, VSize, UBits, VBits
    out += data[r.p:]                                        # anything after: unchanged
    return bytes(out)


def _identity(name_map, obj_map):
    return getattr(name_map, "identity", False) and getattr(obj_map, "identity", False)


def write_pkg(pkg, path=None):
    """Header | names | object data | imports | exports. Kept objects' references are moved by
    pkg.remap (old export number -> new); new objects carry their own maps."""
    h = pkg.h
    for e in pkg.exports:               # dry run first: new objects add their names / imports now,
        if "reencode" in e:             # before the name table is written
            e["reencode"](0)
    hdr = bytearray(pkg.b[:h["hdr_end"]])
    out = bytearray(hdr)
    noff = len(out)
    for s, fl in pkg.names:
        raw = s.encode("latin-1") + b"\0"
        out += compact(len(raw)) + raw + struct.pack("<I", fl)
    for e in pkg.exports:
        if not e["size"] and not e["data"]:
            e["off"] = 0
            continue
        start = len(out)
        data = e["reencode"](start) if "reencode" in e else e["data"]
        out += data
        e["off"], e["size"] = start, len(data)
    ioff = len(out)
    for i in pkg.imports:
        out += compact(i["cpkg"]) + compact(i["cls"]) + struct.pack("<i", i["outer"]) + compact(i["name"])
    eoff = len(out)
    for e in pkg.exports:
        out += compact(e["cls"]) + compact(e["sup"]) + struct.pack("<i", e["outer"]) + compact(e["name"])
        out += struct.pack("<I", e["flags"]) + compact(e["size"]) + (compact(e["off"]) if e["size"] else b"")
    struct.pack_into("<6i", out, 12, len(pkg.names), noff, len(pkg.exports), eoff, len(pkg.imports), ioff)
    gc = struct.unpack_from("<i", out, 52)[0]
    if gc >= 1:
        struct.pack_into("<ii", out, 56 + 8 * (gc - 1), len(pkg.exports), len(pkg.names))
    if path:
        open(path, "wb").write(out)
    return bytes(out)


# ----------------------------------------------------------------------------
# texture pack: replace / add / remove one character's group
# ----------------------------------------------------------------------------
def objects_covered(old_path, new):
    """True when every object (class + full path) of `new` (bytes or a path) is already in the
    package at old_path: same characters, same textures, nothing added or renamed."""
    def objs(pk):
        return {(pk.class_name(e).lower(), pk.path(k).lower()) for k, e in enumerate(pk.exports, 1)}
    new_pk = Pkg(data=new) if isinstance(new, (bytes, bytearray)) else Pkg(new)
    return objs(new_pk) <= objs(Pkg(old_path))


def choose_guid(old_path, new, log):
    """The GUID a saved package gets. An update that adds no character and no texture and renames
    nothing keeps the GUID it had (players who have the old file stay compatible, and it is
    checked); anything else gets a fresh one. None when there is no old file to keep."""
    old = kf_guid.read_guid(old_path) if os.path.isfile(old_path) else None
    if old is None:
        return None
    try:
        keep = objects_covered(old_path, new)
    except Exception:  # noqa: BLE001
        keep = True
    if keep:
        log("  %s: GUID kept (%s)" % (os.path.basename(old_path), old.hex().upper()))
        return old
    log("  %s: something was added or renamed - it gets a new GUID" % os.path.basename(old_path))
    return os.urandom(16)


def group_members(pkg, group):
    """(group export number or None, [export numbers inside it])."""
    gi = next((k + 1 for k, e in enumerate(pkg.exports)
               if e["outer"] == 0 and pkg.name(e["name"]).lower() == group.lower() and pkg.class_name(e) == "Package"), None)
    if not gi:
        return None, []
    inside, todo = [], [gi]
    while todo:
        o = todo.pop()
        for k, e in enumerate(pkg.exports):
            if e["outer"] == o:
                inside.append(k + 1); todo.append(k + 1)
    return gi, inside


def _texture_like(pkg, e):
    return pkg.class_name(e) == "Texture"


def patch_utx(src_path, group, new_utx=None, dst_path=None):
    """new_utx: bytes of a package holding the character's new objects (flat names), or None to
    remove the group. Returns the new package bytes."""
    pkg = Pkg(src_path)
    gi, inside = group_members(pkg, group)
    remove = set(inside)
    if new_utx is None:
        if not gi:
            raise PackError("%s is not in the texture pack" % group)
        remove.add(gi)
    old_exports = pkg.exports
    keep = [k + 1 for k in range(len(old_exports)) if k + 1 not in remove]
    new_no = {old: i + 1 for i, old in enumerate(keep)}
    # kept objects must not point at removed ones
    for old in keep:
        e = old_exports[old - 1]
        if e["outer"] in remove:
            raise PackError("an object outside %s lives inside it" % group)

    ident = lambda v: v
    ident.identity = True

    def keep_obj(v):
        if v > 0:
            if v in remove:
                raise PackError("another character's object uses %s's %s" % (group, pkg.obj_name(v)))
            return new_no[v]
        return v
    keep_obj.identity = not remove or all(new_no[k] == k for k in keep)

    exports = []
    for old in keep:
        e = dict(old_exports[old - 1])
        e["outer"] = keep_obj(e["outer"]) if e["outer"] else 0
        e["sup"] = keep_obj(e["sup"]) if e["sup"] > 0 else e["sup"]
        if e["size"]:
            tex = _texture_like(pkg, old_exports[old - 1])
            e["reencode"] = (lambda d, t: (lambda off: reencode(pkg, d, off, ident, keep_obj, t)))(e["data"], tex)
        exports.append(e)
    pkg.exports = exports

    if new_utx is not None:
        _add_group(pkg, group, new_utx, new_no[gi] if gi else None, os.path.splitext(os.path.basename(src_path))[0])
    return write_pkg(pkg, dst_path)


def patch_utx_many(path, items):
    """Adds several new groups [(group, new_utx bytes)] to the texture package at `path`, written once at the end."""
    pkg = Pkg(path)
    if pkg.exports:
        raise PackError("%s is not empty" % os.path.basename(path))
    for group, new_utx in items:
        _add_group(pkg, group, new_utx, None)
    write_pkg(pkg, path)


def _add_group(pkg, group, new_utx, gnum, own_pkg=None):
    """The objects of `new_utx` go into `group` of the loaded package (gnum: its export number, None = a new group).
    own_pkg: this package's name - what `new_utx` takes from it is already here, in another group."""
    src = Pkg(data=new_utx)
    # the group itself
    if gnum is None:
        pkg_cls = _import(pkg, "Core", "Class", 0, "Package")
        flags = next((e["flags"] for e in pkg.exports if pkg.class_name(e) == "Package"), 0x70004)
        pkg.exports.append({"cls": pkg_cls, "sup": 0, "outer": 0, "name": pkg.name_index(group), "flags": flags,
                            "size": 1, "data": compact(pkg.name_index("None")), "off": 0})
        gnum = len(pkg.exports)
    nmap = {}

    def name_map(i):
        if i not in nmap:
            nmap[i] = pkg.name_index(src.name(i), src.names[i][1])
        return nmap[i]

    imap = {}

    def import_map(i):               # src import (negative) -> pkg import (negative)
        if i in imap:
            return imap[i]
        im = src.imports[-i - 1]
        top, _, rest = src.path(i).partition(".")
        if rest and own_pkg and top.lower() == own_pkg.lower():
            hit = next((k for k in range(1, len(pkg.exports) + 1) if pkg.path(k).lower() == rest.lower()), None)
            if not hit:
                raise PackError("%s is not in the texture pack" % rest)
            imap[i] = hit
            return hit
        outer = import_map(im["outer"]) if im["outer"] < 0 else 0
        r = _import(pkg, src.name(im["cpkg"]), src.name(im["cls"]), outer, src.name(im["name"]))
        imap[i] = r
        return r
    first = len(pkg.exports) + 1
    src_order = [k + 1 for k, e in enumerate(src.exports) if src.class_name(e) != "Package"]
    emap = {old: first + n for n, old in enumerate(src_order)}

    def obj_map(v):
        if v > 0:
            return emap[v]
        if v < 0:
            return import_map(v)
        return 0
    taken = {pkg.name(e["name"]).lower() for e in pkg.exports if e["outer"] == gnum}
    for old in src_order:
        e = src.exports[old - 1]
        nm = src.name(e["name"])
        if nm.lower() in taken:
            raise PackError("%s is already in %s" % (nm, group))
        ne = {"cls": obj_map(e["cls"]), "sup": 0, "outer": gnum, "name": name_map(e["name"]), "flags": e["flags"],
              "size": e["size"], "data": e["data"], "off": 0}
        if e["size"]:
            tex = src.class_name(e) == "Texture"
            ne["reencode"] = (lambda d, t: (lambda off: reencode(src, d, off, name_map, obj_map, t)))(e["data"], tex)
        pkg.exports.append(ne)


def replace_textures(utx, tex_pkg):
    """The .utx bytes with every reimported / overwritten texture of it given its new picture, whichever character's
    group it is in (same object, name and flags). None when there is nothing to replace."""
    import kf_vfs
    from kf_utx import build_utx, TEXTURE_FLAGS
    want = {p[len(kf_vfs.GAME):].split(".", 1)[1].lower(): p for p in kf_vfs.texture_overrides()
            if p.lower().startswith("%s%s." % (kf_vfs.GAME, tex_pkg.lower()))}
    if not want:
        return None
    pkg = Pkg(utx)
    hits = {n: want[pkg.path(n).lower()] for n, e in enumerate(pkg.exports, 1)
            if pkg.class_name(e) == "Texture" and pkg.path(n).lower() in want}
    if not hits:
        return None
    ident = lambda v: v
    ident.identity = True
    for n, e in enumerate(pkg.exports, 1):
        if e["size"]:
            e["reencode"] = (lambda d, t: (lambda off: reencode(pkg, d, off, ident, ident, t)))(e["data"], _texture_like(pkg, e))
    for n, path in hits.items():
        e = pkg.exports[n - 1]
        name = pkg.name(e["name"])
        props = _split_props(pkg, e["data"])[0]
        flags = {f: True for f, _raw in props if f in TEXTURE_FLAGS}
        src = Pkg(data=build_utx([(name, kf_vfs.read_bytes(path), flags)]))
        obj = next(x for x in src.exports if src.class_name(x) == "Texture")
        nmap = lambda i: pkg.name_index(src.name(i), src.names[i][1])
        omap = lambda v: 0 if not v else _import(pkg, "Core", "Class", _import(pkg, "Core", "Package", 0, "Engine"), src.obj_name(v))
        data = reencode(src, obj["data"], 0, nmap, omap, True)
        e["data"], e["size"] = data, obj["size"]
        e["reencode"] = (lambda d: (lambda off: reencode(pkg, d, off, ident, ident, True)))(data)
    return write_pkg(pkg, None)


def _package_export(pkg, name):
    """Export number of a top-level group (found or added)."""
    for k, e in enumerate(pkg.exports, 1):
        if e["outer"] == 0 and pkg.class_name(e) == "Package" and pkg.name(e["name"]).lower() == name.lower():
            return k
    flags = next((e["flags"] for e in pkg.exports if pkg.class_name(e) == "Package"), 0x70004)
    pkg.exports.append({"cls": _import(pkg, "Core", "Class", 0, "Package"), "sup": 0, "outer": 0, "name": pkg.name_index(name),
                        "flags": flags, "size": 1, "data": compact(pkg.name_index("None")), "off": 0})
    return len(pkg.exports)


def arrange_utx(path, moves, drops=()):
    """The texture package with objects in other groups / under other names. moves: {path inside the package (lower case):
    (group, "" = none; name)};
    drops: paths (lower case) that leave it. The pictures stay as they are. Returns the bytes."""
    pkg = Pkg(path)
    at = {pkg.path(k).lower(): k for k in range(1, len(pkg.exports) + 1)}
    remove = {at[d] for d in drops if d in at}
    left = set()
    for p, (group, name) in moves.items():
        e = pkg.exports[at[p] - 1]
        if pkg.name(e["name"]) != name:
            e["name"] = pkg.name_index(name)
        if e["outer"] > 0:
            left.add(e["outer"])
        e["outer"] = _package_export(pkg, group) if group else 0
    left |= {pkg.exports[k - 1]["outer"] for k in remove if pkg.exports[k - 1]["outer"] > 0}
    for g in left:                                        # a group nothing is left in goes too
        if pkg.exports[g - 1]["outer"] == 0 and not any(e["outer"] == g for k, e in enumerate(pkg.exports, 1) if k not in remove):
            remove.add(g)
    seen = set()
    for k in range(1, len(pkg.exports) + 1):
        low = pkg.path(k).lower()
        if k not in remove:
            if low in seen:
                raise PackError("%s is there already" % pkg.path(k))
            seen.add(low)
    new_no, n = {}, 0
    for k in range(1, len(pkg.exports) + 1):
        if k not in remove:
            n += 1
            new_no[k] = n
    ident = lambda v: v
    ident.identity = True

    def keep_obj(v):
        if v > 0:
            if v not in new_no:
                raise PackError("%s is still used by another object" % pkg.obj_name(v))
            return new_no[v]
        return v
    keep_obj.identity = not remove
    out = []
    olds = pkg.exports
    for k, old in enumerate(olds, 1):
        if k in remove:
            continue
        e = dict(old, outer=keep_obj(old["outer"]), sup=keep_obj(old["sup"]))
        if e["size"]:
            e["reencode"] = (lambda d, t: (lambda off: reencode(pkg, d, off, ident, keep_obj, t)))(old["data"], _texture_like(pkg, old))
        out.append(e)
    # keep_obj names objects by their old numbers: the messages above need the old list, the writer the new one
    pkg.exports = out
    return write_pkg(pkg, None)


def arrange_imports(path, tex_pkg, moves):
    """A mesh (or other) package that takes textures out of `tex_pkg` finds the moved ones in their new group.
    moves as in arrange_utx. Returns True when the file changed (it gets a new GUID)."""
    pkg = Pkg(path)
    low, hits = tex_pkg.lower() + ".", []
    for k, im in enumerate(pkg.imports):
        p = pkg.path(-(k + 1)).lower()
        if p.startswith(low) and p[len(low):] in moves and pkg.name(im["cls"]) != "Package":
            hits.append((k, moves[p[len(low):]]))
    if not hits:
        return False
    root = _import(pkg, "Core", "Package", 0, tex_pkg)
    for k, (group, name) in hits:
        pkg.imports[k]["name"] = pkg.name_index(name)
        pkg.imports[k]["outer"] = _import(pkg, "Core", "Package", root, group) if group else root
    # a group nothing is taken from any more may be gone from the package: its entry must not ask for it
    used = {im["outer"] for im in pkg.imports}
    for k, im in enumerate(pkg.imports):
        if im["outer"] == root and pkg.name(im["cls"]) == "Package" and -(k + 1) not in used:
            im["outer"], im["name"] = 0, pkg.imports[-root - 1]["name"]
    tmp = path + ".tmp"
    try:
        _write_appended(pkg, tmp)
        with open(tmp, "rb") as fh:
            data = kf_guid.with_guid(fh.read(), os.urandom(16))
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return True


def set_texture_flags(utx, flags):
    """{path inside the package (lower case): {flag: bool}}: the texture options of textures outside a character's own
    group. Returns the bytes, or None when they are like that already."""
    from kf_utx import TEXTURE_FLAGS, object_props
    pkg, changed = Pkg(utx), False
    ident = lambda v: v
    ident.identity = True
    for k, e in enumerate(pkg.exports, 1):
        tex = _texture_like(pkg, e)
        want = flags.get(pkg.path(k).lower()) if tex else None
        if want is not None:
            now = object_props(utx, pkg.name(e["name"]))[1]
            if any(bool(now.get(f)) != bool(want.get(f)) for f in TEXTURE_FLAGS):
                props, tail = _split_props(pkg, e["data"])
                data = b"".join(raw for n, raw in props if n not in TEXTURE_FLAGS)
                data += b"".join(_tag(pkg, f, "bool", 1) for f in TEXTURE_FLAGS if want.get(f))
                e["data"] = data + compact(pkg.name_index("None")) + tail
                changed = True
        if e["size"]:
            e["reencode"] = (lambda d, t: (lambda off: reencode(pkg, d, off, ident, ident, t)))(e["data"], tex)
    return write_pkg(pkg, None) if changed else None


def _import(pkg, cpkg, cls, outer, name):
    """Import number for Core.Class/Engine.Shader... (found or added)."""
    for k, im in enumerate(pkg.imports):
        if (pkg.name(im["cpkg"]).lower() == cpkg.lower() and pkg.name(im["cls"]).lower() == cls.lower()
                and im["outer"] == outer and pkg.name(im["name"]).lower() == name.lower()):
            return -(k + 1)
    if cls == "Class" and outer == 0:                      # a class lives in its package: Engine.Shader
        owner = "Core" if name in ("Package", "Class") else "Engine"
        outer = _import(pkg, "Core", "Package", 0, owner)
    pkg.imports.append({"cpkg": pkg.name_index(cpkg, 0x7001F), "cls": pkg.name_index(cls, 0x7001F),
                        "outer": outer, "name": pkg.name_index(name)})
    return -len(pkg.imports)


# ----------------------------------------------------------------------------
# checks
# ----------------------------------------------------------------------------
def texture_fingerprints(path, skip_group=None):
    """{full path: sha1 of its bytes, references} for every object except skip_group's."""
    import hashlib
    pkg = Pkg(path)
    out = {}
    gi, inside = group_members(pkg, skip_group) if skip_group else (None, [])
    skip = set(inside) | ({gi} if gi else set())
    for k, e in enumerate(pkg.exports):
        if k + 1 in skip:
            continue
        cls = pkg.class_name(e)
        if cls == "Texture":
            from kf_utx import extract_texture_dds
            dds = extract_texture_dds(path, pkg.name(e["name"]))
            out[pkg.path(k + 1)] = (cls, hashlib.sha1(dds or b"").hexdigest())
        else:
            out[pkg.path(k + 1)] = (cls, _refs(pkg, e))
    return out


def _refs(pkg, e):
    """The object references in an object's tagged properties, as full paths."""
    r = R(e["data"])
    refs = []
    try:
        while True:
            n = r.ci()
            if pkg.name(n) == "None":
                break
            info = r.u8(); t = info & 0xF; si = (info >> 4) & 7; arr = info & 0x80
            if t == 10:
                r.ci()
            size = FIXED.get(si)
            if size is None:
                size = r.u8() if si == 5 else r.u16() if si == 6 else r.i32()
            if arr and t != 3:
                b0 = r.u8()
                if b0 >= 0x80:
                    r.bytes(1 if (b0 & 0xC0) == 0x80 else 3)
            v = r.bytes(size)
            if t in (5, 8):
                refs.append((pkg.name(n), pkg.path(R(v).ci())))
    except Exception:  # noqa: BLE001
        refs.append(("?", "unreadable"))
    return tuple(refs)


def backup(paths, folder):
    os.makedirs(folder, exist_ok=True)
    saved = {}
    for p in paths:
        if os.path.exists(p):
            b = os.path.join(folder, os.path.basename(p))
            shutil.copy2(p, b)
            saved[p] = b
    return saved


def restore(saved):
    for p, b in saved.items():
        shutil.copy2(b, p)


# ----------------------------------------------------------------------------
# saving / deleting one character of a pack
# ----------------------------------------------------------------------------
MATERIAL_CLASSES = {"Shader", "Combiner", "Texture", "FinalBlend", "TexEnvMap", "TexPanner", "TexRotator",
                    "TexScaler", "TexOscillator", "ColorModifier", "ConstantColor", "MaterialSwitch"}


def mesh_material_paths(ukx_path):
    """{material name (lower): full path} of the materials a .ukx's meshes use."""
    pkg = Pkg(ukx_path)
    out = {}
    for k, im in enumerate(pkg.imports):
        if pkg.name(im["cls"]) in MATERIAL_CLASSES:
            out[pkg.name(im["name"]).lower()] = pkg.path(-(k + 1))
    return out


def _pack_character_objects(job, log):
    """The edited / new character's textures and materials (names as they are in the pack),
    and the full material path of each mesh slot."""
    import hashlib
    import kf_vfs
    import kf_charbuild as cb
    from kf_utx import build_utx
    char, tex_pkg = job["character"], job["tex_pkg"]
    textures, materials, by_key, by_hash, taken = [], [], {}, {}, set()
    utx = os.path.join(cm.KF_DIR, "Textures", tex_pkg + ".utx")
    mine, shared, elsewhere = set(), {}, set()
    if os.path.isfile(utx):              # names already in this character's group
        pk = Pkg(utx)
        mine = {pk.obj_name(k).lower() for k in group_members(pk, char)[1]}
        # textures in a group of the user's own (or in none): they stay where they are, for every character that uses them
        from kf_ukxmesh import package_index
        ukx = os.path.join(cm.KF_DIR, "Animations", (job.get("pack_ukx") or "") + ".ukx")
        chars = {char.lower()} | ({e[1].lower() for e in package_index(ukx)[2] if e[0] == "SkeletalMesh"} if os.path.isfile(ukx) else set())
        for k, e in enumerate(pk.exports if job.get("pack_ukx") else [], 1):      # (Pack Into One writes a new package: nothing is there yet)
            full = pk.path(k)
            if not full.lower().startswith(char.lower() + "."):
                elsewhere.add(full.split(".")[-1].lower())
            if pk.class_name(e) == "Texture" and full.count(".") < 2 and ("." not in full or full.split(".")[0].lower() not in chars):
                shared[full.lower()] = full
    made = job.setdefault("_made", {})     # source path -> where it went
    placed_flags = job.setdefault("_flags", {})

    def placed(path):
        head = "kfgame:%s." % tex_pkg.lower()
        if not path or not path.lower().startswith(head):
            return None
        full = shared.get(path[len(head):].lower())
        if not full:
            return None
        group, _, name = full.rpartition(".")
        return {"pkg": tex_pkg, "group": group or None, "name": name, "cls": "Texture", "clspkg": "Engine"}

    def where(t):
        return ".".join(filter(None, (t["pkg"], t["group"], t["name"]))) if isinstance(t, dict) else "%s.%s.%s" % (tex_pkg, char, t)

    def own_name(path):                  # a texture that is already this character's in the pack
        if not path or not path.lower().startswith("kfgame:%s." % tex_pkg.lower()):
            return None
        last = path.split(".")[-1]
        return last if last.lower() in mine else None

    def tex(path, want, flags=None):
        if not path:
            return None
        ref = kf_vfs.game_ref(path)
        if ref:
            return {k: ref[k] for k in ("pkg", "group", "name", "cls", "clspkg")}
        there = placed(path)
        if there:
            if flags is not None:
                placed_flags[where(there).split(".", 1)[1].lower()] = flags
            return there
        key = path.lower()
        if key in by_key:
            return by_key[key]
        data = kf_vfs.read_bytes(path)
        h = hashlib.sha1(data).hexdigest()
        if h in by_hash:
            by_key[key] = made[key] = by_hash[h]
            kf_paths.remember_source("%s.%s.%s" % (tex_pkg, char, by_key[key]), path)
            return by_key[key]
        if path == cb.PLACEHOLDER["mask"]:
            want = char + "_M"
        name, others = own_name(path) or want, set()
        if not path.lower().startswith("kfgame:") and name.lower() in elsewhere - mine:
            # a new picture for a slot that used a texture of another group: it gets a name of its own (names are unique in a pack)
            others = elsewhere | mine
            name = __import__("re").sub(r"[^A-Za-z0-9_]", "_", os.path.splitext(kf_vfs.display_name(path))[0])
            if not name.lower().startswith(char.lower() + "_"):
                name = "%s_%s" % (char, name)
        base, n = name, 2
        while name.lower() in taken or name.lower() in others:
            name = "%s%d" % (base, n); n += 1
        taken.add(name.lower())
        textures.append((name, data, flags or {}))
        by_key[key] = by_hash[h] = made[key] = name
        kf_paths.remember_source("%s.%s.%s" % (tex_pkg, char, name), path)
        return name

    finals = []
    for s in job["slots"]:
        cls, flags, sh, _cmb = cb.slot_material(s)
        if job["mode"] == "save" or job.get("keep_names"):   # keep the name the mesh and scripts use
            final = __import__("re").sub(r"[^A-Za-z0-9_]", "_", s["material"])
        else:
            final = cb.slot_names(char, s["material"])["texture" if cls == "Texture" else "cmb" if cls == "Combiner" else "shader"]
        base = __import__("re").sub(r"_(Shader|CMB|D)$", "", final, flags=__import__("re").I)
        if cls == "Texture":
            taken.discard(final.lower())
            main = tex(s["dds"], final, flags)
            finals.append(main)
            continue
        main = tex(s["dds"], base + "_D" if (base + "_D").lower() != final.lower() else base + "_Diffuse", flags)
        taken.add(final.lower())
        if cls == "Shader":
            materials.append({"class": "Shader", "name": final, "props": [
                ("Diffuse", "obj", main),
                ("Opacity", "obj", tex(sh.get("opacity"), base + "_Opacity")),
                ("SelfIllumination", "obj", tex(sh.get("selfillum"), base + "_SelfIllum")),
                ("SelfIlluminationMask", "obj", tex(sh.get("selfillum_mask"), base + "_SelfIllumMask")),
                ("OutputBlending", "byte", int(sh.get("output_blending") or 0)),
                ("TwoSided", "bool", bool(sh.get("two_sided")))]})
        else:                                          # Combiner, like KF_RachelC_mat
            env = base + "_env_cmb"
            taken.add(env.lower())
            materials.append({"class": "Combiner", "name": env, "props": [
                ("CombineOperation", "byte", 6), ("Material1", "obj", main),
                ("Material2", "obj", tex("kfref:weapon_reflection_env", base + "_Env"))]})
            materials.append({"class": "Combiner", "name": final, "props": [
                ("CombineOperation", "byte", 5), ("Material1", "obj", main),
                ("Material2", "obj", env), ("Mask", "obj", main)]})
        finals.append(final)
    for key, suffix in (("portrait", "_Portrait"), ("sleeves", "_FirstPersonSleeves_D")):
        p = job.get(key)
        if p and not placed(p):
            nm = own_name(p) or char + suffix
            if key == "portrait" and p.startswith(kf_vfs.MEMT) and kf_vfs.display_name(p).lower().startswith(nm.lower()):
                nm = kf_vfs.display_name(p)                  # a crop keeps the name it was given (_Portrait1 ...)
            if p.lower() not in by_key:
                taken.add(nm.lower())
                textures.append((nm, kf_vfs.read_bytes(p), {}))
                by_key[p.lower()] = made[p.lower()] = nm
                kf_paths.remember_source("%s.%s.%s" % (tex_pkg, char, nm), p)
    for p, flags in [x if isinstance(x, (list, tuple)) else (x, None) for x in job.get("extras") or []]:             # textures of this group that other characters use
        tex(p, p.split(".")[-1], flags)
    data = build_utx(textures, materials)
    log("  %s: %d textures, %d materials" % (char, len(textures), len(materials)))
    for k, name in list(made.items()):
        made[k] = "%s.%s.%s" % (tex_pkg, char, name)
    return data if textures or materials or not job.get("pack_ukx") else None, [where(f) for f in finals]


def _mesh_lines(m):
    import kf_charbuild as cb
    n = m["name"]
    sx, sy, sz = m["scale"]
    ox, oy, oz = m["origin"]
    pitch, yaw, roll = (int(round(v / 256.0)) for v in m["rot"])
    lines = ['#exec MESH MODELIMPORT MESH=%s MODELFILE="%s" LODSTYLE=%d' % (n, os.path.abspath(m["psk"]), 10),
             "#exec MESH ORIGIN MESH=%s X=%.4f Y=%.4f Z=%.4f YAW=%d PITCH=%d ROLL=%d" % (n, ox, oy, oz, yaw, pitch, roll),
             "#exec MESHMAP SCALE MESHMAP=%s X=%.4f Y=%.4f Z=%.4f" % (n, sx, sy, sz),
             "#exec MESH DEFAULTANIM MESH=%s ANIM=Soldier_Animations_Trip" % n]
    for i, mat in enumerate(m["materials"]):
        lines.append("#exec MESHMAP SETTEXTURE MESHMAP=%s NUM=%d TEXTURE=%s" % (n, i, cb.settexture_ref(mat)))
    return lines


def prune_ukx(src, dst, drop):
    """Copy of a mesh package without the export named `drop` (bytes stay in place, so the other
    meshes' internal offsets stay valid; only the export table is rewritten)."""
    from ukx_from_u import compact
    b, h, names, imps, exps = load_pkg(src)
    hit = [i for i, e in enumerate(exps) if names[e['name']][0].lower() == drop.lower()]
    if len(hit) != 1:
        raise PackError("%s is not in %s" % (drop, os.path.basename(src)))
    gone = hit[0] + 1
    for e in exps:
        if gone in (e['cls'], e['sup'], e['outer']):
            raise PackError("another object in %s depends on %s" % (os.path.basename(src), drop))
    keep = [e for i, e in enumerate(exps) if i + 1 != gone]
    if any(e['cls'] > 0 or e['sup'] > 0 or e['outer'] > 0 for e in keep):
        raise PackError("%s holds more than character meshes" % os.path.basename(src))
    data = bytearray(b)
    table = bytearray()
    for e in keep:
        table += compact(e['cls']) + compact(e['sup']) + struct.pack('<i', e['outer'])
        table += compact(e['name']) + struct.pack('<I', e['flags']) + compact(e['size'])
        table += compact(e['off']) if e['size'] else b''
    eoff = len(data)
    data += table
    struct.pack_into('<ii', data, 20, len(keep), eoff)
    gc = struct.unpack_from('<i', data, 52)[0]
    if gc >= 1:
        struct.pack_into('<i', data, 56 + 8 * (gc - 1), len(keep))
    open(dst, 'wb').write(data)


def mesh_signature(path, mesh):
    """What a mesh holds, independent of where it sits in the file: the (count, element size) of
    every non-empty lazy array (raw import data and each LOD) plus its materials. UCC saving a
    loaded mesh again must give the same signature."""
    from kf_ukxmesh import package_index
    exps = package_index(path)[2]
    hit = next(e for e in exps if e[0] == "SkeletalMesh" and e[1].lower() == mesh.lower())
    size, base = hit[2], hit[3]
    with open(path, "rb") as fh:
        fh.seek(base)
        seg = fh.read(size)
    sig = _array_shapes(seg, base)
    mats = sigs_mats(path, mesh)
    return sig, mats


def _lazy_array_starts(seg, base):
    """Every position p (0 <= p <= len - 6) whose int32 could be a lazy array's end offset inside the
    object (p + 5 <= value - base <= len), in order. Such a value is positive and below 2**31, so
    its two high bytes (seg[p + 2:p + 4]) are one of (base + 5) >> 16 .. (base + len) >> 16: only
    the places those byte pairs occur are looked at, instead of unpacking every position."""
    n = len(seg)
    lo, hi = base + 5, base + n
    if lo < 0 or hi >= 1 << 31:
        return range(0, n - 5)
    found = []
    unpack = struct.unpack_from
    for h in range(lo >> 16, (hi >> 16) + 1):
        pat = struct.pack("<H", h)
        j = seg.find(pat, 2)
        while 0 <= j <= n - 4:
            p = j - 2
            if lo + p <= unpack("<i", seg, p)[0] <= hi:
                found.append(p)
            j = seg.find(pat, j + 1)
    found.sort()
    return found


def _array_shapes(seg, base):
    """(count, element size) of the lazy arrays found in a mesh's bytes (see mesh_signature)."""
    sig = []
    n = len(seg)
    for p in _lazy_array_starts(seg, base):
        end = struct.unpack_from("<i", seg, p)[0] - base
        if not p + 5 <= end <= n:
            continue
        c = seg[p + 4]
        cnt, q, shift = c & 0x3F, p + 5, 6
        if c & 0x80:
            continue
        if c & 0x40:
            while q < n:
                d = seg[q]; q += 1
                cnt |= (d & 0x7F) << shift; shift += 7
                if not d & 0x80:
                    break
        if cnt and (end - q) % cnt == 0 and (end - q) // cnt in (2, 4, 8, 10, 12, 16, 20, 24, 28, 32, 40):
            sig.append((cnt, (end - q) // cnt))
    return sig


def _import_classes(ukx):
    """{material path lower: class} for the material imports of a mesh package."""
    pkg = Pkg(ukx)
    out = {}
    for k, im in enumerate(pkg.imports):
        cls = pkg.name(im['cls'])
        if cls in MATERIAL_CLASSES:
            out[pkg.path(-k - 1).lower()] = cls
    return out


def _utx_classes(utx, tex_pkg):
    pkg = Pkg(utx)
    return {("%s.%s" % (tex_pkg, pkg.path(k + 1))).lower(): pkg.class_name(e) for k, e in enumerate(pkg.exports)}


# ----------------------------------------------------------------------------
# a pack that keeps its textures inside the .ukx (no .utx): only what was edited is written
# ----------------------------------------------------------------------------
def _split_props(pkg, data):
    """([(property name, its whole tag bytes)], what follows the closing None)."""
    r, out = R(data), []
    while True:
        start = r.p
        name = pkg.name(r.ci())
        if name == "None":
            return out, data[r.p:]
        info = r.u8(); t = info & 0xF; si = (info >> 4) & 7; arr = info & 0x80
        if t == 10:
            r.ci()
        size = FIXED.get(si)
        if size is None:
            size = r.u8() if si == 5 else r.u16() if si == 6 else r.i32()
        if arr and t != 3:
            b0 = r.u8()
            if b0 >= 0x80:
                r.bytes(1 if (b0 & 0xC0) == 0x80 else 3)
        r.bytes(size)
        out.append((name, data[start:r.p]))


def _tag(pkg, name, kind, value):
    head = compact(pkg.name_index(name))
    if kind == "bool":
        return head + bytes([0xD3 if value else 0x53, 0])
    if kind == "byte":
        return head + bytes([0x01, value & 0xFF])
    payload = compact(value)
    si, extra = _size_bytes(len(payload))
    return head + bytes([5 | (si << 4)]) + extra + payload


def _write_appended(pkg, path):
    """The package with every original byte where it was: changed and new objects, and fresh tables,
    go on the end - so the meshes and animations (which hold file positions) are not touched at all."""
    h = pkg.h
    for e in pkg.exports:               # dry run: new names / imports must exist before the tables are written
        if "reencode" in e:
            e["reencode"](0)
    out = bytearray(pkg.b)
    for e in pkg.exports:
        if "reencode" in e:
            start = len(out)
            data = e["reencode"](start)
            out += data
            e["off"], e["size"] = start, len(data)
    noff = len(out)
    for s, fl in pkg.names:
        raw = s.encode("latin-1") + b"\0"
        out += compact(len(raw)) + raw + struct.pack("<I", fl)
    ioff = len(out)
    for i in pkg.imports:
        out += compact(i["cpkg"]) + compact(i["cls"]) + struct.pack("<i", i["outer"]) + compact(i["name"])
    eoff = len(out)
    for e in pkg.exports:
        out += compact(e["cls"]) + compact(e["sup"]) + struct.pack("<i", e["outer"]) + compact(e["name"])
        out += struct.pack("<I", e["flags"]) + compact(e["size"]) + (compact(e["off"]) if e["size"] else b"")
    struct.pack_into("<6i", out, 12, len(pkg.names), noff, len(pkg.exports), eoff, len(pkg.imports), ioff)
    if struct.unpack_from("<i", out, 52)[0] >= 1:
        struct.pack_into("<ii", out, 56 + 8 * (struct.unpack_from("<i", out, 52)[0] - 1), len(pkg.exports), len(pkg.names))
    open(path, "wb").write(out)


def imports_package(path, name):
    """Does this package take anything out of the package <name>?"""
    from kf_ukxmesh import package_index
    return any(c == "Package" and outer == 0 and n.lower() == name.lower() for c, outer, n in package_index(path)[1])


def rename_import(path, old, new):
    """The package now looks for <new> where it looked for <old>. New content, so a new GUID: a client that downloaded the
    old one must not keep using it."""
    pkg = Pkg(path)
    ni = pkg.name_index(new)
    for im in pkg.imports:
        if im["outer"] == 0 and pkg.name(im["cls"]) == "Package" and pkg.name(im["name"]).lower() == old.lower():
            im["name"] = ni
    tmp = path + ".tmp"
    try:
        _write_appended(pkg, tmp)
        with open(tmp, "rb") as fh:
            data = kf_guid.with_guid(fh.read(), os.urandom(16))
        with open(tmp, "wb") as fh:
            fh.write(data)
        if imports_package(tmp, old) or not imports_package(tmp, new):
            raise PackError("%s could not be pointed at %s" % (os.path.basename(path), new))
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def save_internal(job, log=print):
    """Writes the edits of one character into Animations\\<pack>.ukx. job["saved"] is the character as it
    was loaded: only what differs from it is changed, so anything the tool does not show (a Specular
    map, an animated sequence...) stays as it is."""
    import re
    import kf_vfs
    import kf_defaults
    import kf_gamedata
    import kf_charbuild as cb
    from kf_ukxmesh import read_mesh
    from kf_utx import build_utx, extract_texture_dds, object_props, TEXTURE_FLAGS
    kf, pack = cm.KF_DIR, job["pack_ukx"]
    ukx = os.path.join(kf, "Animations", pack + ".ukx")
    was = job.get("saved")
    if job["mode"] != "save" or not was:
        raise PackError("%s keeps its textures inside the .ukx: its characters can be edited, not added or removed" % pack)
    if job["psk"] != was.get("psk") or abs(float(job.get("scale") or 0) - float(was.get("scale") or 0)) > 1e-6:
        raise PackError("only textures and materials can be saved into %s, not the mesh or its scale" % pack)
    old_slots = was.get("slots") or []
    if len(old_slots) != len(job["slots"]):
        raise PackError("the material slots changed - reopen the character")
    pkg = Pkg(ukx)
    if not any(pkg.class_name(e) == "Texture" for e in pkg.exports):
        raise PackError("%s has no texture package and no textures of its own" % pack)
    count = len(pkg.exports)
    by_name = {pkg.name(e["name"]).lower(): k for k, e in enumerate(pkg.exports, 1)
               if pkg.class_name(e) in MATERIAL_CLASSES | {"MaterialSequence"}}
    # names the pack's character list (.u) points at: renaming or moving them would break it
    listed = {}
    for c in kf_gamedata.list_characters(kf):
        if (c.get("mesh") or "").split(".")[0].lower() == pack.lower():
            for key in ("body", "face", "portrait", "sleeves"):
                ref = c.get(key)
                if ref and ref.split(".")[0].lower() == pack.lower():
                    listed[ref.split(".")[-1].lower()] = c.get("name") or c["mesh"].split(".")[1]
    ident = lambda v: v
    ident.identity = True

    def cls_ref(name):
        return _import(pkg, "Core", "Class", 0, name)

    def chain(owner, group, name, clspkg, cls):
        outer = _import(pkg, "Core", "Package", 0, owner)
        for g in (group or "").split("."):
            if g:
                outer = _import(pkg, "Core", "Package", outer, g)
        return _import(pkg, clspkg, cls, outer, name)

    def group_export(name):
        if not name:
            return 0
        gi = group_members(pkg, name)[0]
        if gi:
            return gi
        pkg.exports.append({"cls": cls_ref("Package"), "sup": 0, "outer": 0, "name": pkg.name_index(name), "flags": 0x70004,
                            "size": 1, "data": compact(pkg.name_index("None")), "off": 0, "reencode": None})
        e = pkg.exports[-1]
        e["reencode"] = lambda off, d=e["data"]: d
        return len(pkg.exports)

    def texture_object(name, data, flags):
        src = Pkg(data=build_utx([(name, data, flags)]))
        obj = next(e for e in src.exports if src.class_name(e) == "Texture")
        nmap = lambda i: pkg.name_index(src.name(i), src.names[i][1])
        omap = lambda v: 0 if not v else chain("Engine", "", src.obj_name(v), "Core", "Class")
        # renumbered for this package straight away, so its properties can still be edited afterwards
        data = reencode(src, obj["data"], 0, nmap, omap, True)
        return dict(obj, data=data), lambda off: reencode(pkg, data, off, ident, ident, True)

    added = {}

    def unique(want):
        base = name = re.sub(r"[^A-Za-z0-9_]", "_", os.path.splitext(want)[0]) or "Texture"
        taken, n = {pkg.name(e["name"]).lower() for e in pkg.exports}, 2
        while name.lower() in taken:
            name, n = "%s%d" % (base, n), n + 1
        return name

    def new_texture(path, want, group="", flags=None):
        if path not in added:
            name = unique(want)
            obj, enc = texture_object(name, kf_vfs.read_bytes(path), flags or {})
            pkg.exports.append({"cls": cls_ref("Texture"), "sup": 0, "outer": group_export(group),
                                "name": pkg.name_index(name), "flags": obj["flags"], "size": obj["size"],
                                "data": obj["data"], "off": 0, "reencode": enc})
            added[path] = len(pkg.exports)
            by_name[name.lower()] = added[path]
            log("  new texture %s" % name)
        return added[path]

    def own(path):                      # export number of a path that is an object of this package
        if path and path.startswith(kf_vfs.GAME):
            parts = path[len(kf_vfs.GAME):].split(".")
            if parts[0].lower() == pack.lower():
                return by_name.get(parts[-1].lower())
        return None

    def ref_of(path, want):
        if not path:
            return 0
        game = kf_vfs.game_ref(path)
        if game:
            return chain(game["pkg"], game.get("group"), game["name"], game["clspkg"], game["cls"])
        if own(path):
            return own(path)
        if path.startswith(kf_vfs.GAME):
            parts = path[len(kf_vfs.GAME):].split(".")
            src = kf_defaults.find_utx(kf, parts[0])
            if not src or parts[0].lower() == pack.lower():
                raise PackError("%s can't be found" % path)
            other = Pkg(src)
            for k, e in enumerate(other.exports, 1):
                if other.name(e["name"]).lower() == parts[-1].lower() and other.class_name(e) in MATERIAL_CLASSES:
                    full = other.path(k).split(".")
                    return chain(parts[0], ".".join(full[:-1]), full[-1], "Engine", other.class_name(e))
            raise PackError("%s can't be found" % path)
        return new_texture(path, want)

    def set_props(k, changes):
        """changes: {property: (kind, value)}; a value of 0 / False removes the property."""
        e = pkg.exports[k - 1]
        texture = pkg.class_name(e) == "Texture"
        props, tail = _split_props(pkg, e["data"])
        data = b"".join(raw for n, raw in props if n not in changes)
        data += b"".join(_tag(pkg, n, kind, int(v)) for n, (kind, v) in changes.items() if v)
        data += compact(pkg.name_index("None")) + tail
        e["data"] = data
        e["reencode"] = (lambda off, d=data: reencode(pkg, d, off, ident, ident, True)) if texture else (lambda off, d=data: d)

    def new_image(k, path):             # same object, same name (so whatever points at it still does)
        e = pkg.exports[k - 1]
        name = pkg.name(e["name"])
        now = object_props(ukx, name)[1]
        obj, enc = texture_object(name, kf_vfs.read_bytes(path), {f: True for f in TEXTURE_FLAGS if now.get(f)})
        e["data"], e["reencode"] = obj["data"], enc
        added[path] = k
        log("  %s: new image" % name)

    def is_file(path):
        return bool(path) and not path.startswith(kf_vfs.GAME) and not kf_vfs.game_ref(path)

    # --- images imported into the Texture Viewer ---
    for t in job.get("imports") or []:
        new_texture(t["path"], t.get("name") or kf_vfs.display_name(t["path"]), t.get("group") or "")
    # --- the material slots ---
    shader_props = {"opacity": "Opacity", "selfillum": "SelfIllumination", "selfillum_mask": "SelfIlluminationMask"}
    comb_props = {"combine_op": ("CombineOperation", "byte"), "alpha_op": ("AlphaOperation", "byte"),
                  "material2": ("Material2", "obj"), "mask": ("Mask", "obj"), "invert_mask": ("InvertMask", "bool"),
                  "modulate2x": ("Modulate2X", "bool"), "modulate4x": ("Modulate4X", "bool")}
    renames = []
    for s, o in zip(job["slots"], old_slots):
        name, cls, ocls = o["material"], s.get("cls"), o.get("cls")
        sh, osh = s.get("shader") or {}, o.get("shader") or {}
        cb_, ocb = s.get("combiner") or {}, o.get("combiner") or {}
        flags, oflags = s.get("flags") or {}, o.get("flags") or {}
        swapped = cls != ocls
        edited = swapped or s.get("dds") != o.get("dds") or flags != oflags \
            or (cls == "Shader" and sh != osh) or (cls == "Combiner" and cb_ != ocb)
        if s["material"] != name:
            renames.append((name, s["material"]))
        if not edited:
            continue
        k = by_name.get(name.lower())
        if not k:
            raise PackError("%s is not stored in %s.ukx, so its changes can't be saved" % (name, pack))
        e = pkg.exports[k - 1]
        if swapped:
            if {cls, ocls} != {"Shader", "Combiner"}:
                raise PackError("%s: changing %s to %s can't be saved into a .ukx" % (name, ocls, cls))
            e["cls"] = cls_ref(cls)
            e["data"] = compact(pkg.name_index("None"))
            osh, ocb = {}, {}
        main = s.get("dds")
        if cls in ("Shader", "Combiner"):
            changes = {}
            if swapped or main != o.get("dds"):
                changes["Diffuse" if cls == "Shader" else "Material1"] = ("obj", ref_of(main, name + "_D"))
            if cls == "Shader":
                for key, prop in shader_props.items():
                    if swapped or sh.get(key) != osh.get(key):
                        changes[prop] = ("obj", ref_of(sh.get(key), name + prop))
                if swapped or sh.get("output_blending") != osh.get("output_blending"):
                    changes["OutputBlending"] = ("byte", int(sh.get("output_blending") or 0))
                if swapped or sh.get("two_sided") != osh.get("two_sided"):
                    changes["TwoSided"] = ("bool", bool(sh.get("two_sided")))
            else:
                for key, (prop, kind) in comb_props.items():
                    if swapped or cb_.get(key) != ocb.get(key):
                        v = cb_.get(key)
                        changes[prop] = (kind, ref_of(v, name + prop) if kind == "obj" else int(v or 0))
            set_props(k, changes)
            log("  %s: %s" % (name, ", ".join(sorted(changes)) or "saved"))
            holder = (added.get(main) or own(main)) if flags != oflags else None
        else:
            if main != o.get("dds"):
                if not is_file(main):
                    raise PackError("%s is a plain texture: it can get a new image, not point at another texture" % name)
                new_image(k, main)
            holder = k if flags != oflags else None
        if flags != oflags:
            if not holder:
                raise PackError("%s: the texture options belong to a texture outside %s.ukx" % (name, pack))
            set_props(holder, {f: ("bool", bool(flags.get(f))) for f in TEXTURE_FLAGS})
    # --- portrait / first person sleeves: the pack's list names them, so the image is replaced in place ---
    extras = was.get("extras") or {}
    for label, now, before in (("portrait", job.get("portrait"), extras.get("portrait")),
                               ("sleeves", job.get("sleeves"), extras.get("sleeves") if was.get("sleevesCustom") else None)):
        if now == before or (label == "sleeves" and not now):
            continue
        k = own(before or (extras.get(label)))
        if not k or not is_file(now):
            raise PackError("the %s is named by the pack's .u: it can only get a new image of one stored in %s.ukx" % (label, pack))
        new_image(k, now)
    # --- textures reimported in place (same path, new picture) ---
    for path in kf_vfs.texture_overrides():
        k = own(path)
        if k and pkg.class_name(pkg.exports[k - 1]) == "Texture":
            new_image(k, path)
    # --- renames and group moves made in the Texture Viewer ---
    for path, new in (job.get("renames") or {}).items():
        renames.append((path.split(".")[-1], new))
    moves = [(p.split(".")[-1], g) for p, g in (job.get("moves") or {}).items()]

    def movable(old):
        k = by_name.get(old.lower())
        if not k or k > count:
            raise PackError("%s is not in %s.ukx" % (old, pack))
        if old.lower() in listed:
            raise PackError("%s is named by the character list (%s), so it can't be renamed or moved" % (old, listed[old.lower()]))
        e = pkg.exports[k - 1]
        e.setdefault("reencode", lambda off, d=e["data"], k=k: reencode(pkg, d, off, ident, ident, pkg.class_name(pkg.exports[k - 1]) == "Texture"))
        return e

    for old, group in moves:
        e = movable(old)
        e["outer"] = group_export(group)
        log("  %s: moved to %s" % (old, group or "the top level"))
    for old, new in renames:
        e = movable(old)
        new = re.sub(r"[^A-Za-z0-9_]", "_", new)
        if new.lower() != old.lower() and any(pkg.name(x["name"]).lower() == new.lower() for x in pkg.exports):
            raise PackError("%s already has something named %s" % (pack, new))
        e["name"] = pkg.name_index(new)
        log("  %s: renamed to %s" % (old, new))

    changed = [e for e in pkg.exports if e.get("reencode")]
    if not changed:
        log("  nothing to save")
        return []
    before = Pkg(ukx)
    tmp = ukx + ".tmp"
    try:
        _write_appended(pkg, tmp)
        after = Pkg(tmp)
        for k, e in enumerate(before.exports):
            if "reencode" not in pkg.exports[k] and after.exports[k]["data"] != e["data"]:
                raise PackError("another object changed while saving")
        for e in after.exports:
            if after.class_name(e) == "Texture" and e["size"]:
                _split_props(after, e["data"])
        cm.check_cancel()
        guid = choose_guid(ukx, tmp, log) or kf_guid.read_guid(ukx)
        kf_guid.restore_file(tmp, guid, log)
        for tries in range(50, -1, -1):      # a thumbnail (or a virus scanner) may be reading it just now
            try:
                os.replace(tmp, ukx)
                break
            except PermissionError:
                if not tries:
                    raise PackError("%s.ukx is in use by another program (the editor or the game?)" % pack)
                time.sleep(0.2)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    kf_vfs._mem.clear()
    kf_vfs.drop_overrides(pack)
    return [pack]


def change_pack(job, log=print):
    """job: mode 'save' | 'add' | 'delete', pack_ukx (BACharacterPack01_A), tex_pkg
    (BACharacterPack01_T), character (its mesh / group name); for save / add also slots, portrait,
    sleeves, scale, psk. Both packs are backed up and restored if anything goes wrong.
    The other characters' meshes are never rebuilt: UCC loads them from (a copy of) the pack as
    they are, so meshes without raw import data survive too."""
    import kf_vfs
    import kf_charbuild as cb
    from kf_ukxmesh import package_index, read_mesh
    from ukx_from_u import convert as convert_u_to_ukx
    kf = cm.KF_DIR
    mode, char = job["mode"], job["character"]
    ukx = os.path.join(kf, "Animations", job["pack_ukx"] + ".ukx")
    utx = os.path.join(kf, "Textures", job["tex_pkg"] + ".utx")
    if not os.path.isfile(utx) and os.path.isfile(ukx) and mode == "save":
        return save_internal(job, log)
    fresh = mode == "add" and not os.path.exists(ukx)     # a new, empty pack gets its first character (a texture package left behind by a deleted pack does not count)
    for p in (ukx, utx):
        if not fresh and not os.path.isfile(p):
            raise PackError("%s is not in your Killing Floor folder" % os.path.relpath(p, kf))
    if fresh:
        from kf_utx import build_utx
        if os.path.isfile(utx):                       # left over from a pack that was deleted: out of the way (Recycle Bin), it is not part of this new pack
            import kf_compile
            kf_compile._recycle([utx])
        open(utx, "wb").write(build_utx([], []))
    tmpdir = os.path.join(__import__("kf_paths").APP_DIR, "temp", "pack")
    saved = backup([ukx, utx], os.path.join(tmpdir, "backup"))
    import contextlib
    stack = contextlib.ExitStack()
    src_name = "CharModPackSrc.ukx"
    import kf_journal
    try:
        stack.enter_context(kf_journal.note(kf, remove=[ukx, utx] if fresh else [], copy=[] if fresh else [ukx, utx]))
        # --- read everything first (the packs are about to be rewritten) ---
        names = [e[1] for e in package_index(ukx)[2] if e[0] == "SkeletalMesh"] if os.path.isfile(ukx) else []
        if mode != "add" and char not in names:
            raise PackError("%s is not in %s" % (char, job["pack_ukx"]))
        if mode == "add" and char.lower() in (n.lower() for n in names):
            raise PackError("%s already has a character named %s" % (job["pack_ukx"], char))
        others = [n for n in names if n != char]
        if mode == "delete" and not others:
            raise PackError("the pack would be empty - use Delete Character Pack instead")
        before = texture_fingerprints(utx, char)
        new_utx, mesh = None, None
        ref = job.get("ref_finals")             # Duplicate: the mesh uses the source pack's textures, none are copied
        if mode in ("save", "add"):
            if ref is not None and mode == "add":
                new_utx, finals = None, list(ref)
            else:
                new_utx, finals = _pack_character_objects(job, log)
            scale = float(job.get("scale") or cb.REF_SCALE)
            same_mesh = mode == "save" and job["psk"] == kf_vfs.mesh(ukx, char)
            old = read_mesh(ukx, char) if same_mesh else None
            same_scale = old is not None and abs(old["scale"][0] - scale) < 1e-4
            keep_mesh = same_mesh and same_scale and [f.lower() for f in finals] == \
                [p.lower() for p in sigs_mats(ukx, char)]
            if not keep_mesh:
                try:
                    psk = job["psk"]
                    if kf_vfs.is_virtual(psk):
                        psk = stack.enter_context(kf_vfs.materialize(psk, ".psk"))
                except Exception as e:  # noqa: BLE001
                    raise PackError("%s's mesh has no import data left in %s, so it can't be imported "
                                    "again (%s). Import its .psk instead." % (char, job["pack_ukx"], e))
                if same_scale:
                    origin, rot = old["origin"], old["rot"]
                else:
                    tz = cb.translation_for_scale(scale, cb.read_psk(psk)["foot_z"])
                    origin, rot = (0.0, 0.0, -tz), (0, -16384, 0)
                mesh = {"name": char, "psk": psk, "scale": (scale,) * 3, "origin": origin,
                        "rot": rot, "materials": finals}
        cm.check_cancel()
        # --- textures: only this character's group changes ---
        if new_utx is None and ref is not None:
            guids = {ukx: kf_guid.read_guid(ukx)}        # the texture pack is left alone
        else:
            log("  patching %s" % os.path.basename(utx))
            if new_utx is None and not group_members(Pkg(utx), char)[0]:
                data = open(utx, "rb").read()             # everything it uses is in other groups
            else:
                data = patch_utx(utx, char, new_utx)
            guids = {utx: choose_guid(utx, data, log), ukx: kf_guid.read_guid(ukx)}
            open(utx, "wb").write(kf_guid.with_guid(data, guids[utx]))
            after = texture_fingerprints(utx, char)
            if after != before:
                raise PackError("the other characters' textures did not survive unchanged")
            data = replace_textures(utx, job["tex_pkg"])      # overwritten textures outside this character's group
            if data:
                open(utx, "wb").write(kf_guid.with_guid(data, guids[utx]))
            data = set_texture_flags(utx, job["_flags"]) if job.get("_flags") else None
            if data:
                open(utx, "wb").write(kf_guid.with_guid(data, guids[utx]))
        if mode == "save" and mesh is None:
            # the mesh stays as it is: its materials must still be there, with the same class
            want = {p: c for p, c in _import_classes(ukx).items() if p in {x.lower() for x in finals}}
            have = _utx_classes(utx, job["tex_pkg"])
            for p, c in want.items():
                if have.get(p) != c:
                    raise PackError("%s changed to %s; the mesh still expects a %s"
                                    % (p, have.get(p) or "nothing", c))
            log("  %s: mesh unchanged, textures saved" % char)
        else:
            # --- meshes: the others loaded as they are, this one imported (or left out) ---
            # (what the others hold is only needed here: the pack's .ukx is still the file it was)
            sigs = {n: mesh_signature(ukx, n) for n in others}
            lines =["class %s extends Object;" % cb.BUILD_PKG, "",
                     r"#exec OBJ LOAD FILE=..\Animations\%s.ukx" % cb.DEFAULT_ANIM_PKG,
                     r"#exec OBJ LOAD FILE=..\Textures\%s.utx" % job["tex_pkg"]]
            for rp in job.get("ref_pkgs") or []:
                if rp.lower() != job["tex_pkg"].lower():
                    lines.append(r"#exec OBJ LOAD FILE=..\Textures\%s.utx" % rp)
            extra = {}
            if others:
                src = os.path.join(tmpdir, src_name)
                if char in names:
                    prune_ukx(ukx, src, char)
                else:
                    shutil.copyfile(ukx, src)
                extra[src_name] = src
                lines.append(r"#exec OBJ LOAD FILE=..\%s\%s PACKAGE=%s" % (cb.BUILD_PKG, src_name, cb.BUILD_PKG))
            if mesh:
                lines += _mesh_lines(mesh)
            want = sorted(others + ([char] if mesh else []))
            cm.check_cancel()
            log("  rebuilding %s (%d meshes, %s)" % (os.path.basename(ukx), len(want),
                "%s imported" % char if mesh else "%s left out" % char))
            built = cb.ucc_build(lines, log, extra)
            tmp = ukx + ".tmp"
            try:
                got = convert_u_to_ukx(built, tmp)
            except SystemExit as e:
                raise PackError(str(e))
            finally:
                if os.path.exists(built):
                    os.remove(built)
            if sorted(n.lower() for n in got) != sorted(n.lower() for n in want):      # UCC may re-case a name the engine already knows (KrisS -> KRISS)
                if os.path.exists(tmp):
                    os.remove(tmp)
                raise PackError("UCC built %s instead of %s" % (", ".join(got), ", ".join(want)))
            for n in others:                      # the others must come out exactly as they went in
                now = mesh_signature(tmp, n)
                # the scan is a heuristic: a few bytes can look like a small array in one file and not in the other
                # (it depends on the pack's name and offsets), so only arrays of real size are compared
                big = lambda sig: [x for x in sig if x[0] * x[1] >= 2048]
                if now[1] != sigs[n][1] or big(now[0]) != big(sigs[n][0]):
                    os.remove(tmp)
                    (old_sig, old_mats), (new_sig, new_mats) = sigs[n], now
                    why = []
                    if old_mats != new_mats:
                        why.append("materials %s -> %s" % (old_mats, new_mats))
                    if old_sig != new_sig:
                        diff = [(i, a, b) for i, (a, b) in enumerate(zip(old_sig, new_sig)) if a != b]
                        why.append("data arrays %d -> %d, first difference %s" % (len(old_sig), len(new_sig), diff[:2]))
                    for line in why:
                        log("  %s changed: %s" % (n, line))
                    raise PackError("%s did not come through the rebuild unchanged (%s)" % (n, "; ".join(why) or "unknown"))
            guids[ukx] = choose_guid(ukx, tmp, log)
            if guids[ukx] is None:
                guids[ukx] = kf_guid.read_guid(ukx)
            kf_guid.restore_file(tmp, guids[ukx], log)
            cm.check_cancel()
            os.replace(tmp, ukx)
        for p, gd in guids.items():            # both packs must come out with the GUID they went in with
            if gd and kf_guid.read_guid(p) != gd:
                raise PackError("the GUID of %s changed while saving" % os.path.basename(p))
        # --- check: every mesh's materials are in the texture pack ---
        have = {p.lower() for p in texture_paths(utx, job["tex_pkg"])}
        result = [e[1] for e in package_index(ukx)[2] if e[0] == "SkeletalMesh"]
        for n in result:
            for path in sigs_mats(ukx, n):
                if path is None:
                    raise PackError("a material of %s could not be found after the rebuild" % n)
                if path.split(".")[0].lower() == job["tex_pkg"].lower() and path.lower() not in have:
                    raise PackError("%s (used by %s) is missing from the texture pack" % (path, n))
        kf_vfs._mem.clear()
        kf_vfs.drop_overrides(job["tex_pkg"])
        log("  %s: %s" % (job["pack_ukx"], ", ".join(result)))
        return result
    except Exception:
        restore(saved)
        if fresh:                                  # nothing was there before: nothing stays
            for p in (ukx, ukx + ".tmp", utx):
                if os.path.exists(p):
                    os.remove(p)
        kf_vfs._mem.clear()
        log("  restored %s and %s from the backup" % (os.path.basename(ukx), os.path.basename(utx)) if not fresh else "  the new pack was not created")
        raise
    finally:
        stack.close()
        shutil.rmtree(tmpdir, ignore_errors=True)
        try:
            os.rmdir(os.path.dirname(tmpdir))     # the tool's temp folder: gone when empty
        except OSError:
            pass


def sigs_mats(ukx, mesh):
    """Full material paths of one mesh, read from its header (works without raw import data)."""
    from kf_ukxmesh import mesh_header_materials
    paths = mesh_material_paths(ukx)
    return [paths.get(m.lower()) for m in mesh_header_materials(ukx, mesh)]


def texture_paths(utx, tex_pkg):
    pkg = Pkg(utx)
    return ["%s.%s" % (tex_pkg, pkg.path(k + 1)) for k in range(len(pkg.exports))]

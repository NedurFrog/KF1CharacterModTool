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

import kf_charmod as cm
import kf_guid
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
        src = Pkg(data=new_utx)
        # the group itself
        if gi:
            gnum = new_no[gi]
        else:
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
    return write_pkg(pkg, dst_path)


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
    mine = set()
    if os.path.isfile(utx):              # names already in this character's group
        pk = Pkg(utx)
        mine = {pk.obj_name(k).lower() for k in group_members(pk, char)[1]}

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
        key = path.lower()
        if key in by_key:
            return by_key[key]
        data = kf_vfs.read_bytes(path)
        h = hashlib.sha1(data).hexdigest()
        if h in by_hash:
            by_key[key] = by_hash[h]
            return by_key[key]
        if path == cb.PLACEHOLDER["mask"]:
            want = char + "_M"
        name = own_name(path) or want
        base, n = name, 2
        while name.lower() in taken:
            name = "%s%d" % (base, n); n += 1
        taken.add(name.lower())
        textures.append((name, data, flags or {}))
        by_key[key] = by_hash[h] = name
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
        if p:
            nm = own_name(p) or char + suffix
            if p.lower() not in by_key:
                taken.add(nm.lower())
                textures.append((nm, kf_vfs.read_bytes(p), {}))
                by_key[p.lower()] = nm
    data = build_utx(textures, materials)
    log("  %s: %d textures, %d materials" % (char, len(textures), len(materials)))
    return data, ["%s.%s.%s" % (tex_pkg, char, f) for f in finals]


def _mesh_lines(m):
    n = m["name"]
    sx, sy, sz = m["scale"]
    ox, oy, oz = m["origin"]
    pitch, yaw, roll = (int(round(v / 256.0)) for v in m["rot"])
    lines = ['#exec MESH MODELIMPORT MESH=%s MODELFILE="%s" LODSTYLE=%d' % (n, os.path.abspath(m["psk"]), 10),
             "#exec MESH ORIGIN MESH=%s X=%.4f Y=%.4f Z=%.4f YAW=%d PITCH=%d ROLL=%d" % (n, ox, oy, oz, yaw, pitch, roll),
             "#exec MESHMAP SCALE MESHMAP=%s X=%.4f Y=%.4f Z=%.4f" % (n, sx, sy, sz),
             "#exec MESH DEFAULTANIM MESH=%s ANIM=Soldier_Animations_Trip" % n]
    for i, mat in enumerate(m["materials"]):
        lines.append("#exec MESHMAP SETTEXTURE MESHMAP=%s NUM=%d TEXTURE=%s" % (n, i, mat))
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
    sig = []
    n = len(seg)
    for p in range(0, n - 5):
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
    mats = sigs_mats(path, mesh)
    return sig, mats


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
    for p in (ukx, utx):
        if not os.path.isfile(p):
            raise PackError("%s is not in your Killing Floor folder" % os.path.relpath(p, kf))
    tmpdir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "temp", "pack")
    saved = backup([ukx, utx], os.path.join(tmpdir, "backup"))
    import contextlib
    stack = contextlib.ExitStack()
    src_name = "CharModPackSrc.ukx"
    try:
        # --- read everything first (the packs are about to be rewritten) ---
        names = [e[1] for e in package_index(ukx)[2] if e[0] == "SkeletalMesh"]
        if mode != "add" and char not in names:
            raise PackError("%s is not in %s" % (char, job["pack_ukx"]))
        if mode == "add" and char.lower() in (n.lower() for n in names):
            raise PackError("%s already has a character named %s" % (job["pack_ukx"], char))
        others = [n for n in names if n != char]
        if mode == "delete" and not others:
            raise PackError("the pack would be empty - use Delete Character Pack instead")
        sigs = {n: mesh_signature(ukx, n) for n in others}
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
            data = patch_utx(utx, char, new_utx)
            guids = {utx: choose_guid(utx, data, log), ukx: kf_guid.read_guid(ukx)}
            open(utx, "wb").write(kf_guid.with_guid(data, guids[utx]))
            after = texture_fingerprints(utx, char)
            if after != before:
                raise PackError("the other characters' textures did not survive unchanged")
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
            lines = ["class %s extends Object;" % cb.BUILD_PKG, "",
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
            if sorted(got) != want:
                if os.path.exists(tmp):
                    os.remove(tmp)
                raise PackError("UCC built %s instead of %s" % (", ".join(got), ", ".join(want)))
            for n in others:                      # the others must come out exactly as they went in
                now = mesh_signature(tmp, n)
                if now != sigs[n]:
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
        log("  %s: %s" % (job["pack_ukx"], ", ".join(result)))
        return result
    except Exception:
        restore(saved)
        kf_vfs._mem.clear()
        log("  restored %s and %s from the backup" % (os.path.basename(ukx), os.path.basename(utx)))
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

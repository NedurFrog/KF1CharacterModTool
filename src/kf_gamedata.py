"""
kf_gamedata.py - everything the tool learns about installed characters comes from the
Killing Floor folder only.

Characters
  Every System\\*.u that isn't one of Killing Floor's own packages is read, whatever its size:
    * <Name>ModSP.u   PlayerRecordClass source: Mesh, BodySkin, FaceSkin, Portrait, TextName, Species
    * <Name>Mod.u     species only - the character itself is a Player= line in some System\\*.upl
  Species SleeveTexture defaults are read from the same small .u.

Animations
  Animations\\KF_Soldier_Trip.ukx  MeshAnimation 'Soldier_Animations_Trip' (decoded here,
  converted to the .psk/.psa axis convention used by the 3D view).
"""
import os
import re
import struct

from kf_utx import _Reader, _package_tables, package_imports
from kf_defaults import _class_default_object, texture_dds_bytes, find_utx
import kf_vfs

SMALL_U = 20 * 1024                       # (no longer used to decide what is custom)
# Killing Floor's own code packages: never a custom character. Everything else in System is
# checked, however big it is (a pack of many characters easily passes 20 KB).
import kf_charmod as _cm
OFFICIAL_U = set(_cm.STOCK_PACKAGES)


def custom_packages(kf_dir):
    """{package name (lower case): path} of the .u files in System that are not Killing Floor's own."""
    system = os.path.join(kf_dir or "", "System")
    out = {}
    if os.path.isdir(system):
        for f in os.listdir(system):
            stem, ext = os.path.splitext(f)
            if ext.lower() == ".u" and stem.lower() not in OFFICIAL_U:
                out[stem.lower()] = os.path.join(system, f)
    return out


# ----------------------------------------------------------------------------
# the character skeleton (the bones of KF_Soldier_Trip.British_Soldier1; the game's animations need them all)
# ----------------------------------------------------------------------------
_SIDE = "collar upper forearm palm".split() + ["digit%d%d" % (f, j) for f in range(1, 6) for j in range(1, 4)]
RIG_BONES = frozenset(
    ["chr_pelvis", "chr_spine1", "chr_spine2", "chr_spine3", "chr_ribcage", "chr_neck", "chr_head",
     "weaponl_bone", "weaponr_bone"]
    + ["chr_%sarm%s" % (s, p) for s in "lr" for p in _SIDE]
    + ["chr_%s%s" % (s, p) for s in "lr" for p in ("thigh", "calf", "ankle", "toe1")])


def rig_error(label, bones):
    """Why a mesh with these bone names can't be a KF character, or None."""
    names = {b.strip().lower() for b in bones}
    if any(n.startswith("chr_") for n in names):          # the game's CHR_ bones: that is the character rig
        return None
    missing = len(RIG_BONES - names)
    if missing:
        return ("%s doesn't use the Killing Floor character skeleton (%d of its %d bones are missing)."
                % (label, missing, len(RIG_BONES)))


def mesh_rig_error(ukx_path, mesh):
    from kf_ukxmesh import read_mesh
    return rig_error(mesh, [b[0] for b in read_mesh(ukx_path, mesh, bones_only=True)["bones"]])


# ----------------------------------------------------------------------------
# characters
# ----------------------------------------------------------------------------
def _ref(text, pattern, flags=0):
    m = re.search(pattern, text, flags)
    return m.group(1) if m else None


def _loaded_packages(src, ext):
    """Packages a class #exec-loads. With PACKAGE=X the file's contents were built into X (usually the .u itself)."""
    out = []
    for m in re.finditer(r'#exec\s+obj\s+load\s+file\s*=\s*"?([\w.]+?)\.%s\b([^\r\n]*)' % ext, src, re.I):
        into = re.search(r'\bpackage\s*=\s*"?(\w+)', m.group(2), re.I)
        out.append(into.group(1) if into else m.group(1))
    return out


def _parse_record(src, own_pkg):
    """Fields of a PlayerRecordClass FillPlayerRecord() source block.
    Unqualified names are resolved the way UCC does: against the packages the class
    #exec-loads (.ukx for the mesh, .utx for textures) or its own package (species)."""
    ukx = _loaded_packages(src, "ukx")
    utx = _loaded_packages(src, "utx")
    if not utx and own_pkg.lower() in (p.lower() for p in ukx):      # mesh and textures are inside the .u itself
        utx = [own_pkg]

    def q(ref, pkgs):
        if not ref:
            return None
        return ref if "." in ref or not pkgs else pkgs[0] + "." + ref

    out = {}
    out["mesh"] = q(_ref(src, r"MeshName\s*=\s*string\(\s*\w*Mesh'([\w.]+)'"), ukx)
    out["body"] = q(_ref(src, r"BodySkinName\s*=\s*string\(\s*\w+'([\w.]+)'"), utx)
    out["face"] = q(_ref(src, r"FaceSkinName\s*=\s*string\(\s*\w+'([\w.]+)'"), utx)
    out["portrait"] = q(_ref(src, r"Portrait\s*=\s*\w+'([\w.]+)'"), utx)
    out["species"] = q(_ref(src, r"Species\s*=\s*Class'([\w.]+)'", re.I), [own_pkg])      # class'X' / Class'X' both occur
    m = re.search(r'TextName\s*=\s*"((?:[^"\\]|\\.)*)"', src)
    bio = m.group(1).replace('\\"', '"') if m else ""
    try:
        bio = bio.encode("latin-1").decode("utf-8")      # UCC keeps the source bytes as written
    except UnicodeError:
        pass
    out["bio"] = bio
    return out


def _parse_upl_line(line):
    body = line[line.index("(") + 1:line.rindex(")")]
    out = {}
    for m in re.finditer(r'(\w+)=("([^"]*)"|[^,]*)', body):
        out[m.group(1).lower()] = m.group(3) if m.group(3) is not None else m.group(2)
    return out


_LC_MEM = {}


def _lc_signature(kf_dir):
    """Name, size and date of every .u / .upl in System plus the .ukx names in Animations."""
    sig = []
    for sub, exts in (("System", (".u", ".upl")), ("Animations", (".ukx",))):
        d = os.path.join(kf_dir, sub)
        try:
            names = sorted(os.listdir(d), key=str.lower)
        except OSError:
            continue
        for fn in names:
            if fn.lower().endswith(exts):
                try:
                    st = os.stat(os.path.join(d, fn))
                except OSError:
                    continue
                sig.append((sub, fn.lower(), st.st_size, st.st_mtime_ns) if sub == "System" else (sub, fn.lower()))
    return tuple(sig)


def list_characters(kf_dir):
    """Cached in memory only: the character list is asked for several times while the tool starts, and
    building it means reading every custom .u. It is rebuilt as soon as a file in System / Animations changes."""
    import copy
    try:
        key = (os.path.normcase(os.path.abspath(kf_dir)), _lc_signature(kf_dir))
    except OSError:
        return _list_characters_raw(kf_dir)
    if key not in _LC_MEM:
        _LC_MEM.clear()
        _LC_MEM[key] = _list_characters_raw(kf_dir)
    return copy.deepcopy(_LC_MEM[key])


def package_records(path):
    """The Server Perks character records (PlayerRecordClass) of one compiled package."""
    text = open(path, "rb").read().decode("latin-1")
    pkg, out = os.path.splitext(os.path.basename(path))[0], []
    for m in re.finditer(r"class\s+(\w+)\s+extends\s+PlayerRecordClass\s*;", text):
        nxt = text.find("class ", m.end())
        rec = _parse_record(text[m.start(): nxt if nxt > 0 else len(text)], pkg)
        rec["record"] = m.group(1)
        rec["source"] = os.path.basename(path)
        out.append(rec)
    return out


def _list_characters_raw(kf_dir):
    system = os.path.join(kf_dir, "System")
    if not os.path.isdir(system):
        return []
    small = custom_packages(kf_dir)          # every .u that isn't one of Killing Floor's own
    chars = {}

    def add(entry):
        mesh = entry.get("mesh")
        if not mesh or "." not in mesh:
            return
        key = (mesh + "|" + (entry.get("body") or "")).lower()   # one mesh can carry several skins
        cur = chars.get(key, {})
        for k, v in entry.items():
            if v and not cur.get(k):
                cur[k] = v
        seen_in = cur.setdefault("_pk", [])        # every package that holds this character (it can sit in several collections)
        for p in ((entry.get("species") or "").split(".")[0], os.path.splitext(entry.get("source") or "")[0] if (entry.get("source") or "").lower().endswith(".u") else ""):
            if p and p.lower() not in (x.lower() for x in seen_in):
                seen_in.append(p)
        chars[key] = cur

    # server-side records (PlayerRecordClass) in custom .u files
    for pkg, path in small.items():
        for rec in package_records(path):
            add(rec)
    # client-side: .upl lines whose species lives in a custom .u
    for f in os.listdir(system):
        if not f.lower().endswith(".upl") or f.lower() in __import__("kf_paths").UNUSABLE_UPL:
            continue
        try:
            lines = open(os.path.join(system, f), encoding="latin-1").read().splitlines()
        except OSError:
            continue
        for line in lines:
            s = line.strip()
            if s.lower().startswith("/modplayer=("):          # a character taken off its slot: still a mod character
                s = s[4:]
            if not s.lower().startswith("player=(") or ")" not in s:
                continue
            d = _parse_upl_line(s)
            species = d.get("species", "")
            if species.split(".")[0].lower() not in small:
                continue
            add({"mesh": d.get("mesh"), "body": d.get("bodyskin"), "face": d.get("faceskin"),
                 "portrait": d.get("portrait"), "species": species, "bio": d.get("text", ""),
                 "source": f})
    # species nothing registers (no character record, no .upl line): still a character if its
    # package uses a mesh package in Animations - take the mesh, textures and portrait from there
    covered = {(c.get("species") or "").lower() for c in chars.values()}
    covered_cls = {(c.get("species") or "").split(".")[-1].lower() for c in chars.values() if c.get("species")}
    covered_cls |= {(c.get("record") or "").lower() + "species" for c in chars.values() if c.get("record")}
    from kf_ukxmesh import package_index
    for pkg, path in small.items():
        try:
            names, imps, exps = package_index(path)
        except Exception:  # noqa: BLE001
            continue
        pkg_name = os.path.splitext(os.path.basename(path))[0]
        for cname, cls_name, size, off, outer in exps:
            if cname != "Class" or not cls_name.lower().endswith("species"):
                continue
            sp = pkg_name + "." + cls_name
            if sp.lower() in covered or cls_name.lower() in covered_cls:   # the same species class in another collection
                continue
            for _, iout, iname in imps:
                if iout != 0:
                    continue
                ukx = os.path.join(kf_dir, "Animations", iname + ".ukx")
                if not os.path.isfile(ukx):
                    continue
                _, _, uexps = package_index(ukx)
                mesh = next((e[1] for e in uexps if e[0] == "SkeletalMesh"), None)
                if not mesh:
                    continue
                portrait = next((iname + "." + e[1] for e in uexps if e[0] == "Texture" and "portrait" in e[1].lower()), None)
                label = re.sub(r"(_Mesh|_A)$", "", mesh, flags=re.I)
                if not portrait:                     # a Textures\*Portrait*.utx named after it
                    tex = os.path.join(kf_dir, "Textures")
                    for f in (os.listdir(tex) if os.path.isdir(tex) else []):
                        if f.lower().endswith(".utx") and "portrait" in f.lower() and label.lower() in f.lower():
                            from kf_utx import list_textures
                            t = list_textures(os.path.join(tex, f))
                            if t:
                                portrait = os.path.splitext(f)[0] + "." + (t[0] if isinstance(t[0], str) else t[0][0])
                                break
                add({"mesh": iname + "." + mesh, "species": sp, "portrait": portrait, "bio": "",
                     "source": os.path.basename(path), "record": label, "unregistered": True})
                covered.add(sp.lower())
                break

    # a record whose species could not be read (written in an unusual way): take it from the species classes of
    # its own package - the one named after it, else the only one, else the one its sibling records use most
    from kf_ukxmesh import package_index
    classes = {}

    def species_of(pkg):
        if pkg not in classes:
            try:
                exps = package_index(small[pkg])[2]
                classes[pkg] = sorted({e[1] for e in exps if e[0] == "Class" and e[1].lower().endswith("species")}, key=str.lower)
            except Exception:  # noqa: BLE001
                classes[pkg] = []
        return classes[pkg]

    for c in chars.values():
        if c.get("species") or not c.get("source", "").lower().endswith(".u"):
            continue
        pkg = os.path.splitext(c["source"])[0].lower()
        if pkg not in small:
            continue
        own = species_of(pkg)
        used = [x.get("species") for x in chars.values() if (x.get("species") or "").lower().startswith(pkg + ".")]
        pick = next((x for x in own if x.lower() == (c.get("record") or "").lower() + "species"), None) \
            or (own[0] if len(own) == 1 else None) \
            or (max(set(used), key=used.count).split(".", 1)[1] if used else None) \
            or (own[0] if own else None)
        if pick:
            c["species"] = os.path.splitext(os.path.basename(small[pkg]))[0] + "." + pick
            c["species_guessed"] = True

    out = []
    for key, c in chars.items():
        mesh_pkg, mesh_name = c["mesh"].split(".", 1)
        c["mesh_pkg"] = mesh_pkg
        sp_name = re.sub(r"Species$", "", (c.get("species") or "").split(".")[-1], flags=re.I)
        c["label"] = c.get("record") or sp_name or mesh_name
        # the name this tool would save it under (<Name>_A / <Name>_T)
        c["name"] = mesh_pkg[:-2] if mesh_pkg.lower().endswith("_a") and mesh_pkg[:-2].lower() == mesh_name.lower() else mesh_name
        if c.get("unregistered"):
            c["name"] = c["label"]
        sp = c.get("species")
        if sp and "." in sp:
            spkg, scls = sp.split(".", 1)
            upath = small.get(spkg.lower())
            if upath:
                try:
                    c["sleeves"] = _class_default_object(upath, scls, "SleeveTexture")
                except Exception:  # noqa: BLE001
                    pass
        colls = []                                   # the shared packages (neither <Name>Mod nor <Name>ModSP) it is in
        for p in c.pop("_pk", []):
            if re.match(r"^(.+?)Mod(SP)?$", p) or p.lower() not in small:
                continue
            base = p[:-2] if p.lower().endswith("sp") and p[:-2].lower() in small else p
            if base.lower() not in (x.lower() for x in colls):
                colls.append(base)
        c["colls"] = colls
        out.append(c)
    out.sort(key=lambda c: c["label"].lower())
    return out


def export_class(kf_dir, full_ref):
    """Class name ('Shader', 'Texture', ...) of 'Pkg.Group.Name' in its .utx, or None."""
    utx = find_utx(kf_dir, full_ref.split(".")[0])
    if not utx:
        return None
    b = open(utx, "rb").read()
    names, exps = _package_tables(b)
    name = full_ref.split(".")[-1].lower()
    hit = next((e for e in exps if e[1].lower() == name and e[2]), None)
    return hit[0] if hit else None


def mesh_slot_materials(kf_dir, mesh_pkg):
    """Materials the mesh package links to, as 'Pkg.Name' refs."""
    ukx = os.path.join(kf_dir, "Animations", mesh_pkg + ".ukx")
    if not os.path.isfile(ukx):
        return []
    imps = package_imports(ukx)
    out = []
    for cls, outer, name in imps:
        if cls in ("Shader", "Texture", "Combiner", "FinalBlend") and outer < 0:
            top = outer
            while top < 0 and imps[-top - 1][1] < 0:
                top = imps[-top - 1][1]
            out.append((cls, imps[-top - 1][2] + "." + name))
    return out


# ----------------------------------------------------------------------------
# animations from KF_Soldier_Trip.ukx
# ----------------------------------------------------------------------------
class MeshAnims:
    """A MeshAnimation export of a .ukx, read without loading the whole package."""
    def __init__(self, path, anim_name):
        from kf_ukxmesh import package_index
        self.path = path
        names, imps, exps = package_index(path)
        self.names = names
        hit = next((e for e in exps if e[0] == "MeshAnimation" and e[1].lower() == anim_name.lower()), None)
        if not hit:
            raise ValueError("%s not found in %s" % (anim_name, os.path.basename(path)))
        with open(path, "rb") as fh:
            fh.seek(hit[3])
            self.data = fh.read(hit[2])
        self._index()

    def _index(self):
        b, N = self.data, self.names
        r = _Reader(b, 0)
        r.ci()                    # no tagged properties
        r.i32()                   # internal version
        self.bones = []
        for _ in range(r.ci()):
            self.bones.append(N[r.ci()]); r.i32(); r.i32()
        self.moves = []
        for _ in range(r.ci()):
            start = r.p
            r.p += 16             # RootSpeed3D, TrackTime
            r.i32(); r.i32()      # StartBone, Flags
            n = r.ci(); r.p += 4 * n
            ntr = r.ci()
            for _ in range(ntr + 1):          # tracks + root track
                r.i32()
                for size in (16, 12, 4):
                    n = r.ci()
                    r.p += size * n
            self.moves.append(start)
        self.seqs = {}
        for i in range(r.ci()):
            r.p += 4
            name = N[r.ci()]
            for _ in range(r.ci()):
                r.ci()
            r.i32(); frames = r.i32()
            for _ in range(r.ci()):
                r.p += 4; r.ci(); r.ci()
            rate = struct.unpack_from("<f", b, r.p)[0]; r.p += 4
            self.seqs[name.lower()] = (name, i, frames, rate)

    def get(self, name):
        """{'name','rate','frames','bones', 'tracks': [{q:[x,y,z,w,...], p:[...], t:[...]}]} in .psa convention."""
        s = self.seqs.get(name.lower())
        if not s:
            return None
        real, i, frames, rate = s
        b = self.data
        r = _Reader(b, self.moves[i])
        r.p += 16
        r.i32(); r.i32()
        n = r.ci()
        bone_idx = list(struct.unpack_from("<%di" % n, b, r.p)); r.p += 4 * n
        tracks = []
        for _ in range(r.ci()):
            r.i32()
            nq = r.ci(); q = struct.unpack_from("<%df" % (4 * nq), b, r.p); r.p += 16 * nq
            npos = r.ci(); p = struct.unpack_from("<%df" % (3 * npos), b, r.p); r.p += 12 * npos
            nt = r.ci(); t = struct.unpack_from("<%df" % nt, b, r.p); r.p += 4 * nt
            qq = []
            for k in range(nq):                     # .ukx -> .psa axes: (x,-y,z,-w)
                qq += [q[4 * k], -q[4 * k + 1], q[4 * k + 2], -q[4 * k + 3]]
            pp = []
            for k in range(npos):
                pp += [p[3 * k], -p[3 * k + 1], p[3 * k + 2]]
            tracks.append({"q": qq, "p": pp, "t": list(t)})
        bones = [self.bones[k] if 0 <= k < len(self.bones) else "" for k in bone_idx] if bone_idx else self.bones
        return {"name": real, "rate": rate, "frames": frames, "bones": bones[:len(tracks)], "tracks": tracks}


class SoldierAnims(MeshAnims):
    def __init__(self, kf_dir):
        super().__init__(os.path.join(kf_dir, "Animations", "KF_Soldier_Trip.ukx"), "Soldier_Animations_Trip")


# ----------------------------------------------------------------------------
# helpers for opening an installed character
# ----------------------------------------------------------------------------
def texture_status(kf_dir, ref):
    """{'ref','dds','cls','problem'}: what the game would load for a material ref."""
    out = {"ref": ref, "dds": None, "cls": None, "problem": None}
    if not ref:
        out["problem"] = "not set"
        return out
    pkg = ref.split(".")[0]
    utx = find_utx(kf_dir, pkg)
    if not utx:
        out["problem"] = "Textures\\%s.utx is missing" % pkg
        return out
    out["cls"] = export_class(kf_dir, ref)
    if not out["cls"]:
        out["problem"] = "%s is not in %s.utx" % (ref.split(".")[-1], pkg)
        return out
    try:
        out["dds"] = kf_vfs.game(ref) if kf_vfs.exists(kf_vfs.game(ref)) else None
    except Exception as e:  # noqa: BLE001
        out["problem"] = "can't read %s (%s)" % (ref, e)
        return out
    if not out["dds"]:
        out["problem"] = "%s has no DXT1/3/5 texture to preview" % ref
    return out


def mesh_scale(kf_dir, mesh_ref):
    """The SkeletalMesh Scale (X) stored in Animations\\<pkg>.ukx, or None."""
    pkg, name = mesh_ref.split(".", 1)
    ukx = mesh_file(kf_dir, pkg)
    if not ukx:
        return None
    try:
        from kf_ukxmesh import read_mesh
        sx = read_mesh(ukx, name.split(".")[-1], bones_only=True)["scale"][0]
    except Exception:  # noqa: BLE001
        return None
    return sx if 0.01 < sx < 100 else None


def mesh_file(kf_dir, pkg):
    """The package file a mesh package is in: Animations\\<pkg>.ukx, or System\\<pkg>.u for a one-file mod that keeps
    its mesh (and textures) inside its script package. None if neither exists."""
    for folder, ext in (("Animations", ".ukx"), ("System", ".u")):
        p = os.path.join(kf_dir, folder, pkg + ext)
        if os.path.isfile(p):
            return p
    return None


def mesh_in_u(kf_dir, mesh_ref):
    """True when the mesh is not in a .ukx but inside System\\<pkg>.u."""
    pkg, _, name = mesh_ref.partition(".")
    if os.path.isfile(os.path.join(kf_dir, "Animations", pkg + ".ukx")):
        return False
    u = os.path.join(kf_dir, "System", pkg + ".u")
    try:
        from kf_ukxmesh import export_paths
        return os.path.isfile(u) and export_paths(u).get(name.split(".")[-1].lower()) == "SkeletalMesh"
    except Exception:  # noqa: BLE001
        return False


def ukx_exists(kf_dir, mesh_ref):
    return os.path.isfile(os.path.join(kf_dir, "Animations", mesh_ref.split(".")[0] + ".ukx")) or mesh_in_u(kf_dir, mesh_ref)


def lewis_skins(kf_dir):
    """[BodySkin, FaceSkin] of Corporal_Lewis.upl (Skins[0], Skins[1] in game)."""
    body, face = "KF_Soldier_Trip_T.Uniforms.brit_soldier_I_cmb", "KFCharacters.GasMaskShader"
    try:
        upl = open(os.path.join(kf_dir, "System", "Corporal_Lewis.upl"), encoding="latin-1").read()
        body = _ref(upl, r"BodySkin=([\w.]+)") or body
        face = _ref(upl, r"FaceSkin=([\w.]+)") or face
    except OSError:
        pass
    return [body, face]

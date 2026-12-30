"""
kf_compile.py - the Compile tab: script packages for a character that is already in the game folder.

  Client-sided:  <Name>Mod.u with only Species, SoundGroup and VoicePack (no PlayerRecordClass - that
                 would get the client mod greylisted), plus a .upl edit: the original Player= line is
                 commented out with '/', the new one goes on line 4.
  ServerPerks:   <Name>ModSP.u with the PlayerRecordClass as well (for ServerPerks CustomCharacters).

The classes are generated from what the packages really contain: the mesh and its skins from the
.ukx, portrait / sleeves from the .utx, and every voice slot pointed at the .uax's own group (custom
names and sub-packages included). EditPackages in KillingFloor.ini is added only for the compile and
the ini is put back byte for byte afterwards.
"""
import json
import os
import re
import shutil
import subprocess

import kf_charmod as cm
import kf_guid
import kf_journal
import kf_paths
import kf_voice
from kf_ukxmesh import package_index, read_mesh, export_paths

OFFICIAL_UKX_EXTRA = {n.lower() for n in (
    "22PatchMesh Foundry_anim FrightYard_SKM Gear_anm HillbillyHorror_anim Patch2Anims Pier_anim Yahct_Anim").split()}
OFFICIAL_UKX = re.compile(
    r"(kfboss|kfcharactermodels|kfcharactersb|kfmapobjects|kfsoldiers|kfvehiclemodels|kfweaponmodels"
    r"|kf_(freaks2?_trip.*|gibbs_trip|ijc_.*|mac10mpanims|rachelc_anim|ringmaster_trip|robotdance|soldier_trip"
    r"|weapons.*|wep_.*|wp3rd.*))$")
MATERIALS = {"Shader", "Texture", "Combiner", "FinalBlend", "TexEnvMap", "TexPanner", "TexRotator", "TexOscillator",
             "TexScaler", "Material", "ConstantColor", "FadeColor", "ColorModifier", "MaterialSwitch", "Cubemap"}


def is_official_ukx(stem):
    s = stem.lower()
    # not every KF_ package is the game's own (KF_FEAR_Chars is a mod), so match the stock names
    return bool(OFFICIAL_UKX.match(s)) or s in OFFICIAL_UKX_EXTRA


OFFICIAL_UTX = re.compile(
    r"(kf(characters|fonts|gui|interfacecontent|killmenow|levelpreviews|mapendtextures|materials|patch2|portraits"
    r"|storygame_tex|thumbs|urbanskin|x|zed_fx_t|portal_t)"
    r"|kf_(dlc|fx_.*|ijc_.*|interfaceart_tex|mac10mptex|rachelc_mat|sirensbelch_t|soldier.*_t|solider.*_t|specimens_.*"
    r"|swansong_tex|weapons.*|icetunnel_t|generic_t|gore_trip_t_two))$")


def is_official_utx(stem):
    """One of Killing Floor's own texture packages (the official sleeves live in them)."""
    return bool(OFFICIAL_UTX.match(stem.lower()))


def is_official_sleeves(ref):
    """The game's own sleeves; some sit in a DLC's package that is_official_utx does not know."""
    from kf_sleeves import OFFICIAL_SLEEVES
    return is_official_utx((ref or "").split(".")[0]) or (ref or "").lower() in {s["ref"].lower() for s in OFFICIAL_SLEEVES}


def is_official_uax(fname):
    """One of Killing Floor's own sound packages (its character voicepacks included)."""
    import kf_character_tool
    f = fname.lower() if fname.lower().endswith(".uax") else fname.lower() + ".uax"
    return f in kf_character_tool.Api.OFFICIAL_UAX or f in kf_character_tool.Api.OFFICIAL_VOICE


def _official(folder, p):
    return is_official_ukx(p) if folder == "Animations" else is_official_utx(p)


# ----------------------------------------------------------------------------
# what is in the packages
# ----------------------------------------------------------------------------
def _paths(path):
    """{object name (lower): full dotted path} for every export and import of a package."""
    names, imps, exps = package_index(path)
    own = os.path.splitext(os.path.basename(path))[0]
    out = {}

    def exp_path(i):
        parts = []
        while i > 0:
            e = exps[i - 1]
            parts.append(e[1]); i = e[4]
        return ".".join([own] + parts[::-1])

    def imp_path(i):
        parts = []
        while i < 0:
            c, outer, n = imps[-i - 1]
            parts.append(n); i = outer
        return ".".join(parts[::-1])

    for k, e in enumerate(exps):
        out.setdefault(("exp", e[1].lower()), (e[0], exp_path(k + 1)))
    for k, im in enumerate(imps):
        out.setdefault(("imp", im[2].lower()), (im[0], imp_path(-k - 1)))
    return out


_RIGGED = {}      # (path, date, mesh) -> has the character skeleton; kept in memory only


def _is_character(path, mesh):
    key = (path, os.stat(path).st_mtime_ns, mesh)
    if key not in _RIGGED:
        import kf_gamedata
        try:
            _RIGGED[key] = not kf_gamedata.mesh_rig_error(path, mesh)
        except Exception:  # noqa: BLE001
            _RIGGED[key] = True              # unreadable: listed, so opening it says why
    return _RIGGED[key]


def list_meshes(kf_dir):
    """Custom character meshes in Animations: [{'ukx', 'mesh', 'ref', 'name'}].
    Meshes without the KF character skeleton (weapons, props) are left out."""
    anim = os.path.join(kf_dir, "Animations")
    out = []
    for f in sorted(os.listdir(anim) if os.path.isdir(anim) else [], key=str.lower):
        stem, ext = os.path.splitext(f)
        if ext.lower() != ".ukx" or is_official_ukx(stem):
            continue
        try:
            meshes = [e[1] for e in package_index(os.path.join(anim, f))[2] if e[0] == "SkeletalMesh"]
            full = {}                                      # mesh name -> 'Group.Mesh' when it sits in a group
            for path, cls in export_paths(os.path.join(anim, f), keep_case=True).items():
                if cls == "SkeletalMesh":
                    full.setdefault(path.rsplit(".", 1)[-1], path)
        except Exception:  # noqa: BLE001
            continue
        for m in meshes:
            if not _is_character(os.path.join(anim, f), m):
                continue
            name = m if len(meshes) > 1 else re.sub(r"_[AH]$", "", stem, flags=re.I)
            name = re.sub(r"[^A-Za-z0-9_]", "_", re.sub(r"_Mesh$", "", name, flags=re.I))
            ref = stem + "." + full.get(m, m)            # the exact path: a mesh in a group is Pkg.Group.Mesh
            out.append({"ukx": f, "mesh": m, "ref": ref, "name": name})
    return out


def mesh_skins(kf_dir, ukx, mesh):
    """Full material paths of the mesh's slots, in slot order (Skins[0] = body, [1] = face)."""
    path = os.path.join(kf_dir, "Animations", ukx)
    mats = read_mesh(path, mesh, bones_only=True)["materials"]
    paths = _paths(path)
    out = []
    for m in mats:
        hit = paths.get(("imp", m.lower())) or paths.get(("exp", m.lower()))
        out.append(hit[1] if hit and hit[0] in MATERIALS else None)
    return out


def find_texture(kf_dir, pkg_file, words, folder="Textures", group=None, who=None):
    """Full path of the first texture in a package whose name contains any of `words`; the one named after the
    character `who` comes first, whichever group it is in, then one inside `group` (a package several characters share)."""
    path = os.path.join(kf_dir, folder, pkg_file)
    if not os.path.isfile(path):
        return None
    first = None
    if who:
        for (kind, low), (cls, full) in _paths(path).items():
            if kind == "exp" and cls in MATERIALS and any(w in low for w in words) and low.split(".")[-1].startswith(who.lower() + "_"):
                return full
    for (kind, low), (cls, full) in _paths(path).items():
        if kind == "exp" and cls in MATERIALS and any(w in low for w in words):
            if not group or ".%s." % group.lower() in full.lower():
                return full
            first = first or full
    return first


def live_ref(kf_dir, ref):
    """`ref` when its package really holds it; the object's new path when it only moved to another group of the same
    package (Rem_T.Rem.Rem_Body_Shader -> Rem_T.Rem_Body_Shader); None when it is gone."""
    if not ref or "." not in ref:
        return None
    pkg, rest = ref.split(".", 1)
    for folder, ext in (("Textures", ".utx"), ("Animations", ".ukx"), ("System", ".u")):
        path = os.path.join(kf_dir, folder, pkg + ext)
        if not os.path.isfile(path):
            continue
        try:
            have = {p.lower(): p for p in export_paths(path, MATERIALS, keep_case=True)}
        except Exception:  # noqa: BLE001
            return ref                       # unreadable: UCC decides
        if rest.lower() in have:
            return ref
        leaf = rest.split(".")[-1].lower()
        same = [p for low, p in have.items() if low.split(".")[-1] == leaf]
        return "%s.%s" % (pkg, same[0]) if len(same) == 1 else None
    return None


def heal_refs(kf_dir, text):
    """Class text read back from a compiled .u: a material that moved to another group of its texture package since then
    is named where it is now, so that one outdated character can't stop the whole package from compiling."""
    def fix(m):
        ref = m.group(2)
        return m.group(0) if is_official_utx(ref.split(".")[0]) else "%s'%s'" % (m.group(1), live_ref(kf_dir, ref) or ref)
    return re.sub(r"\b(Material|%s)'([\w.]+)'" % "|".join(sorted(MATERIALS)), fix, text)


def voice_path(kf_dir, name):
    """Where a voicepack file is: Sounds\\<name>.uax - or, for a mod that keeps its sounds in the mesh package, Animations\\<name>.ukx."""
    return os.path.join(kf_dir, "Animations" if name.lower().endswith(".ukx") else "Sounds", name)


def voice_refs(kf_dir, uax, group=None):
    """{template group: full path of the .uax group that fills that slot}.
    group: only the sound groups inside that sub-package ('' = the ones outside any); None = all."""
    path = voice_path(kf_dir, uax)
    u = kf_voice.read_uax(path)
    slots = kf_voice.slot_map(kf_dir, uax)
    paths = _paths(path)
    if not kf_voice.is_multi_set(u, slots):
        group = None                       # one voice spread over sub-packages: every sound group belongs to it
    out = {}
    for g in u["groups"]:
        if group is not None and (u["outer"].get(g) or "") != group:
            continue
        canon = slots.get(g) or kf_voice.stem_group(g + "_1") or (g if g in kf_voice.GROUPS else None)
        if not canon and "_" in g:            # a voicepack shared by several characters: Wak_MEDIC -> MEDIC
            rest = g.split("_", 1)[1]
            canon = kf_voice.stem_group(rest + "_1") or (rest if rest in kf_voice.GROUPS else None)
        if canon and canon not in out:
            out[canon] = paths[("exp", g.lower())][1]
    return out


# ----------------------------------------------------------------------------
# .upl files (client-sided characters replace one of these)
# ----------------------------------------------------------------------------
def _player_fields(line):
    body = line[line.index("(") + 1:line.rindex(")")]
    return {m.group(1).lower(): (m.group(3) if m.group(3) is not None else m.group(2))
            for m in re.finditer(r'(\w+)=("([^"]*)"|[^,]*)', body)}


_OFFICIAL_UPL = None


def official_upl_line(upl):
    """The game's own Player= line of a stock character (assets/official_upl.json, taken from the verified game files),
    or None. A modder may overwrite a stock .upl without leaving the original line in it: this is what it goes back to."""
    global _OFFICIAL_UPL
    if _OFFICIAL_UPL is None:
        try:
            with open(os.path.join(kf_paths.ASSETS, "official_upl.json"), encoding="utf-8") as fh:
                _OFFICIAL_UPL = {k.lower(): v for k, v in json.load(fh).items()}
        except Exception:  # noqa: BLE001
            _OFFICIAL_UPL = {}
    return _OFFICIAL_UPL.get(upl.lower())


def _same_line(a, b):
    return re.sub(r"\s+", "", a or "").lower() == re.sub(r"\s+", "", b or "").lower()


def list_upls(kf_dir, own_package=None):
    """Every System\\*.upl with what it shows now and whether a mod already took it over."""
    import kf_gamedata
    system = os.path.join(kf_dir, "System")
    custom = kf_gamedata.custom_packages(kf_dir)
    out = []
    for f in sorted(os.listdir(system), key=str.lower):
        if not f.lower().endswith(".upl") or f.lower() in kf_paths.UNUSABLE_UPL:
            continue
        lines = open(os.path.join(system, f), encoding="latin-1").read().splitlines()
        active = next((l.strip() for l in lines if l.strip().lower().startswith("player=(")), None)
        original = next((l.strip()[1:] for l in lines if l.strip().lower().startswith("/player=(")), None)
        if not active:
            continue
        if not original:         # overwritten by a mod without the original line kept: the game's own one is known
            stock = official_upl_line(f)
            original = stock if stock and not _same_line(stock, active) else None
        d = _player_fields(active)
        sp_pkg = (d.get("species") or "").split(".")[0].lower()
        taken = sp_pkg in custom and sp_pkg != (own_package or "").lower()
        orig = _player_fields(original).get("portrait") if original else None
        out.append({"file": f, "default": d.get("defaultname", os.path.splitext(f)[0]), "portrait": d.get("portrait"),
                    "orig_portrait": orig or d.get("portrait"),
                    "species": d.get("species"), "mesh": d.get("mesh"), "body": d.get("bodyskin"), "sex": d.get("sex", ""),
                    "taken_by": sp_pkg and d.get("species").split(".")[0] if taken else None,
                    "ours": sp_pkg == (own_package or "").lower(), "modified": bool(original),
                    "sp_only": bool(sp_pkg and (sp_pkg.endswith("modsp") or (sp_pkg in custom and has_records(custom[sp_pkg]))))})
    return out


def write_upl(kf_dir, upl, fields, log, dest=None):
    """Line 1 [Public], line 2 the original Player= line commented out with '/', line 3 empty,
    line 4 the new Player= line (the original's settings with our mesh, species and skins).
    dest: a folder to write the .upl into instead of the game's System folder (the game's one is only read)."""
    path = os.path.join(kf_dir, "System", upl)
    lines = open(path, encoding="latin-1").read().splitlines()
    original = next((l.strip()[1:] for l in lines if l.strip().lower().startswith("/player=(")), None) \
        or next((l.strip() for l in lines if l.strip().lower().startswith("player=(")), None)
    if not original:
        raise RuntimeError("%s has no Player= line" % upl)
    new = original
    for key, value in fields.items():
        pat = re.compile(r'(?i)(?<=[(,])(%s=)("[^"]*"|[^,)]*)' % key)
        if pat.search(new):
            new = pat.sub(lambda m: m.group(1) + value, new, count=1)
        else:
            new = new[:-1] + ",%s=%s)" % (key, value)
    out = os.path.join(dest, upl) if dest else path
    with open(out, "w", encoding="latin-1", newline="\r\n") as fh:
        fh.write("\n".join(["[Public]", "/" + original, "", new]) + "\n")
    log("  %s: original line commented out, character on line 4" % upl)


# ----------------------------------------------------------------------------
# class defaults (to follow species -> voice pack -> the .uax its sounds are in)
# ----------------------------------------------------------------------------
def _u_path(kf_dir, pkg):
    system = os.path.join(kf_dir, "System")
    p = os.path.join(system, pkg + ".u")
    if os.path.isfile(p):
        return p
    low = (pkg + ".u").lower()
    for f in os.listdir(system):
        if f.lower() == low:
            return os.path.join(system, f)
    return None


# In-memory only (nothing is written to disk): every mod asks about KFMod.u, KFGui.u and its own package,
# and parsing those in Python is what made the start slow. Dropped whenever the mod list is reloaded.
_PKG_MEM = {}
_DEF_MEM = {}


def clear_memory():
    _PKG_MEM.clear()
    _DEF_MEM.clear()


def _stamp(u):
    st = os.stat(u)
    return (u, st.st_mtime_ns, st.st_size)


def class_defaults(kf_dir, pkg, cls, want, depth=0):
    key = None
    try:
        u = _u_path(kf_dir, pkg)
        if u:
            key = (_stamp(u), cls.lower(), tuple(want))
            if key in _DEF_MEM:
                return dict(_DEF_MEM[key])
    except OSError:
        key = None
    try:
        out = _class_defaults(kf_dir, pkg, cls, want, depth)
    except Exception:  # noqa: BLE001  (an unreadable package: nothing known)
        return {}
    if key is not None:
        _DEF_MEM[key] = dict(out)
    return out


def _parsed(u):
    """(bytes, names, imports, export rows) of a package, parsed once per file version."""
    from kf_defaults import _Reader, _package_tables
    from kf_utx import package_imports
    k = _stamp(u)
    hit = _PKG_MEM.get(k)
    if hit:
        return hit
    b = open(u, "rb").read()
    r = _Reader(b, 12)
    ncount, noff, ecount, eoff, icount, ioff = [r.i32() for _ in range(6)]
    names, _ = _package_tables(b)
    imps = package_imports(u)
    r.p = eoff
    exps = []
    for _ in range(ecount):
        c, sup = r.ci(), r.ci(); r.i32(); name = r.ci(); r.i32(); size = r.ci()
        off = r.ci() if size > 0 else 0
        exps.append((c, sup, names[name], size, off))
    if len(_PKG_MEM) > 12:                       # a few big packages at a time is plenty
        _PKG_MEM.clear()
    _PKG_MEM[k] = (b, names, imps, exps)
    return _PKG_MEM[k]


_ROWS_MEM = {}      # (package file version, class) -> its defaultproperties rows; in memory only


def _class_defaults(kf_dir, pkg, cls, want, depth=0):
    """{prop: value} for the props in `want` set in a class's defaultproperties, parents included
    (also across packages). Object refs come back as their full path, strings as text."""
    import struct
    from kf_defaults import _Reader, _package_tables
    from kf_utx import package_imports
    u = _u_path(kf_dir, pkg)
    if not u or depth > 8:
        return {}
    b, names, imps, exps = _parsed(u)

    def full(i):
        parts = []
        while i < 0:
            c, outer, n = imps[-i - 1]
            parts.append(n); i = outer
        return ".".join(reversed(parts))

    want_idx = {names.index(w): w for w in want if w in names}
    none = names.index("None") if "None" in names else -1
    out = {}
    target = next((i for i, e in enumerate(exps) if e[0] == 0 and e[2].lower() == cls.lower()), None)
    seen = set()
    while target is not None and target not in seen:
        seen.add(target)
        c, sup, name, size, off = exps[target]
        d = b[off:off + size]
        rows = []
        if size <= 16384:                  # the real defaultproperties block, not the first byte run that looks like a tag
            try:
                rkey = (_stamp(u), target)         # the same class is asked for again and again (each character, each set of props)
                rows = _ROWS_MEM.get(rkey)
                if rows is None:
                    if len(_ROWS_MEM) > 4000:
                        _ROWS_MEM.clear()
                    rows = _ROWS_MEM[rkey] = tuple(_default_props(b, names, imps, exps, d, pkg))
            except Exception:  # noqa: BLE001
                rows = ()
        for row in rows:
            m = re.match(r"\s*(\w+)(?:\((\d+)\))?=(.*)$", row)
            if not m or m.group(1) not in want or m.group(1) in out:
                continue
            v = m.group(3)
            ref = re.match(r"(\w+)'([\w.]+)'$", v)
            if ref and ref.group(1) != "Object":
                out[m.group(1)] = ref.group(2)
            elif v.startswith('"') and v.endswith('"'):
                out[m.group(1)] = v[1:-1].replace('\\"', '"')
        for p in range(len(d)) if not rows else ():
            rr = _Reader(d, p)
            try:
                n = rr.ci()
            except Exception:  # noqa: BLE001
                continue
            if n not in want_idx or want_idx[n] in out:
                continue
            try:
                info = rr.u8(); t = info & 0xF; si = (info >> 4) & 7
                size_v = {0: 1, 1: 2, 2: 4, 3: 12, 4: 16}.get(si)
                if si == 5: size_v = rr.u8()
                elif si == 6: size_v = struct.unpack_from("<H", d, rr.p)[0]; rr.p += 2
                elif si == 7: size_v = rr.i32()
                if info & 0x80 and t != 3:
                    rr.u8()
                start = rr.p
                # the value must be followed by another tag or None, or it was not a tag
                after = _Reader(d, start + (size_v or 0)).ci()
                if not (after == none or 0 <= after < len(names)):
                    continue
                if t == 5:
                    v = _Reader(d, start).ci()
                    if v < 0:
                        out[want_idx[n]] = full(v)
                elif t == 13:
                    sr = _Reader(d, start); ln = sr.ci()
                    if 0 < ln <= 256:
                        out[want_idx[n]] = d[sr.p:sr.p + ln].split(b"\0")[0].decode("latin-1")
            except Exception:  # noqa: BLE001
                continue
        target = sup - 1 if sup > 0 else None
        if sup < 0:                                        # parent class in another package
            parent = full(sup).split(".")
            rest = class_defaults(kf_dir, parent[0], parent[-1], [w for w in want if w not in out], depth + 1)
            for k2, v2 in rest.items():
                out.setdefault(k2, v2)
    return out


VOICE_PROPS = ["SupportSound", "AcknowledgmentSound", "AlertSound", "DirectionSound", "InsultSound", "AutomaticSound"]


def voice_uax(kf_dir, voice_class):
    """The .uax file(s) a voice pack class ('Pkg.Class') takes its sounds from."""
    if "." not in voice_class:
        return []
    pkg, cls = voice_class.split(".", 1)
    refs = class_defaults(kf_dir, pkg, cls, VOICE_PROPS)
    sounds = os.path.join(kf_dir, "Sounds")
    have = {f.lower(): f for f in os.listdir(sounds)} if os.path.isdir(sounds) else {}
    anims = os.path.join(kf_dir, "Animations")
    own = {f.lower(): f for f in os.listdir(anims) if f.lower().endswith(".ukx")} if os.path.isdir(anims) else {}

    def file_of(v):
        pkg = v.split(".")[0]
        return have.get((pkg + ".uax").lower()) or own.get((pkg + ".ukx").lower()) or pkg + ".uax"
    return sorted({file_of(v) for v in refs.values() if re.match(r"^[A-Za-z_]\w*\.[\w.]+$", v)})     # a value that is not a plain Pkg.Name is not a reference


def voice_group(kf_dir, voice_class):
    """The sub-package of the .uax its sound groups sit in ('' = none), from the voice pack class."""
    if "." not in voice_class:
        return ""
    pkg, cls = voice_class.split(".", 1)
    refs = class_defaults(kf_dir, pkg, cls, VOICE_PROPS)
    for v in refs.values():
        parts = v.split(".")
        if len(parts) >= 3:
            return parts[1]
    return ""


def _split_top(body):
    """A .upl line's fields: split on the commas that are not inside quotes or brackets."""
    out, cur, depth, quote = [], "", 0, False
    for ch in body:
        if ch == '"':
            quote = not quote
        elif not quote and ch in "([":
            depth += 1
        elif not quote and ch in ")]":
            depth -= 1
        if ch == "," and not quote and depth == 0:
            out.append(cur.strip()); cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def format_upl(text):
    """A .upl keeps each character on one or two long lines: one field per line instead."""
    out = []
    for line in text.replace("\r\n", "\n").split("\n"):
        m = re.match(r"^(\s*/?\w+)\s*=\s*\((.*)\)\s*$", line)
        if not m:
            out.append(line.rstrip())
            continue
        out.append(m.group(1) + "=(")
        fields = _split_top(m.group(2))
        out += ["    " + f + ("," if i < len(fields) - 1 else "") for i, f in enumerate(fields)]
        out.append(")")
    return "\n".join(out).strip("\n") + "\n"


def upl_info(kf_dir, upl):
    """What a .upl character uses now: script package, mesh, voicepack and texture package (with files)."""
    from kf_defaults import find_utx
    path = os.path.join(kf_dir, "System", upl)
    lines = open(path, encoding="latin-1").read().splitlines()
    active = next((l.strip() for l in lines if l.strip().lower().startswith("player=(")), "")
    d = _player_fields(active) if active else {}
    species = d.get("species") or ""
    pkg = species.split(".")[0]

    def where(name, folder, ext):
        if not name:
            return "-"
        p = os.path.join(kf_dir, folder, name + ext)
        return "%s  (%s\\%s%s)" % (name, folder, name, ext) if os.path.isfile(p) else name

    mesh = d.get("mesh") or ""
    tex_pkg = (d.get("bodyskin") or "").split(".")[0]
    tex_file = find_utx(kf_dir, tex_pkg) if tex_pkg else None
    # the voice: the species decides (MaleVoice / FemaleVoice by the record's Sex), else VoiceClassName
    female = (d.get("sex") or "").lower().startswith("f")
    voice_cls = ""
    if "." in species:
        sp = class_defaults(kf_dir, pkg, species.split(".", 1)[1], ["MaleVoice", "FemaleVoice"])
        voice_cls = sp.get("FemaleVoice" if female else "MaleVoice") or sp.get("MaleVoice") or ""
    voice_cls = voice_cls or d.get("voiceclassname") or ""
    try:
        files = voice_uax(kf_dir, voice_cls)
    except Exception:  # noqa: BLE001
        files = []
    voice = ("%s  (%s)" % (voice_cls, ", ".join("Sounds\\" + f for f in files))) if files else (voice_cls or "-")
    return {
        "file": upl, "name": d.get("defaultname", os.path.splitext(upl)[0]),
        "package": ("%s  (System\\%s.u)" % (pkg, pkg)) if pkg else "-",
        "species": species or "-",
        "character": (where(mesh.split(".")[0], "Animations", ".ukx") if mesh else "-") + (" > " + mesh.split(".", 1)[1] if "." in mesh else ""),
        "voicepack": voice or "-",
        "textures": ("%s  (%s)" % (tex_pkg, os.path.relpath(tex_file, kf_dir))) if tex_file else (tex_pkg or "-"),
        "modified": any(l.strip().lower().startswith("/player=(") for l in lines),
    }


def restore_upl(kf_dir, upl, keep_mod=True):
    """Back to the game's character: the commented-out original line becomes the only Player= line."""
    path = os.path.join(kf_dir, "System", upl)
    lines = open(path, encoding="latin-1").read().splitlines()
    original = next((l.strip()[1:] for l in lines if l.strip().lower().startswith("/player=(")), None)
    active = next((l.strip() for l in lines if l.strip().lower().startswith("player=(")), None)
    if not original:
        stock = official_upl_line(upl)
        if not stock or _same_line(stock, active):
            raise RuntimeError("%s has no original line to restore (it was not changed this way)" % upl)
        original = stock
    with open(path, "w", encoding="latin-1", newline="\r\n") as fh:
        # the mod's line stays as /ModPlayer=: the character remains in the list and Undo can put it back
        fh.write("[Public]\n" + original + "\n" + ("/Mod" + active + "\n" if active and keep_mod else ""))


def restore_slots_of(kf_dir, pkg, log):
    """A character package was deleted: every vanilla slot whose active line uses a mesh of it goes back to the game's
    own character (the mod's line is not remembered). Returns the .upl files that were restored."""
    system = os.path.join(kf_dir, "System")
    done = []
    if not os.path.isdir(system):
        return done
    pat = re.compile(r"mesh=%s\." % re.escape(pkg.lower()))
    for f in sorted(os.listdir(system)):
        if not f.lower().endswith(".upl"):
            continue
        lines = open(os.path.join(system, f), encoding="latin-1").read().splitlines()
        active = next((l for l in lines if l.strip().lower().startswith("player=(")), None)
        if active and pat.search(active.lower().replace('"', "").replace(" ", "")):
            try:
                restore_upl(kf_dir, f, False)
            except RuntimeError as e:
                log("  %s: %s" % (f, e))
                continue
            done.append(f)
            log("  %s: back to the game's own character" % f)
    return done


def forget_modplayer(kf_dir, share, removed, log):
    """A character taken out of a collection is gone for good: no .upl keeps a remembered /ModPlayer= line of it."""
    system = os.path.join(kf_dir, "System")
    pats = [(share + sfx + "." + ch + "Species").lower() for ch in removed for sfx in ("", "SP")]
    for f in os.listdir(system):
        if not f.lower().endswith(".upl"):
            continue
        p = os.path.join(system, f)
        lines = open(p, encoding="latin-1").read().splitlines()
        keep = [l for l in lines if not (l.strip().lower().startswith("/modplayer=(")
                                         and any(("species=" + x) in l.lower().replace('"', "").replace(" ", "") for x in pats))]
        if len(keep) != len(lines):
            with open(p, "w", encoding="latin-1", newline="\r\n") as fh:
                fh.write("\n".join(keep) + "\n")
            log("  %s: forgot the removed character" % f)


def reapply_upl(kf_dir, upl):
    """Undo of restore_upl: the remembered /ModPlayer= line is the character on this slot again."""
    path = os.path.join(kf_dir, "System", upl)
    lines = open(path, encoding="latin-1").read().splitlines()
    original = next((l.strip() for l in lines if l.strip().lower().startswith("player=(")), None)
    mod = next((l.strip()[4:] for l in lines if l.strip().lower().startswith("/modplayer=(")), None)
    if not original or not mod:
        raise RuntimeError("%s has no character to put back" % upl)
    with open(path, "w", encoding="latin-1", newline="\r\n") as fh:
        fh.write("\n".join(["[Public]", "/" + original, "", mod]) + "\n")


# ----------------------------------------------------------------------------
# sources
# ----------------------------------------------------------------------------
def _voicepack_uc(cls, refs):
    out = ["class %s extends KFVoicePack;" % cls, "", "defaultproperties", "{"]
    for prop, slots in kf_voice.SLOTS.items():
        if isinstance(slots, str):
            continue
        for i, g in enumerate(slots):
            if refs.get(g):
                out.append("\t%s(%d)=Sound'%s'" % (prop, i, refs[g]))
        out.append("")
    return "\r\n".join(out).rstrip() + "\r\n}\r\n"


def _soundgroup_uc(cls, refs):
    out = ["class %s extends KFMaleSoundGroup;" % cls, "", "defaultproperties", "{"]
    if refs.get("Pain"):
        out.append("     BreathingSound=Sound'%s'" % refs["Pain"])
    for i in range(5):
        if refs.get("Death"):
            out.append("     DeathSounds(%d)=Sound'%s'" % (i, refs["Death"]))
    for i in range(6):
        if refs.get("Pain"):
            out.append("     PainSounds(%d)=Sound'%s'" % (i, refs["Pain"]))
    return "\r\n".join(out) + "\r\n}\r\n"


def material_literal(kf_dir, ref):
    """Texture'Pkg.Group.Name' - or Shader'...' (Mr Magma's and Voltage's sleeves are shaders)."""
    import kf_gamedata
    try:
        cls = kf_gamedata.texture_status(kf_dir, ref).get("cls")
    except Exception:  # noqa: BLE001
        cls = None
    return "%s'%s'" % (cls if cls in ("Shader", "Combiner") else "Texture", ref)


def _species_uc(cls, pkg, parent, sleeves, female=False, own_voice=True):
    """sleeves: a material literal (material_literal) or None."""
    out = ["class %s extends %s;" % (cls, parent), ""]
    ref = sleeves.split("'")[1] if sleeves else ""
    if is_official_sleeves(ref):
        out += ['#exec obj load file="%s.utx"' % ref.split(".")[0], ""]
    out += ["defaultproperties", "{"]
    if sleeves:
        out.append("    SleeveTexture=%s" % sleeves)
    if not own_voice:                        # no voicepack chosen: KF's stock voice
        v, g = ("KFMod.KFVoicePackFemale", "KFMod.KFFemaleSoundGroup") if female else ("KFMod.KFVoicePack", "KFMod.KFMaleSoundGroup")
        out += ['    MaleVoice="%s"' % v, '    FemaleVoice="%s"' % v, '    MaleSoundGroup="%s"' % g, '    FemaleSoundGroup="%s"' % g]
        return "\r\n".join(out) + "\r\n}\r\n"
    for k in ("MaleVoice", "FemaleVoice"):
        out.append('    %s="%s.%sVoicePack"' % (k, pkg, cls[:-len("Species")]))
    for k in ("MaleSoundGroup", "FemaleSoundGroup"):
        out.append('    %s="%s.%sSoundGroup"' % (k, pkg, cls[:-len("Species")]))
    return "\r\n".join(out) + "\r\n}\r\n"


def _record_uc(name, pkg, job):
    ukx, utx = os.path.splitext(job["ukx"])[0], os.path.splitext(job["utx"])[0]   # utx may be the .ukx itself
    bio = (job.get("bio") or "").replace("\\", "\\\\").replace('"', '\\"').replace("\r", "").replace("\n", " ")
    bio = bio.encode("latin-1", "replace").decode("latin-1")
    skins = job["skins"]
    lines = [
        "class %s extends PlayerRecordClass;" % name, "",
        '#exec obj load file="%s.ukx"' % ukx] + (['#exec obj load file="%s.utx"' % utx] if job["utx"].lower().endswith(".utx") else []) + ["",
        "simulated static function xUtil.PlayerRecord FillPlayerRecord()", "{",
        "\tlocal xUtil.PlayerRecord PRE;", "",
        "\tPRE.Species = Class'%s.%sSpecies';" % (pkg, name),
        "\tPRE.MeshName = string(Mesh'%s');" % job["mesh_ref"],
        "\tPRE.BodySkinName = string(Material'%s');" % skins[0],
        "\tPRE.FaceSkinName = string(Material'%s');" % (skins[1] if len(skins) > 1 and skins[1] else skins[0]),
    ]
    if job.get("portrait"):
        lines.append("\tPRE.Portrait = Texture'%s';" % job["portrait"])
    lines += ['\tPRE.TextName = "%s";' % bio,
              ("\tPRE.VoiceClassName = string(Class'%s.%sVoicePack');" % (pkg, name)) if job["voice"] else
              ("\tPRE.VoiceClassName = \"KFMod.%s\";" % ("KFVoicePackFemale" if job.get("female") else "KFVoicePack")),
              '\tPRE.Sex = "%s";' % ("F" if job.get("female") else "M"),
              '\tPRE.Menu = "SP";', "\tPRE.Skeleton = string(Mesh'British_Soldier1');",
              '\tPRE.Ragdoll = "British_Soldier1";', "\treturn PRE;", "}"]
    return "\r\n".join(lines) + "\r\n"


def shared_check(kf_dir, share, name):
    names = {n.lower() for n in ([name] if isinstance(name, str) else name)}
    """A package shared by several characters is recompiled from its Classes folder, so every character
    already in it must have its sources there - else compiling would silently drop them.
    Returns the characters whose sources are missing."""
    lost = []
    for pkg in (share, share + "SP"):
        u = _u_path(kf_dir, pkg)
        if not u:
            continue
        have = {f.lower() for f in os.listdir(os.path.join(kf_dir, pkg, "Classes"))} \
            if os.path.isdir(os.path.join(kf_dir, pkg, "Classes")) else set()
        for cls in package_species(kf_dir, pkg):
            ch = cls[:-len("Species")] if cls.lower().endswith("species") else cls
            if ch.lower() not in names and (ch + "Species.uc").lower() not in have and ch not in lost:
                lost.append(ch)
    return lost


_DECOMP = {}


def _default_props(b, names, imps, exps, d, pkg):
    """The defaultproperties block of one class export, as text lines (empty if none can be read).
    UCC keeps a class's source text in the .u but not its defaultproperties, so those are rebuilt
    from the binary tags: byte / int / bool / float / object / name / string values."""
    import struct
    from kf_defaults import _Reader
    none = names.index("None") if "None" in names else -1

    def objref(v):
        if v < 0:
            c, outer, n = imps[-v - 1]
            parts, i = [n], outer
            while i < 0:
                _c, outer2, n2 = imps[-i - 1]
                parts.append(n2); i = outer2
            return c, ".".join(reversed(parts))
        if v > 0:
            return "Object", "%s.%s" % (pkg, exps[v - 1][2])
        return None, "None"

    def chain(p):
        r = _Reader(d, p)
        out = []
        while True:
            n = r.ci()
            if n == none:
                return out if out and r.p <= len(d) else None
            if not (0 <= n < len(names)):
                return None
            info = r.u8(); t = info & 0xF; si = (info >> 4) & 7
            if t not in (1, 2, 3, 4, 5, 6, 9, 13):
                return None
            size_v = {0: 1, 1: 2, 2: 4, 3: 12, 4: 16}.get(si)
            if si == 5: size_v = r.u8()
            elif si == 6: size_v = struct.unpack_from("<H", d, r.p)[0]; r.p += 2
            elif si == 7: size_v = r.i32()
            idx = None
            if info & 0x80 and t != 3:
                f = r.u8()
                idx = f if f < 0x80 else (((f & 0x3F) << 8) | r.u8()) if f < 0xC0 else None
                if idx is None:
                    return None
            start = r.p
            if t == 3:
                val = "True" if info & 0x80 else "False"; size_v = 0
            elif t == 1:
                val = str(d[start])
            elif t == 2:
                val = str(struct.unpack_from("<i", d, start)[0])
            elif t == 4:
                val = ("%g" % struct.unpack_from("<f", d, start)[0])
                val = val if "." in val or "e" in val else val + ".0"
            elif t == 5:
                c, path = objref(_Reader(d, start).ci())
                val = path if path == "None" else "%s'%s'" % (c if c and c != "Class" else "Class", path)
            elif t == 6:
                val = names[_Reader(d, start).ci()]
            elif t == 9:                      # a dynamic array of object refs: count, then one ref each
                ar = _Reader(d, start); cnt = ar.ci()
                if not 0 < cnt <= 64:
                    return None
                refs = [ar.ci() for _ in range(cnt)]
                if ar.p != start + (size_v or 0):
                    return None
                for k, v in enumerate(refs):
                    c, path = objref(v)
                    out.append((names[n], k, path if path == "None" else "%s'%s'" % (c or "Object", path)))
                r.p = start + (size_v or 0)
                continue
            else:
                sr = _Reader(d, start); ln = sr.ci()
                if not 0 <= ln <= 4096:
                    return None
                val = '"%s"' % d[sr.p:sr.p + ln].split(b"\0")[0].decode("latin-1").replace('"', '\\"')
            r.p = start + (size_v or 0)
            out.append((names[n], idx, val))
            if len(out) > 400 or r.p > len(d):
                return None

    cands = []
    for p in range(len(d)):
        try:
            c = chain(p)
        except Exception:  # noqa: BLE001
            continue
        if c:
            cands.append(c)
    # the longest run can start in the class header's bytes: those fake tags carry the name of a package or
    # object (Core, Lighting ...), a string full of control characters, or an object of this package itself
    # (a local variable such as PRE: never a default value) - drop them from the front
    objnames = {n.lower() for _c, _o, n in imps} | {e[2].lower() for e in exps}
    objnames.add(pkg.lower())
    # or a bare name (Lighting=Karma, ConfigName=Engine)
    junk = lambda e: (e[0].lower() in objnames or re.fullmatch(r"[A-Za-z_]\w*", e[2]) or e[2] == '""' or ".ScriptText'" in e[2] or re.fullmatch(r"-?[\d.e+-]+|True|False", e[2])
                      or e[2].startswith("Object'") or (e[2].startswith('"') and re.search(r"[^\x20-\x7e\t]", e[2])))

    def stripped(c):
        c = list(c)
        while c and junk(c[0]):            # (a real block starts with an object / string property)
            c.pop(0)
        return c
    # a fake tag in front can also swallow the real first tag (SupportSound(0), BreathingSound ...): the run that
    # starts right on a real tag is preferred to a longer one that only lines up after a fake start
    good = [c for c in cands if not junk(c[0])]
    best = max(good, key=len) if good else []
    longest = stripped(max(cands, key=len)) if cands else []
    best = list(longest if len(longest) > len(best) else best)
    if len(best) == 1 and not best[0][2].startswith(("\"", "Class'")) and "'" not in best[0][2]:
        return []                                  # one lone number: noise, not a real block
    arrays = {n for n, i, _v in best if i}         # the first element of an array carries no index
    seen = set()
    rows = []
    for n, i, v in best:
        if i is None and n in arrays and n not in seen:
            i = 0
        seen.add(n)
        rows.append("    %s%s=%s" % (n, "" if i is None else "(%d)" % i, v))
    return rows


def decompile_u(kf_dir, pkg):
    """{ClassName.uc: text} of a compiled package that has no source folder: the class text the .u keeps,
    plus a rebuilt defaultproperties block."""
    u = _u_path(kf_dir, pkg)
    if not u:
        return {}
    key = (u, _stamp(u))
    if key in _DECOMP:
        return _DECOMP[key]
    b, names, imps, exps = _parsed(u)
    out = {}
    for c, sup, name, size, off in exps:
        if c != 0:
            continue
        m = re.search(rb"class\s+" + re.escape(name.encode("latin-1")) + rb"\s+(?:extends|expands)[^\x00]*", b, re.I)
        if m:
            text = m.group(0).decode("latin-1").replace("\r\n", "\n").replace("\n", "\r\n").rstrip()
        else:                                # the author's .u keeps no script text: the class line is rebuilt from its header
            if sup > 0 and sup <= len(exps):
                sname = exps[sup - 1][2]
            elif sup < 0 and -sup <= len(imps):
                sname = imps[-sup - 1][2]
            else:
                continue
            text = "// rebuilt from the compiled .u: it keeps no script text, only the class and its default values" + "\r\n" + "class %s extends %s;" % (name, sname)
        props = []
        try:
            props = _default_props(b, names, imps, exps, b[off:off + size], pkg)
        except Exception:  # noqa: BLE001
            pass
        if props and "defaultproperties" not in text.lower():
            text += "\r\n\r\ndefaultproperties\r\n{\r\n" + "\r\n".join(props) + "\r\n}"
        out[name + ".uc"] = text + "\r\n"
    if len(_DECOMP) > 8:
        _DECOMP.clear()
    _DECOMP[key] = out
    return out


def shared_sources(kf_dir, share):
    """{folder: [.uc files]} of a shared package's two source folders (for the Sources viewer); a
    package without a source folder is read from its .u. Second value: the folders that came from a .u."""
    out, from_u, sides = {}, [], {}
    for pkg in (share, share + "SP"):
        d = os.path.join(kf_dir, pkg, "Classes")
        if os.path.isdir(d):
            out[pkg] = sorted(f for f in os.listdir(d) if f.lower().endswith(".uc"))
            has_record = any(re.search(r"extends\s+PlayerRecordClass", open(os.path.join(d, f), encoding="latin-1").read(4000), re.I)
                             for f in out[pkg])
        else:
            dec = decompile_u(kf_dir, pkg)
            if not dec:
                continue
            out[pkg] = sorted(dec)
            from_u.append(pkg)
            has_record = any(re.search(r"extends\s+PlayerRecordClass", t, re.I) for t in dec.values())
        # a PlayerRecordClass is what makes a mod graylisted: a package that holds one is the Server Perks one
        sides[pkg] = "sp" if has_record else "client"
    if sides.get(share) == "sp" and sides.get(share + "SP") == "sp":
        sides[share] = "client"                  # the author kept records in both: <Pkg> is still the client-sided one
    return out, from_u, sides


class scratch_sources:
    """The <Pkg> / <Pkg>_bak source folders a compile uses in the game folder are only working files. When the
    compile is over - done or failed - the ones it made are deleted, and a folder that was already there (the
    modder's own sources) is put back exactly as it was."""
    def __init__(self, kf_dir, pkgs, log=None):
        self.kf, self.log = kf_dir, log
        self.new, self.kept = [], []
        for p in dict.fromkeys(pkgs):
            root, bak, n = os.path.join(kf_dir, p), os.path.join(kf_dir, p + "_bak"), 2
            if os.path.isdir(root):
                while os.path.exists(bak):             # an older _bak is the modder's too: it stays as it is
                    bak = os.path.join(kf_dir, "%s_bak%d" % (p, n)); n += 1
                shutil.copytree(root, bak)             # saved once, before anything is rewritten
                self.kept.append((root, bak))
            else:
                self.new.append(root)

    def __enter__(self):
        self.note = kf_journal.note(self.kf, remove=self.new, move=[(b, r) for r, b in self.kept])
        self.note.__enter__()
        return self

    def __exit__(self, *exc):
        try:
            return self._put_back()
        finally:
            self.note.__exit__(*exc)

    def _put_back(self):
        for root, bak in self.kept:
            if os.path.isdir(bak):                     # the original, saved before the sources were rewritten
                shutil.rmtree(root, ignore_errors=True)
                os.replace(bak, root)
        for d in self.new:
            if os.path.isdir(d):
                shutil.rmtree(d, ignore_errors=True)   # not the Recycle Bin: they are only working files
        return False


def name_taken(kf_dir, name, own_ext=None):
    """Which file already uses <name> as a package name (one name per package for the whole game), or None.
    own_ext: the extension of the file being renamed - that kind of file is the caller's own check."""
    if name.lower() in cm.STOCK_PACKAGES:
        return "%s is a stock Killing Floor package name" % name
    for folder, ext in (("System", ".u"), ("Animations", ".ukx"), ("Textures", ".utx"), ("Sounds", ".uax"),
                        ("StaticMeshes", ".usx")):
        if ext != own_ext and os.path.isfile(os.path.join(kf_dir, folder, name + ext)):
            return "%s\\%s%s already uses that name" % (folder, name, ext)
    return None


def name_clash(kf_dir, pkg):
    """Why a NEW script package can't be called <pkg> (None when it can): a stock package, or another file type
    with the same package name (UnrealEd keeps one name per package)."""
    if pkg.lower() in cm.STOCK_PACKAGES:
        return "%s is a stock Killing Floor package" % pkg
    if os.path.isfile(os.path.join(kf_dir, "System", pkg + ".u")):
        return None                                    # an update of a package that is already there
    for folder, ext in (("Animations", ".ukx"), ("Textures", ".utx"), ("Sounds", ".uax"), ("StaticMeshes", ".usx")):
        if os.path.isfile(os.path.join(kf_dir, folder, pkg + ext)):
            return "%s\\%s%s already uses that name" % (folder, pkg, ext)
    return None


def check_sound_refs(kf_dir, pkgs):
    """Every Sound'Pkg.Name' a package's sources use must have its .uax (or .ukx) in the game: UCC would stop
    with one 'unresolved reference' error per sound. Returns {sound package: [classes that use it]}."""
    have = {f[:-4].lower() for sub in ("Sounds", "Animations") for f in (os.listdir(os.path.join(kf_dir, sub))
            if os.path.isdir(os.path.join(kf_dir, sub)) else []) if f.lower().endswith((".uax", ".ukx"))}
    bad = {}
    for pkg in pkgs:
        d = os.path.join(kf_dir, pkg, "Classes")
        for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            if not f.lower().endswith(".uc"):
                continue
            text = open(os.path.join(d, f), encoding="latin-1").read()
            for sp in set(re.findall(r"Sound'([A-Za-z0-9_]+)\.", text)):
                if sp.lower() not in have and f[:-3] not in bad.setdefault(sp, []):
                    bad[sp].append(f[:-3])
    return bad


def _sound_refs_error(bad):
    return RuntimeError("Not compiled: %s. Put the voicepack back in Sounds (it may be in the Recycle Bin), or give "
                        "those characters another voicepack first."
                        % "; ".join("%s.uax is missing but used by %s" % (sp, ", ".join(sorted(cl))) for sp, cl in sorted(bad.items())))


def restore_sources(kf_dir, share, log):
    """A shared package compiled by someone else has no Classes folder (or only some of it): the class text its
    .u keeps (and its rebuilt defaultproperties) is written back for every class that has no .uc yet, so the
    recompile keeps all of its characters."""
    done = []
    for pkg in (share, share + "SP"):
        dec = decompile_u(kf_dir, pkg)
        if not dec:
            continue
        d = os.path.join(kf_dir, pkg, "Classes")
        have = {f.lower() for f in os.listdir(d)} if os.path.isdir(d) else set()
        todo = {f: t for f, t in dec.items() if f.lower() not in have}
        if not todo:
            continue
        os.makedirs(d, exist_ok=True)
        for f, t in todo.items():
            with open(os.path.join(d, f), "w", encoding="latin-1", newline="") as fh:
                fh.write(heal_refs(kf_dir, t))
        done.append("%s\\Classes: %s" % (pkg, ", ".join(sorted(todo))))
    for l in done:
        log("  sources read back from the compiled .u - " + l)
    return done


def write_sources(kf_dir, job, log):
    """Writes <KF>\\<Pkg>\\Classes fresh. Always called inside scratch_sources, which saves and restores an older folder.
    With job["package"] (a package several characters share) only this character's files are replaced."""
    name = job["name"]
    share = job.get("package")
    sp = job["mode"] == "serverperks"
    pkg = (share + ("SP" if sp else "")) if share else name + ("ModSP" if sp else "Mod")
    root = os.path.join(kf_dir, pkg)
    cls_dir = os.path.join(root, "Classes")
    if share:
        os.makedirs(cls_dir, exist_ok=True)
    else:
        if os.path.isdir(root):
            shutil.rmtree(root)
        os.makedirs(cls_dir)
    if share and not sp:                    # the pack's own client-side record of this character: the record now lives in
        old = os.path.join(cls_dir, name + ".uc")           # the Server Perks package, a second one would list it twice
        try:
            if os.path.isfile(old) and "playerrecordclass" in open(old, encoding="latin-1").read().lower():
                os.remove(old)
                log("  old client-side record %s.uc replaced by the new one" % name)
        except OSError:
            pass
    files = {
        name + "Species.uc": _species_uc(name + "Species", pkg, job.get("species_parent") or "CivilianSpecies",
                                         material_literal(kf_dir, job["sleeves"]) if job.get("sleeves") else None,
                                         job.get("female"), bool(job["voice"])),
    }
    if job["voice"]:
        files[name + "VoicePack.uc"] = _voicepack_uc(name + "VoicePack", job["voice"])
        files[name + "SoundGroup.uc"] = _soundgroup_uc(name + "SoundGroup", job["voice"])
    if sp:
        files[name + ".uc"] = _record_uc(name, pkg, job)      # never in the client-sided package
    for f, text in files.items():
        with open(os.path.join(cls_dir, f), "w", encoding="latin-1", newline="") as fh:
            fh.write(text)
    log("  %s\\Classes: %s" % (pkg, ", ".join(sorted(files))))
    return pkg


# ----------------------------------------------------------------------------
# compile
# ----------------------------------------------------------------------------
def compile_package(kf_dir, pkg, log):
    """UCC make for one package; returns its .u."""
    compile_packages(kf_dir, [pkg], log)
    return os.path.join(kf_dir, "System", pkg + ".u")


def run(kf_dir, job, log):
    base = job.get("package") or job["name"] + ("ModSP" if job["mode"] == "serverperks" else "Mod")
    with scratch_sources(kf_dir, [base, base + "SP"] if job.get("package") else [base], log):
        return _run(kf_dir, job, log)


def _run(kf_dir, job, log):
    pkg = write_sources(kf_dir, job, log)
    compile_package(kf_dir, pkg, log)
    if job["mode"] == "client" and job.get("upl"):
        skins = job["skins"]
        fields = {"Mesh": job["mesh_ref"], "species": "%s.%sSpecies" % (pkg, job["name"]),
                  "BodySkin": skins[0], "FaceSkin": skins[1] if len(skins) > 1 and skins[1] else skins[0]}
        if job.get("portrait"):
            fields.update(Portrait=job["portrait"], LockedPortrait=job["portrait"])
        write_upl(kf_dir, job["upl"], fields, log)
    return pkg


# ----------------------------------------------------------------------------
# Compile tab (mods): one character = <Name>Mod.u (client-sided) + <Name>ModSP.u (Server Perks)
# ----------------------------------------------------------------------------
def base_name(entry):
    """Package base for a listed character: PerlicaMod / PerlicaModSP -> Perlica; a pack -> the character."""
    pkg = (entry.get("species") or "").split(".")[0]
    m = re.match(r"^(.+?)Mod(SP)?$", pkg)
    # a character of someone else's pack: its record's own name (Aya), not a name made from its mesh path
    return m.group(1) if m else re.sub(r"[^A-Za-z0-9_]", "_", entry.get("record") or entry.get("name") or entry.get("label") or "Character")


def member_names(kf_dir, share, entries, removed=()):
    """(names of `entries`, names of `removed`) inside the collection <share>. A character that is already in it keeps the
    name it has there; a new one gets its package's name, or its own label when that is taken (Carlotta / BCarlotta)."""
    import kf_gamedata
    recs = []
    for pkg in (share + "SP", share):
        u = _u_path(kf_dir, pkg)
        if u:
            recs = kf_gamedata.package_records(u)
            if recs:
                break
    low = lambda v: (v or "").lower()
    everyone, out, used = list(entries) + list(removed), {}, set()
    for exact in (True, False):              # the same mesh and skin first, then the only record left with that mesh
        for i, e in enumerate(everyone):
            if i in out:
                continue
            hits = [r for r in recs if low(r["record"]) not in used and low(r.get("mesh")) == low(e.get("mesh"))
                    and (not exact or low(r.get("body")) == low(e.get("body")))]
            if len(hits) == 1:
                out[i] = hits[0]["record"]
                used.add(low(out[i]))
    n = len(entries)
    used = {low(out[i]) for i in out if i < n}
    clean = lambda v: re.sub(r"[^A-Za-z0-9_]", "_", v or "")
    for i, e in enumerate(everyone):
        if i in out:
            continue
        base = base_name(e)
        if i < n:
            tries = [base, clean(e.get("record")), clean(e.get("label"))] + ["%s%d" % (base, k) for k in range(2, len(everyone) + 3)]
            base = next(x for x in tries if x and low(x) not in used)
            used.add(low(base))
        out[i] = base
    names = [out[i] for i in range(len(everyone))]
    return names[:n], names[n:]


def package_species(kf_dir, pkg):
    """Classes in a .u that extend a species (to tell a one-character package from a pack)."""
    u = _u_path(kf_dir, pkg)
    if not u:
        return []
    try:
        _n, _i, exps = package_index(u)
    except Exception:  # noqa: BLE001
        return []
    return sorted({e[1] for e in exps if e[0] == "Class" and e[1].lower().endswith("species")}) or \
        sorted({e[1] for e in exps if e[1].lower().endswith("species")})


def _class_text(data, cls):
    """The script text of ONE class inside a compiled package's bytes (a shared package holds many records, each
    with its own PRE.Sex / PRE.TextName)."""
    heads = [(m.start(), m.group(1)) for m in re.finditer(rb"class\s+(\w+)\s+extends", data)]
    for k, (pos, nm) in enumerate(heads):
        if nm.lower() == (cls or "").encode("latin-1", "replace").lower():
            return data[pos:heads[k + 1][0] if k + 1 < len(heads) else len(data)]
    return b""


def mod_info(kf_dir, entry):
    """What the Package panel shows for a listed mod character."""
    name = base_name(entry)
    species = entry.get("species") or ""
    pkg, cls = (species.split(".", 1) + [""])[:2]
    voice_cls = ""
    female = False
    sp, sex_known = {}, False
    if cls:
        sp = class_defaults(kf_dir, pkg, cls, ["MaleVoice", "FemaleVoice"])
        female = bool(sp.get("FemaleVoice")) and not sp.get("MaleVoice")
    src = entry.get("source") or ""
    if src.lower().endswith(".upl"):
        try:
            for l in open(os.path.join(kf_dir, "System", src), encoding="latin-1"):
                if l.strip().lower().startswith("player=("):
                    female = _player_fields(l.strip()).get("sex", "").lower().startswith("f")
                    sex_known = True
        except OSError:
            pass
    # the record's own script says it: PRE.Sex = "F"
    rec = _u_path(kf_dir, pkg) if pkg else None
    if rec and entry.get("record"):
        m = re.search(rb'PRE\.Sex\s*=\s*"(\w)', _class_text(open(rec, "rb").read(), entry["record"]))
        if m:
            female = m.group(1).upper() == b"F"
            sex_known = True
    bio = entry.get("bio") or ""
    sp_u = _u_path(kf_dir, name + "ModSP")
    if not bio and sp_u:                       # the Server Perks record keeps the biography
        m = re.search(rb'PRE\.TextName\s*=\s*"((?:[^"\\]|\\.)*)"', _class_text(open(sp_u, "rb").read(), name))
        if m:
            raw = m.group(1).replace(b'\\"', b'"').replace(b"\\\\", b"\\")
            try:
                bio = raw.decode("utf-8")
            except UnicodeDecodeError:
                bio = raw.decode("latin-1")
        m = re.search(rb'PRE\.Sex\s*=\s*"(\w)', _class_text(open(sp_u, "rb").read(), name))
        if m:
            female = m.group(1).upper() == b"F"
            sex_known = True
    # the species can name a voice for each sex: the character's own sex decides; without one, the voice
    # that is not the game's stock one (a species often changes only one of the two)
    male_v, female_v = sp.get("MaleVoice") or "", sp.get("FemaleVoice") or ""
    is_stock = lambda v: v.split(".")[0].lower() in cm.STOCK_PACKAGES
    if sex_known:
        voice_cls = (female_v if female else male_v) or male_v or female_v
    else:
        voice_cls = next((v for v in (female_v, male_v) if v and not is_stock(v)), female_v or male_v)
    try:
        uax = voice_uax(kf_dir, voice_cls) if voice_cls else []
    except Exception:  # noqa: BLE001
        uax = []
    stock = voice_cls.split(".")[0].lower() in cm.STOCK_PACKAGES       # KF's own voice: not part of the mod
    sounds = os.path.join(kf_dir, "Sounds")
    have = {f.lower() for f in os.listdir(sounds)} if os.path.isdir(sounds) else set()
    anims = os.path.join(kf_dir, "Animations")
    have |= {f.lower() for f in os.listdir(anims) if f.lower().endswith(".ukx")} if os.path.isdir(anims) else set()
    # its own voicepack can't be found: the class or the .uax it names is gone (or renamed)
    voice_missing = bool(voice_cls) and not stock and (not uax or any(u.lower() not in have for u in uax))
    if voice_missing:
        import kf_convert
        try:
            voice_missing = not kf_convert.voice(kf_dir, entry, female)      # the sounds sit inside the author's own .u
        except Exception:  # noqa: BLE001
            pass
    try:
        vgroup = voice_group(kf_dir, voice_cls) if voice_cls and not stock else ""
    except Exception:  # noqa: BLE001
        vgroup = ""
    # a package several characters share (neither <Name>Mod nor <Name>ModSP): its base name
    package = ""
    if pkg and not re.match(r"^(.+?)Mod(SP)?$", pkg) and pkg.lower() not in cm.STOCK_PACKAGES and _u_path(kf_dir, pkg):
        package = pkg[:-2] if pkg.lower().endswith("sp") and _u_path(kf_dir, pkg[:-2]) else pkg
    return {"name": name, "package": package, "mesh": entry.get("mesh"), "uax": uax[0] if uax and not stock else None, "voice_missing": voice_missing,
            "voice_group": vgroup,
            "voice_class": voice_cls, "female": female,
            "bio": bio, "species_pkg": pkg,
            "client": bool(_u_path(kf_dir, name + "Mod")), "sp": bool(_u_path(kf_dir, name + "ModSP"))}


def _ini_without(raw, enc, pkgs):
    """The ini text as it was, minus any EditPackages= line of `pkgs`: the tool adds them only while UCC runs, so a
    line left by an earlier interrupted compile is not carried forward."""
    text = raw.decode(enc)
    nl = "\r\n" if "\r\n" in text else "\n"
    drop = {p.lower() for p in pkgs}
    keep = [l for l in text.split(nl) if not (l.lower().startswith("editpackages=") and l.split("=", 1)[1].strip().lower() in drop)]
    return nl.join(keep).encode(enc)


def compile_packages(kf_dir, pkgs, log):
    """UCC make for several packages at once (EditPackages only while UCC runs; ini restored)."""
    system = os.path.join(kf_dir, "System")
    ini = os.path.join(system, "KillingFloor.ini")
    raw = open(ini, "rb").read()
    enc = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig" if raw[:3] == b"\xef\xbb\xbf" else "latin-1"
    text = raw.decode(enc)
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(nl)
    sec = next((i for i, l in enumerate(lines) if l.strip().lower() == "[editor.editorengine]"), None)
    if sec is None:
        raise RuntimeError("[Editor.EditorEngine] not found in KillingFloor.ini")
    last, present = sec, set()
    for i in range(sec + 1, len(lines)):
        if lines[i].startswith("["):
            break
        if lines[i].lower().startswith("editpackages="):
            last = i
            present.add(lines[i].split("=", 1)[1].strip().lower())
    add = ["EditPackages=" + p for p in pkgs if p.lower() not in present]
    new_lines = lines[:last + 1] + add + lines[last + 1:]
    wanted = {p.lower() for p in pkgs}
    kept = []
    for l in new_lines:
        if l.lower().startswith("editpackages="):
            p = l.split("=", 1)[1].strip()
            if (p.lower() not in wanted and p.lower() not in cm.STOCK_PACKAGES
                    and not os.path.exists(os.path.join(system, p + ".u"))
                    and not os.path.isdir(os.path.join(kf_dir, p, "Classes"))):
                continue
        kept.append(l)
    ucc = cm.ucc_command(system)             # no UCC.exe: stop now, before anything is touched
    files = [os.path.join(system, p + ".u") for p in pkgs]
    with kf_journal.note(kf_dir, copy=files + [ini], pkgs=pkgs) as note:
        _compile_packages(system, ini, raw, enc, nl.join(kept).encode(enc), ucc, pkgs, files, note, log)


def _compile_packages(system, ini, raw, enc, busy_ini, ucc, pkgs, files, note, log):
    def old_ones_back():                     # all or nothing: an old and a new package of one compile don't go together
        for saved, p in note.data["copy"]:
            if p != ini:
                kf_journal._put_back(saved, p)
    for u in files:
        if os.path.exists(u):
            os.chmod(u, 0o666)
            os.remove(u)                     # ucc make skips packages whose .u exists
    try:
        with open(ini, "wb") as fh:
            fh.write(busy_ini)
        log("  running UCC make ...")
        out = cm.run_ucc(ucc, system)
    except BaseException:
        old_ones_back()
        raise
    finally:
        cm.purge_steam_appid()
        with open(ini, "wb") as fh:
            fh.write(_ini_without(raw, enc, pkgs))
        log("  KillingFloor.ini restored")
    for l in out.splitlines():
        if re.search(r"error|warning|success|compil", l, re.I):
            log("    " + l.strip())
    missing = [p for p in pkgs if not os.path.exists(os.path.join(system, p + ".u"))]
    if missing:
        old_ones_back()
        raise RuntimeError("%s not created - see the Log / System\\UCC.log" % ", ".join(p + ".u" for p in missing))
    for p in pkgs:
        u = os.path.join(system, p + ".u")
        log("  wrote System\\%s.u (%d bytes)" % (p, os.path.getsize(u)))


def create_mod(kf_dir, job, log):
    """Both packages from one character: <Name>Mod (Species, SoundGroup, VoicePack) and
    <Name>ModSP (the same plus the PlayerRecordClass). .upl lines that use <Name>Mod are kept in step."""
    base0 = job.get("package") or job["name"] + "Mod"
    for p in (base0, base0 + "SP" if job.get("package") else job["name"] + "ModSP"):
        why = name_clash(kf_dir, p)
        if why:
            raise RuntimeError("Can not use this name: " + why)
    own = [job["name"] + "Mod"] if job.get("package") and _u_path(kf_dir, job["name"] + "Mod") else []
    with scratch_sources(kf_dir, [base0, base0 + "SP" if job.get("package") else job["name"] + "ModSP"] + own, log):
        _create_mod(kf_dir, job, log)


def _create_mod(kf_dir, job, log):
    name = job["name"]
    share = job.get("package")
    if share:
        lost = shared_check(kf_dir, share, name)
        if lost:
            restore_sources(kf_dir, share, log)
            lost = shared_check(kf_dir, share, name)
        if lost:
            raise RuntimeError("%s and %sSP already hold %s, but their sources are not in %s\\Classes. "
                               "Compiling now would drop them - put their .uc files there first."
                               % (share, share, ", ".join(lost), share))
    base = share or name + "Mod"
    pkgs = [base, base + "SP" if share else name + "ModSP"]
    for mode in ("client", "serverperks"):
        write_sources(kf_dir, dict(job, mode=mode), log)
    bad = check_sound_refs(kf_dir, pkgs)
    if bad:
        raise _sound_refs_error(bad)
    own = name + "Mod"
    if share and _u_path(kf_dir, own):
        # this pack member also has a client-sided version of its own (made when it was assigned): keep it in step
        write_sources(kf_dir, dict(job, mode="client", package=None), log)
        pkgs = pkgs + [own]
        bad = check_sound_refs(kf_dir, pkgs)
        if bad:
            raise _sound_refs_error(bad)
    compile_packages(kf_dir, pkgs, log)
    for u in list_upls(kf_dir, base):          # only the slots that already use THIS character
        mine = (u.get("species") or "").lower().endswith("." + name.lower() + "species") or (
            # a slot given this character through the pack's shared species: the same mesh and skin
            (u.get("mesh") or "").lower().split(".")[-1] == (job.get("mesh_ref") or "-").lower().split(".")[-1]
            and (u.get("body") or "").lower() == ((job.get("skins") or ["-"])[0] or "-").lower())
        if u["ours"] and mine:
            write_upl(kf_dir, u["file"], assign_fields(job, base + ".%sSpecies" % name), log)


def create_collection(kf_dir, share, jobs, log, removed=()):
    """Several characters into one <Share>.u (+ <Share>SP.u): all their sources are written, then one compile."""
    for p in (share, share + "SP"):
        why = name_clash(kf_dir, p)
        if why:
            raise RuntimeError("Can not use this name: " + why)
    with scratch_sources(kf_dir, [share, share + "SP"], log):
        _create_collection(kf_dir, share, jobs, log, removed)


def progress_log(real_log, total, unit):
    """(mark, log): `log` passes every line on and also turns what UCC prints into "@@<percent>|<file>" marks (the
    Compiling box reads them); `total` = how many packages' classes get written, `unit` = the .u that comes out."""
    step = [0]

    def mark(pct, text):
        real_log("@@%d|%s" % (pct, text))

    def log(line):
        m = re.match(r"\s*(\S+)\\Classes: (.*)$", line)
        if m:
            step[0] += 1
            mark(5 + int(35 * min(step[0], total) / total), "%s\\Classes\\%s" % (m.group(1), m.group(2).split(", ")[-1]))
        elif "running UCC make" in line:
            mark(45, unit + ".u")
        else:
            m = re.match(r"\s*wrote System\\(.+?) \(", line)
            if m:
                mark(90, "System\\" + m.group(1))
        real_log(line)
    return mark, log


def _create_collection(kf_dir, share, jobs, log, removed=()):
    real_log, step = log, [0]
    total = max(1, 2 * len(jobs))

    def mark(pct, text):                    # "@@<percent>|<file>": the progress box reads these, the Log tab never sees them
        real_log("@@%d|%s" % (pct, text))

    def log(line):                          # noqa: F811 - the same log, plus progress marks taken from what it says
        m = re.match(r"\s*(\S+)\\Classes: (.*)$", line)
        if m:
            step[0] += 1
            mark(5 + int(35 * step[0] / total), "%s\\Classes\\%s" % (m.group(1), m.group(2).split(", ")[-1]))
        elif "running UCC make" in line:
            mark(45, "%s.u, %sSP.u" % (share, share))
        else:
            m = re.match(r"\s*wrote System\\(.+?) \(", line)
            if m:
                mark(90 if m.group(1).lower() == share.lower() + ".u" else 95, "System\\" + m.group(1))
        real_log(line)
    mark(2, "Checking %s" % share)
    names = [j["name"] for j in jobs]
    lost = shared_check(kf_dir, share, names)
    if lost:
        restore_sources(kf_dir, share, log)
        lost = shared_check(kf_dir, share, names)
    if lost:
        raise RuntimeError("%s and %sSP already hold %s, but their sources are not in %s\\Classes. "
                           "Compiling now would drop them - put their .uc files there first."
                           % (share, share, ", ".join(lost), share))
    gone, stay = [], {n.lower() for n in names}
    for ch in [r for r in removed if r.lower() not in stay]:                      # taken out of the collection: their sources go too
        for pkg in (share, share + "SP"):
            for suf in (".uc", "Species.uc", "VoicePack.uc", "SoundGroup.uc"):
                f = os.path.join(kf_dir, pkg, "Classes", ch + suf)
                if os.path.isfile(f):
                    gone.append(f)
    if gone:
        _recycle(gone)
        log("  removed from the collection: %s" % ", ".join(sorted(set(removed))))
    for j in jobs:
        for mode in ("client", "serverperks"):
            write_sources(kf_dir, dict(j, mode=mode, package=share), log)
    bad = check_sound_refs(kf_dir, [share, share + "SP"])
    if bad:
        raise _sound_refs_error(bad)
    compile_packages(kf_dir, [share, share + "SP"], log)
    # a collection is its own pair of packages: the .upl lines (vanilla slots) keep pointing at each character's own compile
    if removed:
        forget_modplayer(kf_dir, share, removed, log)
    mark(100, "")


def assign_fields(job, species):
    skins = job["skins"]
    f = {"Mesh": job["mesh_ref"], "species": species, "BodySkin": skins[0],
         "FaceSkin": skins[1] if len(skins) > 1 and skins[1] else skins[0]}
    if job.get("portrait"):
        f.update(Portrait=job["portrait"], LockedPortrait=job["portrait"])
    return f


def client_species(kf_dir, species, entry=None):
    """The client-sided species for a listed character ('XModSP.S' -> 'XMod.S' when XMod.u exists).
    A character of someone else's Server Perks pack has its client-sided package made as <Name>Mod (Name.Species)."""
    pkg, cls = species.split(".", 1)
    if pkg.lower().endswith("sp") and _u_path(kf_dir, pkg[:-2]):
        return pkg[:-2] + "." + cls
    if entry:
        name = base_name(entry)
        if name and not pkg.lower().startswith(name.lower() + "mod") and _u_path(kf_dir, name + "Mod") and package_species(kf_dir, name + "Mod"):
            return "%sMod.%sSpecies" % (name, name)
    return species


_REC_MEM = {}


def has_records(path):
    """True when a compiled package holds a PlayerRecordClass (Server Perks character records)."""
    try:
        k = (path, os.path.getmtime(path), os.path.getsize(path))
    except OSError:
        return False
    if k not in _REC_MEM:
        _REC_MEM[k] = bool(re.search(rb"extends\s+PlayerRecordClass", open(path, "rb").read()))
    return _REC_MEM[k]


def sp_only(kf_dir, species, entry=None):
    """The character's species lives in a package with Server Perks records and no client-sided counterpart:
    assigned to a slot like that, the game's perk progression is switched off."""
    if "." not in (species or ""):
        return False
    pkg = client_species(kf_dir, species, entry).split(".")[0]
    if pkg.lower().endswith("modsp"):
        return True
    u = _u_path(kf_dir, pkg)
    return bool(u and pkg.lower() not in cm.STOCK_PACKAGES and has_records(u))


class NeedsClient(Exception):
    """Only the Server Perks package exists; the client-sided one (<Name>Mod) must be made first."""


def assign(kf_dir, upl, entry, log, mode="sp"):
    """mode "sp": assign as it is (a Server Perks package keeps perks off); "client": make a client-sided
    package first (NeedsClient) when only a Server Perks one exists."""
    species = entry.get("species") or ""
    if "." not in species:
        raise RuntimeError("This character has no species class")
    sp = client_species(kf_dir, species, entry)
    if mode == "client" and sp_only(kf_dir, species, entry):
        raise NeedsClient(base_name(entry))      # AlucardModSP -> Alucard: the caller adds the "Mod"
    f = {"Mesh": entry["mesh"], "species": sp, "BodySkin": entry.get("body") or "",
         "FaceSkin": entry.get("face") or entry.get("body") or ""}
    if entry.get("portrait"):
        f.update(Portrait=entry["portrait"], LockedPortrait=entry["portrait"])
    write_upl(kf_dir, upl, f, log)


def _recycle(paths):
    """To the Recycle Bin on Windows (can be undone there); deleted outright elsewhere."""
    paths = [p for p in paths if os.path.exists(p)]
    if not paths:
        return
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                        ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
                        ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]
        op = SHFILEOPSTRUCTW(None, 3, "\0".join(os.path.abspath(p) for p in paths) + "\0\0", None,
                             0x0040 | 0x0010 | 0x0400 | 0x0004, False, None, None)   # ALLOWUNDO|NOCONFIRMATION|NOERRORUI|SILENT
        if ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0:
            return
    for p in paths:
        if os.path.isdir(p):
            shutil.rmtree(p)
        else:
            os.chmod(p, 0o666); os.remove(p)


def delete_plan(kf_dir, entry):
    """What Delete removes for a listed character: its script packages (+ sources), and which
    .upl characters go back to the game's own. Assets are listed separately (optional)."""
    info = mod_info(kf_dir, entry)
    pkgs = []
    sp_pkg = info["species_pkg"]
    for p in {info["name"] + "Mod", info["name"] + "ModSP", sp_pkg}:
        if p and _u_path(kf_dir, p):
            pkgs.append(os.path.splitext(os.path.basename(_u_path(kf_dir, p)))[0])
    pkgs = sorted(set(pkgs))
    others = sorted({s for p in pkgs for s in package_species(kf_dir, p)} -
                    {(entry.get("species") or "").split(".")[-1]})
    upls = [u["file"] for u in list_upls(kf_dir) if u.get("modified") and (u.get("species") or "").split(".")[0].lower() in {p.lower() for p in pkgs}]
    assets = []
    mesh_pkg = (entry.get("mesh") or "").split(".")[0]
    tex_pkg = (entry.get("body") or "").split(".")[0]
    for folder, ext, p in (("Animations", ".ukx", mesh_pkg), ("Textures", ".utx", tex_pkg)):
        if p and os.path.isfile(os.path.join(kf_dir, folder, p + ext)):
            assets.append("%s\\%s%s" % (folder, p, ext))
    if info["uax"] and os.path.isfile(os.path.join(kf_dir, "Sounds", info["uax"])):
        assets.append("Sounds\\" + info["uax"])
    return {"packages": pkgs, "others": others, "upls": upls, "assets": sorted(set(assets))}


def delete_mod(kf_dir, entry, with_assets, log):
    plan = delete_plan(kf_dir, entry)
    for upl in plan["upls"]:
        restore_upl(kf_dir, upl)
        log("  %s: back to the game's own character" % upl)
    files = [os.path.join(kf_dir, "System", p + ".u") for p in plan["packages"]]
    files += [os.path.join(kf_dir, p) for p in plan["packages"] if os.path.isdir(os.path.join(kf_dir, p))]
    files += [os.path.join(kf_dir, p + "_bak") for p in plan["packages"] if os.path.isdir(os.path.join(kf_dir, p + "_bak"))]
    if with_assets:
        files += [os.path.join(kf_dir, a) for a in plan["assets"]]
    _recycle(files)
    for f in files:
        log("  removed %s" % os.path.relpath(f, kf_dir))
    return plan


# ----------------------------------------------------------------------------
# another name for a mod character
# ----------------------------------------------------------------------------
_PARTS = ("Species", "VoicePack", "SoundGroup")


def rename_plan(kf_dir, entry, new):
    """{script package: its new name} that hold the character: <Old>Mod / <Old>ModSP get the new name, a collection keeps
    its own. Raises RuntimeError with the reason when it can't be renamed."""
    import kf_gamedata
    old, low = base_name(entry), lambda v: (v or "").lower()
    if not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", new or ""):
        raise RuntimeError("Use letters, digits and _ only, starting with a letter.")
    if new == old:
        raise RuntimeError("That is already its name.")
    same = lambda c: low(c.get("mesh")) == low(entry.get("mesh")) and low(c.get("body")) == low(entry.get("body"))
    if any(low(new) in (low(c["label"]), low(base_name(c))) and not same(c) for c in kf_gamedata.list_characters(kf_dir)):
        raise RuntimeError("%s already exists." % new)
    own = {low(old) + "mod", low(old) + "modsp"}
    near = own | {low((entry.get("species") or "").split(".")[0])} | {low(c) + s for c in entry.get("colls") or [] for s in ("", "sp")}
    names = {low(old)} | {low(old + p) for p in _PARTS}
    out = {}
    for stem, path in kf_gamedata.custom_packages(kf_dir).items():
        if stem not in near:
            continue
        try:
            exps = package_index(path)[2]
        except Exception as e:  # noqa: BLE001
            raise RuntimeError("%s can't be read (%s)" % (os.path.basename(path), e))
        classes = {low(e[1]) for e in exps if e[0] == "Class"}
        if not classes & names:
            continue
        pkg = os.path.splitext(os.path.basename(path))[0]
        # a collection can hold another character of the same name: its record tells which mesh it shows
        rec = next((r for r in kf_gamedata.package_records(path) if low(r["record"]) == low(old)), None)
        if rec and low(rec.get("mesh")) != low(entry.get("mesh")):
            if stem in own:
                raise RuntimeError("%s.u belongs to another character called %s." % (pkg, old))
            continue
        if any(e[0] in ("SkeletalMesh", "Texture", "Sound", "SoundGroup") for e in exps):
            raise RuntimeError("Its files are inside %s.u. Open it in the Model tab and convert it first." % pkg)
        if low(new) != low(old) and classes & ({low(new)} | {low(new + p) for p in _PARTS}):
            raise RuntimeError("%s already has a character called %s." % (pkg, new))
        out[pkg] = new + pkg[len(old):] if stem in own else pkg
    if not out:
        raise RuntimeError("No script package of %s was found." % old)
    for pkg, to in out.items():
        if low(to) != low(pkg) and (name_taken(kf_dir, to) or os.path.isdir(os.path.join(kf_dir, to))):
            raise RuntimeError("%s already exists." % new)
    return out


def rename_mod(kf_dir, entry, new, log):
    """The character's classes and its own packages get the new name, in its collections too, and the vanilla slots follow.
    The model, texture and voice files keep theirs. All or nothing."""
    old, plan = base_name(entry), rename_plan(kf_dir, entry, new)
    system = os.path.join(kf_dir, "System")
    pkgs = "|".join(re.escape(p) for p in plan)
    to_of = {p.lower(): t for p, t in plan.items()}
    name, part = re.escape(old), "|".join(_PARTS)
    rules = [
        (re.compile(r"\b(%s)\.%s(%s)?(?!\w)" % (pkgs, name, part), re.I), lambda m: "%s.%s%s" % (to_of[m.group(1).lower()], new, m.group(2) or "")),
        (re.compile(r"(\bclass\s+)%s(%s)?(?=\s+(?:extends|expands)\b)" % (name, part), re.I), lambda m: m.group(1) + new + (m.group(2) or "")),
        (re.compile(r"((?:\bClass'|=\s*\"))%s(%s)(?=['\"])" % (name, part), re.I), lambda m: m.group(1) + new + m.group(2)),
    ]

    def apply(text):
        for pat, rep in rules:
            text = pat.sub(rep, text)
        return text
    texts = {}
    for pkg, to in plan.items():
        src = decompile_u(kf_dir, pkg)
        if not src:
            raise RuntimeError("%s.u can't be read" % pkg)
        texts[to] = {re.sub(r"^%s(?=(?:%s)?\.uc$)" % (name, part), lambda m: new, f, flags=re.I): heal_refs(kf_dir, apply(t)) for f, t in src.items()}
    upls = {}
    for f in sorted(os.listdir(system), key=str.lower):
        if f.lower().endswith(".upl"):
            with open(os.path.join(system, f), "rb") as fh:
                raw = fh.read()
            text = rules[0][0].sub(rules[0][1], raw.decode("latin-1")).encode("latin-1")
            if text != raw:
                upls[f] = text
    gone = [os.path.join(system, p + ".u") for p, t in plan.items() if p.lower() != t.lower()]
    fresh = [os.path.join(system, t + ".u") for p, t in plan.items() if p.lower() != t.lower()]
    stay = [os.path.join(system, p + ".u") for p, t in plan.items() if p.lower() == t.lower()]
    with kf_journal.note(kf_dir, remove=fresh, copy=stay + [os.path.join(system, f) for f in upls]) as note:
        try:
            with scratch_sources(kf_dir, list(texts), log):
                for to, files in texts.items():
                    cls_dir = os.path.join(kf_dir, to, "Classes")
                    if os.path.isdir(cls_dir):               # the user's own: saved, it comes back afterwards
                        shutil.rmtree(cls_dir)
                    os.makedirs(cls_dir)
                    for f, t in files.items():
                        with open(os.path.join(cls_dir, f), "w", encoding="latin-1", newline="") as fh:
                            fh.write(t)
                    log("  %s\\Classes: %s" % (to, ", ".join(sorted(files))))
                bad = check_sound_refs(kf_dir, list(texts))
                if bad:
                    raise _sound_refs_error(bad)
                compile_packages(kf_dir, list(texts), log)
            for f, raw in upls.items():
                with open(os.path.join(system, f), "wb") as fh:
                    fh.write(raw)
                log("  %s: now names %s" % (f, new))
        except BaseException:
            note.restore()
            for p in fresh:
                if os.path.isfile(p):
                    os.remove(p)
            clear_memory()
            raise
    clear_memory()
    _recycle(gone)
    for p in gone:
        log("  removed %s" % os.path.relpath(p, kf_dir))
    return plan


def delete_collection(kf_dir, name, log):
    """Delete a character collection: <name>.u and <name>SP.u (Recycle Bin). Slots that use one of its characters go back
    to the game's own character and no .upl keeps a remembered line of it. The characters' own packages, textures,
    meshes and voicepacks are not touched."""
    pkgs = [os.path.splitext(os.path.basename(_u_path(kf_dir, p)))[0] for p in (name, name + "SP") if _u_path(kf_dir, p)]
    if not pkgs:
        raise RuntimeError("System\\%s.u was not found" % name)
    low = name.lower()
    pat = re.compile(r"species=(%s|%ssp)\." % (re.escape(low), re.escape(low)))
    norm = lambda l: l.lower().replace('"', "").replace(" ", "")
    system = os.path.join(kf_dir, "System")
    for f in sorted(os.listdir(system)):
        if not f.lower().endswith(".upl"):
            continue
        path = os.path.join(system, f)
        lines = open(path, encoding="latin-1").read().splitlines()
        active = [l for l in lines if l.strip().lower().startswith("player=(") and pat.search(norm(l))]
        remembered = [l for l in lines if l.strip().lower().startswith("/modplayer=(") and pat.search(norm(l))]
        if active:
            restore_upl(kf_dir, f, False)
            log("  %s: back to the game's own character" % f)
        elif remembered:
            keep = [l for l in lines if l not in remembered]
            with open(path, "w", encoding="latin-1", newline="\r\n") as fh:
                fh.write("\n".join(keep) + "\n")
            log("  %s: forgot the removed characters" % f)
    for p in pkgs:                                       # compile working folders: gone without a trace
        for d in (os.path.join(kf_dir, p), os.path.join(kf_dir, p + "_bak")):
            if os.path.isdir(d):
                shutil.rmtree(d, ignore_errors=True)
    ini = os.path.join(system, "KillingFloor.ini")           # no EditPackages line is left for the deleted packages
    try:
        raw = open(ini, "rb").read()
        enc = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig" if raw[:3] == b"\xef\xbb\xbf" else "latin-1"
        new = _ini_without(raw, enc, pkgs)
        if new != raw:
            open(ini, "wb").write(new)
            log("  KillingFloor.ini: removed the EditPackages line of %s" % ", ".join(pkgs))
    except OSError:
        pass
    files = [os.path.join(system, p + ".u") for p in pkgs]
    _recycle(files)
    for f in files:
        log("  removed %s" % os.path.relpath(f, kf_dir))


CLIENT_DIR, SERVER_DIR = "Client Sided", "Server Perk"       # an export: <where>\\<character or collection>\\<one of these>


def make_mod_folder(kf_dir, mode, entry, dest, log):
    """<dest>\\<Name>\\Client Sided (or Server Perk) with Animations, Textures, Sounds and System -
    everything the mod needs, laid out like the game folder."""
    info = mod_info(kf_dir, entry)
    name = info["name"]
    sp = mode == "serverperks"
    species_pkg = (entry.get("species") or "").split(".")[0]
    if sp:       # <Name>ModSP, or the character's own package when that is its Server Perks one
        pkg = name + "ModSP" if _u_path(kf_dir, name + "ModSP") or not species_pkg.lower().endswith("sp") else species_pkg
    else:        # the package the vanilla characters' .upl lines point at
        pkg = client_species(kf_dir, entry["species"], entry).split(".")[0] if species_pkg else name + "Mod"
        if pkg.lower().endswith("modsp"):
            pkg = name + "Mod"
    u = _u_path(kf_dir, pkg)
    if not u:
        raise RuntimeError("System\\%s.u does not exist yet - press Edit and Save to create it." % pkg)
    pkg = os.path.splitext(os.path.basename(u))[0]
    root = os.path.join(dest, name, SERVER_DIR if sp else CLIENT_DIR)
    copies = [(u, os.path.join("System", os.path.basename(u)))]
    mesh_pkg = (entry.get("mesh") or "").split(".")[0]
    tex_pkg = (entry.get("body") or "").split(".")[0]
    for folder, ext, p in (("Animations", ".ukx", mesh_pkg), ("Textures", ".utx", tex_pkg)):
        f = os.path.join(kf_dir, folder, p + ext)
        if p and os.path.isfile(f) and not _official(folder, p):          # the game's own files are never copied
            copies.append((f, os.path.join(folder, p + ext)))
    if info["uax"] and os.path.isfile(os.path.join(kf_dir, "Sounds", info["uax"])) and not is_official_uax(info["uax"]):
        copies.append((os.path.join(kf_dir, "Sounds", info["uax"]), os.path.join("Sounds", info["uax"])))
    upls = []
    if not sp:
        upls = [x["file"] for x in list_upls(kf_dir, pkg) if x["ours"]]
        copies += [(os.path.join(kf_dir, "System", f), os.path.join("System", f)) for f in upls]
    for folder in ("Animations", "Sounds", "System", "Textures"):
        os.makedirs(os.path.join(root, folder), exist_ok=True)
    for src, rel in copies:
        shutil.copy2(src, os.path.join(root, rel))
        log("  %s" % rel)
    if sp:
        cls = (entry.get("record") or name) if (entry.get("species") or "").split(".")[0].lower() == pkg.lower() else name
        with open(os.path.join(root, "readme.txt"), "w", encoding="latin-1", newline="\r\n") as fh:
            fh.write("Type inside ServerPerks.ini\nCustomCharacters=%s.%s" % (pkg, cls))
        log("  readme.txt")
    return {"folder": root, "upls": upls}


def _asset_copies(kf_dir, entry, copies, seen):
    """The mesh, texture and voice packages a listed character uses, added once to `copies`."""
    mesh_pkg = (entry.get("mesh") or "").split(".")[0]
    tex_pkg = (entry.get("body") or "").split(".")[0]
    for folder, ext, p in (("Animations", ".ukx", mesh_pkg), ("Textures", ".utx", tex_pkg)):
        f = os.path.join(kf_dir, folder, p + ext)
        if p and os.path.isfile(f) and f.lower() not in seen and not _official(folder, p):      # the game's own files are never copied
            seen.add(f.lower()); copies.append((f, os.path.join(folder, p + ext)))
    uax = mod_info(kf_dir, entry)["uax"]
    f = os.path.join(kf_dir, "Sounds", uax) if uax and not is_official_uax(uax) else None
    if f and os.path.isfile(f) and f.lower() not in seen:
        seen.add(f.lower()); copies.append((f, os.path.join("Sounds", uax)))


def make_client_folder(kf_dir, name, pairs, dest, log):
    """<dest>\\<name>\\Client Sided for client side: the packages the characters need and one .upl per
    vanilla slot they take over. pairs = [(upl file, listed character)]. The game's own .upl files are not changed."""
    root = os.path.join(dest, name, CLIENT_DIR)
    copies, seen, fields = [], set(), []
    for upl, entry in pairs:
        sp = client_species(kf_dir, entry.get("species") or "", entry)
        pkg = sp.split(".")[0]
        if not sp or "." not in sp or pkg.lower().endswith("modsp"):
            raise RuntimeError("%s has no client-sided package yet - press Edit and Save to create it." % (entry.get("label") or entry.get("name")))
        u = _u_path(kf_dir, pkg)
        if u and u.lower() not in seen:
            seen.add(u.lower()); copies.append((u, os.path.join("System", os.path.basename(u))))
        _asset_copies(kf_dir, entry, copies, seen)
        f = {"Mesh": entry["mesh"], "species": sp, "BodySkin": entry.get("body") or "",
             "FaceSkin": entry.get("face") or entry.get("body") or ""}
        if entry.get("portrait"):
            f.update(Portrait=entry["portrait"], LockedPortrait=entry["portrait"])
        fields.append((upl, f))
    for folder in ("Animations", "Sounds", "System", "Textures"):
        os.makedirs(os.path.join(root, folder), exist_ok=True)
    for src, rel in copies:
        shutil.copy2(src, os.path.join(root, rel))
        log("  %s" % rel)
    for upl, f in fields:
        write_upl(kf_dir, upl, f, log, os.path.join(root, "System"))
    return {"folder": root, "upls": [u for u, _ in fields]}


def make_collection_server_folder(kf_dir, name, entries, dest, log):
    """<dest>\\<name>\\Server Perk for a character collection: <name>SP.u, the assets of every member and a readme."""
    pkg = name + "SP"
    u = _u_path(kf_dir, pkg)
    if not u and entries:                       # a collection kept in one package: the one its species come from
        u = _u_path(kf_dir, (entries[0].get("species") or "").split(".")[0])
    if not u:
        raise RuntimeError("System\\%s.u does not exist yet." % pkg)
    root = os.path.join(dest, name, SERVER_DIR)
    copies, seen = [(u, os.path.join("System", os.path.basename(u)))], set()
    for e in entries:
        _asset_copies(kf_dir, e, copies, seen)
    for folder in ("Animations", "Sounds", "System", "Textures"):
        os.makedirs(os.path.join(root, folder), exist_ok=True)
    for src, rel in copies:
        shutil.copy2(src, os.path.join(root, rel))
        log("  %s" % rel)
    with open(os.path.join(root, "readme.txt"), "w", encoding="latin-1", newline="\r\n") as fh:
        fh.write("Type inside ServerPerks.ini\n" + "\n".join("CustomCharacters=%s.%s" % (os.path.splitext(os.path.basename(u))[0], n)
                                                                     for n in member_names(kf_dir, name, entries)[0]))
    log("  readme.txt")
    return {"folder": root}

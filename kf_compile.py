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
import os
import re
import shutil
import subprocess

import kf_charmod as cm
import kf_guid
import kf_voice
from kf_ukxmesh import package_index, read_mesh

OFFICIAL_UKX_EXTRA = {n.lower() for n in (
    "22PatchMesh Foundry_anim FrightYard_SKM Gear_anm HillbillyHorror_anim Patch2Anims Pier_anim Yahct_Anim "
    "PieFPG_A").split()}
MATERIALS = {"Shader", "Texture", "Combiner", "FinalBlend", "TexEnvMap", "TexPanner", "TexRotator", "TexOscillator",
             "TexScaler", "Material", "ConstantColor", "FadeColor", "ColorModifier", "MaterialSwitch", "Cubemap"}


def is_official_ukx(stem):
    s = stem.lower()
    return s.startswith("kf") or s in OFFICIAL_UKX_EXTRA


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


def list_meshes(kf_dir):
    """Custom skeletal meshes in Animations: [{'ukx', 'mesh', 'ref', 'name'}]."""
    anim = os.path.join(kf_dir, "Animations")
    out = []
    for f in sorted(os.listdir(anim) if os.path.isdir(anim) else [], key=str.lower):
        stem, ext = os.path.splitext(f)
        if ext.lower() != ".ukx" or is_official_ukx(stem):
            continue
        try:
            meshes = [e[1] for e in package_index(os.path.join(anim, f))[2] if e[0] == "SkeletalMesh"]
        except Exception:  # noqa: BLE001
            continue
        for m in meshes:
            name = m if len(meshes) > 1 else re.sub(r"_[AH]$", "", stem, flags=re.I)
            name = re.sub(r"[^A-Za-z0-9_]", "_", re.sub(r"_Mesh$", "", name, flags=re.I))
            out.append({"ukx": f, "mesh": m, "ref": stem + "." + m, "name": name})
    return out


def mesh_skins(kf_dir, ukx, mesh):
    """Full material paths of the mesh's slots, in slot order (Skins[0] = body, [1] = face)."""
    path = os.path.join(kf_dir, "Animations", ukx)
    mats = read_mesh(path, mesh)["materials"]
    paths = _paths(path)
    out = []
    for m in mats:
        hit = paths.get(("imp", m.lower())) or paths.get(("exp", m.lower()))
        out.append(hit[1] if hit and hit[0] in MATERIALS else None)
    return out


def find_texture(kf_dir, pkg_file, words, folder="Textures"):
    """Full path of the first texture in a package whose name contains any of `words`."""
    path = os.path.join(kf_dir, folder, pkg_file)
    if not os.path.isfile(path):
        return None
    for (kind, low), (cls, full) in _paths(path).items():
        if kind == "exp" and cls in MATERIALS and any(w in low for w in words):
            return full
    return None


def voice_refs(kf_dir, uax, group=None):
    """{template group: full path of the .uax group that fills that slot}.
    group: only the sound groups inside that sub-package ('' = the ones outside any); None = all."""
    path = os.path.join(kf_dir, "Sounds", uax)
    u = kf_voice.read_uax(path)
    slots = kf_voice.slot_map(kf_dir, uax)
    paths = _paths(path)
    out = {}
    for g in u["groups"]:
        if group is not None and (u["outer"].get(g) or "") != group:
            continue
        canon = slots.get(g) or kf_voice.stem_group(g + "_1") or (g if g in kf_voice.GROUPS else None)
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


def list_upls(kf_dir, own_package=None):
    """Every System\\*.upl with what it shows now and whether a mod already took it over."""
    import kf_gamedata
    system = os.path.join(kf_dir, "System")
    custom = kf_gamedata.custom_packages(kf_dir)
    out = []
    for f in sorted(os.listdir(system), key=str.lower):
        if not f.lower().endswith(".upl"):
            continue
        lines = open(os.path.join(system, f), encoding="latin-1").read().splitlines()
        active = next((l.strip() for l in lines if l.strip().lower().startswith("player=(")), None)
        original = next((l.strip()[1:] for l in lines if l.strip().lower().startswith("/player=(")), None)
        if not active:
            continue
        d = _player_fields(active)
        sp_pkg = (d.get("species") or "").split(".")[0].lower()
        taken = sp_pkg in custom and sp_pkg != (own_package or "").lower()
        orig = _player_fields(original).get("portrait") if original else None
        out.append({"file": f, "default": d.get("defaultname", os.path.splitext(f)[0]), "portrait": d.get("portrait"),
                    "orig_portrait": orig or d.get("portrait"),
                    "species": d.get("species"), "mesh": d.get("mesh"), "sex": d.get("sex", ""),
                    "taken_by": sp_pkg and d.get("species").split(".")[0] if taken else None,
                    "ours": sp_pkg == (own_package or "").lower(), "modified": bool(original)})
    return out


def write_upl(kf_dir, upl, fields, log):
    """Line 1 [Public], line 2 the original Player= line commented out with '/', line 3 empty,
    line 4 the new Player= line (the original's settings with our mesh, species and skins)."""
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
    with open(path, "w", encoding="latin-1", newline="\r\n") as fh:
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
        for p in range(len(d)):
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
    return sorted({have.get((v.split(".")[0] + ".uax").lower(), v.split(".")[0] + ".uax") for v in refs.values()})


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


def restore_upl(kf_dir, upl):
    """Back to the game's character: the commented-out original line becomes the only Player= line."""
    path = os.path.join(kf_dir, "System", upl)
    lines = open(path, encoding="latin-1").read().splitlines()
    original = next((l.strip()[1:] for l in lines if l.strip().lower().startswith("/player=(")), None)
    if not original:
        raise RuntimeError("%s has no original line to restore (it was not changed this way)" % upl)
    with open(path, "w", encoding="latin-1", newline="\r\n") as fh:
        fh.write("[Public]\n" + original + "\n")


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


def _species_uc(cls, pkg, parent, sleeves, female=False, own_voice=True):
    out = ["class %s extends %s;" % (cls, parent), "", "defaultproperties", "{"]
    if sleeves:
        out.append("    SleeveTexture=Texture'%s'" % sleeves)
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


def write_sources(kf_dir, job, log):
    """Writes <KF>\\<Pkg>\\Classes fresh (an older folder is moved to <Pkg>_bak first)."""
    name = job["name"]
    pkg = name + ("ModSP" if job["mode"] == "serverperks" else "Mod")
    root = os.path.join(kf_dir, pkg)
    if os.path.isdir(root):
        bak = root + "_bak"
        if os.path.isdir(bak):
            shutil.rmtree(bak)
        shutil.move(root, bak)
        log("  old %s source moved to %s_bak" % (pkg, pkg))
    cls_dir = os.path.join(root, "Classes")
    os.makedirs(cls_dir)
    files = {
        name + "Species.uc": _species_uc(name + "Species", pkg, job.get("species_parent") or "CivilianSpecies",
                                         job.get("sleeves"), job.get("female"), bool(job["voice"])),
    }
    if job["voice"]:
        files[name + "VoicePack.uc"] = _voicepack_uc(name + "VoicePack", job["voice"])
        files[name + "SoundGroup.uc"] = _soundgroup_uc(name + "SoundGroup", job["voice"])
    if job["mode"] == "serverperks":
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
    """UCC make for one package. EditPackages gets it only while UCC runs; the ini is restored
    byte for byte afterwards, whatever happens."""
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
    new_lines = lines[:last + 1] + ([] if pkg.lower() in present else ["EditPackages=" + pkg]) + lines[last + 1:]
    kept = []
    for l in new_lines:                      # entries whose package is gone would stop UCC early
        if l.lower().startswith("editpackages="):
            p = l.split("=", 1)[1].strip()
            if (p.lower() != pkg.lower() and p.lower() not in cm.STOCK_PACKAGES
                    and not os.path.exists(os.path.join(system, p + ".u"))
                    and not os.path.isdir(os.path.join(kf_dir, p, "Classes"))):
                log("  (leaving out stale EditPackages=%s for this compile)" % p)
                continue
        kept.append(l)
    u = os.path.join(system, pkg + ".u")
    old_guid = kf_guid.read_guid(u)
    if os.path.exists(u):
        shutil.copy2(u, u + ".bak")
        os.chmod(u, 0o666)                   # Windows refuses to delete read-only files
        os.remove(u)                         # ucc make skips packages whose .u exists
    try:
        with open(ini, "wb") as fh:
            fh.write(nl.join(kept).encode(enc))
        log("  running UCC make ...")
        out = cm.run_ucc(cm.ucc_command(system), system)
    except cm.Cancelled:
        if os.path.exists(u + ".bak"):       # stopped: the old package comes back
            shutil.copy(u + ".bak", u); os.remove(u + ".bak")
        raise
    finally:
        cm.purge_steam_appid()
        with open(ini, "wb") as fh:
            fh.write(raw)                    # EditPackages back exactly as it was
        log("  KillingFloor.ini restored")
    for l in out.splitlines():
        if re.search(r"error|warning|success|compil", l, re.I):
            log("    " + l.strip())
    if not os.path.exists(u):
        if os.path.exists(u + ".bak"):
            shutil.copy(u + ".bak", u)
        raise RuntimeError("%s.u was not created - see the Log / System\\UCC.log" % pkg)
    if os.path.exists(u + ".bak"):
        os.remove(u + ".bak")
    kf_guid.restore_file(u, old_guid, log)       # recompiled over an old package: same GUID as before
    log("  wrote %s (%d bytes)" % (u, os.path.getsize(u)))
    return u


def run(kf_dir, job, log):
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
    return m.group(1) if m else re.sub(r"[^A-Za-z0-9_]", "_", entry.get("name") or entry.get("label") or "Character")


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


def mod_info(kf_dir, entry):
    """What the Package panel shows for a listed mod character."""
    name = base_name(entry)
    species = entry.get("species") or ""
    pkg, cls = (species.split(".", 1) + [""])[:2]
    voice_cls = ""
    female = False
    if cls:
        sp = class_defaults(kf_dir, pkg, cls, ["MaleVoice", "FemaleVoice"])
        voice_cls = sp.get("FemaleVoice") or sp.get("MaleVoice") or ""
        female = bool(sp.get("FemaleVoice")) and not sp.get("MaleVoice")
    src = entry.get("source") or ""
    if src.lower().endswith(".upl"):
        try:
            for l in open(os.path.join(kf_dir, "System", src), encoding="latin-1"):
                if l.strip().lower().startswith("player=("):
                    female = _player_fields(l.strip()).get("sex", "").lower().startswith("f")
        except OSError:
            pass
    # the record's own script says it: PRE.Sex = "F"
    rec = _u_path(kf_dir, pkg) if pkg else None
    if rec and entry.get("record"):
        m = re.search(rb'PRE\.Sex\s*=\s*"(\w)', open(rec, "rb").read())
        if m:
            female = m.group(1).upper() == b"F"
    try:
        uax = voice_uax(kf_dir, voice_cls) if voice_cls else []
    except Exception:  # noqa: BLE001
        uax = []
    bio = entry.get("bio") or ""
    sp_u = _u_path(kf_dir, name + "ModSP")
    if not bio and sp_u:                       # the Server Perks record keeps the biography
        m = re.search(rb'PRE\.TextName\s*=\s*"((?:[^"\\]|\\.)*)"', open(sp_u, "rb").read())
        if m:
            raw = m.group(1).replace(b'\\"', b'"').replace(b"\\\\", b"\\")
            try:
                bio = raw.decode("utf-8")
            except UnicodeDecodeError:
                bio = raw.decode("latin-1")
        m = re.search(rb'PRE\.Sex\s*=\s*"(\w)', open(sp_u, "rb").read())
        if m:
            female = m.group(1).upper() == b"F"
    stock = voice_cls.split(".")[0].lower() in cm.STOCK_PACKAGES       # KF's own voice: not part of the mod
    sounds = os.path.join(kf_dir, "Sounds")
    have = {f.lower() for f in os.listdir(sounds)} if os.path.isdir(sounds) else set()
    # its own voicepack can't be found: the class or the .uax it names is gone (or renamed)
    voice_missing = bool(voice_cls) and not stock and (not uax or any(u.lower() not in have for u in uax))
    try:
        vgroup = voice_group(kf_dir, voice_cls) if voice_cls and not stock else ""
    except Exception:  # noqa: BLE001
        vgroup = ""
    return {"name": name, "mesh": entry.get("mesh"), "uax": uax[0] if uax and not stock else None, "voice_missing": voice_missing,
            "voice_group": vgroup,
            "voice_class": voice_cls, "female": female,
            "bio": bio, "species_pkg": pkg,
            "client": bool(_u_path(kf_dir, name + "Mod")), "sp": bool(_u_path(kf_dir, name + "ModSP"))}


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
    backups = {}
    for p in pkgs:
        u = os.path.join(system, p + ".u")
        if os.path.exists(u):
            backups[u] = open(u, "rb").read()
            os.chmod(u, 0o666)
            os.remove(u)                     # ucc make skips packages whose .u exists
    try:
        with open(ini, "wb") as fh:
            fh.write(nl.join(kept).encode(enc))
        log("  running UCC make ...")
        out = cm.run_ucc(cm.ucc_command(system), system)
    except cm.Cancelled:
        for bu, data in backups.items():       # stopped: the old packages come back
            if not os.path.exists(bu):
                open(bu, "wb").write(data)
        raise
    finally:
        cm.purge_steam_appid()
        with open(ini, "wb") as fh:
            fh.write(raw)
        log("  KillingFloor.ini restored")
    for l in out.splitlines():
        if re.search(r"error|warning|success|compil", l, re.I):
            log("    " + l.strip())
    missing = [p for p in pkgs if not os.path.exists(os.path.join(system, p + ".u"))]
    if missing:
        for u, data in backups.items():          # put the old ones back
            if not os.path.exists(u):
                open(u, "wb").write(data)
        raise RuntimeError("%s not created - see the Log / System\\UCC.log" % ", ".join(p + ".u" for p in missing))
    for p in pkgs:
        u = os.path.join(system, p + ".u")
        if u in backups:
            kf_guid.restore_file(u, kf_guid.guid_of(backups[u]), log)   # same GUID as the package it replaces
        log("  wrote System\\%s.u (%d bytes)" % (p, os.path.getsize(u)))


def create_mod(kf_dir, job, log):
    """Both packages from one character: <Name>Mod (Species, SoundGroup, VoicePack) and
    <Name>ModSP (the same plus the PlayerRecordClass). .upl lines that use <Name>Mod are kept in step."""
    name = job["name"]
    for mode in ("client", "serverperks"):
        write_sources(kf_dir, dict(job, mode=mode), log)
    compile_packages(kf_dir, [name + "Mod", name + "ModSP"], log)
    for u in list_upls(kf_dir, name + "Mod"):
        if u["ours"]:
            write_upl(kf_dir, u["file"], assign_fields(job, name + "Mod.%sSpecies" % name), log)


def assign_fields(job, species):
    skins = job["skins"]
    f = {"Mesh": job["mesh_ref"], "species": species, "BodySkin": skins[0],
         "FaceSkin": skins[1] if len(skins) > 1 and skins[1] else skins[0]}
    if job.get("portrait"):
        f.update(Portrait=job["portrait"], LockedPortrait=job["portrait"])
    return f


def client_species(kf_dir, species):
    """The client-sided species for a listed character ('XModSP.S' -> 'XMod.S' when XMod.u exists)."""
    pkg, cls = species.split(".", 1)
    if pkg.lower().endswith("sp") and _u_path(kf_dir, pkg[:-2]):
        return pkg[:-2] + "." + cls
    return species


class NeedsClient(Exception):
    """Only the Server Perks package exists; the client-sided one (<Name>Mod) must be made first."""


def assign(kf_dir, upl, entry, log):
    species = entry.get("species") or ""
    if "." not in species:
        raise RuntimeError("This character has no species class")
    sp = client_species(kf_dir, species)
    if sp.split(".")[0].lower().endswith("modsp"):
        raise NeedsClient(sp.split(".")[0][:-5])        # XModSP -> X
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


def make_mod_folder(kf_dir, mode, entry, dest, log):
    """<dest>\\KF_<Name>\\<Name>_KFMod (or _KFModSP) with Animations, Textures, Sounds and System -
    everything the mod needs, laid out like the game folder."""
    info = mod_info(kf_dir, entry)
    name = info["name"]
    sp = mode == "serverperks"
    species_pkg = (entry.get("species") or "").split(".")[0]
    if sp:       # <Name>ModSP, or the character's own package when that is its Server Perks one
        pkg = name + "ModSP" if _u_path(kf_dir, name + "ModSP") or not species_pkg.lower().endswith("sp") else species_pkg
    else:        # the package the vanilla characters' .upl lines point at
        pkg = client_species(kf_dir, entry["species"]).split(".")[0] if species_pkg else name + "Mod"
        if pkg.lower().endswith("modsp"):
            pkg = name + "Mod"
    u = _u_path(kf_dir, pkg)
    if not u:
        raise RuntimeError("System\\%s.u does not exist yet - press Edit and Save to create it." % pkg)
    pkg = os.path.splitext(os.path.basename(u))[0]
    root = os.path.join(dest, "KF_" + name, name + ("_KFModSP" if sp else "_KFMod"))
    copies = [(u, os.path.join("System", os.path.basename(u)))]
    mesh_pkg = (entry.get("mesh") or "").split(".")[0]
    tex_pkg = (entry.get("body") or "").split(".")[0]
    for folder, ext, p in (("Animations", ".ukx", mesh_pkg), ("Textures", ".utx", tex_pkg)):
        f = os.path.join(kf_dir, folder, p + ext)
        if p and os.path.isfile(f):
            copies.append((f, os.path.join(folder, p + ext)))
    if info["uax"] and os.path.isfile(os.path.join(kf_dir, "Sounds", info["uax"])):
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

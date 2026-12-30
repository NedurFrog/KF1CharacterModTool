"""
kf_charbuild.py - the "Create Character" pipeline of the KF1CharacterModTool.

  1. <Name>_T.utx  written directly (textures, optional <Name>_M mask, shaders)
  2. <Name>_A.ukx  .psk imported by UCC (British_Soldier1 mesh properties, chosen
                   scale with feet kept on the floor, DefaultAnimation, materials),
                   then converted from the temporary .u
  3. .uc files     <Name>Mod / <Name>ModSP skins point at the Shader or Texture
"""
import hashlib
import os
import re
import shutil
import struct
import subprocess

import kf_charmod as cm
import kf_guid
import kf_paths
from kf_utx import build_utx, read_dds, DDSError
from ukx_from_u import convert as convert_u_to_ukx

TEMPLATE_TEX = os.path.join(cm.TEMPLATE_DIR, "Textures")
PLACEHOLDER = {
    "mask": os.path.join(TEMPLATE_TEX, "Character_M.dds"),
    "portrait": os.path.join(TEMPLATE_TEX, "Character_Portrait.dds"),
    "sleeves": os.path.join(TEMPLATE_TEX, "Character_FirstPersonSleeves_D.dds"),
}

# British_Soldier1 mesh properties (Tools\british_soldier1_mesh_props.json)
REF_SCALE = 1.25
REF_TRANSLATION_Z = -44.5
ROT_YAW_BYTES = -64            # -16384 Unreal units, in MESH ORIGIN units
LODSTYLE = 10
DEFAULT_ANIM_PKG = "KF_Soldier_Trip"
DEFAULT_ANIM = "Soldier_Animations_Trip"
BUILD_PKG = "CharModBuild"


class BuildError(Exception):
    pass


# ----------------------------------------------------------------------------
# .psk reading
# ----------------------------------------------------------------------------
import kf_vfs                    # noqa: E402  (game data read in memory)


MAX_TRIANGLES = 60000
MAX_WEDGES = 60000                  # vertices, one more for every UV seam: the mesh format counts them with 16 bits (65,535), and importing adds some


def too_big(label, psk):
    """Why a mesh is too big for Killing Floor, or None."""
    n = lambda v: format(v, ",")
    if len(psk["faces"]) > MAX_TRIANGLES:
        return "Too many polygons: %s has %s triangles. The limit is %s." % (label, n(len(psk["faces"])), n(MAX_TRIANGLES))
    if len(psk["wedges"]) > MAX_WEDGES:
        return "Too many vertices: %s has %s, UV seams included. The limit is %s." % (label, n(len(psk["wedges"])), n(MAX_WEDGES))
    return None


def read_psk(path):
    """Returns dict(points, wedges(point,u,v,mat), faces(w0,w1,w2,mat), materials, bones, foot_z)."""
    b = kf_vfs.read_bytes(path)
    p = 0
    out = {"points": [], "wedges": [], "faces": [], "materials": [], "bones": 0}
    while p + 32 <= len(b):
        cid = b[p:p + 20].split(b"\0")[0].decode("latin-1")
        _, size, cnt = struct.unpack_from("<iii", b, p + 20)
        p += 32
        if cid.startswith("PNTS"):
            out["points"] = [struct.unpack_from("<3f", b, p + i * size) for i in range(cnt)]
        elif cid.startswith("VTXW"):
            ws = []
            for i in range(cnt):
                o = p + i * size
                if size >= 16:
                    pi = struct.unpack_from("<I", b, o)[0] & 0xFFFF if size == 16 else struct.unpack_from("<I", b, o)[0]
                    u, v = struct.unpack_from("<2f", b, o + 4)
                    mat = b[o + 12]
                else:
                    raise BuildError("unexpected VTXW record size %d" % size)
                ws.append((pi, u, v, mat))
            out["wedges"] = ws
        elif cid.startswith("FACE"):
            fs = []
            for i in range(cnt):
                o = p + i * size
                if size == 12:
                    w0, w1, w2 = struct.unpack_from("<3H", b, o)
                    mat = b[o + 6]
                else:            # FACE3200: 32-bit wedge indices
                    w0, w1, w2 = struct.unpack_from("<3I", b, o)
                    mat = b[o + 12]
                fs.append((w0, w1, w2, mat))
            out["faces"] = fs
        elif cid.startswith("MATT"):
            out["materials"] = [b[p + i * size:p + i * size + 64].split(b"\0")[0].decode("latin-1")
                                for i in range(cnt)]
        elif cid.startswith("REFSKEL"):
            out["bones"] = cnt
        p += size * cnt
    if not out["points"] or not out["faces"]:
        raise BuildError("%s has no mesh geometry" % os.path.basename(path))
    out["foot_z"] = min(q[2] for q in out["points"])
    return out


# ----------------------------------------------------------------------------
# naming
# ----------------------------------------------------------------------------
def slot_base(name, material):
    base = re.sub(r"_(Shader|D|Mat|Material|CMB)$", "", material, flags=re.I)
    base = re.sub(r"^(M|MI|Mat|MAT|Material)_", "", base)
    base = re.sub(r"[^A-Za-z0-9_]", "_", base)
    if not base.lower().startswith(name.lower() + "_") and base.lower() != name.lower():
        base = name + "_" + base
    return base


def slot_names(name, material):
    base = slot_base(name, material)
    return {"texture": base + "_D", "shader": base + "_Shader", "cmb": base + "_cmb"}


def translation_for_scale(scale, foot_z):
    """Translation Z that keeps the feet where British_Soldier1's settings put them."""
    return REF_SCALE * (foot_z + REF_TRANSLATION_Z) / scale - foot_z


# ----------------------------------------------------------------------------
# validation
# ----------------------------------------------------------------------------
def check(job):
    """job = dict(name, psk, slots=[{material, dds, use_shader}], portrait, sleeves, scale)
    Returns (errors, warnings)."""
    errors, warnings = [], []
    name = job.get("name", "")
    if not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", name or ""):
        errors.append("Character name must be letters/digits/underscore, starting with a letter.")
    try:
        psk = read_psk(job["psk"])
    except (OSError, BuildError) as e:
        errors.append(str(e))
        psk = None
    big = psk and too_big(kf_vfs.display_name(job["psk"]), psk)
    if big:
        errors.append(big)
    for s in job.get("slots", []):
        if not s.get("dds"):
            errors.append("Material '%s' has no diffuse texture." % s["material"])
        else:
            try:
                read_dds(kf_vfs.read_bytes(s["dds"]), kf_vfs.display_name(s["dds"]))
            except (OSError, DDSError) as e:
                errors.append(str(e))
    if psk and len(psk["materials"]) != len(job.get("slots", [])):
        errors.append("Material slot list doesn't match the .psk.")
    for key, label in (("portrait", "Portrait"), ("sleeves", "First person sleeves")):
        if not job.get(key) and job.get(key + "_ref"):
            continue
        if not job.get(key):
            if os.path.exists(PLACEHOLDER[key]):
                warnings.append("%s not assigned - Template placeholder will be used." % label)
            else:
                errors.append("%s not assigned and no placeholder at %s" % (label, PLACEHOLDER[key]))
        else:
            try:
                read_dds(kf_vfs.read_bytes(job[key]), label)
            except (OSError, DDSError) as e:
                errors.append(str(e))
    for s in job.get("slots", []):
        cls, flags, sh, cmb = slot_material(s)
        if cls == "Shader":
            if sh.get("selfillum_mask") == PLACEHOLDER["mask"] and not os.path.exists(PLACEHOLDER["mask"]):
                errors.append("The default SelfIlluminationMask is missing: %s" % PLACEHOLDER["mask"])
            for key, what in (("opacity", "Opacity"), ("selfillum_mask", "SelfIlluminationMask")):
                w = sh.get(key) and kf_vfs.exists(sh[key]) and _alpha_warning(sh[key], "%s of %s:" % (what, s["material"]))
                if w:
                    warnings.append(w)
        elif cls == "Combiner":
            w = s.get("dds") and kf_vfs.exists(s["dds"]) and _alpha_warning(s["dds"], "Diffuse of %s (the reflection mask):" % s["material"])
            if w:
                warnings.append(w)
    if psk and len(psk["materials"]) > 2:
        warnings.append("%d materials: only slots 0 and 1 are BodySkin/FaceSkin; slot 2+ use the mesh's own material."
                        % len(psk["materials"]))
    scale = float(job.get("scale") or REF_SCALE)
    if not 0.1 <= scale <= 10:
        errors.append("Scale %.3f is out of range." % scale)
    return errors, warnings


# ----------------------------------------------------------------------------
# build steps
# ----------------------------------------------------------------------------
def _backup(path, log):
    if os.path.exists(path):
        shutil.copy2(path, path + ".bak")
        log("  backed up old %s -> .bak" % os.path.basename(path))


def slot_material(slot):
    """Normalise a slot from the UI: class + its properties (older jobs only had use_shader)."""
    cls = slot.get("cls") or ("Shader" if slot.get("use_shader") else "Texture")
    sh = dict(slot.get("shader") or {})
    if cls == "Shader" and "selfillum" not in sh:            # the classic KF character shader
        sh.update(selfillum=slot.get("dds"), selfillum_mask=PLACEHOLDER["mask"])
    return cls, slot.get("flags") or {}, sh, dict(slot.get("combiner") or {})


def _alpha_warning(path, what):
    try:
        if read_dds(kf_vfs.read_bytes(path), what)["fourcc"] == "DXT1":
            return "%s %s is DXT1 (no alpha). It needs DXT3 or DXT5 to work." % (what, kf_vfs.display_name(path))
    except Exception:  # noqa: BLE001
        pass
    return None


def tex_of(job):
    """The character's texture package: <Name>_T, or the name its pack was given since."""
    pkg = job.get("utx_pkg") or ""
    return pkg if re.match(r"^[A-Za-z0-9_]+$", pkg) and os.path.isfile(os.path.join(cm.KF_DIR, "Textures", pkg + ".utx")) else job["name"] + "_T"


def build_textures(job, log, write=True):
    name = job["name"]
    textures, materials, refs = [], [], []
    by_path = {}
    main_name = [None]

    by_hash = {}

    def tex(path, obj, flags=None):
        """Texture object for a .dds path. One object per file - and files with identical
        contents are stored once too - however many slots use them."""
        if not path:
            return None
        ref = kf_vfs.game_ref(path)
        if ref:                                   # a Killing Floor material: referenced, not copied
            return {k: ref[k] for k in ("pkg", "group", "name", "cls", "clspkg")}
        key = path.lower()
        if key not in by_path:
            data = kf_vfs.read_bytes(path)
            h = hashlib.sha1(data).hexdigest()
            if h in by_hash:
                by_path[key] = by_hash[h]
                return by_path[key]
            if path == PLACEHOLDER["mask"]:
                obj = name + "_M"
            elif kf_vfs.is_virtual(path) and obj != main_name[0]:
                obj = kf_vfs.display_name(path)             # keep the game object's own name on re-save
            taken = {v.lower() for v in by_path.values()} | {m["name"].lower() for m in materials}
            base_obj, k = obj, 2
            while obj.lower() in taken:
                obj = "%s%d" % (base_obj, k); k += 1
            by_path[key] = obj
            by_hash[h] = obj
            textures.append((obj, data, flags or {}))
            kf_paths.remember_source("%s.%s" % (tex_of(job), obj), path)
        return by_path[key]

    for s in job["slots"]:
        n = slot_names(name, s["material"])
        base = n["texture"][:-2]
        cls, flags, sh, cb_ = slot_material(s)
        main_name[0] = n["texture"]
        main = tex(s["dds"], n["texture"], flags)
        if cls == "Shader":
            props = [("Diffuse", "obj", main),
                     ("Opacity", "obj", tex(sh.get("opacity"), base + "_Opacity")),
                     ("SelfIllumination", "obj", tex(sh.get("selfillum"), base + "_SelfIllum")),
                     ("SelfIlluminationMask", "obj", tex(sh.get("selfillum_mask"), base + "_SelfIllumMask")),
                     ("OutputBlending", "byte", int(sh.get("output_blending") or 0)),
                     ("TwoSided", "bool", bool(sh.get("two_sided")))]
            materials.append({"class": "Shader", "name": n["shader"], "props": props})
            refs.append(("Shader", n["shader"]))
        elif cls == "Combiner":
            # like KF_RachelC_mat: <base>_env_cmb adds the game's weapon_reflection_env to the diffuse
            # (CO_Add_With_Mask_Modulation); <base>_cmb blends that over the diffuse through the
            # diffuse's own alpha (CO_AlphaBlend_With_Mask). The character uses <base>_cmb.
            env, cmb_name = base + "_env_cmb", base + "_cmb"
            materials.append({"class": "Combiner", "name": env, "props": [
                ("CombineOperation", "byte", 6), ("Material1", "obj", main),
                ("Material2", "obj", tex("kfref:weapon_reflection_env", base + "_Env"))]})
            materials.append({"class": "Combiner", "name": cmb_name, "props": [
                ("CombineOperation", "byte", 5), ("Material1", "obj", main),
                ("Material2", "obj", env), ("Mask", "obj", main)]})
            refs.append(("Combiner", cmb_name))
        else:
            refs.append(("Texture", main))
    for key, suffix in (("portrait", "_Portrait"), ("sleeves", "_FirstPersonSleeves_D")):
        if job.get(key):
            textures.append((name + suffix, kf_vfs.read_bytes(job[key])))
            kf_paths.remember_source("%s.%s" % (tex_of(job), name + suffix), job[key])
        elif not job.get(key + "_ref"):                 # no KF default known: bundled placeholder
            textures.append((name + suffix, open(PLACEHOLDER[key], "rb").read()))
    if not write:                                  # nothing in the textures changed: keep the file, only the names are needed
        log("  textures unchanged - %s.utx kept as it is" % tex_of(job))
        return refs
    data = build_utx(textures, materials)
    out = os.path.join(cm.KF_DIR, "Textures", tex_of(job) + ".utx")
    import kf_pack
    old_guid = kf_pack.choose_guid(out, data, log)   # overwriting a package: an update keeps its GUID, additions / renames get a new one
    data = kf_guid.with_guid(data, old_guid)
    _backup(out, log)
    with open(out, "wb") as fh:
        fh.write(data)
    if old_guid and kf_guid.read_guid(out) != old_guid:
        raise BuildError("the GUID of %s did not survive saving" % os.path.basename(out))
    log("  wrote %s (%d textures, %d materials, %d bytes)" % (out, len(textures), len(materials), len(data)))
    return refs


def settexture_ref(ref):
    """What goes after TEXTURE= in #exec MESHMAP SETTEXTURE. UCC reads it into a 64-character buffer, so a long
    Package.Group.Name is cut short and not found; then the bare name does it (names are unique in the pack)."""
    return ref if len(ref) <= 60 else ref.rsplit(".", 1)[-1]


def ucc_build(lines, log, extra=None):
    """Compiles the #exec lines as the temporary CharModBuild package; returns the built .u path
    (EditPackages gets it only while UCC runs). extra: {file name: path} copied next to Classes
    (..\\CharModBuild\\<name> from System) for the script to load."""
    kf = cm.KF_DIR
    system = os.path.join(kf, "System")
    import kf_journal
    ini = os.path.join(system, "KillingFloor.ini")
    built = os.path.join(system, BUILD_PKG + ".u")
    with kf_journal.note(kf, remove=[os.path.join(kf, BUILD_PKG), built], copy=[ini], pkgs=[BUILD_PKG]):
        return _ucc_build(kf, system, lines, log, extra)


def _ucc_build(kf, system, lines, log, extra):
    src = os.path.join(kf, BUILD_PKG, "Classes")
    os.makedirs(src, exist_ok=True)
    for name, path in (extra or {}).items():
        shutil.copyfile(path, os.path.join(kf, BUILD_PKG, name))
    with open(os.path.join(src, BUILD_PKG + ".uc"), "w", newline="\r\n") as fh:
        fh.write("\n".join(lines) + "\n")

    built = os.path.join(system, BUILD_PKG + ".u")
    if os.path.exists(built):
        os.remove(built)
    ini = os.path.join(system, "KillingFloor.ini")
    raw = open(ini, "rb").read()
    enc = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "latin-1"
    text = raw.decode(enc)
    nl = "\r\n" if "\r\n" in text else "\n"
    ini_lines = text.split(nl)
    sec = next(i for i, l in enumerate(ini_lines) if l.strip().lower() == "[editor.editorengine]")
    last = sec
    for i in range(sec + 1, len(ini_lines)):
        if ini_lines[i].startswith("["):
            break
        if ini_lines[i].lower().startswith("editpackages="):
            last = i
    new = ini_lines[:last + 1] + ["EditPackages=" + BUILD_PKG] + ini_lines[last + 1:]
    kept = []
    for l in new:
        if l.lower().startswith("editpackages="):
            p = l.split("=", 1)[1].strip()
            # only Core, Engine and Editor stay besides the build package: UCC then skips reading ~310 MB of stock content
            # (a save takes about a quarter of the time). The mesh data is the same; only the name table order differs.
            if p.lower() != BUILD_PKG.lower() and p.lower() not in ("core", "engine", "editor"):
                continue
        kept.append(l)
    shutil.copy2(ini, ini + ".charbuild_bak")
    try:
        with open(ini, "wb") as fh:
            fh.write(nl.join(kept).encode(enc))
        log("  running UCC make ...")
        try:
            cmd = cm.ucc_command(system)
        except SystemExit as e:
            raise BuildError(str(e))
        ucc_out = cm.run_ucc(cmd, system)
    finally:
        cm.purge_steam_appid()
        with open(ini, "wb") as fh:
            fh.write(raw)
    ucc_log = os.path.join(system, "UCC.log")
    detail = open(ucc_log, "rb").read().decode("latin-1", "replace") if os.path.exists(ucc_log) else ucc_out
    for l in detail.splitlines():
        if re.search(r"error|warning: (?!failed to load 'charmodbuild|failed loading package)|"
                     r"importing skeletal|vmaterials|added texture|success", l, re.I):
            log("    " + l.strip())
    shutil.rmtree(os.path.join(kf, BUILD_PKG), ignore_errors=True)
    if not os.path.exists(built):
        raise BuildError("UCC did not produce %s.u - see System\\UCC.log" % BUILD_PKG)
    return built


def ukx_of(job):
    """The .ukx a character is saved into: <Name>_A, or the file it already lives in (a renamed pack)."""
    pkg = job.get("ukx_pkg") or ""
    if re.match(r"^[A-Za-z0-9_]+$", pkg) and pkg.lower() not in cm.STOCK_PACKAGES and \
            os.path.isfile(os.path.join(cm.KF_DIR, "Animations", pkg + ".ukx")):
        return pkg
    return job["name"] + "_A"


def build_mesh(job, refs, log):
    name = job["name"]
    kf = cm.KF_DIR
    system = os.path.join(kf, "System")
    psk = read_psk(job["psk"])
    scale = float(job.get("scale") or REF_SCALE)
    tz = translation_for_scale(scale, psk["foot_z"])
    log("  scale %.4f  translation Z %.4f  (foot Z %.3f)" % (scale, tz, psk["foot_z"]))

    lines = ["class %s extends Object;" % BUILD_PKG, "",
             r"#exec OBJ LOAD FILE=..\Animations\%s.ukx" % DEFAULT_ANIM_PKG,
             r"#exec OBJ LOAD FILE=..\Textures\%s.utx" % tex_of(job),
             '#exec MESH MODELIMPORT MESH=%s MODELFILE="%s" LODSTYLE=%d' % (name, os.path.abspath(job["psk"]), LODSTYLE),
             "#exec MESH ORIGIN MESH=%s X=0 Y=0 Z=%.4f YAW=%d PITCH=0 ROLL=0" % (name, -tz, ROT_YAW_BYTES),
             "#exec MESHMAP SCALE MESHMAP=%s X=%.4f Y=%.4f Z=%.4f" % (name, scale, scale, scale),
             "#exec MESH DEFAULTANIM MESH=%s ANIM=%s" % (name, DEFAULT_ANIM)]
    for i, (_, obj) in enumerate(refs):
        lines.append("#exec MESHMAP SETTEXTURE MESHMAP=%s NUM=%d TEXTURE=%s" % (name, i, settexture_ref(obj)))
    built = ucc_build(lines, log)
    out = os.path.join(kf, "Animations", ukx_of(job) + ".ukx")
    _backup(out, log)
    tmp = out + ".tmp"
    try:
        meshes = convert_u_to_ukx(built, tmp)
    except SystemExit as e:
        raise BuildError(str(e))
    finally:
        os.remove(built)
    import kf_pack
    old_guid = kf_pack.choose_guid(out, tmp, log)   # UCC gave it a new GUID: an update gets the old one back
    kf_guid.restore_file(tmp, old_guid, log)
    os.replace(tmp, out)
    log("  wrote %s (mesh %s)" % (out, ", ".join(meshes)))


def update_uc(job, refs, log):
    import kf_compile
    name = job["name"]
    for pkg in (name + "Mod", name + "ModSP"):
        cls_dir = os.path.join(cm.KF_DIR, pkg, "Classes")
        if not os.path.isdir(cls_dir):
            log("  %s not found - run MakeCharacter scaffold to create it" % pkg)
            continue
        for f in os.listdir(cls_dir):
            if not f.lower().endswith(".uc"):
                continue
            path = os.path.join(cls_dir, f)
            text = open(path, "rb").read().decode("latin-1")
            new = text
            for i, key in ((0, "BodySkinName"), (1, "FaceSkinName")):
                if i < len(refs):
                    kind, obj = refs[i]
                    new = re.sub(r"(PRE\.%s\s*=\s*string\()\w+'[\w.]+'(\))" % key,
                                 lambda m: "%s%s'%s.%s'%s" % (m.group(1), kind, tex_of(job), obj, m.group(2)), new)
            refs_used = []

            def tex_ref(key, suffix):
                if job.get(key) or not job.get(key + "_ref"):
                    return "%s.%s%s" % (tex_of(job), name, suffix)
                refs_used.append(job[key + "_ref"].split(".")[0])
                return job[key + "_ref"]
            sleeve = tex_ref("sleeves", "_FirstPersonSleeves_D")
            portrait = tex_ref("portrait", "_Portrait")
            new = re.sub(r"(SleeveTexture\s*=\s*)\w+'[\w.]+'",
                         lambda m: m.group(1) + kf_compile.material_literal(cm.KF_DIR, sleeve), new) if "SleeveTexture" in new else new
            new = re.sub(r"(PRE\.Portrait\s*=\s*)\w+'[\w.]+'",
                         lambda m: "%sTexture'%s'" % (m.group(1), portrait), new)
            # packages of Lewis's textures must be loaded for UCC to find them
            used = [p for p in dict.fromkeys(refs_used)
                    if (p == sleeve.split(".")[0] and "SleeveTexture" in new) or (p == portrait.split(".")[0] and "PRE.Portrait" in new)]
            for pkg_name in used:
                line = '#exec obj load file="%s.utx"' % pkg_name
                if line.lower() not in new.lower():
                    nl = "\r\n" if "\r\n" in new else "\n"
                    new = re.sub(r"(class\s+\w+\s+extends\s+\w+\s*;[ \t]*\r?\n)", lambda m: m.group(1) + nl + line + nl, new, count=1)
            bio = (job.get("bio") or "").strip()
            if bio:
                bio = bio.encode("latin-1", "replace").decode("latin-1")
                bio = bio.replace("\\", "\\\\").replace('"', '\\"').replace("\r", "").replace("\n", " ")
                new = re.sub(r'(PRE\.TextName\s*=\s*)".*?";', lambda m: m.group(1) + '"%s";' % bio, new)
            new = re.sub(r"(PRE\.MeshName\s*=\s*string\(Mesh')[\w.]+('\))",
                         lambda m: "%s%s%s" % (m.group(1), name, m.group(2)), new)
            if new != text:
                with open(path, "wb") as fh:
                    fh.write(new.encode("latin-1"))
                log("  updated %s\\%s" % (pkg, f))


def ensure_mod_folders(job, log):
    """Create <Name>Mod / <Name>ModSP from the template if they don't exist (never overwrites)."""
    import argparse
    import contextlib
    import io
    name = job["name"]
    missing = [p for p in (name + "Mod", name + "ModSP") if not os.path.isdir(os.path.join(cm.KF_DIR, p, "Classes"))]
    if not missing:
        return
    a = argparse.Namespace(name=name, force=False, species_parent=None, female=False,
                           body_shader=None, face_shader=None, bio=None)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cm.cmd_scaffold(a)
    log("  created %s from the template" % " and ".join(missing))


def _mesh_matches(ukx, name, refs):
    """True when the mesh already in the .ukx uses exactly the materials the slots will have."""
    try:
        from kf_ukxmesh import mesh_header_materials
        return [m.lower() for m in mesh_header_materials(ukx, name)] == [o.lower() for _, o in refs]
    except Exception:  # noqa: BLE001
        return False


def _psk_newer(psk, ukx):
    """True when the .psk was exported again after the .ukx was built from it (same path, new mesh)."""
    try:
        return not kf_vfs.is_virtual(psk) and os.path.getmtime(psk) > os.path.getmtime(ukx)
    except OSError:
        return False


def create_character(job, log=print):
    errors, warnings = check(job)
    if errors:
        raise BuildError("\n".join(errors))
    for w in warnings:
        log("  ! " + w)
    name = job["name"]
    targets = [os.path.join(cm.KF_DIR, "Textures", tex_of(job) + ".utx"), os.path.join(cm.KF_DIR, "Animations", ukx_of(job) + ".ukx")]
    before = {p: (open(p, "rb").read() if os.path.isfile(p) else None) for p in targets}
    times = {p: os.path.getmtime(p) for p in targets if os.path.isfile(p)}
    try:
        cm.check_cancel()
        skip = job.get("skip") or {}                   # what the window found unchanged since the last save
        log("[1/3] Textures")
        refs = build_textures(job, log, write=not (skip.get("utx") and os.path.isfile(targets[0])))
        cm.check_cancel()
        log("[2/3] Mesh")
        if (skip.get("ukx") and os.path.isfile(targets[1]) and _mesh_matches(targets[1], name, refs)
                and not _psk_newer(job["psk"], targets[1])):
            log("  model unchanged - %s.ukx kept as it is" % ukx_of(job))
        else:
            with kf_vfs.materialize(job["psk"], ".psk") as psk_file:      # UCC needs a real .psk file
                build_mesh(dict(job, psk=psk_file), refs, log)
        cm.check_cancel()
        log("[3/3] Script files")
        ensure_mod_folders(job, log)
        update_uc(job, refs, log)
    except (cm.Cancelled, Exception) as e:       # stopped or failed half way: both packages go back as they were,
        for p, old in before.items():             # so the textures never end up without the mesh that uses them
            try:
                if old is None:
                    if os.path.isfile(p):
                        os.remove(p)
                else:
                    with open(p, "wb") as fh:
                        fh.write(old)
                    os.utime(p, (times[p], times[p]))      # still "older than the .psk": the next save builds it again
                if os.path.isfile(p + ".bak"):
                    os.remove(p + ".bak")
            except OSError as oe:
                log("  ! could not put %s back: %s" % (os.path.basename(p), oe))
        log("  cancelled - nothing was changed" if isinstance(e, cm.Cancelled) else "  failed - both packages were put back as they were")
        raise
    log("Done.")
    return refs

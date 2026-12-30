"""
kf_convert.py - characters whose mesh, textures and sounds sit inside an author's .u, made into normal files.

  one character   <Name>_A.ukx, <Name>_T.utx, KF_<Name>Voice.uax, <Name>Mod.u and <Name>ModSP.u
  several         <Package>Pack_A.ukx, <Package>Pack_T.utx, <Package>PackVoice.uax and the collection <Package>Pack

The author's .u is only read. kf_onepack.build writes the files and takes them out again when anything fails.
"""
import os
import re

import kf_charmod as cm
import kf_compile
import kf_gamedata
import kf_paths
import kf_ukxmesh
import kf_vfs
import kf_voice

KINDS = ("PlayerRecordClass", "Species", "VoicePack", "SoundGroup")        # what the tool writes itself


def u_path(kf, pkg):
    p = os.path.join(kf, "System", pkg + ".u")
    return p if os.path.isfile(p) else None


def characters(kf, pkg):
    """The listed characters whose mesh is inside <pkg>.u."""
    return [c for c in kf_gamedata.list_characters(kf)
            if c["mesh"].split(".")[0].lower() == pkg.lower() and kf_gamedata.mesh_in_u(kf, c["mesh"])]


# ----------------------------------------------------------------------------
# scripts
# ----------------------------------------------------------------------------
def _strip(text):
    return re.sub(r"/\*.*?\*/", "", re.sub(r"//[^\r\n]*", "", text), flags=re.S)


def _setup_body(text):
    m = re.search(r"\bfunction\b[^;{]*\bSetup\s*\([^)]*\)\s*\{", text, re.I)
    if not m:
        return None
    depth, i = 1, m.end()
    while i < len(text) and depth:
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        i += 1
    return text[m.end():i - 1]


def _class_source(kf, pkg, cls):
    src = kf_compile.decompile_u(kf, pkg)
    return _strip(next((t for f, t in src.items() if f.lower() == cls.lower() + ".uc"), ""))


def setup_skins(kf, pkg, species_cls):
    """{slot: material} an author's species sets in Setup() (P.Skins[2] = ...)."""
    body = _setup_body(_class_source(kf, pkg, species_cls)) or ""
    return {int(i): (r if "." in r else pkg + "." + r)
            for i, r in re.findall(r"Skins\s*\[\s*(\d+)\s*\]\s*=\s*\w+'([\w.]+)'", body, re.I)}


def custom_code(kf, pkg):
    """Classes and functions of the .u the converted character won't have."""
    out = []
    _b, names, imps, exps = kf_compile._parsed(u_path(kf, pkg))
    known = {}

    def kind(cls_no):
        """Does this class come down from one the tool writes?"""
        for _ in range(12):
            nm = exps[cls_no - 1][2] if cls_no > 0 else imps[-cls_no - 1][2] if cls_no < 0 else ""
            if any(nm.lower().endswith(k.lower()) for k in KINDS) or re.search(r"species", nm, re.I):
                return True
            if cls_no <= 0:
                return False
            cls_no = exps[cls_no - 1][1]
        return False
    for n, (c, sup, name, _size, _off) in enumerate(exps, 1):
        if c == 0:
            known[name] = kind(sup)
            if not known[name]:
                out.append(name)
    rows = kf_ukxmesh.package_index(u_path(kf, pkg))[2]
    for cls, name, _size, _off, outer in rows:
        if cls not in ("Function", "State") or outer <= 0:
            continue
        owner = rows[outer - 1][1]
        if not known.get(owner) or name.lower() == "fillplayerrecord":
            continue
        if name.lower() == "setup":
            body = _setup_body(_class_source(kf, pkg, owner))
            if body is not None and not re.sub(r"[^;]*Skins\s*(\[\s*\d+\s*\]|\.\s*Length)\s*=[^;]*;|\s*return\s+Super(\(\w+\))?\.Setup\([^;]*;|\s",
                                               "", body, flags=re.I):
                continue                                 # it only sets skins: those are read above
        out.append("%s.%s" % (owner, name))
    return out


# ----------------------------------------------------------------------------
# voice
# ----------------------------------------------------------------------------
def _own_class(rows, pkg, ref):
    """The class name when `ref` ('Cls' or 'Pkg.Cls') is a class of this .u."""
    if not ref or ("." in ref and ref.split(".")[0].lower() != pkg.lower()):
        return None
    cls = ref.split(".")[-1]
    return next((e[1] for e in rows if e[0] == "Class" and e[1].lower() == cls.lower()), None)


def voice(kf, entry, female):
    """{slot: [(sound name, wav bytes)]} of the voice inside the character's own .u ([] = the author left the slot
    silent), or None when its voice isn't in there."""
    pkg, _, sp_cls = (entry.get("species") or "").partition(".")
    path = u_path(kf, pkg)
    if not path or not sp_cls:
        return None
    names, imps, rows = kf_ukxmesh.package_index(path)
    d = kf_compile.class_defaults(kf, pkg, sp_cls, ["MaleVoice", "FemaleVoice", "MaleSoundGroup", "FemaleSoundGroup"])
    order = ("Female", "Male") if female else ("Male", "Female")
    rec = re.search(r"VoiceClassName\s*=\s*(?:string\(\s*Class'|\")([\w.]+)", _class_source(kf, pkg, entry.get("record") or ""), re.I)
    voices = [d.get(s + "Voice") for s in order] + [rec.group(1) if rec else None]
    classes = [next((c for c in (_own_class(rows, pkg, v) for v in voices) if c), None),
               next((c for c in (_own_class(rows, pkg, d.get(s + "SoundGroup")) for s in order) if c), None)]
    with open(path, "rb") as fh:
        b = fh.read()
    out = {}
    for cls in filter(None, classes):
        for slot, ref in kf_voice.class_slots(b, names, imps, rows, cls).items():
            if ref < 0 or slot in out:
                continue                                 # a sound of another package: not inside this .u
            out[slot] = [(rows[s - 1][1], kf_voice.wav_at(b, names, rows[s - 1])) for s in kf_voice.group_members(b, names, rows, ref)]
    return out if any(out.values()) else None


def _counts(kf, pkg):
    rows = kf_ukxmesh.package_index(u_path(kf, pkg))[2]
    return {k: sum(1 for e in rows if e[0] == c) for k, c in (("textures", "Texture"), ("sounds", "Sound"))}


# ----------------------------------------------------------------------------
# names
# ----------------------------------------------------------------------------
def _files(name, single):
    import kf_onepack
    return {"ukx": name + "_A", "utx": name + "_T", "uax": "KF_%sVoice" % name} if single else kf_onepack.file_names(name)


def _free_name(kf, base, single, pkg, chars):
    """The first of base, base2, base3 ... whose files don't exist yet and whose scripts would not replace the author's .u
    or someone else's mod."""
    base = re.sub(r"[^A-Za-z0-9_]", "_", base)
    base = base if re.match(r"[A-Za-z]", base) else "C" + base
    meshes = {c["mesh"].split(".")[-1].lower() for c in characters(kf, pkg)}
    n = 1
    while True:
        name = base if n == 1 else "%s%d" % (base, n)
        n += 1
        scripts = [name + "Mod", name + "ModSP"] if single else [name, name + "SP"]
        if any(kf_compile.name_taken(kf, f) for f in _files(name, single).values()) or pkg.lower() in (s.lower() for s in scripts):
            continue
        if any(kf_compile.name_clash(kf, s) for s in scripts):
            continue
        if single:                                       # the client-sided version made for this same character may be replaced
            users = [c for c in chars if (c.get("species") or "").split(".")[0].lower() in (s.lower() for s in scripts)]
            if any(c["mesh"].split(".")[-1].lower() not in meshes for c in users):
                continue
        elif any(u_path(kf, s) for s in scripts):
            continue
        return name


# ----------------------------------------------------------------------------
# plan / run
# ----------------------------------------------------------------------------
def plan(kf, pkg):
    """What converting <pkg>.u gives, for the question; nothing is written."""
    chars = kf_gamedata.list_characters(kf)
    good, bad, used = [], [], set()
    for c in characters(kf, pkg):
        try:
            why = kf_gamedata.mesh_rig_error(u_path(kf, pkg), c["mesh"].split(".")[-1])
        except Exception as e:  # noqa: BLE001
            why = "its mesh can't be read (%s)" % e
        if why:
            bad.append({"label": c["label"], "why": why})
            continue
        base = re.sub(r"[^A-Za-z0-9_]", "_", c.get("record") or c["label"])
        name, n = base, 2
        while name.lower() in used:
            name = "%s%d" % (base, n); n += 1
        used.add(name.lower())
        good.append((name, c))
    if not good:
        return {"error": "; ".join("%s: %s" % (b["label"], b["why"]) for b in bad) or "%s.u has no character inside." % pkg}
    single = len(good) == 1
    name = _free_name(kf, kf_compile.base_name(good[0][1]) if single else pkg + "Pack", single, pkg, chars)
    if single:
        good = [(name, good[0][1])]
    n = _files(name, single)
    return dict(_counts(kf, pkg), name=name, single=single, members=good, bad=bad, files=n, custom=custom_code(kf, pkg),
                scripts=[name + "Mod.u", name + "ModSP.u"] if single else [name + ".u", name + "SP.u"])


def _member(kf, tool, pkg, name, entry, say):
    info = kf_compile.mod_info(kf, entry)
    mesh = entry["mesh"].split(".")[-1]
    path, sp = u_path(kf, pkg), (entry.get("species") or "").partition(".")
    skins = setup_skins(kf, sp[0], sp[2]) if u_path(kf, sp[0]) else {}
    sleeves = entry.get("sleeves") or kf_compile.class_defaults(kf, sp[0], sp[2], ["SleeveTexture"]).get("SleeveTexture")
    own = dict(entry, has_ukx=True, name=name, label=name, body=skins.get(0) or entry.get("body"),
               face=skins.get(1) or entry.get("face"), sleeves=sleeves)
    psk = kf_vfs.mesh(path, mesh)
    ct = tool.character_textures(own, psk)
    problems = [p for p in ct["problems"] if not re.match(r"Slot \d+ \(.*\): no material found", p)]
    for i, ref in skins.items():
        if 2 <= i < len(ct["slots"]):
            st = kf_gamedata.texture_status(kf, ref)
            if st["dds"]:
                slot = {"material": ct["slots"][i]["material"], "dds": st["dds"], "cls": "Texture", "ref": st["ref"]}
                slot.update(tool._material_from_game(kf, st["ref"], problems, "Slot %d" % i))
                ct["slots"][i] = slot
    bad = [s["material"] for s in ct["slots"] if not s.get("dds")]
    if bad or not ct["slots"]:
        raise RuntimeError("%s: %s" % (name, "; ".join(problems) or "no material found for %s" % (", ".join(bad) or "its mesh")))
    head = kf_ukxmesh.read_mesh(path, mesh, bones_only=True)
    job = {"name": name, "package": None, "mesh": mesh, "mesh_ref": entry["mesh"], "female": info.get("female"),
           "bio": info.get("bio") or entry.get("bio") or "", "voice": {}, "uax": None, "voice_group": None,
           "portrait": entry.get("portrait"), "sleeves": sleeves}
    wavs = voice(kf, entry, info.get("female"))
    if wavs:
        job["wavs"] = wavs
        silent = sorted(s for s, w in wavs.items() if not w)
        if silent:
            say("  %s: slots the author left silent stay silent: %s" % (name, ", ".join(silent)))
    elif info.get("uax") and not info.get("voice_missing"):
        got = tool.compile_voice(info["uax"], info.get("voice_group"))
        if got.get("error"):
            raise RuntimeError("%s: %s" % (name, got["error"]))
        job.update(uax=info["uax"], voice_group=info.get("voice_group"), voice=got["refs"])
    mine = {}
    for k in ("portrait", "sleeves"):
        mine[k] = ct.get(k) if job[k] and not kf_compile.is_official_sleeves(job[k]) else None
        if job[k] and not mine[k] and not kf_compile.is_official_sleeves(job[k]):
            say("  ! %s: its %s can't be read and was left out" % (name, k))
            job[k] = None
    return dict(mine, job=job, slots=ct["slots"], psk=psk, scale=head["scale"], origin=head["origin"], rot=head["rot"], extras=[])


def _used_textures(m):
    out = set()

    def walk(v):
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, str):
            out.add(v.split(".")[-1].lower())
    for s in m["slots"]:
        walk({k: v for k, v in s.items() if k not in ("material", "ref", "cls")})
    return out | {(m[k] or "").split(".")[-1].lower() for k in ("portrait", "sleeves")}


def _spare_textures(kf, pkg, members, say):
    """Textures no slot uses (another hand texture, a second skin) come along, with the character they are named after."""
    used = set().union(*(_used_textures(m) for m in members))
    rows = kf_ukxmesh.package_index(u_path(kf, pkg))[2]

    def full(n):
        parts = []
        while n > 0:
            parts.append(rows[n - 1][1]); n = rows[n - 1][4]
        return ".".join([pkg] + parts[::-1])
    for n, e in enumerate(rows, 1):
        if e[0] != "Texture" or e[1].lower() in used:
            continue
        path = kf_vfs.game(full(n))
        try:
            kf_vfs.read_bytes(path)
        except Exception as x:  # noqa: BLE001
            say("  ! %s is not used by the character and can't be read: left out (%s)" % (e[1], x))
            continue
        home = next((m for m in members if e[1].lower().startswith(m["job"]["name"].lower())), members[0])
        home["extras"].append(path)


def _spare_sounds(kf, pkg, members, say):
    """Sounds of the .u that fill no voice slot stay in the voicepack, in a group named like the author's."""
    path = u_path(kf, pkg)
    names, _imps, rows = kf_ukxmesh.package_index(path)
    with open(path, "rb") as fh:
        b = fh.read()
    have = {s.lower() for m in members for w in (m["job"].get("wavs") or {}).values() for s, _d in w}
    with_voice = [m for m in members if m["job"].get("wavs")]
    if not with_voice:
        return
    groups, seen = [(e[1], kf_voice.group_members(b, names, rows, n)) for n, e in enumerate(rows, 1) if e[0] == "SoundGroup"], set()
    kept = []
    groups.append(("Unused", [n for n, e in enumerate(rows, 1) if e[0] == "Sound"]))
    for g, sounds in groups:
        left = [n for n in sounds if rows[n - 1][1].lower() not in have and n not in seen]
        if not left:
            continue
        seen.update(left)
        home = next((m for m in with_voice if g.lower().startswith(m["job"]["name"].lower())), with_voice[0])["job"]
        taken = {s.lower() for s in home["wavs"]} | {s.lower() for s in home.get("spare", {})} | {x.lower() for x in kf_voice.GROUPS}
        while g.lower() in taken:
            g += "_"
        home.setdefault("spare", {})[g] = [(rows[n - 1][1], kf_voice.wav_at(b, names, rows[n - 1])) for n in left]
        kept.append("%s (%d)" % (g, len(left)))
    if kept:
        say("  sounds that fill no voice slot are kept in the voicepack, in groups of their own: %s" % ", ".join(kept))


def run(kf, tool, pkg, say, mark):
    """Converts <pkg>.u; returns {'name', 'single', 'pairs': [[old mesh, old body, new mesh ref]]}."""
    import kf_onepack
    p = plan(kf, pkg)
    if p.get("error"):
        raise RuntimeError(p["error"])
    say("=== CONVERT %s.u: %s ===" % (pkg, ", ".join(n for n, _ in p["members"])))
    for x in p["bad"]:
        say("  ! %s is left out: %s" % (x["label"], x["why"]))
    if p["custom"]:
        say("  ! script code that is not carried over: %s" % ", ".join(p["custom"]))
    mark(1, "Reading %s.u" % pkg)
    members = []
    for name, entry in p["members"]:
        cm.check_cancel()
        members.append(_member(kf, tool, pkg, name, entry, say))
    _spare_textures(kf, pkg, members, say)
    _spare_sounds(kf, pkg, members, say)
    for f in kf_onepack.build(kf, p["name"], members, say, mark, files=p["files"], single=p["single"], collection_copies=False):
        say("  %s" % os.path.relpath(f, kf))
    pairs = [[e["mesh"], e.get("body") or "", m["job"]["mesh_ref"]] for (_n, e), m in zip(p["members"], members)]
    s = kf_paths.load_settings()                         # the lists show the converted character instead, while its .ukx is there
    s["u_converted"] = dict(s.get("u_converted") or {}, **{old.lower(): new.split(".")[0] for old, _b, new in pairs})
    kf_paths.save_settings(s)
    return {"name": p["name"], "single": p["single"], "pairs": pairs}


def hidden(kf):
    """Meshes (lower case) inside an author's .u whose converted version is listed instead."""
    s = kf_paths.load_settings()
    return {m.lower() for m in s.get("u_extracted", [])} | {
        m for m, new in (s.get("u_converted") or {}).items() if os.path.isfile(os.path.join(kf, "Animations", new + ".ukx"))}


# ----------------------------------------------------------------------------
# vanilla slots and collections that still use the author's version
# ----------------------------------------------------------------------------
def _match(pairs, mesh, body):
    hits = [p for p in pairs if p[0].lower() == (mesh or "").lower()]
    return next((p for p in hits if p[1].lower() == (body or "").lower()), hits[0] if len(hits) == 1 else None)


def users(kf, pairs):
    """{'slots': [[.upl, new mesh]], 'collections': {name: ...}} that use one of the old meshes."""
    slots = [[u["file"], m[2]] for u in kf_compile.list_upls(kf) for m in [_match(pairs, u.get("mesh"), u.get("body"))] if m]
    src = {p[0].split(".")[0].lower() for p in pairs}
    chars, colls = kf_gamedata.list_characters(kf), {}
    for c in chars:
        if _match(pairs, c["mesh"], c.get("body")):
            for share in c.get("colls") or []:
                if share.lower() not in src:
                    colls[share] = [x for x in chars if share.lower() in (y.lower() for y in x.get("colls") or [])]
    return {"slots": slots, "collections": colls}


def move(kf, tool, pairs, say, mark):
    """Slots and collections of the author's version now use the converted one."""
    use = users(kf, pairs)
    chars = {c["mesh"].lower(): c for c in kf_gamedata.list_characters(kf)}
    total = max(1, len(use["collections"]) + 1)
    for i, (share, entries) in enumerate(sorted(use["collections"].items())):
        mark(100 * i // total, share)
        names = kf_compile.member_names(kf, share, entries)[0]
        new = [chars.get(m[2].lower(), e) if m else e for e in entries for m in [_match(pairs, e["mesh"], e.get("body"))]]
        jobs = tool._collection_jobs(share, new, None)
        if isinstance(jobs, dict):
            raise RuntimeError("%s: %s" % (share, jobs["error"]))
        for j, n in zip(jobs, names):
            j["name"] = n                                # it keeps the name it has in the collection
        kf_compile.create_collection(kf, share, jobs, lambda l: None if l.startswith("@@") else say(l))
        say("  %s: now uses the converted files" % share)
    for f, mesh in use["slots"]:
        kf_compile.assign(kf, f, chars[mesh.lower()], say)
        say("  %s: now uses %s" % (f, mesh))
    mark(100, "Done")

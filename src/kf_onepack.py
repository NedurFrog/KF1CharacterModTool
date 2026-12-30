"""
kf_onepack.py - a character collection packed into one model package, one texture package and one voicepack.

  <Name>_A.ukx     every member's mesh (its own scale, origin and rotation)
  <Name>_T.utx     one group per member with the textures and materials it uses
  <Name>Voice.uax  one sub-package per member with a voice; identical sounds are stored once
  <Name>.u / <Name>SP.u   compiled again so that they name only these three

The members' own packages are only read. Everything is prepared first; the files are put in the game folder at the
end and taken out again (or put back as they were) when anything fails.
"""
import hashlib
import os
import re
import shutil
import tempfile

import kf_charbuild as cb
import kf_charmod as cm
import kf_compile
import kf_guid
import kf_journal
import kf_pack
import kf_paths
import kf_vfs
import kf_voice


def file_names(name):
    return {"ukx": name + "_A", "utx": name + "_T", "uax": name + "Voice"}


def existing(kf, name):
    """The pack files of this collection that are already in the game folder."""
    n = file_names(name)
    paths = [os.path.join(kf, "Animations", n["ukx"] + ".ukx"), os.path.join(kf, "Textures", n["utx"] + ".utx"),
             os.path.join(kf, "Sounds", n["uax"] + ".uax")]
    return [p for p in paths if os.path.isfile(p)]


def clash(kf, name, entries):
    """Why the three files can't be written, or None. Files from an earlier packing of the same collection are replaced,
    as long as no other mod uses a character that would go."""
    n = file_names(name)
    for pkg, ext in ((n["ukx"], ".ukx"), (n["utx"], ".utx"), (n["uax"], ".uax")):
        why = kf_compile.name_taken(kf, pkg, ext)
        if why:
            return why
    have = existing(kf, name)
    if have:
        if not os.path.isfile(os.path.join(kf, "Animations", n["ukx"] + ".ukx")):
            return "%s is already in your Killing Floor folder" % os.path.relpath(have[0], kf)
        import kf_gamedata
        extra = {("%s.%s" % (n["ukx"], m)).lower() for m in left_out(kf, name, [e.get("mesh") for e in entries])}
        used = sorted({c["label"] for c in kf_gamedata.list_characters(kf) if (c.get("mesh") or "").lower() in extra})
        if used:
            return "%s.ukx also holds %s, which another mod uses" % (n["ukx"], ", ".join(used))
        others = _users(kf, n.values(), (name, name + "SP"))
        if others:                                       # packing renames voice groups and materials inside these files
            return "%s would be replaced, but %s uses them too" % (
                ", ".join(os.path.basename(p) for p in have), ", ".join(others))
        in_pack = lambda ref, pkg: not ref or ref.split(".")[0].lower() == pkg.lower()
        if all(in_pack(e.get("mesh"), n["ukx"]) and in_pack(e.get("body"), n["utx"])
               and in_pack(own_voice(kf, e), n["uax"]) for e in entries) \
                and not left_out(kf, name, [e.get("mesh") for e in entries]):
            return "%s already uses one character pack and one voicepack" % name
    return None


def own_voice(kf, entry):
    """The character's voicepack file, None when it has none or uses one of the game's own."""
    uax = kf_compile.mod_info(kf, entry).get("uax")
    return uax if uax and not kf_compile.is_official_uax(uax) else None


def _users(kf, pkgs, own):
    """The other mods' script packages that name one of `pkgs`."""
    import kf_gamedata
    pkgs, own, out = {p.lower() for p in pkgs}, {o.lower() for o in own}, []
    for stem, path in kf_gamedata.custom_packages(kf).items():
        if stem in own:
            continue
        try:
            imps = kf_compile.package_index(path)[1]
        except Exception:  # noqa: BLE001
            continue
        if any(outer == 0 and nm.lower() in pkgs for _c, outer, nm in imps):
            out.append(os.path.basename(path))
    return sorted(out, key=str.lower)


def left_out(kf, name, meshes):
    """Characters inside the existing <Name>_A.ukx that are not in `meshes`: packing again drops them."""
    pkg = file_names(name)["ukx"]
    ukx = os.path.join(kf, "Animations", pkg + ".ukx")
    keep = {(m or "").lower() for m in meshes}
    if not os.path.isfile(ukx):
        return []
    return [m for m, c in kf_compile.export_paths(ukx, keep_case=True).items()
            if c == "SkeletalMesh" and ("%s.%s" % (pkg, m)).lower() not in keep]


def _own_wavs(j, pkg, pre, groups, objects, wavs):
    """A voice taken out of an author's .u (kf_convert): its sounds are already in memory. pre: the voice group, None for
    a voicepack of one character."""
    refs, spare = {}, j.pop("spare", {})
    for slot, sounds in list(j.pop("wavs").items()) + list(spare.items()):
        shown = "%s_%s" % (pre, slot) if pre else slot
        keys = []
        for name, data in sounds:
            keys.append("%s|%s" % (hashlib.sha1(data).hexdigest(), name))
            wavs[keys[-1]] = data
        groups[shown] = keys
        if pre:
            objects[shown] = [shown, pre]
        if slot not in spare:
            refs[slot] = "%s.%s" % (pkg, "%s.%s" % (pre, shown) if pre else shown)
    j["voice"], j["uax"], j["voice_group"] = refs, pkg + ".uax", pre


def _voice(kf, jobs, pkg, log, wavs, single=False):
    """(groups, objects) for kf_voice.build_voicepack, and each job's voice refs into the new voicepack."""
    groups, objects, prefixes = {}, {}, set()
    for j in jobs:
        if single and not j.get("wavs"):
            continue                                     # one converted character with a .uax of its own keeps it
        if not j.get("wavs") and (not j["voice"] or not j.get("uax") or kf_compile.is_official_uax(j["uax"])):
            continue                                     # no voice, or one of the game's own: every player has it
        base = re.sub(r"[^A-Za-z0-9]", "", j["name"]) or "Voice"
        pre, k = base, 2
        while pre.lower() in prefixes:
            pre = "%s%d" % (base, k); k += 1
        prefixes.add(pre.lower())
        if j.get("wavs"):
            _own_wavs(j, pkg, None if single else pre, groups, objects, wavs)
            continue
        path = kf_compile.voice_path(kf, j["uax"])
        u = kf_voice.read_uax(path)
        by_low = {g.lower(): g for g in u["groups"]}
        sounds = {s.lower() for s in u["sounds"]}
        refs = {}
        for slot, ref in j["voice"].items():
            obj = ref.split(".")[-1].lower()
            members = u["groups"].get(by_low.get(obj)) if obj in by_low else None
            if members is None and obj in sounds:
                members = [obj]
            if not members:
                continue
            shown = "%s_%s" % (pre, slot)
            groups[shown] = [kf_voice.sound_ref(path, s) for s in members]
            objects[shown] = [shown, pre]
            refs[slot] = "%s.%s.%s" % (pkg, pre, shown)
        lost = sorted(set(j["voice"]) - set(refs))
        if lost:
            log("  ! %s: empty voice slots left out: %s" % (j["name"], ", ".join(lost)))
        j["voice"], j["uax"], j["voice_group"] = refs, pkg + ".uax", pre
    return groups, objects


def _move_slots(kf, name, jobs, log):
    """Vanilla slots that use (or remember) this collection's own package follow it into the new files."""
    by_species = {("%s.%sSpecies" % (name, j["name"])).lower(): j for j in jobs}
    system = os.path.join(kf, "System")
    for f in sorted(os.listdir(system), key=str.lower):
        if not f.lower().endswith(".upl"):
            continue
        path = os.path.join(system, f)
        lines, hit = open(path, "rb").read().decode("latin-1").split("\n"), False
        for i, l in enumerate(lines):
            if not re.match(r"\s*(/mod)?player=\(", l, re.I):
                continue
            sp = re.search(r'(?i)[(,]species="?([^",)]+)', l)
            j = by_species.get(sp.group(1).strip().lower()) if sp else None
            if not j:
                continue
            for key, value in kf_compile.assign_fields(j, sp.group(1)).items():
                l = re.sub(r'(?i)(?<=[(,])(%s=)("[^"]*"|[^,)]*)' % key, lambda m, v=value: m.group(1) + v, l, count=1)
            lines[i], hit = l, True
        if hit:
            with open(path, "wb") as fh:
                fh.write("\n".join(lines).encode("latin-1"))
            log("  %s: now uses the packed files" % f)


def build(kf, name, members, log, mark, files=None, single=False, collection_copies=True):
    """members: [{'job': the collection job, 'slots', 'portrait', 'sleeves' (textures to copy or None), 'psk', 'scale',
    'origin', 'rot'}]. Writes the three packages and compiles the collection; returns their paths.
    single: one character of its own (<Name>Mod / <Name>ModSP) instead of a collection."""
    from kf_utx import build_utx
    from kf_ukxmesh import package_index
    from ukx_from_u import convert
    n = files or file_names(name)
    ukx = os.path.join(kf, "Animations", n["ukx"] + ".ukx")
    utx = os.path.join(kf, "Textures", n["utx"] + ".utx")
    uax = os.path.join(kf, "Sounds", n["uax"] + ".uax")
    os.makedirs(os.path.join(kf_paths.APP_DIR, "temp"), exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="onepack", dir=os.path.join(kf_paths.APP_DIR, "temp"))
    was = {p: os.path.isfile(p) for p in (ukx, utx, uax)}
    note, done = None, False
    try:
        # --- read everything (the members can already be in the files that are about to be replaced) ---
        meshes, t_utx = [], os.path.join(tmp, n["utx"] + ".utx")
        with open(t_utx, "wb") as fh:
            fh.write(build_utx([], []))
        mats, clean = set(), lambda v: re.sub(r"[^A-Za-z0-9_]", "_", v).lower()
        for i, m in enumerate(members):
            cm.check_cancel()
            j = m["job"]
            mark(2 + int(38 * i / len(members)), "%s: textures and model" % j["name"])
            psk = os.path.join(tmp, "m%03d.psk" % i)
            with open(psk, "wb") as fh:
                fh.write(kf_vfs.read_bytes(m["psk"]) if kf_vfs.is_virtual(m["psk"]) else open(m["psk"], "rb").read())
            # a mesh names its materials without their group: two characters with one mesh need different names
            m["slots"] = [dict(s, material="%s_%s" % (j["name"], s["material"])) if clean(s["material"]) in mats else s for s in m["slots"]]
            data, finals = kf_pack._pack_character_objects(
                {"mode": "add", "keep_names": True, "character": j["name"], "tex_pkg": n["utx"], "slots": m["slots"],
                 "portrait": m["portrait"], "sleeves": m["sleeves"], "extras": m.get("extras")}, log)
            m["textures"] = data
            mats |= {f.split(".")[-1].lower() for f in finals}
            meshes.append({"name": j["name"], "psk": psk, "scale": m["scale"], "origin": m["origin"], "rot": m["rot"],
                           "materials": finals})
            j["skins"] = [finals[0], finals[1] if len(finals) > 1 else finals[0]]
        mark(40, n["utx"] + ".utx")
        kf_pack.patch_utx_many(t_utx, [(m["job"]["name"], m.pop("textures")) for m in members])
        with open(t_utx, "rb") as fh:
            fresh = kf_guid.with_guid(fh.read(), os.urandom(16))
        with open(t_utx, "wb") as fh:
            fh.write(fresh)
        have = {p.lower(): p for p in kf_pack.texture_paths(t_utx, n["utx"])}
        for m in members:
            j = m["job"]
            for key, suffix in (("portrait", "_Portrait"), ("sleeves", "_FirstPersonSleeves_D")):
                if m[key]:
                    pre = "%s.%s." % (n["utx"].lower(), j["name"].lower())
                    own = [p for low, p in have.items() if low.startswith(pre) and suffix.lower() in low]
                    if not own:
                        log("  ! %s: its %s is also one of its model textures and was left out" % (j["name"], key))
                    j[key] = own[0] if own else None
        mark(48, n["uax"] + ".uax")
        sounds = {}
        groups, objects = _voice(kf, [m["job"] for m in members], n["uax"], log, sounds, single)
        by_file = {}
        for p in {p for a in groups.values() for p in a} - set(sounds):
            path, _, snd = p[len(kf_voice.SND):].rpartition("|")
            by_file.setdefault(path, []).append(snd)
        for path, wanted in by_file.items():
            cm.check_cancel()
            sounds.update((kf_voice.sound_ref(path, s), b) for s, b in kf_voice.sounds_bytes(path, wanted).items())
        cm.check_cancel()

        # --- write ---
        note = kf_journal.note(kf, remove=[p for p, there in was.items() if not there],
                               copy=[p for p, there in was.items() if there]).__enter__()
        kf_compile._recycle([p for p, there in was.items() if there])      # they can be taken back from the Recycle Bin
        shutil.copyfile(t_utx, utx)
        log("  wrote Textures\\%s.utx (%d bytes)" % (n["utx"], os.path.getsize(utx)))
        if groups:
            if os.path.isfile(uax):
                os.remove(uax)                           # new content: a new GUID, or clients would keep their cached copy
            kf_voice.build_voicepack(name, groups, sounds.__getitem__, lambda p: p.split("|")[-1], log,
                                     n["uax"] + ".uax", objects)
        mark(52, n["ukx"] + ".ukx")
        lines = ["class %s extends Object;" % cb.BUILD_PKG, "",
                 r"#exec OBJ LOAD FILE=..\Animations\%s.ukx" % cb.DEFAULT_ANIM_PKG,
                 r"#exec OBJ LOAD FILE=..\Textures\%s.utx" % n["utx"]]
        borrowed = {f.split(".")[0] for x in meshes for f in x["materials"]} - {n["utx"]}
        lines += [r"#exec OBJ LOAD FILE=..\Textures\%s.utx" % p for p in sorted(borrowed)]
        for x in meshes:
            lines += kf_pack._mesh_lines(x)
        built = cb.ucc_build(lines, log)
        t_ukx = os.path.join(tmp, n["ukx"] + ".ukx")
        try:
            got = convert(built, t_ukx)
        finally:
            os.remove(built)
        if sorted(g.lower() for g in got) != sorted(x["name"].lower() for x in meshes):
            raise RuntimeError("UCC built %s only" % ", ".join(got))
        shutil.copyfile(t_ukx, ukx)
        # --- check: every mesh shows exactly the materials it was given, and they are there ---
        real = {e[1].lower(): e[1] for e in package_index(ukx)[2] if e[0] == "SkeletalMesh"}
        for m, x in zip(members, meshes):
            paths = kf_pack.sigs_mats(ukx, x["name"])
            if [(p or "").lower() for p in paths] != [f.lower() for f in x["materials"]]:
                raise RuntimeError("%s did not keep its materials: %s" % (x["name"], paths))
            gone = [f for f in x["materials"] if f.split(".")[0] == n["utx"] and f.lower() not in have]
            if gone:
                raise RuntimeError("%s is missing from %s.utx" % (gone[0], n["utx"]))
            if m["job"].get("mesh_ref"):
                kf_paths.copy_slots(m["job"]["mesh_ref"], "%s.%s" % (n["ukx"], real[x["name"].lower()]))
            m["job"].update(ukx=n["ukx"] + ".ukx", utx=n["utx"] + ".utx", mesh=real[x["name"].lower()],
                            mesh_ref="%s.%s" % (n["ukx"], real[x["name"].lower()]))
        log("  wrote Animations\\%s.ukx (%d meshes, %d bytes)" % (n["ukx"], len(meshes), os.path.getsize(ukx)))
        kf_vfs._mem.clear()
        kf_compile.clear_memory()
        cm.check_cancel()

        def scaled(line):                                # the compile's own 0..100 goes into the last part of the bar
            p = re.match(r"@@(\d+)\|(.*)$", line)
            mark(75 + int(p.group(1)) * 24 // 100, p.group(2)) if p else log(line)
        if single:
            kf_compile.create_mod(kf, members[0]["job"], kf_compile.progress_log(scaled, 2, name + "Mod")[1])
        else:
            kf_compile.create_collection(kf, name, [m["job"] for m in members], scaled)
        done = True
    finally:
        if note:
            if not done:
                note.restore()
                for p, there in was.items():
                    if not there and os.path.exists(p):
                        os.remove(p)
                log("  nothing was changed: the new packages were taken out again")
            note.__exit__()
        kf_vfs._mem.clear()
        shutil.rmtree(tmp, ignore_errors=True)
        try:
            os.rmdir(os.path.dirname(tmp))
        except OSError:
            pass
    if not collection_copies:                            # converted from a .u: they are the characters, not copies of listed ones
        mark(100, "Done")
        return [p for p in (ukx, utx, uax) if os.path.isfile(p)]
    _move_slots(kf, name, [m["job"] for m in members], log)
    s = kf_paths.load_settings()                         # its characters are copies: the list shows each one once
    s["packed"] = sorted(set(s.get("packed", [])) | {os.path.splitext(os.path.basename(ukx))[0]}, key=str.lower)
    kf_paths.save_settings(s)
    mark(100, "Done")
    return [p for p in (ukx, utx, uax) if os.path.isfile(p)]

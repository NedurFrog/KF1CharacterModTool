"""
kf_voice.py - voice packs (KF_<Name>Voice.uax) for the Voicelines tab.

A voiceline is either a .wav file on disk or a Sound inside a .uax ('kfsnd:<path.uax>|<Sound>',
read in memory through kf_vfs). The pack is written with kf_charmod.build_uax: one Sound object
per distinct audio (same file, or identical bytes, is stored once and shared by every group).
"""
import hashlib
import os
import re
import struct

import kf_charmod as cm
from kf_utx import _Reader

SND = "kfsnd:"
GROUPS = cm.GROUPS


def is_sound_ref(path):
    return isinstance(path, str) and path.startswith(SND)


def sound_ref(uax, name):
    return SND + uax + "|" + name


def _tables(path):
    from kf_ukxmesh import package_index
    return package_index(path)


def _skip_props(b, p, names):
    r = _Reader(b, p)
    while True:
        n = names[r.ci()]
        if n == "None":
            return r.p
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
        r.p += size


def read_uax(path):
    """{'sounds': [names], 'groups': {group: [sound names]}, 'outer': {group: sub-package or ''}}."""
    names, imps, exps = _tables(path)
    sounds, groups, outer, sound_outer = [], {}, {}, {}
    with open(path, "rb") as fh:
        for cls, name, size, off, out in exps:
            if cls == "SoundGroup":
                outer[name] = exps[out - 1][1] if out > 0 else ""
            if cls == "Sound":
                sounds.append(name)
                sound_outer[name] = exps[out - 1][1] if out > 0 else ""
            elif cls == "SoundGroup" and size:
                fh.seek(off)
                b = fh.read(size)
                try:
                    r = _Reader(b, _skip_props(b, 0, names))
                    refs = []
                    for _ in range(r.ci()):
                        v = r.ci()
                        if v > 0 and exps[v - 1][0] == "Sound":
                            refs.append(exps[v - 1][1])
                    groups[name] = refs
                except (IndexError, struct.error):
                    groups[name] = []
    return {"sounds": sounds, "groups": groups, "outer": outer, "sound_outer": sound_outer}


def sound_bytes(uax, name):
    """The .wav bytes stored in a Sound object."""
    return sounds_bytes(uax, [name])[name]


def sounds_bytes(uax, wanted):
    """{name: .wav bytes} of several Sound objects, the package read only once."""
    names, imps, exps = _tables(uax)
    hits = {}
    for e in exps:
        if e[0] == "Sound":
            hits.setdefault(e[1].lower(), e)
    out = {}
    with open(uax, "rb") as fh:
        for name in wanted:
            hit = hits.get(name.lower())
            if not hit:
                raise FileNotFoundError("%s is not in %s" % (name, os.path.basename(uax)))
            fh.seek(hit[3])
            out[name] = _wav_of(fh.read(hit[2]), names)
    return out


def _wav_of(b, names):
    r = _Reader(b, _skip_props(b, 0, names))
    r.ci()                    # FileType ('WAV')
    r.p += 4                  # Likelihood
    r.p += 4                  # lazy array end offset
    n = r.ci()
    return b[r.p:r.p + n]


def wav_info(data):
    """Duration and format problems (KF needs mono, 22050 Hz, 8-bit PCM)."""
    out = {"seconds": 0.0, "problems": [], "channels": 0, "bits": 0, "rate": 0}
    try:
        if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
            p, rate, ch, bits = 12, 0, 0, 0
            while p + 8 <= len(data):
                cid, size = data[p:p + 4], struct.unpack_from("<I", data, p + 4)[0]
                if cid == b"fmt ":
                    _, ch, rate = struct.unpack_from("<HHI", data, p + 8)
                    bits = struct.unpack_from("<H", data, p + 22)[0]
                    out.update(channels=ch, bits=bits, rate=rate)
                elif cid == b"data" and rate and ch and bits:
                    out["seconds"] = size / float(rate * ch * bits // 8)
                p += 8 + size + (size & 1)
    except struct.error:
        pass
    return out


def stem_group(name):
    """Sound group a voiceline belongs to by its name: Follow_me02 -> Follow_me (or None)."""
    lookup = {g.lower(): g for g in GROUPS}
    lookup.update({k.lower(): v for k, v in cm.ALIASES.items()})
    stem = os.path.splitext(name)[0]
    m = re.match(r"(.*?)[ _-]?(\d+)$", stem)
    prefix = (m.group(1) if m else stem).replace(" ", "_").replace("-", "_")
    return lookup.get(prefix.lower())


def _num_key(name):
    m = re.match(r"(.*?)[ _-]?(\d+)$", os.path.splitext(name)[0])
    return (m.group(1).lower(), int(m.group(2))) if m else (name.lower(), 0)


# keywords that put a voiceline in a sound group when its name isn't the group's own name
KEYWORDS = {
    "Auto_Drop_Cash": "Cash", "Auto_Dying": "Dying", "Auto_Healing": "Heal", "Auto_Out_of_Ammo": "Ammo, Outof, Out_of",
    "Auto_Reloading": "Reload", "Auto_Welding": "Weld", "Auto_Unwelding": "Unweld", "BloatPuking": "Bloat, Puking",
    "Death": "death", "Drop_Weapon": "Weapon", "EnemyBurnedToDeath": "Burn, ignite, fire", "Follow_me": "Follow",
    "Get_inside": "inside", "Get_to_the_trader": "Trader", "Go_outside": "outside", "Go_upstairs": "upstair, upstairs",
    "GrabbedByClot": "Grab, Clot", "Head_downstairs": "downstairs", "Help": "Help", "Hole_up": "Hole, Hold",
    "Insult_players": "player, players", "Insult_Specimens": "Specimen, Specimens, Zed, Zeds",
    "KilledStalkerMelee": "Melee, KilledStalker", "Look_Out": "Look, Out, LookOut", "MEDIC": "MEDIC",
    "Need_money": "Need, Money, Some, Dosh, Cash", "No": "No", "Pain": "Pain, Hurt, Wound, Harm",
    "PatriarchChainGun": "Minigun, Chain, Chaingun", "PatriarchInvisible": "Invisible",
    "PatriarchRockets": "Rocket, Rockets, Missile", "Run": "Run", "SirenAfterScream": "Scream", "sorry": "sorry",
    "SpottedCrawler": "Crawler", "SpottedFleshpound": "FP, Fleshpound, Flesh, pound",
    "SpottedGorefast": "GF, Gorefast, Gore, fast", "SpottedScrake": "Scrake, SC", "SpottedSiren": "Siren",
    "StalkerUncloaks": "cloak, Stalker", "SwitchToAxe": "Axe", "SwitchToDBShotgun": "Double, Barrel, DB, Shotgun",
    "SwitchToDualHC": "Dual, Handcannon, handcannons, HC", "SwitchToLAW": "LAW", "Thanks": "Thank, Thx, Thanks",
    "Wait_for_me": "Wait", "Weld_the_doors": "door, doors", "Yes": "Yes",
}
_KW = {g: [re.sub(r"[^a-z0-9]", "", k.lower()) for k in v.split(",") if k.strip()] for g, v in KEYWORDS.items()}


def _tokens(name):
    """Lower-case words of a voiceline name: Out_of_Ammo02 / OutOfAmmo -> out, of, ammo (numbers dropped).
    'out of' is joined to 'outof' so it can't be taken for 'out' (Look_Out)."""
    stem = os.path.splitext(name)[0]
    stem = re.sub(r"([a-z])([A-Z])", r"\1 \2", stem)
    words = [w for w in re.split(r"[^A-Za-z]+", stem.lower()) if w]
    out, i = [], 0
    while i < len(words):
        if words[i] == "out" and i + 1 < len(words) and words[i + 1] == "of":
            out.append("outof"); i += 2
        else:
            out.append(words[i]); i += 1
    return out


def guess_group(name, groups=None):
    """The one sound group a voiceline belongs to: its own group name first, then keywords
    (whole words; words of 4+ letters also match the start of a word or inside a long one)."""
    allowed = {g.lower() for g in groups} if groups else None
    g = stem_group(name)
    if g and (allowed is None or g.lower() in allowed):
        return g
    toks = _tokens(name)
    joined = "".join(toks)
    best, best_score = None, 0
    for grp in GROUPS:                       # table order breaks ties
        if allowed is not None and grp.lower() not in allowed:
            continue
        score = 0
        for kw in _KW.get(grp, []):
            if kw in toks:
                score += len(kw) + 1
            elif len(kw) >= 4 and (any(t.startswith(kw) for t in toks) or (kw in joined and "outof" not in kw and kw != "out")):
                score += len(kw)
        if score > best_score:
            best, best_score = grp, score
    return best


def auto_assign(voicelines, groups=None):
    """voicelines: [(path, display name)] -> {group: [paths]}. Every voiceline goes to one group at most."""
    out = {g: [] for g in GROUPS}
    for path, name in sorted(voicelines, key=lambda v: _num_key(v[1])):
        g = guess_group(name, groups)
        if g:
            out[g].append(path)
    return out


def _object_name(name, taken):
    base = re.sub(r"[^A-Za-z0-9_]", "_", os.path.splitext(name)[0]) or "Sound"
    if not base[0].isalpha():
        base = "S_" + base
    n, k = base, 2
    while n.lower() in taken:
        n = "%s_%d" % (base, k); k += 1
    taken.add(n.lower())
    return n


def build_voicepack(name, groups, read_bytes, display_name, log=print, fname=None, objects=None, names=None):
    """groups: {group: [path, ...]} -> writes KF_<name>Voice.uax, returns its path.
    One Sound object per distinct audio: the same file, or files with identical bytes, are stored
    once and every group that uses them points at that one object."""
    # objects: {group as shown: [object name, sub-package]} - keeps a loaded .uax's own group names
    # and packages, so the mod classes that reference them keep working
    objects = objects or {}
    by_path, by_hash, sounds, skipped = {}, {}, [], []
    # a sound must not be called like a sound group: two objects of one name in the package, and UCC stops with "bad cast"
    taken = {((objects.get(g) or [g])[0]).lower() for g in groups}
    members = {}
    for g in groups:
        members[g] = []
        for p in groups.get(g) or []:
            if not p:
                continue
            key = p.lower()
            if key not in by_path:
                data = read_bytes(p)
                probs = []                                                  # every WAV goes in as it is
                if probs:
                    skipped.append((display_name(p), ", ".join(probs)))
                    by_path[key] = None
                else:
                    h = hashlib.sha1(data).hexdigest()
                    if p.startswith("kfwav:"):         # imported again next to its renamed copy: both voicelines stay
                        h = p
                    if h not in by_hash:
                        obj = _object_name((names or {}).get(p) or display_name(p), taken)   # a renamed voiceline keeps its new name
                        by_hash[h] = obj
                        sounds.append((obj, data))
                    by_path[key] = by_hash[h]
            if by_path[key] and by_path[key] not in members[g]:
                members[g].append(by_path[key])
    # a .uax being saved over may also be what the sounds are read from: read everything first (done above)
    obj = {g: (objects.get(g) or [g, ""])[0] for g in members}
    outers = {obj[g]: (objects.get(g) or [g, ""])[1] for g in members}
    # the sounds sit in the same package as the sound group that uses them (the game's own packs are laid out so)
    sound_outers = {}
    for g in members:
        for s in members[g]:
            if outers.get(obj[g]):
                sound_outers.setdefault(s, outers[obj[g]])
    data = cm.build_uax(sounds, [(obj[g], members[g]) for g in members], outers, sound_outers)
    out = os.path.join(cm.KF_DIR, "Sounds", fname or "KF_%sVoice.uax" % name)
    import kf_guid
    cm.check_cancel()
    old_guid = kf_guid.read_guid(out)                  # saved over an existing pack: it keeps its GUID
    data = kf_guid.with_guid(data, old_guid)
    if os.path.exists(out):
        import shutil
        shutil.copy2(out, out + ".bak")
        log("  backed up old %s -> .bak" % os.path.basename(out))
    with open(out, "wb") as fh:
        fh.write(data)
    if old_guid:
        if kf_guid.read_guid(out) != old_guid:
            raise RuntimeError("the GUID of %s did not survive saving" % os.path.basename(out))
        log("  GUID kept (%s)" % old_guid.hex().upper())
    if os.path.exists(out + ".bak"):                   # the new file is written and checked: the safety copy is not needed any more
        os.remove(out + ".bak")
    empty = [g for g in members if not members[g]]
    log("  wrote %s (%d sounds, %d groups, %d bytes)" % (out, len(sounds), len(members), len(data)))
    for f, why in skipped:
        log("  ! skipped %s: %s" % (f, why))
    return {"path": out, "sounds": len(sounds), "empty": empty, "skipped": skipped, "stored": by_path}


# ----------------------------------------------------------------------------
# which sound group fills which voice slot
# ----------------------------------------------------------------------------
# The voice slots of KFVoicePack / KFMaleSoundGroup and the template group that fills each one
# (same as PerlicaVoicePack.uc / PerlicaSoundGroup.uc).
SLOTS = {
    "SupportSound": ["MEDIC", "Help", "Need_money", "Drop_Weapon"],
    "AcknowledgmentSound": ["Yes", "No", "Thanks", "sorry"],
    "AlertSound": ["Look_Out", "Run", "Wait_for_me", "Weld_the_doors", "Hole_up", "Follow_me"],
    "DirectionSound": ["Get_to_the_trader", "Go_upstairs", "Head_downstairs", "Get_inside", "Go_outside"],
    "InsultSound": ["Insult_Specimens", "Insult_players"],
    "AutomaticSound": ["Auto_Welding", "Auto_Unwelding", "Auto_Reloading", "Auto_Out_of_Ammo", "Auto_Drop_Cash",
                       "Auto_Healing", "Auto_Dying", "BloatPuking", "PatriarchInvisible", "PatriarchChainGun",
                       "PatriarchRockets", "GrabbedByClot", "SpottedFleshpound", "SpottedGorefast", "SpottedScrake",
                       "SpottedSiren", "SirenAfterScream", "StalkerUncloaks", "SpottedCrawler", "KilledStalkerMelee",
                       "EnemyBurnedToDeath", "SwitchToDBShotgun", "SwitchToDualHC", "SwitchToLAW", "SwitchToAxe"],
    "DeathSounds": "Death", "PainSounds": "Pain", "BreathingSound": "Pain",
}


def is_multi_set(u, slots):
    """Does this voicepack hold several voices (voice groups)? Sub-packages are voice sets only when a slot
    lives in more than one of them, or their groups carry a prefix (Aru_Help). Otherwise they are just
    categories (Alerts, Directions ...) feeding one SoundGroup - the game's own layout."""
    tmpl = {x.lower() for x in GROUPS}
    canon_of = lambda g: slots.get(g) or stem_group(g + "_1") or g
    seen, by_outer = set(), {}
    for g in u["groups"]:
        o = u["outer"].get(g) or ""
        if o:
            by_outer.setdefault(o, []).append(g)
    for items in by_outer.values():
        pref = [g for g in items if g.lower() not in tmpl and (re.match(r"^([^_]+)_(.+)$", g) or [0, 0, ""])[2].lower() in tmpl]
        if len(pref) >= 2 and len(pref) * 2 >= len(items):          # a set named by a prefix, not one stray group
            return True
        mine = {canon_of(g) for g in items}
        if mine & seen:
            return True
        seen |= mine
    return False


def _ci(v):
    out = bytearray(); b0 = v & 0x3F; v >>= 6
    if v:
        b0 |= 0x40
    out.append(b0)
    while v:
        x = v & 0x7F; v >>= 7
        if v:
            x |= 0x80
        out.append(x)
    return bytes(out)


_SLOTS_IN = {}      # path of a .u -> (its stamp, {sound package: {group object: template group}})


def slot_map(kf_dir, uax_name):
    """{group object name in the .uax: template group name}, read from the installed mod(s) whose
    voice pack / sound group classes use that .uax (any System\\*.u but Killing Floor's own). Empty if none found."""
    import kf_gamedata
    pkg = os.path.splitext(uax_name)[0].lower()
    found = {}
    if not os.path.isdir(os.path.join(kf_dir, "System")):
        return found
    for path in kf_gamedata.custom_packages(kf_dir).values():
        for obj, slot in _slots_in(path).get(pkg, {}).items():
            # mods can disagree (one was compiled with a mix-up): the slot the group is named after wins
            if obj not in found or found[obj] != slot and obj.lower().endswith(slot.lower()) and not obj.lower().endswith(found[obj].lower()):
                found[obj] = slot
    return found


def _tag_run(b, p, names, none):
    """Tags from p up to 'None': [(name, array index, value object ref)], or None if not a real tag run."""
    out, r = [], _Reader(b, p)
    for _ in range(400):
        n = r.ci()
        if n == none:
            return out
        if not 0 <= n < len(names):
            return None
        info = r.u8(); t = info & 0xF; si = (info >> 4) & 7
        if t == 0:
            return None
        if t == 10:
            r.ci()
        size = {0: 1, 1: 2, 2: 4, 3: 12, 4: 16}.get(si)
        if si == 5: size = r.u8()
        elif si == 6: size = struct.unpack_from("<H", b, r.p)[0]; r.p += 2
        elif si == 7: size = r.i32()
        if t == 3:
            size = 0
        if size is None or size > 4096:
            return None
        idx = 0
        if info & 0x80 and t != 3:
            idx = r.u8()
        start = r.p
        vals = []
        if t == 5:
            vals = [_Reader(b, start).ci()]
        elif t == 9:                                     # dynamic array (DeathSounds, PainSounds)
            rr = _Reader(b, start)
            cnt = rr.ci()
            if 0 <= cnt <= 64:
                vals = [rr.ci() for _ in range(cnt)]
        out.append((names[n], idx, vals))
        r.p = start + size
        if r.p > len(b):
            return None
    return None


def _slot_tags(d, names, imps, exps):
    """[(voice slot, object ref)] from the bytes of one class: its default values are one unbroken run of tags. A run can
    also seem to start in the middle of other data and misread what follows, so the one with the most real slots is it."""
    if "None" not in names:
        return []
    none, best, at = names.index("None"), [], -9
    firsts = {_ci(names.index(p))[0] for p in SLOTS if p in names}

    def sound(ref):
        row = exps[ref - 1] if 0 < ref <= len(exps) else imps[-ref - 1] if 0 < -ref <= len(imps) else None
        return ref == 0 or bool(row) and row[0] in ("SoundGroup", "Sound")
    for p in range(len(d)):
        if d[p] not in firsts:
            continue
        try:
            tags = _tag_run(d, p, names, none)
        except (IndexError, struct.error):
            continue
        if not tags or tags[0][0] not in SLOTS:
            continue
        got = []
        for name, idx, vals in tags:
            slots = SLOTS.get(name)
            slot = slots if isinstance(slots, str) else slots[idx] if slots and idx < len(slots) else None
            if slot and vals and all(sound(v) for v in vals) and (len(vals) == 1 or isinstance(slots, str)):      # only Death / Pain are lists
                got += [(slot, v) for v in vals]
        # (the second byte of a two-byte name number reads as another name with the same values: that is not a new start)
        if len(got) > len(best) or len(got) == len(best) and not (p == at + 1 and d[at] & 0x40):
            best, at = got, p
    return best


def class_slots(b, names, imps, exps, cls):
    """{voice slot: export number (0 = set to None, negative = in another package)} from one class of a parsed package."""
    row = next((e for e in exps if e[0] == "Class" and e[1].lower() == cls.lower()), None)
    out = {}
    for slot, ref in _slot_tags(b[row[3]:row[3] + row[2]], names, imps, exps) if row else ():
        if not out.get(slot):
            out[slot] = ref
    return out


def group_members(b, names, exps, ref):
    """Export numbers of the sounds in a SoundGroup (or the Sound itself)."""
    if ref <= 0:
        return []
    row = exps[ref - 1]
    if row[0] == "Sound":
        return [ref]
    d = b[row[3]:row[3] + row[2]]
    r = _Reader(d, _skip_props(d, 0, names))
    refs = [r.ci() for _ in range(r.ci())]
    return [x for x in refs if x > 0 and exps[x - 1][0] == "Sound"]


def wav_at(b, names, row):
    return _wav_of(b[row[3]:row[3] + row[2]], names)


def _slots_in(path):
    """What one compiled package says about every sound package it uses (read once per version of the file)."""
    st = os.stat(path)
    stamp = (st.st_mtime_ns, st.st_size)
    if _SLOTS_IN.get(path, (None,))[0] == stamp:
        return _SLOTS_IN[path][1]
    found = {}
    try:
        names, imps, exps = _tables(path)
    except Exception:  # noqa: BLE001
        names = []                                       # a package that can't be read says nothing
    if any(p in names for p in SLOTS):
        with open(path, "rb") as fh:
            whole = fh.read()
        # only the classes: their default values name the sounds, and a .u with its own mesh and textures is megabytes of other data
        parts = [whole[e[3]:e[3] + e[2]] for e in exps if e[0] == "Class" and e[2] > 0]

        def top(i):
            while imps[i][1] < 0:
                i = -imps[i][1] - 1
            return imps[i][2]

        for b in parts:
            for slot, ref in _slot_tags(b, names, imps, exps):
                if ref < 0:
                    found.setdefault(top(-ref - 1).lower(), {}).setdefault(imps[-ref - 1][2], slot)
    _SLOTS_IN[path] = (stamp, found)
    return found

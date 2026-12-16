#!/usr/bin/env python3
"""
kf_charmod.py - Killing Floor 1 character mod helper (by Claude for NedurFrog)

Automates workflow steps 3-6:
  voice     Build KF_<Name>Voice.uax straight from a folder of .wav files.
            Every SoundGroup (Yes, No, Thanks, ...) is filled automatically from
            files named <Group>_<N>.wav. No UnrealEd needed.
  scaffold  Copy Template\\CharacterMod + CharacterModSP into the KF folder as
            <Name>Mod / <Name>ModSP and replace every "Character" with <Name>.
  compile   Add EditPackages to KillingFloor.ini, delete the old .u files,
            run UCC make, then put the ini back the way it was.
  all       voice + scaffold + compile in one go.

Examples (run from a command prompt):
  python kf_charmod.py all Perlica
  python kf_charmod.py voice Perlica --sounds "E:\\Work\\3D\\KFModding\\KF_Perlica\\Sounds"
  python kf_charmod.py voice Perlica --dry-run          (report only, writes nothing)
  python kf_charmod.py scaffold Perlica --female --species-parent CivilianSpecies ^
         --body-shader Perlica_Body01_Shader --face-shader Perlica_Body02_Shader --bio bio.txt
  python kf_charmod.py compile Perlica

Needs Python 3.8+ (no extra packages).
"""

import argparse
import difflib
import os
import threading
import re
import shutil
import struct
import subprocess
import sys
import uuid

# ----------------------------------------------------------------------------
# Paths - edit these if your folders move
# ----------------------------------------------------------------------------
KF_DIR = ""                                        # found at start-up (Steam), or chosen by the user
MODDING_DIR = os.path.expanduser("~")             # only where file dialogs start; nothing is read from it
TEMPLATE_DIR = os.path.join(MODDING_DIR, "Template")
# Default sounds folder when --sounds is not given ({name} = character name)
DEFAULT_SOUNDS = os.path.join(MODDING_DIR, "KF_{name}", "Sounds")
# Command used to compile, run from KF_DIR\System
UCC_COMMAND = ["UCC.exe", "make"]



class Cancelled(Exception):
    """The person pressed Cancel in the Saving... box."""


_cancel = threading.Event()
_proc = [None]


def reset_cancel():
    _cancel.clear()


def request_cancel():
    _cancel.set()
    p = _proc[0]
    if p is not None:
        try:
            p.kill()                     # a running UCC is stopped
        except OSError:
            pass


def check_cancel():
    if _cancel.is_set():
        raise Cancelled("cancelled")


def run_ucc(cmd, cwd):
    """Run UCC and return its output; Cancel kills it."""
    check_cancel()
    proc = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    _proc[0] = proc
    try:
        out, _ = proc.communicate()
    finally:
        _proc[0] = None
    check_cancel()
    return out.decode("latin-1", "replace")


def purge_steam_appid():
    """UCC leaves a steam_appid.txt in System; with it the game can't join online servers."""
    try:
        p = os.path.join(KF_DIR, "System", "steam_appid.txt")
        if os.path.isfile(p):
            os.chmod(p, 0o666)
            os.remove(p)
    except OSError:
        pass


NO_UCC = "UCC.exe was not found"          # the UI looks for this in the log to show its "install the SDK" box


def ucc_command(system):
    """Full path to UCC (Windows doesn't search the working folder)."""
    exe = UCC_COMMAND[0]
    full = exe if os.path.isabs(exe) else os.path.abspath(os.path.join(system, exe))
    if not os.path.exists(full):
        sys.exit("  %s in %s.\n  Compiling needs the Killing Floor SDK (free on Steam, under Tools): "
                 "install it, then try again." % (NO_UCC, system))
    return [full] + UCC_COMMAND[1:]


# Stock EditPackages - never touched by the compile step
STOCK_PACKAGES = {p.lower() for p in (
    "Core Engine Fire Editor UnrealEd IpDrv UWeb GamePlay UnrealGame XGame "
    "XInterface XAdmin XWebAdmin GUI2K4 xVoting UTV2004c UTV2004s ROEffects "
    "ROEngine ROInterface Old2k4 KFMod KFChar KFGui GoodKarma KFMutators "
    "KFStoryGame KFStoryUI SideShowScript FrightScript").split()}

# ----------------------------------------------------------------------------
# Sound groups (same 48 as Template\Sounds\KF_TemplateVoice.uax)
# ----------------------------------------------------------------------------
GROUPS = [
    "Auto_Drop_Cash", "Auto_Dying", "Auto_Healing", "Auto_Out_of_Ammo",
    "Auto_Reloading", "Auto_Unwelding", "Auto_Welding", "BloatPuking",
    "Drop_Weapon", "EnemyBurnedToDeath", "Follow_me", "Get_inside",
    "Get_to_the_trader", "Go_outside", "Go_upstairs", "GrabbedByClot",
    "Head_downstairs", "Help", "Hole_up", "Insult_players", "Insult_Specimens",
    "KilledStalkerMelee", "Look_Out", "MEDIC", "Need_money", "No",
    "PatriarchChainGun", "PatriarchInvisible", "PatriarchRockets", "Run",
    "SirenAfterScream", "sorry", "SpottedCrawler", "SpottedFleshpound",
    "SpottedGorefast", "SpottedScrake", "SpottedSiren", "StalkerUncloaks",
    "SwitchToAxe", "SwitchToDBShotgun", "SwitchToDualHC", "SwitchToLAW",
    "Thanks", "Wait_for_me", "Weld_the_doors", "Yes", "Pain", "Death",
]

AUDIO_EXTS = (".mp3", ".ogg", ".flac", ".m4a", ".aac", ".wma", ".aif", ".aiff", ".opus")

# Other spellings of a group's file prefix (all matching is case-insensitive)
ALIASES = {
    "weld_the_door": "Weld_the_doors",
    "weld_doors": "Weld_the_doors",
    "weld_door": "Weld_the_doors",
    "weld_the_doors": "Weld_the_doors",
    "insult_player": "Insult_players",
    "insult_specimen": "Insult_Specimens",
    "out_of_ammo": "Auto_Out_of_Ammo",
    "dying": "Auto_Dying",
}

# ----------------------------------------------------------------------------
# Unreal Engine 2 package writer (KF1: version 128, licensee 29)
# ----------------------------------------------------------------------------
PKG_TAG = 0x9E2A83C1
PKG_VERSION = 128
PKG_LICENSEE = 29
NAME_FLAGS_OBJ = 0x00070010
NAME_FLAGS_CORE = 0x04070010
NAME_FLAGS_SPECIAL = 0x04070410
OBJ_FLAGS = 0x000F0004   # Public | Standalone | LoadForClient/Server/Edit


def compact(v):
    """FCompactIndex encoding."""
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


def build_uax(sounds, groups, outers=None, sound_outers=None):
    """sounds: list of (object_name, wav_bytes)
    groups: list of (group_name, [object_name, ...])
    outers: optional {group_name: sub-package name} - groups that live in a package inside the .uax
            (character packs reference e.g. KF_PackVoice.Character.X_MEDIC)
    sound_outers: optional {object_name: sub-package name} - the sounds themselves sit in the package of their group
    Returns the .uax file bytes."""
    outers = {g: o for g, o in (outers or {}).items() if o}
    sound_outers = {s: o for s, o in (sound_outers or {}).items() if o}
    subpkgs = list(dict.fromkeys(list(outers.values()) + list(sound_outers.values())))
    names, name_index = [], {}

    def nm(s, flags=NAME_FLAGS_OBJ):
        k = s.lower()                  # Unreal names are case-insensitive
        if k not in name_index:
            name_index[k] = len(names)
            names.append((s, flags))
        return name_index[k]

    nm("None", NAME_FLAGS_SPECIAL)
    if sounds:
        nm("WAV")
    for s in ("Core", "Engine", "SoundGroup"):
        nm(s, NAME_FLAGS_CORE)
    if sounds:
        nm("Sound", NAME_FLAGS_CORE)
    nm("Package", NAME_FLAGS_SPECIAL)
    nm("Class", NAME_FLAGS_SPECIAL)

    imports = [("Core", "Package", 0, "Engine")]          # -1
    if sounds:
        imports.append(("Core", "Class", -1, "Sound"))       # -2
    imports.append(("Core", "Class", -1, "SoundGroup"))
    cls_sound = -2 if sounds else None
    cls_group = -len(imports)
    cls_package = None
    if subpkgs:
        imports.append(("Core", "Package", 0, "Core"))
        imports.append(("Core", "Class", -len(imports), "Package"))
        cls_package = -len(imports)

    export_index = {}
    exports = []  # (class_ref, name, kind, payload, outer export index)
    pkg_index = {}
    for p in subpkgs:
        exports.append((cls_package, p, "pkg", None, 0))
        pkg_index[p] = len(exports)
    for obj, data in sounds:
        exports.append((cls_sound, obj, "snd", data, pkg_index.get(sound_outers.get(obj), 0)))
        export_index[obj.lower()] = len(exports)       # 1-based reference
    for g, members in groups:
        exports.append((cls_group, g, "grp", members, pkg_index.get(outers.get(g), 0)))
    for _, n, _, _, _ in exports:
        nm(n)

    out = bytearray(64)
    name_off = len(out)
    for s, flags in names:
        raw = s.encode("latin-1") + b"\0"
        out += compact(len(raw)) + raw + struct.pack("<I", flags)

    serial = []
    for cls, n, kind, payload, _ in exports:
        start = len(out)
        if kind == "pkg":
            body = bytearray(compact(0))                    # a package: no properties
        elif kind == "snd":
            body = bytearray(compact(0))                    # properties: None
            body += compact(name_index["wav"])               # FileType
            body += struct.pack("<f", 1.0)                   # Likelihood
            head_len = len(body) + 4 + len(compact(len(payload)))
            end_pos = start + head_len + len(payload)
            body += struct.pack("<i", end_pos)               # lazy array skip
            body += compact(len(payload)) + payload
        else:
            body = bytearray(compact(0)) + compact(len(payload))
            for m in payload:
                body += compact(export_index[m.lower()])
        out += body
        serial.append((start, len(body)))

    import_off = len(out)
    for cpkg, ccls, outer, n in imports:
        out += compact(name_index[cpkg.lower()]) + compact(name_index[ccls.lower()])
        out += struct.pack("<i", outer) + compact(name_index[n.lower()])

    export_off = len(out)
    for (cls, n, _, _, outer), (off, size) in zip(exports, serial):
        out += compact(cls) + compact(0) + struct.pack("<i", outer)
        out += compact(name_index[n.lower()]) + struct.pack("<I", OBJ_FLAGS)
        out += compact(size) + (compact(off) if size else b"")

    header = struct.pack("<IHHI", PKG_TAG + 1, PKG_VERSION, PKG_LICENSEE, 1)
    header += struct.pack("<6i", len(names), name_off, len(exports), export_off,
                          len(imports), import_off)
    header += uuid.uuid4().bytes + struct.pack("<iii", 1, len(exports), len(names))
    assert len(header) == 64
    out[0:64] = header
    return bytes(out)


# ----------------------------------------------------------------------------
# Step 3+4: voice package
# ----------------------------------------------------------------------------
# Required format for every sound. Files that differ are NOT imported.
REQUIRED_CHANNELS = 1        # mono
REQUIRED_RATE = 22050        # Hz
REQUIRED_BITS = 8            # 8-bit PCM (always unsigned in WAV)


def wav_problems(data):
    """Return a list of reasons the file doesn't match the required format."""
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return ["not a real WAV file"]
    pos = 12
    fmt = None
    has_data = False
    while pos + 8 <= len(data):
        cid, size = data[pos:pos + 4], struct.unpack_from("<I", data, pos + 4)[0]
        if cid == b"fmt " and size >= 16:
            fmt = struct.unpack_from("<HHIIHH", data, pos + 8)
        elif cid == b"data":
            has_data = size > 0
        pos += 8 + size + (size & 1)
    if fmt is None:
        return ["no format info (broken WAV)"]
    tag, ch, rate, _, _, bits = fmt
    if tag == 0xFFFE and len(data) > 0:          # WAVE_FORMAT_EXTENSIBLE
        tag = "extensible"
    out = []
    if tag != 1:
        out.append("encoding is not plain PCM (%s)" % ({3: "32-bit float", 2: "ADPCM",
                   6: "A-law", 7: "mu-law", 85: "MP3"}.get(tag, "format %s" % tag)))
    if bits != REQUIRED_BITS:
        out.append("%d-bit (needs %d-bit unsigned)" % (bits, REQUIRED_BITS))
    if ch != REQUIRED_CHANNELS:
        out.append("%s (needs mono)" % ("stereo" if ch == 2 else "%d channels" % ch))
    if rate != REQUIRED_RATE:
        out.append("%d Hz (needs %d Hz)" % (rate, REQUIRED_RATE))
    if not has_data:
        out.append("no audio data")
    return out


def load_overrides(path, group_lookup):
    """voice_map.txt lines:  Group = item, item   or   Group += item
    item = a sound name (Yes_3) or @OtherGroup"""
    rules = []
    if not os.path.isfile(path):
        return rules
    for ln, line in enumerate(open(path, encoding="utf-8-sig"), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        m = re.match(r"(\w+)\s*(\+?=)\s*(.*)$", line)
        if not m or m.group(1).lower() not in group_lookup:
            print("  ! voice_map.txt line %d ignored: %s" % (ln, line))
            continue
        items = [i.strip() for i in m.group(3).split(",") if i.strip()]
        rules.append((group_lookup[m.group(1).lower()], m.group(2) == "+=", items))
    return rules


def cmd_voice(a):
    name = a.name
    sounds_dir = a.sounds or DEFAULT_SOUNDS.format(name=name)
    if not os.path.isdir(sounds_dir):
        sys.exit("Sounds folder not found: " + sounds_dir)

    group_lookup = {g.lower(): g for g in GROUPS}
    group_lookup.update({k.lower(): v for k, v in ALIASES.items()})
    members = {g: [] for g in GROUPS}
    sounds, used = [], set()

    def num_key(f):
        m = re.match(r"(.*?)[ _-]?(\d+)$", os.path.splitext(f)[0])
        return (m.group(1).lower(), int(m.group(2))) if m else (f.lower(), 0)

    group_names = list(group_lookup)
    skipped = []   # (file, reason) - files in the folder that were NOT imported
    for f in sorted(os.listdir(sounds_dir), key=num_key):
        full = os.path.join(sounds_dir, f)
        if os.path.isdir(full) or f.lower() == "voice_map.txt":
            continue
        stem, ext = os.path.splitext(f)
        if ext.lower() != ".wav":
            if ext.lower() in AUDIO_EXTS:
                skipped.append((f, "not a .wav file - convert it to WAV"))
            continue
        m = re.match(r"(.*?)[ _-]?(\d+)$", stem)
        prefix = (m.group(1) if m else stem).replace(" ", "_").replace("-", "_")
        group = group_lookup.get(prefix.lower())
        if group is None:
            close = difflib.get_close_matches(prefix.lower(), group_names, n=1, cutoff=0.6)
            hint = (" - did you mean %s?" % group_lookup[close[0]]) if close else ""
            skipped.append((f, "name matches no sound group" + hint))
            continue
        if not m:
            skipped.append((f, "no number at the end (should be like %s_1.wav)" % group))
            continue
        if not re.match(r"^[A-Za-z0-9_]+$", stem):
            skipped.append((f, "name has spaces or special characters (use only letters, digits, _)"))
            continue
        data = open(full, "rb").read()
        obj = stem                                          # any WAV goes in as it is
        if obj.lower() in used:
            skipped.append((f, "duplicate name (same as another file, ignoring upper/lower case)"))
            continue
        used.add(obj.lower())
        sounds.append((obj, data))
        members[group].append(obj)

    sound_names = {s.lower(): s for s, _ in sounds}

    # voice_map.txt overrides
    for group, append, items in load_overrides(os.path.join(sounds_dir, "voice_map.txt"), group_lookup):
        new = []
        for it in items:
            if it.startswith("@"):
                src = group_lookup.get(it[1:].lower())
                if src:
                    new += members[src]
                else:
                    print("  ! voice_map.txt: unknown group " + it)
            elif it.lower() in sound_names:
                new.append(sound_names[it.lower()])
            else:
                print("  ! voice_map.txt: unknown sound " + it)
        members[group] = (members[group] if append else []) + new

    # report
    print("\nVoice package for %s  (from %s)\n" % (name, sounds_dir))
    for g in GROUPS:
        n = len(members[g])
        tag = "  ** EMPTY" if not n else ""
        print("  %-20s %3d%s" % (g, n, tag))
    empty = [g for g in GROUPS if not members[g]]
    print("\n  %d sounds, %d groups filled, %d empty" % (
        len(sounds), len(GROUPS) - len(empty), len(empty)))
    if empty:
        print("\n  ! EMPTY sound groups (silent in game) - add .wav files or a voice_map.txt line:")
        for g in empty:
            print("      " + g)
    print_skipped(skipped)

    if a.dry_run:
        print("\n(dry run - nothing written)")
        return empty, skipped
    out = a.out or os.path.join(KF_DIR, "Sounds", "KF_%sVoice.uax" % name)
    data = build_uax(sounds, [(g, members[g]) for g in GROUPS])
    if os.path.exists(out):
        shutil.copy2(out, out + ".bak")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "wb") as fh:
        fh.write(data)
    print("\n  Wrote %s (%d bytes)" % (out, len(data)))
    return empty, skipped


# ----------------------------------------------------------------------------
# Step 5: scaffold the script packages
# ----------------------------------------------------------------------------
def ucstr(s):
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("\r", "").replace("\n", " ")


def customize(text, a):
    name = a.name
    if a.species_parent:
        text = re.sub(r"(class\s+\w+Species\s+extends\s+)\w+", r"\g<1>" + a.species_parent, text)
    if a.female and "FemaleVoice" not in text:
        text = re.sub(r'([ \t]*)MaleVoice=(".*?")(\r?\n)', r'\g<0>\1FemaleVoice=\2\3', text)
        text = re.sub(r'([ \t]*)MaleSoundGroup=(".*?")(\r?\n)', r'\g<0>\1FemaleSoundGroup=\2\3', text)
    if a.body_shader:
        text = re.sub(r"(BodySkinName\s*=\s*string\(Shader')[\w.]+('\))",
                      r"\g<1>%s_T.%s\2" % (name, a.body_shader), text)
    if a.face_shader:
        text = re.sub(r"(FaceSkinName\s*=\s*string\(Shader')[\w.]+('\))",
                      r"\g<1>%s_T.%s\2" % (name, a.face_shader), text)
    if a.bio:
        bio = open(a.bio, encoding="utf-8-sig").read().strip()
        try:
            bio.encode("latin-1")
        except UnicodeEncodeError:
            print("  ! bio has characters KF can't show; they were replaced with '?'")
            bio = bio.encode("latin-1", "replace").decode("latin-1")
        text = re.sub(r'(PRE\.TextName\s*=\s*)".*?";', lambda m: m.group(1) + '"%s";' % ucstr(bio), text)
    return text


def cmd_scaffold(a):
    name = a.name
    for src_pkg, dst_pkg in (("CharacterMod", name + "Mod"), ("CharacterModSP", name + "ModSP")):
        src = os.path.join(TEMPLATE_DIR, src_pkg)
        dst = os.path.join(KF_DIR, dst_pkg)
        if os.path.exists(dst) and not a.force:
            print("  %s already exists - skipped (use --force to rebuild it; old one is backed up)" % dst)
            continue
        if os.path.exists(dst):
            bak = dst + "_bak"
            if os.path.exists(bak):
                shutil.rmtree(bak)
            shutil.move(dst, bak)
            print("  Backed up old %s to %s" % (dst_pkg, bak))
        for root, _, files in os.walk(src):
            rel = os.path.relpath(root, src)
            out_dir = os.path.join(dst, rel.replace("Character", name))
            os.makedirs(out_dir, exist_ok=True)
            for f in files:
                raw = open(os.path.join(root, f), "rb").read()
                out_name = f.replace("Character", name)
                if f.lower().endswith((".uc", ".txt", ".ini", ".int")):
                    text = raw.decode("latin-1").replace("Character", name)
                    raw = customize(text, a).encode("latin-1")
                with open(os.path.join(out_dir, out_name), "wb") as fh:
                    fh.write(raw)
                print("  %s\\%s" % (dst_pkg, os.path.join(rel, out_name).lstrip(".\\")))


# ----------------------------------------------------------------------------
# Step 6: compile
# ----------------------------------------------------------------------------
def cmd_compile(a):
    name = a.name
    system = os.path.join(KF_DIR, "System")
    ini = os.path.join(system, "KillingFloor.ini")
    pkgs = [name + "Mod", name + "ModSP"]

    for folder, fname in (("Animations", "%s_A.ukx"), ("Textures", "%s_T.utx"), ("Sounds", "KF_%sVoice.uax")):
        p = os.path.join(KF_DIR, folder, fname % name)
        if not os.path.exists(p):
            print("  ! Missing %s - compile will probably fail" % p)
    for p in pkgs:
        if not os.path.isdir(os.path.join(KF_DIR, p, "Classes")):
            sys.exit("  %s\\Classes not found - run scaffold first" % p)

    raw = open(ini, "rb").read()
    # KF may save its ini as UTF-16 (with BOM) - keep whatever encoding it uses
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        enc = "utf-16"
    elif raw[:3] == b"\xef\xbb\xbf":
        enc = "utf-8-sig"
    else:
        enc = "latin-1"
    text = raw.decode(enc)
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(nl)
    try:
        sec = next(i for i, l in enumerate(lines) if l.strip().lower() == "[editor.editorengine]")
    except StopIteration:
        sys.exit("  [Editor.EditorEngine] not found in " + ini)
    last = sec
    present = set()
    for i in range(sec + 1, len(lines)):
        if lines[i].startswith("["):
            break
        if lines[i].lower().startswith("editpackages="):
            last = i
            present.add(lines[i].split("=", 1)[1].strip().lower())
    to_add = [p for p in pkgs if p.lower() not in present]
    new_lines = lines[:last + 1] + ["EditPackages=" + p for p in to_add] + lines[last + 1:]
    # Leftover entries from old mods (no .u and no source) would stop UCC before
    # it reaches ours, so leave them out for this run only.
    kept = []
    for l in new_lines:
        if l.lower().startswith("editpackages="):
            p = l.split("=", 1)[1].strip()
            if (p.lower() not in (x.lower() for x in pkgs)
                    and p.lower() not in STOCK_PACKAGES
                    and not os.path.exists(os.path.join(system, p + ".u"))
                    and not os.path.isdir(os.path.join(KF_DIR, p, "Classes"))):
                print("  (skipping stale EditPackages=%s for this compile)" % p)
                continue
        kept.append(l)
    new_lines = kept
    shutil.copy2(ini, ini + ".charmod_bak")
    with open(ini, "wb") as fh:
        fh.write(nl.join(new_lines).encode(enc))

    for p in pkgs:
        u = os.path.join(system, p + ".u")
        if os.path.exists(u):
            os.remove(u)                 # ucc make skips packages whose .u exists
    try:
        print("  Running %s in %s ...\n" % (" ".join(UCC_COMMAND), system))
        proc = subprocess.run(ucc_command(system), cwd=system, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        out = proc.stdout.decode("latin-1", "replace")
        print(out)
    finally:
        if not a.keep_ini:
            with open(ini, "wb") as fh:
                fh.write(raw)            # put the ini back exactly as it was
    ok = True
    for p in pkgs:
        u = os.path.join(system, p + ".u")
        if os.path.exists(u):
            print("  OK  %s (%d bytes)" % (u, os.path.getsize(u)))
        else:
            ok = False
            print("  FAILED  %s was not created - see errors above / System\\UCC.log" % u)
    if not ok:
        sys.exit(1)


def print_skipped(skipped):
    if not skipped:
        return
    print("\n  ! %d file(s) in the Sounds folder were NOT imported:" % len(skipped))
    w = max(len(f) for f, _ in skipped)
    for f, why in skipped:
        print("      %-*s  %s" % (w, f, why))


def cmd_all(a):
    empty, skipped = cmd_voice(a)
    if not a.dry_run:
        print("\n--- scaffold ---")
        cmd_scaffold(a)
        print("\n--- compile ---")
        try:
            cmd_compile(a)
        finally:
            remind(empty, skipped)


def remind(empty, skipped):
    print("\n==================================================")
    if skipped:
        print(" Reminder - these files were NOT imported:")
        for f, why in skipped:
            print("   %s  (%s)" % (f, why))
    if empty:
        print(" Reminder - these sound groups are EMPTY:")
        for g in empty:
            print("   " + g)
    elif not skipped:
        print(" All 48 sound groups have sounds, all files imported.")
    print("==================================================")


def main():
    ap = argparse.ArgumentParser(description="KF1 character mod helper")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("name", help="Character name, e.g. Perlica")

    def voice_args(p):
        p.add_argument("--sounds", help="Folder of .wav files (default: KFModding\\KF_<Name>\\Sounds)")
        p.add_argument("--out", help="Output .uax (default: KF\\Sounds\\KF_<Name>Voice.uax)")
        p.add_argument("--dry-run", action="store_true", help="Only print the report")

    def scaffold_args(p):
        p.add_argument("--force", action="store_true", help="Rebuild packages that already exist")
        p.add_argument("--species-parent", help="e.g. CivilianSpecies (template: PoliceSpecies)")
        p.add_argument("--female", action="store_true", help="Add FemaleVoice/FemaleSoundGroup lines")
        p.add_argument("--body-shader", help="e.g. Perlica_Body01_Shader")
        p.add_argument("--face-shader", help="e.g. Perlica_Body02_Shader")
        p.add_argument("--bio", help="Text file with the character description")

    def compile_args(p):
        p.add_argument("--keep-ini", action="store_true", help="Leave the EditPackages lines in the ini")

    p = sub.add_parser("voice", help="Build the voice .uax");             common(p); voice_args(p)
    p = sub.add_parser("scaffold", help="Create <Name>Mod / <Name>ModSP"); common(p); scaffold_args(p)
    p = sub.add_parser("compile", help="UCC make both packages");          common(p); compile_args(p)
    p = sub.add_parser("all", help="voice + scaffold + compile")
    common(p); voice_args(p); scaffold_args(p); compile_args(p)

    a = ap.parse_args()
    if not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", a.name):
        sys.exit("Name must be letters/digits/underscore and start with a letter")
    {"voice": cmd_voice, "scaffold": cmd_scaffold, "compile": cmd_compile, "all": cmd_all}[a.cmd](a)


if __name__ == "__main__":
    main()

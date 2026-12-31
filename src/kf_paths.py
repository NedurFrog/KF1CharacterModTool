"""
kf_paths.py - where things are, for both the .py scripts and the packaged .exe.

  BASE      read-only files shipped with the tool (web UI, bundled Template, animation)
  APP_DIR   folder of the .exe / scripts (crash log goes here)
  settings  %APPDATA%\\KF1CharacterModTool\\settings.json  (remembers the KF folder)
"""
import json
import os
import re
import sys

FROZEN = getattr(sys, "frozen", False)
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))          # the folder above src
BASE = getattr(sys, "_MEIPASS", _ROOT)
APP_DIR = os.path.dirname(sys.executable) if FROZEN else _ROOT
ASSETS = os.path.join(BASE, "assets")
WEB = os.path.join(BASE, "web")
# vanilla .upl files that can not be used in the game: never read, listed or offered anywhere
UNUSABLE_UPL = {"harchier_spebbington.upl"}
SETTINGS = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "KF1CharacterModTool", "settings.json")


def _migrate_old_settings():
    """The app used to be called KFCharacterTool: its saved settings and projects are copied over once."""
    import shutil
    old = os.path.join(os.path.dirname(os.path.dirname(SETTINGS)), "KFCharacterTool")
    new = os.path.dirname(SETTINGS)
    try:
        if os.path.isdir(old) and not os.path.exists(SETTINGS):
            os.makedirs(new, exist_ok=True)
            for name in ("settings.json", "projects"):
                src = os.path.join(old, name)
                dst = os.path.join(new, name)
                if os.path.isfile(src):
                    shutil.copy2(src, dst)
                elif os.path.isdir(src) and not os.path.exists(dst):
                    shutil.copytree(src, dst)
    except OSError:
        pass


_migrate_old_settings()


def load_settings():
    try:
        with open(SETTINGS, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def save_settings(d):
    os.makedirs(os.path.dirname(SETTINGS), exist_ok=True)
    with open(SETTINGS, "w", encoding="utf-8") as fh:
        json.dump(d, fh, indent=2)


def is_kf_dir(path):
    """A Killing Floor install has System\\KillingFloor.exe (UCC.exe sits next to it)."""
    if not path:
        return False
    sysdir = os.path.join(path, "System")
    return os.path.isfile(os.path.join(sysdir, "KillingFloor.exe")) or os.path.isfile(os.path.join(sysdir, "UCC.exe"))


PROJECTS = os.path.join(os.path.dirname(SETTINGS), "projects")


def save_project(job):
    os.makedirs(PROJECTS, exist_ok=True)
    with open(os.path.join(PROJECTS, job["name"] + ".json"), "w", encoding="utf-8") as fh:
        json.dump(job, fh, indent=2)


def load_project(name):
    try:
        with open(os.path.join(PROJECTS, name + ".json"), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


TEX_SOURCES = os.path.join(os.path.dirname(SETTINGS), "tex_sources.json")


def _load_sources():
    try:
        with open(TEX_SOURCES, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def remember_source(ref, path):
    """The picture file a texture of a package was made from: {"Pkg.Group.Name" (lower case): path}. Kept only on this
    computer, so Reimport can write the file's current look into the .utx again."""
    try:
        if not ref or not path or not os.path.isfile(path):
            return
        d = _load_sources()
        key = ref.lower()
        if d.get(key) == path:
            return
        d[key] = path
        os.makedirs(os.path.dirname(TEX_SOURCES), exist_ok=True)
        with open(TEX_SOURCES, "w", encoding="utf-8") as fh:
            json.dump(d, fh, indent=1)
    except OSError:
        pass


def rename_sources(old_pkg, new_pkg):
    """A texture package got another name: its textures keep the picture files they were made from."""
    d, old = _load_sources(), old_pkg.lower() + "."
    new = {(new_pkg.lower() + "." + k[len(old):] if k.startswith(old) else k): v for k, v in d.items()}
    if new != d:
        d.clear()
        d.update(new)
        try:
            with open(TEX_SOURCES, "w", encoding="utf-8") as fh:
                json.dump(d, fh, indent=1)
        except OSError:
            pass


def move_sources(moved):
    """Textures went to other groups: {old path (lower case): new path}."""
    d = _load_sources()
    new = {moved.get(k, k).lower(): v for k, v in d.items()}
    if new != d:
        d.clear()
        d.update(new)
        try:
            with open(TEX_SOURCES, "w", encoding="utf-8") as fh:
                json.dump(d, fh, indent=1)
        except OSError:
            pass


VOICE_SOURCES = os.path.join(os.path.dirname(SETTINGS), "voice_sources.json")


def voice_sources(uax):
    """{sound name (lower case): the .wav it was imported from} of a voicepack. Kept only on this computer, for Reimport."""
    try:
        with open(VOICE_SOURCES, encoding="utf-8") as fh:
            return json.load(fh).get(os.path.basename(uax).lower()) or {}
    except (OSError, ValueError, AttributeError):
        return {}


def remember_voice_sources(uax, found):
    """A voicepack was saved: `found` takes the place of what was known about it."""
    try:
        with open(VOICE_SOURCES, encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        d = {}
    key, was = os.path.basename(uax).lower(), json.dumps(d, sort_keys=True)
    d.pop(key, None)
    if found:
        d[key] = found
    if json.dumps(d, sort_keys=True) == was:
        return
    try:
        os.makedirs(os.path.dirname(VOICE_SOURCES), exist_ok=True)
        with open(VOICE_SOURCES, "w", encoding="utf-8") as fh:
            json.dump(d, fh, indent=1)
    except OSError:
        pass


def _sleeve_key(mesh_ref):
    parts = mesh_ref.lower().split(".")
    return parts[0] + "." + parts[-1]


def remember_sleeves(mesh_ref, official):
    """The game's own sleeves chosen for a character ("Pkg.Mesh"); None = it has a texture of its own. Nothing in the
    character's packages can hold this, only a compiled mod does."""
    s = load_settings()
    d, key = s.setdefault("sleeves", {}), _sleeve_key(mesh_ref)
    if d.get(key) != official:
        d.pop(key, None) if not official else d.update({key: official})
        save_settings(s)


def chosen_sleeves(mesh_ref):
    """What remember_sleeves kept - or the last save of a character from before it existed."""
    key = _sleeve_key(mesh_ref)
    ref = (load_settings().get("sleeves") or {}).get(key)
    if ref:
        return ref
    pkg, mesh = key.split(".")
    p = load_project(mesh) or {}
    return p.get("sleeves_ref") if not p.get("sleeves") and (p.get("ukx_pkg") or mesh + "_A").lower() == pkg else None


def remember_slots(mesh_ref, names):
    """The names a character's material slots have in its .psk. A .ukx only holds the names of the textures in them."""
    s = load_settings()
    d, key = s.setdefault("slot_names", {}), _sleeve_key(mesh_ref)
    if names and d.get(key) != list(names):
        d[key] = list(names)
        save_settings(s)


def slot_names(mesh_ref, count):
    """What remember_slots kept, or the last save of a character from before it existed; None when it doesn't fit the mesh."""
    key = _sleeve_key(mesh_ref)
    names = (load_settings().get("slot_names") or {}).get(key)
    if not names:
        pkg, mesh = key.split(".")
        p = load_project(mesh) or {}
        if (p.get("ukx_pkg") or mesh + "_A").lower() == pkg:
            names = [x.get("label") or x.get("material") for x in p.get("slots") or []]
    return names if names and len(names) == count and all(names) else None


def remember_look(mesh_ref, look):
    """The portrait / sleeves textures a character of a pack was saved with: {"portrait": "Pkg.Group.Name", ...}. The pack
    itself doesn't say which texture is whose (a compiled mod does)."""
    s = load_settings()
    d, key = s.setdefault("looks", {}), _sleeve_key(mesh_ref)
    look = {k: v for k, v in look.items() if v}
    if d.get(key, {}) != look:
        d.pop(key, None) if not look else d.update({key: look})
        save_settings(s)


def look(mesh_ref, what):
    return ((load_settings().get("looks") or {}).get(_sleeve_key(mesh_ref)) or {}).get(what)


def move_looks(moved):
    """Textures went to other groups / got other names: {old path (lower case): new path}."""
    s = load_settings()
    d = s.get("looks") or {}
    new = {m: {k: moved.get(v.lower(), v) for k, v in x.items()} for m, x in d.items()}
    if new != d:
        s["looks"] = new
        save_settings(s)


def copy_slots(old_ref, new_ref):
    remember_slots(new_ref, (load_settings().get("slot_names") or {}).get(_sleeve_key(old_ref)))


def rename_sleeves(old_pkg, new_pkg):
    """The mesh package got another name: what is remembered of its characters goes along."""
    s, old = load_settings(), old_pkg.lower() + "."
    names = s.get("slot_names") or {}
    moved = {(new_pkg.lower() + "." + k[len(old):] if k.startswith(old) else k): v for k, v in names.items()}
    if moved != names:
        s["slot_names"] = moved
        save_settings(s)
    d = s.get("sleeves") or {}
    new = {(new_pkg.lower() + "." + k[len(old):] if k.startswith(old) else k): v for k, v in d.items()}
    if new != d:
        s["sleeves"] = new
        save_settings(s)


def source_of(ref):
    """ref: "Pkg.Group.Name" or "Pkg.Name" (a character package has no group) - with or without the kfgame: prefix."""
    d = _load_sources()
    ref = (ref or "").split(":", 1)[-1].lower()
    parts = ref.split(".")
    return d.get(ref) or (len(parts) == 3 and d.get(parts[0] + "." + parts[2])) or None


def _steam_roots():
    roots = []
    try:
        import winreg
        for hive, key in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
                          (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam"),
                          (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam")):
            for value in ("SteamPath", "InstallPath"):
                try:
                    with winreg.OpenKey(hive, key) as k:
                        roots.append(winreg.QueryValueEx(k, value)[0])
                except OSError:
                    pass
    except ImportError:
        pass
    roots += [r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam"]
    libs = []
    for r in roots:
        r = os.path.normpath(r)
        libs.append(r)
        vdf = os.path.join(r, "steamapps", "libraryfolders.vdf")
        try:
            text = open(vdf, encoding="utf-8", errors="replace").read()
            libs += [p.replace("\\\\", "\\") for p in re.findall(r'"path"\s+"([^"]+)"', text)]
        except OSError:
            pass
    seen, out = set(), []
    for l in libs:
        k = os.path.normcase(os.path.normpath(l))
        if k not in seen:
            seen.add(k)
            out.append(l)
    return out


def find_kf_dir(default=None):
    """Saved setting -> the scripts' default -> every Steam library."""
    s = load_settings().get("kf_dir")
    cands = [s, default]
    for lib in _steam_roots():
        apps = os.path.join(lib, "steamapps")
        # Killing Floor is Steam app 1250: its manifest names the install folder (it may have been renamed)
        try:
            text = open(os.path.join(apps, "appmanifest_1250.acf"), encoding="utf-8", errors="replace").read()
            m = re.search(r'"installdir"\s+"([^"]+)"', text)
            m and cands.append(os.path.join(apps, "common", m.group(1)))
        except OSError:
            pass
        cands.append(os.path.join(apps, "common", "KillingFloor"))
    for cand in cands:
        if is_kf_dir(cand):
            return os.path.normpath(cand)
    return None


def prefer(user_path, bundled_rel):
    """The user's own file if it exists (e.g. their Template), otherwise the bundled copy."""
    if user_path and os.path.exists(user_path):
        return user_path
    return os.path.join(ASSETS, bundled_rel)

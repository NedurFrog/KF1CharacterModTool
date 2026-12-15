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

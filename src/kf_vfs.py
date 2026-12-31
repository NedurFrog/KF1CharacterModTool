"""
kf_vfs.py - files the tool reads straight out of the game, without caching them on disk.

  kfgame:<Pkg.Group.Name>       a texture/material in Textures\\<Pkg>.utx -> .dds bytes
  kfmesh:<path.ukx>|<MeshName>  a SkeletalMesh in a .ukx           -> .psk bytes

Anything else is an ordinary file path. Data is kept in memory only. When something
outside the tool needs a real file (UCC importing the mesh), `materialize` writes it to
<tool folder>\\temp and deletes it again afterwards.
"""
import contextlib
import os
import shutil
import uuid

import kf_paths

GAME, MESH, SND, REF, MEMT = "kfgame:", "kfmesh:", "kfsnd:", "kfref:", "memtex:"
WAV = "kfwav:"                    # kfwav:<n>|<file.wav>: that file as a voiceline of its own, next to a renamed one made from it

# Killing Floor materials a character can point at instead of carrying a copy
# (stored in the .utx as an import, the way UnrealEd does it)
GAME_REFS = {
    "weapon_reflection_env": {"pkg": "KF_Weapons_Trip_T", "group": "reflection", "name": "weapon_reflection_env",
                              "cls": "TexEnvMap", "clspkg": "Engine", "preview": "KF_Weapons_Trip_T.reflection_cube__c00",
                              "label": "weapon_reflection_env (Killing Floor)"},
}
TEMP = os.path.join(kf_paths.APP_DIR, "temp")
_mem = {}                        # small in-memory store for this session
_memtex = {}                     # pictures made inside the tool (a cropped portrait): .dds bytes, kept while the app runs
_MEM_MAX = 48
_ovr = {}                        # path -> sound bytes that stand in for the file until the voicepack is saved (Compress)
_pins = {}                       # .wav path -> its bytes when its voiceline was renamed: the file can be replaced and imported again
_hist, _cur = {}, {}             # path -> [None (the file itself), compress 1, compress 2 ...] and which of them is in use (for undo)


def kf_dir():
    import kf_charmod
    return kf_charmod.KF_DIR


def game(ref):
    return GAME + ref


def mesh(ukx, name):
    return MESH + ukx + "|" + name


def is_virtual(path):
    return isinstance(path, str) and path.startswith((GAME, MESH, SND, REF, MEMT))


def game_ref(path):
    """The GAME_REFS entry for a 'kfref:' path, else None."""
    return GAME_REFS.get(path[len(REF):]) if isinstance(path, str) and path.startswith(REF) else None


def display_name(path):
    """Short name for the UI: the texture / mesh name."""
    if path.startswith(GAME):
        return path[len(GAME):].split(".")[-1]
    if path.startswith((MESH, SND)):
        return path.rsplit("|", 1)[1]
    if path.startswith(REF):
        return path[len(REF):]
    if path.startswith(MEMT):
        return path[len(MEMT):]
    return os.path.basename(path)


def describe(path):
    """Where it lives, for the Detail panel."""
    if path.startswith(GAME):
        ref = path[len(GAME):]
        import kf_defaults
        f = kf_defaults.find_utx(kf_dir(), ref.split(".")[0])          # .utx, or the .ukx / .usx it lives in
        where = "%s\\%s" % (os.path.basename(os.path.dirname(f)), os.path.basename(f)) if f else "Textures\\%s.utx" % ref.split(".")[0]
        return "Killing Floor\\%s  >  %s" % (where, ".".join(ref.split(".")[1:]))
    if path.startswith((MESH, SND)):
        f, name = path.split(":", 1)[1].rsplit("|", 1)
        return "%s  >  %s" % (f, name)
    if path.startswith(MEMT):
        return "made in this tool (cropped), not a file"
    if path.startswith(REF):
        g = GAME_REFS.get(path[len(REF):], {})
        return "Killing Floor\\Textures\\%s.utx  >  %s.%s  (referenced, not copied)" % (g.get("pkg"), g.get("group"), g.get("name"))
    return path


def _remember(key, data):
    if len(_mem) >= _MEM_MAX:
        _mem.pop(next(iter(_mem)))
    _mem[key] = data
    return data


def set_override(path, data):
    """Compress: `data` replaces the sound from now on; returns its version number (0 is the file itself)."""
    h = _hist.setdefault(path, [None])
    del h[_cur.get(path, 0) + 1:]
    h.append(data)
    _cur[path] = len(h) - 1
    _ovr[path] = data
    return _cur[path]


def set_version(path, v):
    """Undo / redo of a compress: back to version v."""
    h = _hist.get(path)
    if not h or not 0 <= v < len(h):
        return False
    _cur[path] = v
    if h[v] is None:
        _ovr.pop(path, None)
    else:
        _ovr[path] = h[v]
    return True


def clear_override(prefix=None):
    """Drops the stand-in sounds (all of them, or those whose path starts with `prefix`)."""
    for p in [p for p in set(_ovr) | set(_hist) if prefix is None or p.startswith(prefix)]:
        _ovr.pop(p, None)
        _hist.pop(p, None)
        _cur.pop(p, None)


_texovr = {}                     # "kfgame:Pkg.Tex" -> .dds bytes that replace a saved texture until it is written (Reimport)


def pin(path):
    if path not in _pins and not path.startswith((GAME, MESH, SND, REF, MEMT)):
        _pins[path] = read_bytes(path)


def unpin(path):
    return _pins.pop(path, None) is not None


def override_texture(path, data):
    _texovr[path] = data


def drop_overrides(package):
    """The package was saved: its new pictures are in the file now."""
    for path in [p for p in _texovr if p.lower().startswith((GAME + package + ".").lower())]:
        del _texovr[path]


def texture_overrides():
    return list(_texovr)


def read_bytes(path):
    if path in _texovr:
        return _texovr[path]
    if path in _ovr:
        return _ovr[path]
    if path in _pins:
        return _pins[path]
    if path.startswith(WAV):
        path = path.split("|", 1)[1]
    if not is_virtual(path):
        import kf_tex
        if kf_tex.is_image(path):                   # a picture: handed on as the .dds it becomes when saved
            return kf_tex.read(path)
        with open(path, "rb") as fh:
            return fh.read()
    if path in _memtex:
        return _memtex[path]
    if path in _mem:
        return _mem[path]
    if path.startswith(MEMT):
        raise FileNotFoundError("%s is no longer in memory" % path[len(MEMT):])
    if path.startswith(GAME):
        import kf_defaults
        data = kf_defaults.texture_dds_bytes(kf_dir(), path[len(GAME):])
        if not data:
            raise FileNotFoundError("%s is not readable from the game" % path[len(GAME):])
    elif path.startswith(SND):
        import kf_voice
        uax, name = path[len(SND):].rsplit("|", 1)
        data = kf_voice.sound_bytes(uax, name)
    elif path.startswith(REF):                     # preview picture of a referenced game material
        import kf_defaults
        g = GAME_REFS.get(path[len(REF):])
        data = g and kf_defaults.texture_dds_bytes(kf_dir(), g["preview"])
        if not data:
            raise FileNotFoundError("%s is not readable from the game" % path[len(REF):])
    else:
        import kf_ukxmesh
        ukx, name = path[len(MESH):].rsplit("|", 1)
        data = kf_ukxmesh.psk_bytes(kf_ukxmesh.read_mesh(ukx, name))
    return _remember(path, data)


def put_memtex(name, data):
    """Keeps a picture made inside the tool; returns the path to use for it."""
    path = MEMT + name
    _memtex[path] = data
    return path


def forget(path):
    _mem.pop(path, None)


def exists(path):
    if not path:
        return False
    if not is_virtual(path):
        return os.path.isfile(path)
    try:
        read_bytes(path)
        return True
    except Exception:  # noqa: BLE001
        return False


@contextlib.contextmanager
def materialize(path, suffix):
    """A real file for `path` while the block runs (a temp copy for game data)."""
    if not is_virtual(path):
        yield path
        return
    folder = os.path.join(TEMP, uuid.uuid4().hex[:8])
    os.makedirs(folder, exist_ok=True)
    out = os.path.join(folder, display_name(path) + suffix)
    try:
        with open(out, "wb") as fh:
            fh.write(read_bytes(path))
        yield out
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        try:
            os.rmdir(TEMP)                 # leave nothing behind when it's empty
        except OSError:
            pass


def cleanup_old():
    """Remove what older versions left behind (AppData cache, stale temp)."""
    shutil.rmtree(os.path.join(os.path.dirname(kf_paths.SETTINGS), "cache"), ignore_errors=True)
    shutil.rmtree(TEMP, ignore_errors=True)

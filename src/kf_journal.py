"""
kf_journal.py - what a compile has open in the game folder, written down so that it can be undone.

A compile puts working folders in the Killing Floor folder, adds EditPackages lines to KillingFloor.ini and takes the old
.u files away while UCC runs. Normally all of that is put back when it ends. If the tool is closed by force or the PC
loses power in between, the note left here lets the next start put it back.
"""
import itertools
import json
import os
import shutil

import kf_paths

DIR = os.path.join(os.path.dirname(kf_paths.SETTINGS), "unfinished")
_COUNT = itertools.count(1)


class note:
    """with note(kf, ...): the work. remove: files / folders that were not there before; move: [(backup, place)] folders;
    copy: files that are about to change (saved first); pkgs: packages whose EditPackages lines are temporary."""
    def __init__(self, kf, remove=(), move=(), copy=(), pkgs=()):
        self.id = "%d_%04d" % (os.getpid(), next(_COUNT))
        self.dir = os.path.join(DIR, self.id)
        self.data = {"pid": os.getpid(), "kf": kf, "remove": list(remove), "move": [list(m) for m in move], "copy": [],
                     "pkgs": list(pkgs)}
        self.want = list(copy)

    def __enter__(self):
        os.makedirs(self.dir, exist_ok=True)
        for i, p in enumerate(self.want):
            if os.path.isfile(p):
                saved = os.path.join(self.dir, "%d.bin" % i)
                shutil.copy2(p, saved)
                self.data["copy"].append([saved, p])
        tmp = os.path.join(self.dir, "note.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.data, fh)
        os.replace(tmp, os.path.join(self.dir, "note.json"))
        return self

    def restore(self):
        """The saved files back in their place."""
        for saved, p in self.data["copy"]:
            _put_back(saved, p)

    def __exit__(self, *exc):
        shutil.rmtree(self.dir, ignore_errors=True)
        try:
            os.rmdir(DIR)
        except OSError:
            pass
        return False


def _put_back(saved, p):
    if os.path.exists(p):
        os.chmod(p, 0o666)
    shutil.copy2(saved, p)


def _alive(pid):
    if pid == os.getpid():
        return False                                     # a note of this process number from an earlier run
    if os.name != "nt":
        return os.path.exists("/proc/%d" % pid)
    import ctypes
    from ctypes import wintypes
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = wintypes.HANDLE
    k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k.OpenProcess(0x1000, False, pid)                # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = wintypes.DWORD()
    k.GetExitCodeProcess(h, ctypes.byref(code))
    k.CloseHandle(h)
    return code.value == 259                             # STILL_ACTIVE


def recover(log=print):
    """Undoes what an earlier run left open, newest first. Returns how many notes were handled. A copy of the tool that is
    still running keeps its own; a note that can't be handled yet (a file in use) stays for the next start."""
    done = 0
    try:
        ids = [d for d in os.listdir(DIR) if os.path.isdir(os.path.join(DIR, d))]
    except OSError:
        return 0
    for d in sorted(ids, key=lambda x: (x.split("_")[0], x), reverse=True):
        folder = os.path.join(DIR, d)
        try:
            with open(os.path.join(folder, "note.json"), encoding="utf-8") as fh:
                n = json.load(fh)
        except (OSError, ValueError):
            if d.split("_")[0].isdigit() and not _alive(int(d.split("_")[0])):
                shutil.rmtree(folder, ignore_errors=True)       # it never got to the point of changing anything
            continue
        if _alive(n["pid"]):
            continue
        try:
            _undo(n, log)
        except OSError as e:
            log("! could not finish cleaning up after an interrupted compile: %s" % e)
            break                                        # older notes wait for this one
        shutil.rmtree(folder, ignore_errors=True)
        done += 1
    try:
        os.rmdir(DIR)
    except OSError:
        pass
    return done


def _edit_packages_back(saved, p):
    def read(path):
        with open(path, "rb") as fh:
            raw = fh.read()
        enc = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig" if raw[:3] == b"\xef\xbb\xbf" else "latin-1"
        text = raw.decode(enc)
        nl = "\r\n" if "\r\n" in text else "\n"
        return text.split(nl), nl, enc
    is_ep = lambda l: l.lower().startswith("editpackages=")
    old = [l for l in read(saved)[0] if is_ep(l)]
    lines, nl, enc = read(p)
    at = next((i for i, l in enumerate(lines) if is_ep(l)), None)
    if at is None or [l for l in lines if is_ep(l)] == old:
        return
    lines = lines[:at] + old + [l for l in lines[at:] if not is_ep(l)]
    with open(p, "wb") as fh:
        fh.write(nl.join(lines).encode(enc))


def _undo(n, log):
    kf = os.path.normcase(os.path.abspath(n["kf"]))
    inside = lambda p: os.path.normcase(os.path.abspath(p)).startswith(kf + os.sep)
    for p in n["remove"]:
        if inside(p) and os.path.isdir(p):
            shutil.rmtree(p)
            log("  cleaned up after an interrupted compile: %s" % p)
        elif inside(p) and os.path.isfile(p):
            os.chmod(p, 0o666)
            os.remove(p)
            log("  cleaned up after an interrupted compile: %s" % p)
    for bak, place in n["move"]:
        if inside(place) and inside(bak) and os.path.isdir(bak):
            if os.path.isdir(place):
                shutil.rmtree(place)
            os.replace(bak, place)
            log("  put back after an interrupted compile: %s" % place)
    for saved, p in n["copy"]:
        if p.lower().endswith("killingfloor.ini"):
            if inside(p) and os.path.isfile(saved) and os.path.isfile(p):
                _edit_packages_back(saved, p)            # only those lines: the game may have saved other settings since
        elif inside(p) and os.path.isfile(saved):
            _put_back(saved, p)
            log("  put back after an interrupted compile: %s" % p)
    if n["pkgs"]:
        import kf_compile
        ini = os.path.join(n["kf"], "System", "KillingFloor.ini")
        if os.path.isfile(ini):
            with open(ini, "rb") as fh:
                raw = fh.read()
            enc = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig" if raw[:3] == b"\xef\xbb\xbf" else "latin-1"
            new = kf_compile._ini_without(raw, enc, n["pkgs"])
            if new != raw:
                with open(ini, "wb") as fh:
                    fh.write(new)

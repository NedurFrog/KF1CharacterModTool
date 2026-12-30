"""DXT1 / DXT3 / DXT5 blocks from RGBA pixels, by assets/kf_dxt.dll (its source: src/native/dxt.c). Much closer to the
picture than Pillow's own encoder, which only takes the darkest and brightest colour of each block."""
import ctypes
import os
from concurrent.futures import ThreadPoolExecutor

import kf_paths

_dll = None


def _load():
    global _dll
    if _dll is None:
        try:
            _dll = ctypes.CDLL(os.path.join(kf_paths.ASSETS, "kf_dxt.dll")).kf_dxt
            _dll.argtypes = [ctypes.c_char_p] + [ctypes.c_int] * 5 + [ctypes.c_void_p]
            _dll.restype = ctypes.c_int
        except (OSError, AttributeError):
            _dll = False
    return _dll


def encode(rgba, w, h, fmt):
    """The blocks of one mip level, or None when the .dll can't be used here."""
    fn = _load()
    if not fn:
        return None
    rows = (h + 3) // 4
    out = ctypes.create_string_buffer(((w + 3) // 4) * rows * (8 if fmt == "DXT1" else 16))
    kind, step = int(fmt[3]), max(1, min(16, rows))
    cuts = [(y, min(rows, y + step)) for y in range(0, rows, step)]
    work = lambda c: fn(rgba, w, h, kind, c[0], c[1], out)
    if len(cuts) == 1:
        work(cuts[0])
    else:
        with ThreadPoolExecutor(min(8, os.cpu_count() or 1)) as pool:      # (the .dll runs outside Python's lock)
            list(pool.map(work, cuts))
    return out.raw

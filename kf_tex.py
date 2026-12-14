"""Images -> DDS. png / jpg / tiff / gif / bmp / tga are turned into DXT1 (no alpha channel) or
DXT5 (has one) with a full mip chain, the way Killing Floor wants its textures. Needs Pillow + numpy."""
import os
import struct

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".gif", ".bmp", ".tga")
_cache = {}


def is_image(path):
    return isinstance(path, str) and path.lower().endswith(IMAGE_EXTS)


def _pow2(n):
    """Nearest power of two (a texture's sides have to be)."""
    lo = 1 << (max(1, n).bit_length() - 1)
    return lo if n - lo < (lo << 1) - n else lo << 1


def _bc1_color(px):
    """px: (N, 16, 3) float -> (N, 2) uint16 endpoints (c0 > c1) and (N,) uint32 indices."""
    import numpy as np
    mean = px.mean(axis=1, keepdims=True)
    d = px - mean
    cov = np.einsum("nki,nkj->nij", d, d)
    w, vec = np.linalg.eigh(cov)
    axis = vec[:, :, -1]                                    # principal axis of each block
    t = np.einsum("nki,ni->nk", d, axis)
    p0 = mean[:, 0] + axis * t.max(axis=1, keepdims=True)
    p1 = mean[:, 0] + axis * t.min(axis=1, keepdims=True)

    def q565(c):
        c = np.clip(np.rint(c), 0, 255)
        r = np.clip(np.rint(c[:, 0] * 31 / 255), 0, 31).astype(np.uint32)
        g = np.clip(np.rint(c[:, 1] * 63 / 255), 0, 63).astype(np.uint32)
        b = np.clip(np.rint(c[:, 2] * 31 / 255), 0, 31).astype(np.uint32)
        return (r << 11) | (g << 5) | b

    def un565(v):
        r = (v >> 11) & 31; g = (v >> 5) & 63; b = v & 31
        return np.stack([r * 255 / 31, g * 255 / 63, b * 255 / 31], axis=1)

    c0, c1 = q565(p0), q565(p1)
    swap = c0 < c1
    c0, c1 = np.where(swap, c1, c0), np.where(swap, c0, c1)       # 4-colour mode needs c0 > c1
    same = c0 == c1
    e0, e1 = un565(c0), un565(c1)
    pal = np.stack([e0, e1, (2 * e0 + e1) / 3, (e0 + 2 * e1) / 3], axis=1)    # (N, 4, 3)
    dist = ((px[:, :, None, :] - pal[:, None, :, :]) ** 2).sum(axis=3)        # (N, 16, 4)
    idx = dist.argmin(axis=2).astype(np.uint32)
    idx[same] = 0
    packed = np.zeros(len(px), dtype=np.uint32)
    for k in range(16):
        packed |= idx[:, k] << (2 * k)
    return c0.astype(np.uint16), c1.astype(np.uint16), packed


def _bc3_alpha(a):
    """a: (N, 16) float -> (N,) uint64 holding a0, a1 and 16 three-bit indices."""
    import numpy as np
    a0 = a.max(axis=1); a1 = a.min(axis=1)                    # a0 >= a1: 8-value mode
    pal = np.stack([a0, a1] + [((7 - i) * a0 + i * a1) / 7 for i in range(1, 7)], axis=1)   # (N, 8)
    idx = np.abs(a[:, :, None] - pal[:, None, :]).argmin(axis=2).astype(np.uint64)
    out = a0.astype(np.uint64) | (a1.astype(np.uint64) << np.uint64(8))
    for k in range(16):
        out |= idx[:, k] << np.uint64(16 + 3 * k)
    return out


def _encode(rgba, alpha):
    """rgba: (h, w, 4) uint8 with h, w multiples of 4 or smaller (padded by edge) -> DXT bytes."""
    import numpy as np
    h, w = rgba.shape[:2]
    ph, pw = max(4, (h + 3) // 4 * 4), max(4, (w + 3) // 4 * 4)
    if (ph, pw) != (h, w):
        rgba = np.pad(rgba, ((0, ph - h), (0, pw - w), (0, 0)), mode="edge")
    blocks = rgba.reshape(ph // 4, 4, pw // 4, 4, 4).transpose(0, 2, 1, 3, 4).reshape(-1, 16, 4).astype(np.float64)
    c0, c1, ix = _bc1_color(blocks[:, :, :3])
    n = len(blocks)
    col = np.zeros((n, 2), dtype="<u4")
    col[:, 0] = c0.astype(np.uint32) | (c1.astype(np.uint32) << 16)
    col[:, 1] = ix
    if not alpha:
        return col.tobytes()
    al = _bc3_alpha(blocks[:, :, 3])
    out = np.zeros((n, 4), dtype="<u4")
    out[:, 0] = (al & np.uint64(0xFFFFFFFF)).astype(np.uint32)
    out[:, 1] = (al >> np.uint64(32)).astype(np.uint32)
    out[:, 2:] = col
    return out.tobytes()


def image_to_dds(data, label="image"):
    """Bytes of an image file -> bytes of a legacy DXT1 / DXT5 .dds with mip maps."""
    import io
    try:
        from PIL import Image
        import numpy as np
    except ImportError:
        raise RuntimeError("Pillow and numpy are needed to import %s (run BuildExe.bat again)" % label)
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception as e:  # noqa: BLE001
        raise RuntimeError("%s could not be read as a picture (%s)" % (label, e))
    has_alpha = im.mode in ("RGBA", "LA", "PA", "La", "RGBa") or (im.mode == "P" and "transparency" in im.info)
    im = im.convert("RGBA" if has_alpha else "RGB")
    w, h = im.size
    tw, th = _pow2(w), _pow2(h)
    if (tw, th) != (w, h):
        im = im.resize((tw, th), Image.LANCZOS)
    levels, cur = [], im
    while True:
        arr = np.asarray(cur.convert("RGBA"), dtype=np.uint8)
        levels.append(_encode(arr, has_alpha))
        if cur.size == (1, 1):
            break
        cur = cur.resize((max(1, cur.size[0] // 2), max(1, cur.size[1] // 2)), Image.BOX)
    fourcc = b"DXT5" if has_alpha else b"DXT1"
    head = b"DDS " + struct.pack("<7I", 124, 0x1 | 0x2 | 0x4 | 0x1000 | 0x20000 | 0x80000, th, tw, len(levels[0]), 0, len(levels))
    head += b"\0" * 44 + struct.pack("<2I4s5I", 32, 4, fourcc, 0, 0, 0, 0, 0) + struct.pack("<5I", 0x401008, 0, 0, 0, 0)
    return head + b"".join(levels)


def read(path):
    """Bytes for `path` as a .dds: a picture is converted (and remembered while the file is unchanged)."""
    st = os.stat(path)
    key = (path, st.st_mtime_ns, st.st_size)
    hit = _cache.get(path)
    if hit and hit[0] == key:
        return hit[1]
    with open(path, "rb") as fh:
        out = image_to_dds(fh.read(), os.path.basename(path))
    _cache[path] = (key, out)
    return out

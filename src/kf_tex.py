"""Images -> DDS. png / jpg / tiff / gif / bmp / tga are turned into DXT1 (no alpha channel) or
DXT5 (has one) with a full mip chain, the way Killing Floor wants its textures. Needs Pillow."""
import os
import struct

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".gif", ".bmp", ".tga")
_cache = {}
FORMATS = ("DXT1", "DXT3", "DXT5")


def forced(path):
    """The DXT format picked for this picture in its Properties window, or None (chosen by its alpha)."""
    import kf_paths
    f = kf_paths.load_settings().get("tex_format", {}).get((path or "").lower())
    return f if f in FORMATS else None


def force(path, fmt):
    import kf_paths
    d = kf_paths.load_settings()
    d.setdefault("tex_format", {})[path.lower()] = fmt
    kf_paths.save_settings(d)


def is_image(path):
    return isinstance(path, str) and path.lower().endswith(IMAGE_EXTS)


ALPHA_OPAQUE = 200                  # the lowest alpha an image may have and still become DXT1 (below it: DXT5)


def _pow2(n):
    """Nearest power of two (a texture's sides have to be)."""
    lo = 1 << (max(1, n).bit_length() - 1)
    return lo if n - lo < (lo << 1) - n else lo << 1


def _pad4(im):
    """Sides up to a multiple of 4 by repeating the last row / column (DXT works in 4x4 blocks)."""
    from PIL import Image
    w, h = im.size
    pw, ph = (w + 3) // 4 * 4, (h + 3) // 4 * 4
    if (pw, ph) == (w, h):
        return im
    out = Image.new(im.mode, (pw, ph))
    out.paste(im, (0, 0))
    if pw > w:
        out.paste(im.crop((w - 1, 0, w, h)).resize((pw - w, h)), (w, 0))
    if ph > h:
        out.paste(out.crop((0, h - 1, pw, h)).resize((pw, ph - h)), (0, h))
    return out


def _encode(im, fmt):
    """One mip level as DXT1 / DXT3 / DXT5 blocks."""
    import io
    import kf_dxt
    data = kf_dxt.encode(im.convert("RGBA").tobytes(), im.width, im.height, fmt)
    if data:
        return data
    # without the .dll: Pillow's own, plainer encoder
    has_alpha = fmt != "DXT1"
    im = _pad4(im.convert("RGBA" if has_alpha else "RGB"))
    buf = io.BytesIO()
    im.save(buf, "DDS", pixel_format=fmt)
    data = buf.getvalue()[128:]
    want = (im.width // 4) * (im.height // 4) * (16 if has_alpha else 8)
    if len(data) != want:
        raise RuntimeError("unexpected DDS size from Pillow (%d, expected %d)" % (len(data), want))
    return data


def image_to_dds(data, label="image", fmt=None):
    """Bytes of an image file -> bytes of a legacy DXT .dds with mip maps. fmt: DXT1 / DXT3 / DXT5; None = by its alpha."""
    import io
    try:
        from PIL import Image
    except ImportError:
        raise RuntimeError("Pillow is needed to import %s (run BuildExe.bat again)" % label)
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception as e:  # noqa: BLE001
        raise RuntimeError("%s could not be read as a picture (%s)" % (label, e))
    has_alpha = im.mode in ("RGBA", "LA", "PA", "La", "RGBa") or (im.mode == "P" and "transparency" in im.info)
    if has_alpha and im.convert("RGBA").getchannel("A").getextrema()[0] >= ALPHA_OPAQUE:
        has_alpha = False                      # alpha that never drops below the threshold counts as opaque: DXT1 is enough
    if fmt:
        has_alpha = fmt != "DXT1"
    fmt = fmt or ("DXT5" if has_alpha else "DXT1")
    im = im.convert("RGBA" if has_alpha else "RGB")
    w, h = im.size
    tw, th = _pow2(w), _pow2(h)
    if (tw, th) != (w, h):
        im = im.resize((tw, th), Image.LANCZOS)
    levels, cur = [], im
    while True:
        levels.append(_encode(cur, fmt))
        if cur.size == (1, 1):
            break
        cur = cur.resize((max(1, cur.size[0] // 2), max(1, cur.size[1] // 2)), Image.BOX)
    fourcc = fmt.encode()
    head = b"DDS " + struct.pack("<7I", 124, 0x1 | 0x2 | 0x4 | 0x1000 | 0x20000 | 0x80000, th, tw, len(levels[0]), 0, len(levels))
    head += b"\0" * 44 + struct.pack("<2I4s5I", 32, 4, fourcc, 0, 0, 0, 0, 0) + struct.pack("<5I", 0x401008, 0, 0, 0, 0)
    return head + b"".join(levels)


def read(path):
    """Bytes for `path` as a .dds: a picture is converted (and remembered while the file is unchanged)."""
    st = os.stat(path)
    fmt = forced(path)
    key = (path, st.st_mtime_ns, st.st_size, fmt)
    hit = _cache.get(path)
    if hit and hit[0] == key:
        return hit[1]
    with open(path, "rb") as fh:
        out = image_to_dds(fh.read(), os.path.basename(path), fmt)
    _cache[path] = (key, out)
    return out

"""
kf_anim.py - read .psk skeleton/weights and .psa animations for the 3D view.
"""
import struct


def _chunks(b):
    p = 0
    while p + 32 <= len(b):
        cid = b[p:p + 20].split(b"\0")[0].decode("latin-1")
        _, size, cnt = struct.unpack_from("<iii", b, p + 20)
        p += 32
        yield cid, size, cnt, p
        p += size * cnt


def psk_skin(path):
    """Bones [(name, parent, quat xyzw, pos xyz)] and raw weights [(point, bone, weight)]."""
    import kf_vfs
    b = kf_vfs.read_bytes(path)
    bones, weights = [], []
    for cid, size, cnt, p in _chunks(b):
        if cid.startswith("REFSKEL"):
            for i in range(cnt):
                o = p + i * size
                name = b[o:o + 64].split(b"\0")[0].decode("latin-1").strip()
                _, _, parent = struct.unpack_from("<3i", b, o + 64)
                q = struct.unpack_from("<4f", b, o + 76)
                pos = struct.unpack_from("<3f", b, o + 92)
                bones.append((name, parent, q, pos))
        elif cid.startswith("RAWW"):
            for i in range(cnt):
                w, pt, bone = struct.unpack_from("<fii", b, p + i * size)
                weights.append((pt, bone, w))
    return bones, weights


class PSA:
    def __init__(self, path):
        self.path = path
        b = open(path, "rb").read()
        self.bones, self.seqs, self.keys_off = [], [], None
        for cid, size, cnt, p in _chunks(b):
            if cid == "BONENAMES":
                self.bones = [b[p + i * size:p + i * size + 64].split(b"\0")[0].decode("latin-1").strip()
                              for i in range(cnt)]
            elif cid == "ANIMINFO":
                for i in range(cnt):
                    o = p + i * size
                    name = b[o:o + 64].split(b"\0")[0].decode("latin-1")
                    tb, _, _, _, _, track, rate, _, first, nframes = struct.unpack_from("<4i3f3i", b, o + 128)
                    self.seqs.append({"name": name, "bones": tb, "rate": rate, "first": first, "frames": nframes})
            elif cid == "ANIMKEYS":
                self.keys_off = p
        self._data = b

    def names(self):
        return [{"name": s["name"], "frames": s["frames"], "rate": s["rate"]} for s in self.seqs]

    def keys(self, name):
        """Float32 bytes: frames x bones x (px,py,pz, qx,qy,qz,qw)."""
        s = next((s for s in self.seqs if s["name"].lower() == name.lower()), None)
        if s is None:
            return None
        nb = len(self.bones)
        start = self.keys_off + s["first"] * nb * 32
        out = bytearray()
        for k in range(s["frames"] * nb):
            o = start + k * 32
            out += self._data[o:o + 28]          # position(3) + quat(4); skip time
        return {"name": s["name"], "rate": s["rate"], "frames": s["frames"], "bones": self.bones,
                "data": bytes(out)}

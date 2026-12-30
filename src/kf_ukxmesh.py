"""
kf_ukxmesh.py - read a SkeletalMesh out of a KF (UE2.5) .ukx and write it back out as an
ActorX .psk, so installed characters open without their source files.

KF keeps the imported mesh in the SkeletalMesh object:
  * ULodMesh header: Textures (material refs), Materials (texture index per material)
  * RefSkeleton: FMeshBone {FName, u32 flags, VJointPos{quat, pos, length, xyz size}, int children, int parent}
  * raw import data as lazy arrays (i32 end offset + TArray) near the end of the object:
      Points FVector, Wedges {u16 point, f32 u, f32 v}, Triangles {u16 wedge[3], u8 mat, u8 aux, u32 smooth},
      Influences {f32 weight, u16 point, u16 bone}
Engine space differs from .psk by a Y flip: point (x,-y,z), quat (x,-y,z,-w).
"""
import os
import struct

from kf_utx import _Reader, _package_tables, package_imports


class UkxMeshError(Exception):
    pass


def _ci_len(b, p):
    r = _Reader(b, p); r.ci(); return r.p - p


def package_index(path):
    """(names, imports [(class, outer, name)], exports [(class, name, size, offset)]) - read from
    the package tables only, so big packages (KF_Soldier_Trip.ukx is 90 MB) aren't loaded whole."""
    with open(path, "rb") as fh:
        head = fh.read(64)
        ncount, noff, ecount, eoff, icount, ioff = struct.unpack_from("<6i", head, 12)

        def chunk(off, guess):
            fh.seek(off)
            return fh.read(guess)

        nb = chunk(noff, max(4096, ncount * 80))
        r = _Reader(nb, 0); names = []
        for _ in range(ncount):
            l = r.ci(); names.append(nb[r.p:r.p + l - 1].decode("latin-1")); r.p += l + 4
        ib = chunk(ioff, max(1024, icount * 24))
        r = _Reader(ib, 0); imps = []
        for _ in range(icount):
            r.ci(); c = r.ci(); outer = r.i32(); n = r.ci()
            imps.append((names[c], outer, names[n]))
        eb = chunk(eoff, max(1024, ecount * 40))
        r = _Reader(eb, 0); exps = []
        for _ in range(ecount):
            c = r.ci(); r.ci(); outer = r.i32(); n = r.ci(); r.i32(); sz = r.ci()
            off = r.ci() if sz > 0 else 0
            cname = imps[-c - 1][2] if c < 0 else (exps[c - 1][1] if c > 0 else "Class")
            exps.append((cname, names[n], sz, off, outer))       # outer: 0, or the export (1-based) it sits in
    return names, imps, exps


def export_paths(path, classes=None, keep_case=False):
    """{'group.sub.name' (lower case): class} of every export in a package, groups followed up the outer chain.
    A mesh ref 'Pkg.Group.Mesh' is only real when that exact path exists in Pkg."""
    exps = package_index(path)[2]
    out = {}
    for cname, name, _sz, _off, outer in exps:
        if classes and cname not in classes:
            continue
        parts, o, guard = [name], outer, 0
        while o and guard < 32:
            parts.append(exps[o - 1][1])
            o = exps[o - 1][4]
            guard += 1
        full = ".".join(reversed(parts))
        out[full if keep_case else full.lower()] = cname
    return out


def import_paths(imps):
    """The full path of every import, as a list of name parts (['GFLCharacterPack01_T', 'HK416', 'HK416_Face_Shader'])."""
    out = []
    for _c, outer, name in imps:
        parts, guard = [name], 0
        while outer < 0 and guard < 32:
            _c2, outer, n = imps[-outer - 1]
            parts.append(n)
            guard += 1
        out.append(parts[::-1])
    return out


def _find_chain(seg, base, start):
    """Offset of the lazy Points array. Every lazy array starts with an int32 that points just past
    its own data, so only offsets whose int32 lands inside the object are candidates."""
    n = len(seg)
    cands = []
    try:
        import numpy as np                                    # fast path when numpy is around
        for k in range(4):
            cnt = (n - k - 8) // 4
            v = np.frombuffer(seg, dtype="<i4", count=cnt, offset=k).astype(np.int64) - base
            pos = np.arange(cnt, dtype=np.int64) * 4 + k
            cands += pos[(v > pos + 16) & (v <= n) & (pos >= start)].tolist()
    except ImportError:
        # the same positions as above without numpy: a value in (base + 16, base + n] is positive and
        # below 2**31, so its two high bytes (seg[p + 2:p + 4]) are one of a few byte pairs - only the
        # places those occur are unpacked, instead of every position of the object
        lo = base + 16
        hi = base + n
        if hi >= 1 << 31:
            for k in range(4):
                cnt = (n - k - 8) // 4
                vals = struct.unpack_from("<%di" % cnt, seg, k)
                cands += [i * 4 + k for i, v in enumerate(vals) if lo < v <= hi and v - base > i * 4 + k + 16]
        else:
            unpack = struct.unpack_from
            for h in range((lo + 1) >> 16, (hi >> 16) + 1):
                pat = struct.pack("<H", h)
                j = seg.find(pat, 2)
                while j >= 0:
                    p = j - 2
                    k = p & 3
                    if (p >> 2) >= (n - k - 8) // 4:          # past the last position looked at above
                        if p >= n - 8:
                            break
                    else:
                        v = unpack("<i", seg, p)[0]
                        if lo < v <= hi and v - base > p + 16:
                            cands.append(p)
                    j = seg.find(pat, j + 1)
        cands = [p for p in cands if p >= start]
    for p in sorted(cands):
        if _chain_at(seg, base, p):
            return p
    return None


def _lazy(seg, base, p, elem):
    end = struct.unpack_from("<i", seg, p)[0] - base
    rr = _Reader(seg, p + 4); n = rr.ci()
    if end <= p or end > len(seg) or rr.p + elem * n != end:
        return None
    return n, rr.p, end


def _chain_at(seg, base, p):
    try:
        a = _lazy(seg, base, p, 12)
        if not a or a[0] < 3:
            return None
        w = _lazy(seg, base, a[2], 10)
        t = w and w[0] >= 3 and _lazy(seg, base, w[2], 12)
        inf = t and t[0] >= 1 and _lazy(seg, base, t[2], 8)
        return (a, w, t, inf) if inf and inf[0] >= a[0] else None    # every point has an influence
    except (struct.error, IndexError):
        return None


def mesh_header_materials(ukx_path, mesh_name):
    """Material names of a mesh from its ULodMesh header only (no raw data needed)."""
    names, imps, exps = package_index(ukx_path)
    hit = next((e for e in exps if e[0] == "SkeletalMesh" and e[1].lower() == mesh_name.lower()), None)
    if not hit:
        raise UkxMeshError("%s has no SkeletalMesh %s" % (os.path.basename(ukx_path), mesh_name))
    with open(ukx_path, "rb") as fh:
        fh.seek(hit[3])
        seg = fh.read(min(hit[2], 1 << 20))          # the header has two bytes per triangle
    r = _Reader(seg, 0)
    if names[r.ci()] != "None":
        raise UkxMeshError("unexpected properties on the mesh")
    r.p += 25 + 16
    r.i32(); r.i32()
    n = r.ci(); r.p += 4 * n
    obj = lambda i: imps[-i - 1][2] if i < 0 else (exps[i - 1][1] if i > 0 else None)
    textures = [obj(r.ci()) for _ in range(r.ci())]
    r.p += 36
    for size in (2, 8, 2, 10):
        n = r.ci(); r.p += size * n
    mats = []
    for _ in range(r.ci()):
        r.i32(); mats.append(r.i32())
    return [textures[t] if 0 <= t < len(textures) and textures[t] else "Material%d" % k
            for k, t in enumerate(mats or range(len(textures)))]


def _read_lod0(seg, bones_end, nb):
    """Fallback when raw import data was stripped: decode LODModels[0] render mesh."""
    rr = _Reader(seg, bones_end)
    rr.i32()                                      # SkeletalDepth
    rr.ci(); rr.ci(); rr.ci()                     # DefaultAnim + 2 refs
    for _ in range(rr.ci()):                      # AttachAliases
        rr.ci()
    for _ in range(rr.ci()):                      # AttachBoneNames
        rr.ci()
    ac = rr.ci()
    rr.p += ac * 48                               # AttachCoords (FCoords)

    n_lods = rr.ci()
    if n_lods < 1:
        return None
    n_dword = rr.ci()
    end_skin = rr.p + n_dword * 4
    if not n_dword or end_skin > len(seg):
        return None
    lim = end_skin - 4 if seg[end_skin - 4:end_skin] == b"\xff\xff\xff\xff" else end_skin
    verts = []
    while rr.p < lim:
        w0 = struct.unpack_from("<I", seg, rr.p)[0]
        rr.p += 4
        extra = 0 if (w0 >> 28) == 0xF else ((w0 >> 28) & 7)
        if rr.p + 4 * extra + 8 > end_skin:
            return None
        ws = [w0] + [struct.unpack_from("<I", seg, rr.p + 4 * k)[0] for k in range(extra)]
        rr.p += 4 * extra
        u, v = struct.unpack_from("<2f", seg, rr.p)
        rr.p += 8
        verts.append((ws, u, v))
    rr.p = end_skin

    n_pts = rr.ci()
    if n_pts < 3 or rr.p + n_pts * 16 + 4 > len(seg):
        return None
    points = [struct.unpack_from("<3f", seg, rr.p + 16 * i) for i in range(n_pts)]
    rr.p += n_pts * 16

    rr.i32()                                      # wedge count
    sections = []
    for _ in range(2):                            # soft + rigid FSkelMeshSection arrays (18 bytes each)
        ns = rr.ci()
        if rr.p + ns * 18 > len(seg):
            return None
        for _ in range(ns):
            vals = struct.unpack_from("<9H", seg, rr.p)
            rr.p += 18
            sections.append((vals[0], vals[7], vals[8]))

    n_idx = rr.ci()
    if n_idx < 3 or rr.p + n_idx * 2 > len(seg):
        return None
    indices = struct.unpack_from("<%dH" % n_idx, seg, rr.p)

    pt_seq = 0
    cache = []
    wedges = []
    influences = []
    for ws, u, v in verts:
        if (ws[0] >> 28) == 0xF:
            ci = (ws[0] & 0xFFFF) // 6
            if ci >= len(cache):
                return None
            pidx = cache[ci]
        else:
            if pt_seq >= n_pts:
                return None
            pidx = pt_seq
            pt_seq += 1
            if ws[0] >> 31:
                cache.append(pidx)
            for w in ws:
                bn = (w & 0xFFF) // 6
                wt = ((w >> 12) & 0xFFFF) / 65535.0
                if bn < nb:
                    influences.append((wt, pidx, bn))
        wedges.append((pidx, u, v))

    n_tris = n_idx // 3
    tri_mat = [0] * n_tris
    for mat_idx, first_face, num_faces in sections:
        for fi in range(first_face, min(n_tris, first_face + num_faces)):
            tri_mat[fi] = mat_idx
    tris = [(indices[3 * i], indices[3 * i + 1], indices[3 * i + 2], tri_mat[i], 0, 1)
            for i in range(n_tris)]
    return points, wedges, tris, influences


def read_mesh(ukx_path, mesh_name, bones_only=False):
    names, imps, exps = package_index(ukx_path)
    hit = next((e for e in exps if e[0] == "SkeletalMesh" and e[1].lower() == mesh_name.lower()), None)
    if not hit:
        raise UkxMeshError("%s has no SkeletalMesh %s" % (os.path.basename(ukx_path), mesh_name))
    size, base = hit[2], hit[3]
    with open(ukx_path, "rb") as fh:
        fh.seek(base)
        seg = fh.read(size)

    def obj_name(i):
        if i < 0:
            return imps[-i - 1][2]
        if i > 0:
            return exps[i - 1][1]
        return None

    # --- ULodMesh header -------------------------------------------------
    r = _Reader(seg, 0)
    while names[r.ci()] != "None":                # tagged properties (none expected)
        raise UkxMeshError("unexpected properties on the mesh")
    r.p += 25 + 16                                # bounding box + sphere
    r.i32(); r.i32()                              # version, vertex count
    n = r.ci(); r.p += 4 * n                      # packed verts (unused for skeletal)
    textures = [obj_name(r.ci()) for _ in range(r.ci())]
    scale = struct.unpack_from("<3f", seg, r.p)
    origin = struct.unpack_from("<3f", seg, r.p + 12)
    rot = struct.unpack_from("<3i", seg, r.p + 24)    # pitch, yaw, roll (65536 = 360 degrees)
    r.p += 36
    n = r.ci(); r.p += 2 * n                      # face level
    n = r.ci(); r.p += 8 * n                      # faces
    n = r.ci(); r.p += 2 * n                      # collapse wedge
    n = r.ci(); r.p += 10 * n                     # wedges
    mats = []
    for _ in range(r.ci()):
        r.i32(); mats.append(r.i32())             # PolyFlags, TextureIndex
    after_header = r.p

    # --- RefSkeleton: first array that parses as plausible bones -------
    bones = None
    bones_end = None
    for p in range(after_header, min(len(seg) - 64, after_header + 4096)):
        try:
            rr = _Reader(seg, p)
            nb = rr.ci()
            if not 1 <= nb <= 256:
                continue
            out = []
            for i in range(nb):
                ni = rr.ci()
                if not 0 <= ni < len(names):
                    raise ValueError
                rr.i32()
                q = struct.unpack_from("<4f", seg, rr.p)
                pos = struct.unpack_from("<3f", seg, rr.p + 16)
                rr.p += 44
                ch = rr.i32(); par = rr.i32()
                if abs(sum(x * x for x in q) - 1) > 0.01 or not 0 <= par < nb or ch < 0 or (i and par >= i):
                    raise ValueError
                out.append((names[ni], par, ch, q, pos))
            bones = out
            bones_end = rr.p
            break
        except (ValueError, struct.error, IndexError):
            continue
    if not bones:
        raise UkxMeshError("couldn't find the skeleton in %s" % mesh_name)
    mat_names = [textures[t] if 0 <= t < len(textures) and textures[t] else "Material%d" % k
                 for k, t in enumerate(mats or range(len(textures)))]
    if bones_only:                                # quick: the geometry is the slow part
        return {"bones": bones, "materials": mat_names, "scale": scale, "origin": origin, "rot": rot}

    # --- raw import data: lazy Points -> Wedges -> Triangles -> Influences chain ---
    p = _find_chain(seg, base, after_header)
    chain = _chain_at(seg, base, p) if p is not None else None
    if chain:
        (np_, pp, _), (nw, wp, _), (nt, tp, _), (ni, ip, _) = chain
        points = [struct.unpack_from("<3f", seg, pp + 12 * i) for i in range(np_)]
        wedges = [struct.unpack_from("<Hff", seg, wp + 10 * i) for i in range(nw)]
        tris = [struct.unpack_from("<3H2BI", seg, tp + 12 * i) for i in range(nt)]
        infl = [struct.unpack_from("<fHH", seg, ip + 8 * i) for i in range(ni)]
    else:
        try:
            lod = _read_lod0(seg, bones_end, len(bones))
        except (ValueError, struct.error, IndexError):
            lod = None
        if not lod:
            raise UkxMeshError("%s keeps only the game's render data, not its import data, so it can't be shown or imported again from the .ukx" % mesh_name)
        points, wedges, tris, infl = lod
    return {"points": points, "wedges": wedges, "tris": tris, "influences": infl,
            "bones": bones, "materials": mat_names, "scale": scale, "origin": origin, "rot": rot}


def _chunk(cid, size, items):
    return cid.encode().ljust(20, b"\0") + struct.pack("<3i", 0x1E83B9, size, len(items)) + b"".join(items)


def psk_bytes(mesh):
    """The mesh as a standard ActorX .psk (in .psk axes)."""
    pts = [struct.pack("<3f", x, -y, z) for x, y, z in mesh["points"]]
    tri_mat = {}
    for w0, w1, w2, m, aux, sm in mesh["tris"]:
        for w in (w0, w1, w2):
            tri_mat.setdefault(w, m)
    wed = [struct.pack("<HHff4B", pi, 0, u, v, tri_mat.get(i, 0), 0, 0, 0)
           for i, (pi, u, v) in enumerate(mesh["wedges"])]
    faces = [struct.pack("<3H2BI", w0, w2, w1, m, 0, sm) for w0, w1, w2, m, aux, sm in mesh["tris"]]   # Y flip reverses winding
    mats = [n.encode("latin-1")[:63].ljust(64, b"\0") + struct.pack("<6i", i, 0, 0, 0, 0, 0)
            for i, n in enumerate(mesh["materials"])]
    bones = []
    for name, par, ch, q, p in mesh["bones"]:
        bones.append(name.encode("latin-1")[:63].ljust(64, b"\0") + struct.pack("<3i", 0, ch, par)
                     + struct.pack("<4f", q[0], -q[1], q[2], -q[3]) + struct.pack("<3f", p[0], -p[1], p[2])
                     + struct.pack("<4f", 0, 0, 0, 0))
    weights = [struct.pack("<fii", w, pt, bn) for w, pt, bn in mesh["influences"]]
    data = (_chunk("ACTRHEAD", 0, []) + _chunk("PNTS0000", 12, pts) + _chunk("VTXW0000", 16, wed)
            + _chunk("FACE0000", 12, faces) + _chunk("MATT0000", 88, mats) + _chunk("REFSKELT", 120, bones)
            + _chunk("RAWWEIGHTS", 12, weights))
    return data


def first_mesh(ukx_path):
    return next((e[1] for e in package_index(ukx_path)[2] if e[0] == "SkeletalMesh"), None)

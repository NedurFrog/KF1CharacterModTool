"""
kf_meshexport.py - write a mesh from kf_ukxmesh.read_mesh as .obj or binary .fbx (7.4), in the same place,
size and facing as the .psk of it (axes: x, -y, z of the game).
"""
import math
import os
import struct


def _data(mesh):
    """Points (.psk axes), triangles as (corner wedges, material) wound counter-clockwise, and wedge UVs (v up)."""
    pts = [(x, -y, z) for x, y, z in mesh["points"]]
    tris = [((w0, w1, w2), m) for w0, w1, w2, m, aux, sm in mesh["tris"]]
    uvs = [(u, 1.0 - v) for pi, u, v in mesh["wedges"]]
    return pts, tris, uvs


def write_obj(mesh, path):
    """.obj (Y up, as importers expect) plus a .mtl naming its materials."""
    pts, tris, uvs = _data(mesh)
    wed = mesh["wedges"]
    mats = [n.replace(" ", "_") for n in mesh["materials"]]
    mtl = os.path.splitext(path)[0] + ".mtl"
    out = ["mtllib " + os.path.basename(mtl)]
    out += ["v %.6f %.6f %.6f" % (x, z, -y) for x, y, z in pts]
    out += ["vt %.6f %.6f" % uv for uv in uvs]
    for k, name in enumerate(mats):
        out.append("usemtl " + name)
        out += ["f " + " ".join("%d/%d" % (wed[w][0] + 1, w + 1) for w in c) for c, m in tris if m == k]
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(out) + "\n")
    with open(mtl, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("".join("newmtl %s\nKd 0.8 0.8 0.8\n\n" % n for n in mats))


# -- binary FBX --------------------------------------------------------------------------------------------------
class L(int):
    """A 64-bit integer property."""


def N(name, *props, kids=()):
    return (name, props, list(kids))


def _prop(v):
    if isinstance(v, L):
        return b"L" + struct.pack("<q", v)
    if isinstance(v, int):
        return b"I" + struct.pack("<i", v)
    if isinstance(v, float):
        return b"D" + struct.pack("<d", v)
    if isinstance(v, str):
        v = v.encode("utf-8")
        return b"S" + struct.pack("<I", len(v)) + v
    if isinstance(v, bytes):
        return b"R" + struct.pack("<I", len(v)) + v
    code, items = v                                  # ("i" | "d", list)
    raw = struct.pack("<%d%s" % (len(items), code), *items)
    return code.encode() + struct.pack("<3I", len(items), 0, len(raw)) + raw


def _node(node, at):
    name, props, kids = node
    pb = b"".join(_prop(p) for p in props)
    nm = name.encode()
    body = b""
    start = at + 13 + len(nm) + len(pb)
    for k in kids:
        body += _node(k, start + len(body))
    if kids:
        body += b"\0" * 13
    return struct.pack("<3IB", start + len(body), len(props), len(pb), len(nm)) + nm + pb + body


def _p(name, kind, label, flags, *values):
    return N("P", name, kind, label, flags, *values)


def _qmul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz)


def _matrix(q):
    x, y, z, w = q
    n = math.sqrt(x * x + y * y + z * z + w * w) or 1.0
    x, y, z, w = x / n, y / n, z / n, w / n
    return [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]


def _euler(m):
    """Degrees for FBX's default XYZ order (R = Rz * Ry * Rx)."""
    s = max(-1.0, min(1.0, -m[2][0]))
    y = math.asin(s)
    if abs(s) < 0.999999:
        x, z = math.atan2(m[2][1], m[2][2]), math.atan2(m[1][0], m[0][0])
    else:
        x, z = math.atan2(-m[1][2], m[1][1]), 0.0
    return [math.degrees(a) for a in (x, y, z)]


def _skeleton(bones):
    """Per bone: parent (-1 for a root), local euler + translation, and world rotation + position."""
    out, world = [], {}
    local = []
    for i, (name, par, ch, q, p) in enumerate(bones):
        par = -1 if par == i or i == 0 else par
        q = (q[0], -q[1], q[2], -q[3])               # as written to the .psk
        local.append((par, (-q[0], -q[1], -q[2], q[3]), (p[0], -p[1], p[2])))

    def solve(i):
        if i not in world:
            par, q, p = local[i]
            if par < 0:
                world[i] = (q, p)
            else:
                pq, pp = solve(par)
                r = _matrix(pq)
                world[i] = (_qmul(pq, q), tuple(pp[a] + sum(r[a][b] * p[b] for b in range(3)) for a in range(3)))
        return world[i]

    for i, (par, q, p) in enumerate(local):
        wq, wp = solve(i)
        out.append((par, _euler(_matrix(q)), p, _matrix(wq), wp))
    return out


def fbx_bytes(mesh, name):
    pts, tris, uvs = _data(mesh)
    wed = mesh["wedges"]
    ids = iter(range(1000, 10 ** 9))
    objects, links = [], []

    def add(kind, label, cls, sub, kids):
        i = L(next(ids))
        objects.append(N(kind, i, label + "\0\x01" + cls, sub, kids=kids))
        return i

    def link(child, parent):
        links.append(N("C", "OO", child, parent))

    def model(label, sub, t=(0.0, 0.0, 0.0), r=(0.0, 0.0, 0.0)):
        return add("Model", label, "Model", sub, [
            N("Version", 232),
            N("Properties70", kids=[_p("Lcl Translation", "Lcl Translation", "", "A", *map(float, t)),
                                    _p("Lcl Rotation", "Lcl Rotation", "", "A", *map(float, r))])])

    # mesh
    index = []
    for (a, b, c), m in tris:
        index += [wed[a][0], wed[b][0], ~wed[c][0]]
    geo = add("Geometry", name, "Geometry", "Mesh", [
        N("Vertices", ("d", [v for p in pts for v in p])),
        N("PolygonVertexIndex", ("i", index)),
        N("GeometryVersion", 124),
        N("LayerElementUV", 0, kids=[
            N("Version", 101), N("Name", "UVMap"),
            N("MappingInformationType", "ByPolygonVertex"), N("ReferenceInformationType", "IndexToDirect"),
            N("UV", ("d", [v for uv in uvs for v in uv])),
            N("UVIndex", ("i", [w for c, m in tris for w in c]))]),
        N("LayerElementMaterial", 0, kids=[
            N("Version", 101), N("Name", ""),
            N("MappingInformationType", "ByPolygon"), N("ReferenceInformationType", "IndexToDirect"),
            N("Materials", ("i", [m for c, m in tris]))]),
        N("Layer", 0, kids=[N("Version", 100)] + [
            N("LayerElement", kids=[N("Type", t), N("TypedIndex", 0)])
            for t in ("LayerElementUV", "LayerElementMaterial")])])
    mod = model(name, "Mesh")
    link(mod, L(0))
    link(geo, mod)
    for m in mesh["materials"]:
        mat = add("Material", m, "Material", "", [
            N("Version", 102), N("ShadingModel", "lambert"),
            N("Properties70", kids=[_p("DiffuseColor", "Color", "", "A", 0.8, 0.8, 0.8)])])
        link(mat, mod)

    # skeleton
    skel = _skeleton(mesh["bones"])
    root = model(name + "_rig", "Null")
    link(root, L(0))
    bone_ids, matrices = [], []
    for (bname, *_), (par, rot, pos, m, wp) in zip(mesh["bones"], skel):
        attr = add("NodeAttribute", bname, "NodeAttribute", "LimbNode", [N("TypeFlags", "Skeleton")])
        bone = model(bname, "LimbNode", pos, rot)
        link(attr, bone)
        bone_ids.append(bone)
        matrices.append((m, wp))
    for bone, (par, *_) in zip(bone_ids, skel):
        link(bone, bone_ids[par] if par >= 0 else root)

    # skin
    weights = {}
    for w, pt, bn in mesh["influences"]:
        weights.setdefault(bn, {}).setdefault(pt, 0.0)
        weights[bn][pt] += w
    skin = add("Deformer", name, "Deformer", "Skin", [N("Version", 101), N("Link_DeformAcuracy", 50.0)])
    link(skin, geo)
    ident = [1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0]
    poses = [N("PoseNode", kids=[N("Node", mod), N("Matrix", ("d", ident))])]
    for bn, (bone, (m, wp)) in enumerate(zip(bone_ids, matrices)):
        world = [m[0][0], m[1][0], m[2][0], 0, m[0][1], m[1][1], m[2][1], 0, m[0][2], m[1][2], m[2][2], 0,
                 wp[0], wp[1], wp[2], 1]
        inv = [m[0][0], m[0][1], m[0][2], 0, m[1][0], m[1][1], m[1][2], 0, m[2][0], m[2][1], m[2][2], 0]
        inv += [-sum(m[r][c] * wp[r] for r in range(3)) for c in range(3)] + [1]
        poses.append(N("PoseNode", kids=[N("Node", bone), N("Matrix", ("d", world))]))
        hit = weights.get(bn, {})
        cl = add("Deformer", mesh["bones"][bn][0], "SubDeformer", "Cluster", [
            N("Version", 100), N("UserData", "", ""),
            N("Indexes", ("i", list(hit))), N("Weights", ("d", list(hit.values()))),
            N("Transform", ("d", inv)), N("TransformLink", ("d", world))])
        link(cl, skin)
        link(bone, cl)
    add("Pose", name, "Pose", "BindPose", [N("Type", "BindPose"), N("Version", 100),
                                            N("NbPoseNodes", len(poses)), *poses])

    counts = {}
    for o in objects:
        counts[o[0]] = counts.get(o[0], 0) + 1
    settings = [_p(k, "int", "Integer", "", v) for k, v in (
        ("UpAxis", 2), ("UpAxisSign", 1), ("FrontAxis", 1), ("FrontAxisSign", -1),
        ("CoordAxis", 0), ("CoordAxisSign", 1))]
    settings.append(_p("UnitScaleFactor", "double", "Number", "", 100.0))
    top = [
        N("FBXHeaderExtension", kids=[N("FBXHeaderVersion", 1003), N("FBXVersion", 7400)]),
        N("GlobalSettings", kids=[N("Version", 1000), N("Properties70", kids=settings)]),
        N("Definitions", kids=[N("Version", 100), N("Count", len(objects))] +
          [N("ObjectType", k, kids=[N("Count", v)]) for k, v in counts.items()]),
        N("Objects", kids=objects),
        N("Connections", kids=links),
    ]
    out = bytearray(b"Kaydara FBX Binary  \x00\x1a\x00" + struct.pack("<I", 7400))
    for n in top:
        out += _node(n, len(out))
    out += b"\0" * 13
    out += bytes.fromhex("fabcab09d0c8d466b176fb831cf7267e") + b"\0" * 4
    out += b"\0" * (16 - len(out) % 16)
    out += struct.pack("<I", 7400) + b"\0" * 120 + bytes.fromhex("f85a8c6adef5d97eece90ce3758f290b")
    return bytes(out)

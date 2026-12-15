"""Turn a UCC-built .u (script class + imported SkeletalMesh) into a clean .ukx.
Keeps every byte in place (so internal file offsets stay valid), drops the script
exports from the export table, blanks their data, and writes the British_Soldier1
'pasted' bounds into each mesh."""
import struct
from ue2pkg import load, R

SOLDIER_BOX = (-50.0, -35.0, -10.0, 50.0, 35.0, 125.0)
SOLDIER_SPHERE_RADIUS = 100.0


def compact(v):
    out = bytearray(); neg = v < 0; v = abs(v)
    b0 = (0x80 if neg else 0) | (v & 0x3F); v >>= 6
    if v: b0 |= 0x40
    out.append(b0)
    while v:
        b = v & 0x7F; v >>= 7
        if v: b |= 0x80
        out.append(b)
    return bytes(out)


def convert(src, dst):
    b, h, names, imps, exps = load(src)
    N = lambda i: names[i][0]
    def cls_name(e):
        c = e['cls']
        return 'Class' if c == 0 else (N(imps[-c - 1]['name']) if c < 0 else N(exps[c - 1]['name']))
    keep = [i for i, e in enumerate(exps) if cls_name(e) == 'SkeletalMesh']
    if not keep:
        raise SystemExit('no SkeletalMesh in ' + src)
    if keep != list(range(len(exps) - len(keep), len(exps))):
        raise SystemExit('meshes are not the last exports - export refs would shift')
    data = bytearray(b[:h['eoff']])
    for i, e in enumerate(exps):
        if i not in keep and e['size']:
            data[e['off']:e['off'] + e['size']] = bytes(e['size'])   # blank script bytes
    from kf_voice import _skip_props
    plain = [n for n, _ in names]
    for i in keep:
        e = exps[i]
        o = _skip_props(b, e['off'], plain)    # past the tagged properties (usually none)
        struct.pack_into('<6f', data, o, *SOLDIER_BOX)
        struct.pack_into('<f', data, o + 25 + 12, SOLDIER_SPHERE_RADIUS)
    table = bytearray()
    for i in keep:
        e = exps[i]
        table += compact(e['cls']) + compact(e['sup']) + struct.pack('<i', e['outer'])
        table += compact(e['name']) + struct.pack('<I', e['flags']) + compact(e['size'])
        table += compact(e['off']) if e['size'] else b''
    eoff = len(data)
    data += table
    struct.pack_into('<ii', data, 20, len(keep), eoff)              # export count/offset
    gc = struct.unpack_from('<i', data, 52)[0]                      # generation count
    if gc >= 1:
        struct.pack_into('<i', data, 56 + 8 * (gc - 1), len(keep))  # latest generation
    open(dst, 'wb').write(data)
    return [N(exps[i]['name']) for i in keep]


if __name__ == '__main__':
    import sys
    print(convert(sys.argv[1], sys.argv[2]))

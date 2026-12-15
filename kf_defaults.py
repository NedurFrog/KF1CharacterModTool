"""
kf_defaults.py - things read from the player's KF install:

  * the Portrait / first-person sleeves Corporal Lewis uses (what "Clear" falls back to):
      System\\Corporal_Lewis.upl  Portrait=KFPortraits.gasmask_portrait, species=KFmod.SoldierSpecies
      species SleeveTexture default (walking up the class parents in KFMod.u)
  * resolving a material (Shader / Combiner / Texture) in a .utx down to a texture to preview
"""
import os
import re

from kf_utx import _package_tables, _Reader, package_imports, object_refs, extract_texture_dds

FALLBACK = {"portrait": "KFPortraits.gasmask_portrait",
            "sleeves": "KF_Weapons_Trip_T.hands.hands_1stP_military_diff"}


_CDO_MEM = {}


def _class_default_object(u_path, class_name, prop):
    """Memoised (in memory only) wrapper: the same stock packages are asked about again and again."""
    try:
        st = os.stat(u_path)
        key = (u_path, st.st_mtime_ns, st.st_size, class_name.lower(), prop)
    except OSError:
        return _class_default_object_raw(u_path, class_name, prop)
    if key not in _CDO_MEM:
        _CDO_MEM[key] = _class_default_object_raw(u_path, class_name, prop)
    return _CDO_MEM[key]


def _class_default_object_raw(u_path, class_name, prop):
    """Object referenced by `prop` in a class's defaults inside a .u, following parent classes."""
    b = open(u_path, "rb").read()
    r = _Reader(b, 12)
    ncount, noff, ecount, eoff, icount, ioff = [r.i32() for _ in range(6)]
    names, _ = _package_tables(b)
    imps = package_imports(u_path)
    r.p = eoff
    exps = []
    for _ in range(ecount):
        cls, sup = r.ci(), r.ci(); outer = r.i32(); name = r.ci(); r.i32(); size = r.ci()
        off = r.ci() if size > 0 else 0
        exps.append((cls, sup, names[name], size, off))

    def full(i):
        parts = []
        while i < 0:
            c, outer, n = imps[-i - 1]
            parts.append(n)
            i = outer
        return ".".join(reversed(parts))

    try:
        pidx = names.index(prop)
    except ValueError:
        return None
    pat = bytearray()
    v = pidx
    b0 = v & 0x3F; v >>= 6
    if v:
        b0 |= 0x40
    pat.append(b0)
    while v:
        x = v & 0x7F; v >>= 7
        if v:
            x |= 0x80
        pat.append(x)
    pat = bytes(pat)
    target = next((i for i, e in enumerate(exps) if e[0] == 0 and e[2].lower() == class_name.lower()), None)
    seen = set()
    while target is not None and target not in seen:
        seen.add(target)
        cls, sup, name, size, off = exps[target]
        d = b[off:off + size]
        p = d.find(pat)
        while p >= 0:
            if p + len(pat) < len(d) and d[p + len(pat)] & 0xF == 5:
                val = _Reader(d, p + len(pat) + 1).ci()
                if val < 0:
                    return full(val)
            p = d.find(pat, p + 1)
        target = sup - 1 if sup > 0 else None
    return None


def lewis_defaults(kf_dir):
    """{'portrait': 'Pkg.Group.Tex', 'sleeves': 'Pkg.Group.Tex'} used by Corporal_Lewis."""
    out = dict(FALLBACK)
    system = os.path.join(kf_dir or "", "System")
    try:
        upl = open(os.path.join(system, "Corporal_Lewis.upl"), encoding="latin-1").read()
        m = re.search(r"Portrait=([\w.]+)", upl)
        if m:
            out["portrait"] = m.group(1)
        m = re.search(r"species=(\w+)\.(\w+)", upl, re.I)
        if m:
            u = os.path.join(system, m.group(1) + ".u")
            if not os.path.isfile(u):
                u = next((os.path.join(system, f) for f in os.listdir(system)
                          if f.lower() == m.group(1).lower() + ".u"), u)
            sleeve = _class_default_object(u, m.group(2), "SleeveTexture")
            if sleeve:
                out["sleeves"] = sleeve
    except OSError:
        pass
    return out


_SLEEVE_LIST_VERSION = 4
_SLEEVE_NAMES = {"hands_1stp_military_diff": "Corporal Lewis", "hands_1stp_riot_d": "Police Briar/Davin"}


def _system_signature(system):
    """Name, size and date of every .upl / .u in System: when none changed the remembered list is good."""
    import hashlib
    h = hashlib.sha1(str(_SLEEVE_LIST_VERSION).encode())
    for fn in sorted(os.listdir(system), key=str.lower):
        if fn.lower().endswith((".upl", ".u")):
            try:
                st = os.stat(os.path.join(system, fn))
            except OSError:
                continue
            h.update(("%s|%d|%d;" % (fn.lower(), st.st_size, st.st_mtime_ns)).encode())
    return h.hexdigest()


def official_sleeves(kf_dir):
    """The official sleeve textures (remembered in the settings; System is only scanned when it changed)."""
    import kf_paths
    system = os.path.join(kf_dir or "", "System")
    if not os.path.isdir(system):
        return []
    sig = _system_signature(system)
    st = kf_paths.load_settings()
    mem = st.get("official_sleeves") or {}
    if mem.get("sig") == sig and mem.get("dir") == os.path.normcase(os.path.abspath(kf_dir)) and isinstance(mem.get("items"), list):
        return mem["items"]
    items = _scan_official_sleeves(kf_dir)
    st["official_sleeves"] = {"sig": sig, "dir": os.path.normcase(os.path.abspath(kf_dir)), "items": items}
    try:
        kf_paths.save_settings(st)
    except OSError:
        pass
    return items


def _scan_official_sleeves(kf_dir):
    """All official SleeveTexture refs used by vanilla .upl -> species in System."""
    import kf_charmod as cm
    system = os.path.join(kf_dir or "", "System")
    stock_u = cm.STOCK_PACKAGES
    u_files = {f.lower(): os.path.join(system, f) for f in os.listdir(system) if f.lower().endswith(".u")}
    by_ref = {}
    for fn in sorted(os.listdir(system), key=str.lower):
        if not fn.lower().endswith(".upl") or fn.lower() in __import__("kf_paths").UNUSABLE_UPL:
            continue
        try:
            lines = open(os.path.join(system, fn), encoding="latin-1").read().splitlines()
        except OSError:
            continue
        for line in lines:
            s = line.strip().lstrip("/")
            if not s.lower().startswith("player=(") or ")" not in s:
                continue
            m_sp = re.search(r"species=([\w.]+)", s, re.I)
            if not m_sp or "." not in m_sp.group(1):
                continue
            sp_pkg, sp_cls = m_sp.group(1).split(".", 1)
            if sp_pkg.lower() not in stock_u:
                continue
            u_path = u_files.get(sp_pkg.lower() + ".u")
            if not u_path:
                continue
            sl = _class_default_object(u_path, sp_cls, "SleeveTexture")
            if not sl:
                continue
            m_dn = re.search(r'DefaultName=("([^"]*)"|[^,)]+)', s, re.I)
            cname = (m_dn.group(2) if m_dn and m_dn.group(2) is not None else (m_dn.group(1) if m_dn else fn[:-4])).replace("_", " ").strip()
            k = sl.lower()
            if k not in by_ref:
                by_ref[k] = {"ref": sl, "chars": []}
            if cname and cname not in by_ref[k]["chars"]:
                by_ref[k]["chars"].append(cname)
    out = []
    for item in sorted(by_ref.values(), key=lambda x: (x["chars"][0].lower() if x["chars"] else "", x["ref"].lower())):
        tex_name = item["ref"].split(".")[-1]
        chars = item["chars"]
        shown = ", ".join(chars[:2]) + (" +%d" % (len(chars) - 2) if len(chars) > 2 else "")
        item["label"] = _SLEEVE_NAMES.get(tex_name.lower()) or shown or tex_name           # the character name(s) only
        out.append(item)
    return out


def find_utx(kf_dir, package):
    """The package file holding `package`'s materials: Textures\\<pkg>.utx, or - since a mod can
    keep its textures inside its mesh or static mesh package - Animations\\<pkg>.ukx / StaticMeshes\\<pkg>.usx."""
    for folder, ext in (("Textures", ".utx"), ("Animations", ".ukx"), ("StaticMeshes", ".usx")):
        d = os.path.join(kf_dir or "", folder)
        p = os.path.join(d, package + ext)
        if os.path.isfile(p):
            return p
        if os.path.isdir(d):
            for f in os.listdir(d):
                if f.lower() == (package + ext).lower():
                    return os.path.join(d, f)
    return None


def texture_dds_bytes(kf_dir, full_ref):
    """.dds bytes of 'Pkg.Group.Name' (following Shader/Combiner links); None if not possible."""
    parts = full_ref.split(".")
    utx = find_utx(kf_dir, parts[0])
    if not utx:
        return None
    name = parts[-1]
    for _ in range(4):                               # Shader -> Diffuse, Combiner -> Material1 ...
        d = extract_texture_dds(utx, name)
        if d:
            return d
        refs = object_refs(utx, name)
        nxt = refs.get("Diffuse") or refs.get("Material1") or refs.get("Material") or refs.get("Material2")
        if not nxt:
            return None
        name = nxt
    return None

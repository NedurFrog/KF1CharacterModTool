#!/usr/bin/env python3
"""
KF1CharacterModTool - import a .psk, assign textures, set scale, Create Character.

  python kf_character_tool.py            app window (needs: pip install pywebview)
  python kf_character_tool.py --browser  same UI in a web browser instead (file dialogs via tkinter)
"""
import base64
import io
import json
import os
import shutil
import struct
import sys
import subprocess
import threading
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import kf_paths                  # noqa: E402
import kf_charmod as cm          # noqa: E402
import kf_charbuild as cb        # noqa: E402
import kf_anim                   # noqa: E402
import kf_uiart                  # noqa: E402
import kf_defaults               # noqa: E402
import kf_gamedata               # noqa: E402
import kf_meshexport             # noqa: E402
import kf_ukxmesh                # noqa: E402
import kf_vfs                    # noqa: E402
import kf_voice                  # noqa: E402
import kf_compile                # noqa: E402




def setup_paths():
    """Point the build code at this PC's KF folder and at Template files (yours or bundled)."""
    kf = kf_paths.find_kf_dir(cm.KF_DIR)
    if kf:
        cm.KF_DIR = kf
        cm.purge_steam_appid()
    user_tpl = cm.TEMPLATE_DIR
    if not os.path.isdir(os.path.join(user_tpl, "CharacterMod", "Classes")):
        cm.TEMPLATE_DIR = os.path.join(kf_paths.ASSETS, "Template")
    tex = os.path.join(user_tpl, "Textures")
    cb.PLACEHOLDER = {
        key: kf_paths.prefer(os.path.join(tex, fn), os.path.join("Template", "Textures", fn))
        for key, fn in (("mask", "Character_M.dds"), ("portrait", "Character_Portrait.dds"),
                        ("sleeves", "Character_FirstPersonSleeves_D.dds"))}
    return bool(kf)
from kf_utx import (_package_tables, read_dds, object_props, TEXTURE_FLAGS, DDSError, list_textures, extract_texture_dds,   # noqa: E402
                    mesh_materials, object_refs)
import re                        # noqa: E402

WEB = kf_paths.WEB


class Api:
    def __init__(self):
        self._window = None
        self._quit = False
        self._voice_touched = set()        # characters whose voice state was written in this run
        self._lines = []
        self._running = False
        self._ok = True
        self._lock = threading.Lock()
        self._last_dir = {"psk": cm.MODDING_DIR, "dds": cm.MODDING_DIR}

    # -- closing the window ---------------------------------------------------
    def quit_app(self):
        try:
            self._drop_unsaved_voice()
        except Exception:  # noqa: BLE001  - never keeps the window from closing
            traceback.print_exc()
        self._quit = True
        self._window.destroy()

    def _drop_unsaved_voice(self):
        """Closing discards voice edits that were not saved: the next run loads the saved .uax again."""
        for name in self._voice_touched:
            proj = kf_paths.load_project(name)
            state = (proj or {}).get("voice")
            if not (state and state.get("dirty")):
                continue
            uax = state.get("uax")
            if uax and os.path.isfile(os.path.join(cm.KF_DIR, "Sounds", uax)):
                proj["voice"] = {"uax": uax, "reload": True}
            else:                                  # a voicepack that was never written: nothing to go back to
                del proj["voice"]
            kf_paths.save_project(proj)

    def _ask_quit(self):
        """The page shows the question when something is unsaved; otherwise (or if it can't answer) the window closes."""
        try:
            asked = self._window.evaluate_js("window.__quitCheck ? window.__quitCheck() : false")
        except Exception:  # noqa: BLE001
            asked = False
        if not asked:
            self.quit_app()

    # -- config ---------------------------------------------------------------
    def config(self):
        return {"ref_scale": cb.REF_SCALE, "ref_tz": cb.REF_TRANSLATION_Z, "kf_dir": cm.KF_DIR,
                "kf_ok": kf_paths.is_kf_dir(cm.KF_DIR),
                "missing_placeholders": [p for p in cb.PLACEHOLDER.values() if not os.path.exists(p)],
                "mask_default": cb.PLACEHOLDER["mask"],
                "last": kf_paths.load_settings().get("last"),
                "volume": kf_paths.load_settings().get("volume", 0.2),
                "dup_texture": kf_paths.load_settings().get("dup_texture", True),
                "u_extracted": sorted(__import__("kf_convert").hidden(cm.KF_DIR)) if cm.KF_DIR else [],
                "game_refs": {k: v["label"] for k, v in kf_vfs.GAME_REFS.items()}}

    def set_setting(self, key, value):
        """Small remembered settings: 'last' (character to reopen), 'volume'."""
        if key not in ("last", "volume", "fp_favs", "dup_texture", "u_extracted"):
            return False
        st = kf_paths.load_settings()
        st[key] = value
        kf_paths.save_settings(st)
        return True

    def source_exists(self, path):
        """Is the .psk / .ukx a character was imported from still where it was?"""
        f = path[len(kf_vfs.MESH):].rsplit("|", 1)[0] if path.startswith(kf_vfs.MESH) else path
        return {"exists": os.path.isfile(f), "file": f}

    def choose_kf_dir(self):
        """Folder dialog for the Killing Floor install; remembered in settings.json."""
        start = cm.KF_DIR if os.path.isdir(cm.KF_DIR or "") else "C:\\"
        if self._window is not None:
            import webview
            mode = webview.FileDialog.FOLDER if hasattr(webview, "FileDialog") else webview.FOLDER_DIALOG
            res = self._window.create_file_dialog(mode, directory=start)
            path = res[0] if res else None
        else:
            import tkinter
            from tkinter import filedialog
            root = tkinter.Tk(); root.withdraw(); root.attributes("-topmost", True)
            path = filedialog.askdirectory(initialdir=start) or None
            root.destroy()
        if not path:
            return {"ok": kf_paths.is_kf_dir(cm.KF_DIR), "kf_dir": cm.KF_DIR}
        if not kf_paths.is_kf_dir(path):
            return {"ok": False, "kf_dir": cm.KF_DIR,
                    "error": "%s is not a Killing Floor folder (no System\\KillingFloor.exe)" % path}
        cm.KF_DIR = os.path.normpath(path)
        cm.purge_steam_appid()
        st = kf_paths.load_settings(); st["kf_dir"] = cm.KF_DIR; kf_paths.save_settings(st)
        return {"ok": True, "kf_dir": cm.KF_DIR}

    def ui_art(self):
        """KF's own button/border/cursor textures from the KF folder (empty if unavailable)."""
        if getattr(self, "_art_dir", None) != cm.KF_DIR:
            self._art = kf_uiart.load_ui_art(cm.KF_DIR) if kf_paths.is_kf_dir(cm.KF_DIR) else {}
            self._art_dir = cm.KF_DIR
        return self._art

    def default_extras(self):
        """What 'Clear' falls back to: Corporal Lewis's Portrait and sleeves (ref + preview .dds)."""
        if getattr(self, "_defaults_dir", None) != cm.KF_DIR:
            out = {}
            if kf_paths.is_kf_dir(cm.KF_DIR):
                for key, ref in kf_defaults.lewis_defaults(cm.KF_DIR).items():
                    dds = kf_vfs.game(ref) if kf_vfs.exists(kf_vfs.game(ref)) else None
                    out[key] = {"ref": ref, "dds": dds}
            self._defaults, self._defaults_dir = out, cm.KF_DIR
        return self._defaults

    def startup_timing(self):
        """[(call, seconds)] of the calls that took 0.3 s or more so far (shown in the Log tab)."""
        return [(n, round(s, 2)) for n, s in getattr(self, "_slow", [])]

    def official_sleeves(self):
        """All official SleeveTextures referenced by vanilla .upl -> species."""
        if getattr(self, "_off_sleeves_dir", None) != cm.KF_DIR:
            out = []
            if kf_paths.is_kf_dir(cm.KF_DIR):
                for item in kf_defaults.official_sleeves(cm.KF_DIR):
                    ref = item["ref"]
                    out.append({"ref": ref, "dds": kf_vfs.game(ref),     # the texture is loaded only when it is shown
                                "label": item["label"], "chars": item["chars"]})
            self._off_sleeves, self._off_sleeves_dir = out, cm.KF_DIR
        return self._off_sleeves

    def soldier_preview(self):
        """British_Soldier1 (UModel export) wearing Corporal Lewis's skins, for the size comparison."""
        st = kf_paths.load_settings()
        cands = [st.get("soldier_psk")]            # the game's own KF_Soldier_Trip.ukx is read first (above)
        path = None
        game = os.path.join(cm.KF_DIR or "", "Animations", "KF_Soldier_Trip.ukx")
        if os.path.isfile(game):
            try:
                path = kf_vfs.mesh(game, "British_Soldier1")
                kf_vfs.read_bytes(path)
            except Exception:  # noqa: BLE001
                path = None
        path = path or next((c for c in cands if c and os.path.isfile(c)), None)
        if not path:
            return {"need_pick": True, "expected": "British_Soldier1.psk"}
        g = self.load_psk(path)
        if g.get("error"):
            return g
        skins = kf_gamedata.lewis_skins(cm.KF_DIR) if kf_paths.is_kf_dir(cm.KF_DIR) else [None, None]
        g["textures"] = []
        for i, m in enumerate(g["materials"]):
            dds = None
            if kf_paths.is_kf_dir(cm.KF_DIR):
                for ref in ([skins[i]] if i < 2 else []) + ["KF_Soldier_Trip_T." + m]:
                    dds = kf_vfs.game(ref) if ref and kf_vfs.exists(kf_vfs.game(ref)) else None
                    if dds:
                        break
            g["textures"].append(dds)
        return g

    def choose_soldier_psk(self):
        path = self.pick_file("psk")
        if not path:
            return {"ok": False}
        st = kf_paths.load_settings(); st["soldier_psk"] = path; kf_paths.save_settings(st)
        return {"ok": True}

    def describe(self, path):
        return {"name": kf_vfs.display_name(path), "where": kf_vfs.describe(path)}

    @staticmethod
    def _is_disk_picture(path):
        import kf_tex
        return bool(path) and not kf_vfs.is_virtual(path) and kf_tex.is_image(path)

    def dds_info(self, path):
        try:
            if self._is_disk_picture(path):                  # a picture: what it will be saved as, without converting it now
                import kf_tex
                from PIL import Image
                im = Image.open(path)
                alpha = im.mode in ("RGBA", "LA", "PA", "La", "RGBa") or (im.mode == "P" and "transparency" in im.info)
                return {"w": kf_tex._pow2(im.width), "h": kf_tex._pow2(im.height), "fmt": kf_tex.forced(path) or ("DXT5" if alpha else "DXT1")}
            d = read_dds(kf_vfs.read_bytes(path), kf_vfs.display_name(path))
            return {"w": d["width"], "h": d["height"], "fmt": d["fourcc"]}
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}

    def tex_override(self, path, src):
        """Reimport of a saved texture: the same texture (name, place, everything using it) gets the file's picture."""
        try:
            import kf_tex
            if not path.startswith(kf_vfs.GAME):
                return {"error": "not a saved texture"}
            if kf_tex.is_image(src):
                data = kf_tex.read(src)
            else:
                with open(src, "rb") as fh:
                    data = fh.read()
                read_dds(data, os.path.basename(src))
            kf_vfs.override_texture(path, data)
            return {"ok": True}
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}

    def tex_format_set(self, path, fmt):
        """Properties window: makes a texture this DXT format. Returns the path that now holds it: the same one for a
        picture not saved yet, else its remembered picture file or an in-memory copy, which replaces it like a Reimport."""
        try:
            import kf_tex
            if fmt not in kf_tex.FORMATS:
                return {"error": "Unknown format"}
            if self._is_disk_picture(path):
                kf_tex.force(path, fmt)
                return {"path": path}
            if path.startswith(kf_vfs.GAME):
                src = kf_paths.source_of(path)
                if src and os.path.isfile(src) and kf_tex.is_image(src):
                    kf_tex.force(src, fmt)
                    kf_vfs.override_texture(path, kf_tex.read(src))
                    return {"path": path}
            from PIL import Image
            im = Image.open(io.BytesIO(kf_vfs.read_bytes(path))).convert("RGBA")
            buf = io.BytesIO()
            im.save(buf, "PNG", compress_level=1)
            dds = kf_tex.image_to_dds(buf.getvalue(), kf_vfs.display_name(path), fmt)
            if path.startswith(kf_vfs.GAME):
                kf_vfs.override_texture(path, dds)
                return {"path": path}
            return {"path": kf_vfs.put_memtex(os.path.splitext(kf_vfs.display_name(path))[0], dds)}
        except Exception as e:  # noqa: BLE001
            return {"error": "can't change the format: %s" % e}

    # -- character menu -------------------------------------------------------
    # Everything here comes from the KF folder only: System\*.u under 20 KB (custom
    # character packages) and System\*.upl, then the packages those point at.
    def list_characters(self):
        kf = cm.KF_DIR
        if not kf_paths.is_kf_dir(kf):
            return []
        try:
            chars = kf_gamedata.list_characters(kf)
        except Exception as e:  # noqa: BLE001
            self._lines.append("! reading characters: %s" % e)
            return []
        for c in chars:
            c["has_ukx"] = kf_gamedata.ukx_exists(kf, c["mesh"])
            c["in_u"] = c["has_ukx"] and kf_gamedata.mesh_in_u(kf, c["mesh"])          # the mesh sits inside the author's .u
        return chars

    def character_portrait(self, ref):
        st = kf_gamedata.texture_status(cm.KF_DIR, ref)
        if not st["dds"]:
            return {"error": st["problem"]}
        return {"data": base64.b64encode(kf_vfs.read_bytes(st["dds"])).decode()}

    def open_character(self, entry):
        """Name, description, scale and the .psk remembered from the last save (if any)."""
        kf = cm.KF_DIR
        proj = kf_paths.load_project(entry["name"]) or {}
        psk = proj.get("psk") if proj.get("psk") and not kf_vfs.is_virtual(proj["psk"]) and os.path.isfile(proj["psk"]) else None
        mesh_error = None
        if entry.get("has_ukx"):
            pkg, mesh = entry["mesh"].split(".", 1)
            try:
                err = kf_gamedata.mesh_rig_error(kf_gamedata.mesh_file(kf, pkg) or os.path.join(kf, "Animations", pkg + ".ukx"), mesh)
            except Exception:  # noqa: BLE001
                err = None                               # unreadable: reported below
            if err:
                return {"error": err}
        if not psk and entry.get("has_ukx"):
            try:
                psk = kf_vfs.mesh(kf_gamedata.mesh_file(kf, entry["mesh"].split(".")[0]),
                                  entry["mesh"].split(".", 1)[1])
                kf_vfs.read_bytes(psk)
            except Exception as e:  # noqa: BLE001
                psk, mesh_error = None, str(e)
        scale = kf_gamedata.mesh_scale(kf, entry["mesh"]) if entry.get("has_ukx") else None
        return {"name": entry["name"], "label": entry.get("label"), "bio": entry.get("bio") or "",
                "scale": scale or proj.get("scale") or cb.REF_SCALE, "psk": psk,
                "has_ukx": entry.get("has_ukx"), "mesh_error": mesh_error}

    def character_textures(self, entry, psk):
        """What the game would use for each .psk slot, Portrait and sleeves - read from the game
        packages only. Anything the game can't find is reported (and stays red in the tool)."""
        kf = cm.KF_DIR
        lewis = self.default_extras()
        entry = dict(entry, sleeves=self._chosen_sleeves(entry["mesh"]) or entry.get("sleeves"))
        materials = cb.read_psk(psk)["materials"] if kf_vfs.exists(psk) else []
        problems = []
        if entry.get("unregistered"):
            self._lines.append("%s: nothing in System (no .upl line or character record) registers %s - "
                               "mesh, textures and portrait were taken from %s.ukx"
                               % (entry["label"], entry["species"], entry["mesh"].split(".")[0]))
        if not entry.get("has_ukx"):
            problems.append("Animations\\%s.ukx is missing" % entry["mesh"].split(".")[0])
        # Skins[0] = BodySkin, Skins[1] = FaceSkin; further slots keep the mesh's own materials
        skins = [entry.get("body"), entry.get("face")]
        extra = {}
        if entry.get("has_ukx"):
            ukx = kf_gamedata.mesh_file(kf, entry["mesh"].split(".")[0])
            for cls, name, tp in mesh_materials(ukx):
                if tp:
                    extra.setdefault(name.lower(), tp + "." + name)
                    extra.setdefault(cb.slot_base(entry["name"], name).lower(), tp + "." + name)
        slots = []
        for i, m in enumerate(materials):
            ref = skins[i] if i < 2 and skins[i] else (extra.get(m.lower()) or extra.get(cb.slot_base(entry["name"], m).lower()))
            st = kf_gamedata.texture_status(kf, ref) if ref else {"ref": None, "dds": None, "cls": None,
                                                                          "problem": "no material found for this slot"}
            if st["problem"]:
                problems.append("Slot %d (%s): %s" % (i, m, st["problem"]))
            slot = {"material": m, "dds": st["dds"], "cls": "Texture", "ref": st["ref"]}
            if st["dds"]:
                slot.update(self._material_from_game(kf, st["ref"], problems, "Slot %d (%s)" % (i, m)))
            slots.append(slot)
        out = {"slots": slots, "problems": problems, "sleeves_ref": entry.get("sleeves")}
        for key, label in (("portrait", "Portrait"), ("sleeves", "First person sleeves")):
            ref = entry.get(key)
            if not ref or (lewis.get(key) and ref.lower() == (lewis[key].get("ref") or "").lower()):
                out[key] = None                    # Corporal Lewis's = the tool's default
                continue
            if key == "sleeves" and kf_compile.is_official_sleeves(ref):
                out[key], out["sleeves_official"] = None, True      # the game's own: only ever named, never copied
                continue
            st = kf_gamedata.texture_status(kf, ref)
            if st["problem"]:
                problems.append("%s: %s" % (label, st["problem"]))
            out[key] = st["dds"]
        return out

    @staticmethod
    def _material_from_game(kf, ref, problems, where):
        """Class and properties of a game material, as the Detail panel edits them."""
        utx = kf_defaults.find_utx(kf, ref.split(".")[0])
        cls, props = object_props(utx, ref.split(".")[-1]) if utx else (None, {})

        def path(r, label):
            if not r:
                return None
            if r.split(".")[-1].lower() in kf_vfs.GAME_REFS:          # e.g. weapon_reflection_env
                return kf_vfs.REF + r.split(".")[-1].lower()
            p = kf_vfs.game(r)
            if kf_vfs.exists(p):
                return p
            problems.append("%s: %s %s can't be read" % (where, label, r))
            return None

        def flags_of(r):
            if not r:
                return {}
            u = kf_defaults.find_utx(kf, r.split(".")[0])
            c, pr = object_props(u, r.split(".")[-1]) if u else (None, {})
            return {f: bool(pr.get(f)) for f in TEXTURE_FLAGS} if c == "Texture" else {}

        if cls == "Shader":
            return {"cls": "Shader", "dds": path(props.get("Diffuse"), "Diffuse") or kf_vfs.game(ref),
                    "flags": flags_of(props.get("Diffuse")),
                    "shader": {"opacity": path(props.get("Opacity"), "Opacity"),
                               "selfillum": path(props.get("SelfIllumination"), "SelfIllumination"),
                               "selfillum_mask": path(props.get("SelfIlluminationMask"), "SelfIlluminationMask"),
                               "output_blending": props.get("OutputBlending", 0),
                               "two_sided": bool(props.get("TwoSided"))}}
        if cls == "Combiner":
            return {"cls": "Combiner", "dds": path(props.get("Material1"), "Material1") or kf_vfs.game(ref),
                    "flags": flags_of(props.get("Material1")),
                    "combiner": {"combine_op": props.get("CombineOperation", 0),
                                 "alpha_op": props.get("AlphaOperation", 0),
                                 "material2": path(props.get("Material2"), "Material2"),
                                 "mask": path(props.get("Mask"), "Mask"),
                                 "invert_mask": bool(props.get("InvertMask")),
                                 "modulate2x": bool(props.get("Modulate2X")),
                                 "modulate4x": bool(props.get("Modulate4X"))}}
        return {"cls": "Texture", "flags": flags_of(ref) if cls == "Texture" else {}}

    # -- first-person sleeves preview: KF_Weapons_Trip.9mm_Trip -----------------
    def _fp_cat(self):
        """The official first-person weapons, scanned once from KFMod.u and the Animations folder and shipped
        in assets/fp_weapons.json - no game scan at run time."""
        if getattr(self, "_fpcat", None) is None:
            try:
                with open(os.path.join(kf_paths.ASSETS, "fp_weapons.json"), encoding="utf-8") as f:
                    self._fpcat = json.load(f)
            except Exception:  # noqa: BLE001
                self._fpcat = []
        return self._fpcat

    def fp_weapons(self):
        return [{"cls": w["cls"], "label": w["label"], "perk": w.get("perk", "Other"), "anims": [a[0] for a in w["anims"]]}
                for w in self._fp_cat()]

    FP_PERK_ICONS = {"Medic": "KillingFloorHUD.Perks.Perk_Medic", "Support": "KillingFloorHUD.Perks.Perk_Support",
                     "Sharpshooter": "KillingFloorHUD.Perks.Perk_SharpShooter", "Commando": "KillingFloorHUD.Perks.Perk_Commando",
                     "Berserker": "KillingFloorHUD.Perks.Perk_Berserker", "Firebug": "KillingFloorHUD.Perks.Perk_Firebug",
                     "Demolitions": "KillingFloor2HUD.Perk_Icons.Perk_Demolition"}

    def fp_perk_icons(self):
        """The perks' HUD icons as small PNGs (data URLs), read from the game's own textures and kept in
        memory only. The chevron under each symbol is cut off so the symbol can be shown bigger."""
        if getattr(self, "_perk_icons_dir", None) == cm.KF_DIR:
            return self._perk_icons
        import base64
        from PIL import Image
        out = {}
        for k, ref in self.FP_PERK_ICONS.items():
            try:
                p = kf_vfs.game(ref)
                if not kf_vfs.exists(p):
                    continue
                im = Image.open(io.BytesIO(kf_vfs.read_bytes(p))).convert("RGBA")
                if im.size == (256, 256):
                    al = bytearray(im.getchannel("A").tobytes())
                    for x in range(66, 190):          # the chevron: a band ~32 px tall above the lowest ink
                        last = -1
                        for y in range(255, -1, -1):
                            if al[y * 256 + x] > 0:
                                last = y
                                break
                        if last >= 0:
                            for y in range(max(0, last - 34), last + 1):
                                al[y * 256 + x] = 0
                    im.putalpha(Image.frombytes("L", (256, 256), bytes(al)))
                box = im.getchannel("A").point(lambda v: 255 if v > 8 else 0).getbbox()
                if box:
                    im = im.crop(box)
                side = max(im.size)
                sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
                sq.paste(im, ((side - im.width) // 2, (side - im.height) // 2))
                buf = io.BytesIO()
                sq.resize((64, 64), Image.LANCZOS).save(buf, "PNG")
                out[k] = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
            except Exception:  # noqa: BLE001
                continue
        self._perk_icons, self._perk_icons_dir = out, cm.KF_DIR
        return out

    def fp_favs(self):
        v = kf_paths.load_settings().get("fp_favs")
        return v if isinstance(v, list) else []

    def _fp_entry(self, cls):
        cat = self._fp_cat()
        for w in cat:
            if w["cls"] == cls:
                return w
        for w in cat:
            if w["cls"] == "Single":
                return w
        return None

    def fp_weapon(self, cls="Single"):
        """A first-person weapon mesh and its game textures; the sleeves go on slot `sleeve`.
        Offset / FOV / SleeveNum come from the weapon's class defaults in KFMod.u."""
        w = self._fp_entry(cls)
        if not w:
            return {"error": "weapon catalog is missing"}
        fn = w["ukx"] + ".ukx"
        ukx = os.path.join(cm.KF_DIR or "", "Animations", fn)
        if not os.path.isfile(ukx):
            return {"error": "Animations\\%s is missing" % fn}
        path = kf_vfs.mesh(ukx, w["mesh"])
        g = self._load_psk(path)
        if g.get("error"):
            return g
        mesh = kf_ukxmesh.read_mesh(ukx, w["mesh"])
        tex = []
        refs = {n.lower(): (tp + "." + n) for c, n, tp in mesh_materials(ukx) if tp}
        skins = w.get("skins") or {}                # the weapon class's own SkinRefs override the mesh's materials
        mrefs = []
        for i, m in enumerate(g["materials"]):
            ref = skins.get(str(i)) or refs.get(m.lower())
            mrefs.append(ref)
            tex.append(kf_vfs.game(ref) if ref and kf_vfs.exists(kf_vfs.game(ref)) else None)
        slot = w["sleeve"] if w["sleeve"] < len(g["materials"]) else min(1, len(g["materials"]) - 1)
        alpha = []                      # scope lenses etc.: a Shader with an Opacity map is see-through where the picture's alpha is
        for ref in mrefs:
            a = False
            try:
                if ref:
                    import kf_defaults
                    utx = kf_defaults.find_utx(cm.KF_DIR, ref.split(".")[0])
                    nm = ref.split(".")[-1]
                    for _ in range(4):
                        r = kf_defaults.object_refs(utx, nm) if utx else {}
                        if r.get("Opacity"):
                            a = True
                            break
                        nm = r.get("Diffuse") or r.get("Material1") or r.get("Material") or r.get("Material2")
                        if not nm:
                            break
            except Exception:  # noqa: BLE001
                pass
            alpha.append(a)
        g.update(textures=tex, alpha=alpha, sleeve_slot=slot, mesh_scale=mesh["scale"], view_offset=w["offset"], fov=w["fov"],
                 cls=w["cls"], anims=[a[0] for a in w["anims"]])
        return g

    WEAPON3RD_UKX = "KF_Weapons3rd_Trip.ukx"

    def _w3_index(self):
        """{mesh name: .ukx file name} of the third-person weapon packages (KF_Weapons3rd*_Trip / _IJC; not the camo / gold skins)."""
        if getattr(self, "_w3_for", None) == cm.KF_DIR:
            return self._w3
        idx = {}
        anim = os.path.join(cm.KF_DIR or "", "Animations")
        for f in sorted(os.listdir(anim)) if os.path.isdir(anim) else []:
            if re.match(r"^KF_Weapons3rd\d*_(Trip|IJC)\.ukx$", f, re.I):
                try:
                    for e in kf_ukxmesh.package_index(os.path.join(anim, f))[2]:
                        if e[0] == "SkeletalMesh":
                            idx.setdefault(e[1], f)
                except Exception:  # noqa: BLE001
                    pass
        self._w3, self._w3_for = idx, cm.KF_DIR
        return idx

    def weapon3rd_list(self):
        """The third-person weapon meshes of the game (Knife_3rd, AK47_3rd ...)."""
        return sorted(self._w3_index())

    def weapon3rd(self, name):
        """A third-person weapon (Knife_3rd, Single9mm_3rd, Dual9mm_3rd) with its game textures,
        mesh Scale and RotOrigin - what KnifeAttachment / SingleAttachment / DualiesAttachment show."""
        fname = self._w3_index().get(name)
        if not fname:
            return {"error": "unknown weapon"}
        ukx = os.path.join(cm.KF_DIR or "", "Animations", fname)
        g = self._load_psk(kf_vfs.mesh(ukx, name))
        if g.get("error"):
            return g
        mesh = kf_ukxmesh.read_mesh(ukx, name)
        refs = {n.lower(): (tp + "." + n) for c, n, tp in mesh_materials(ukx) if tp}
        tex = []
        for m in g["materials"]:
            ref = refs.get(m.lower())
            tex.append(kf_vfs.game(ref) if ref and kf_vfs.exists(kf_vfs.game(ref)) else None)
        g.update(textures=tex, mesh_scale=mesh["scale"], rot_origin=mesh["rot"], origin=mesh["origin"])
        return g

    def fp_anim(self, name, cls="Single"):
        w = self._fp_entry(cls)
        try:
            key = (cm.KF_DIR, w["ukx"], w["anim"])
            if getattr(self, "_fp_key", None) != key:
                self._fp = kf_gamedata.MeshAnims(os.path.join(cm.KF_DIR, "Animations", w["ukx"] + ".ukx"), w["anim"])
                self._fp_key = key
            return self._fp.get(name) or {"error": name + " not found in " + w["anim"]}
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}

    # -- export a first-person weapon mesh (.psk) or one of its animations (.psa), like UE Explorer ------------------
    @staticmethod
    def _psa_bytes(seqs, mesh_bones):
        """Sequences of a MeshAnimation as one ActorX .psa (sampled at every frame)."""
        import bisect
        names = list({n.lower(): n for seq in seqs for n in seq["bones"]}.values())
        nb = len(names)
        by = {b[0].lower(): (i, b) for i, b in enumerate(mesh_bones)}
        idx = {n.lower(): i for i, n in enumerate(names)}

        def chunk(cid, size, items):
            return cid.encode().ljust(20, b"\0") + struct.pack("<3i", 0x1E83B9, size, len(items)) + b"".join(items)

        vb, rest = [], []
        for n in names:
            hit = by.get(n.lower())
            par = idx.get(mesh_bones[hit[1][1]][0].lower(), 0) if hit and hit[1][1] != hit[0] and hit[1][1] < len(mesh_bones) else 0
            q, pos = (hit[1][3], hit[1][4]) if hit else ((0, 0, 0, 1), (0, 0, 0))
            rest.append(((q[0], -q[1], q[2], -q[3]), (pos[0], -pos[1], pos[2])))   # for bones a sequence leaves alone
            vb.append(n.encode("latin-1")[:63].ljust(64, b"\0") + struct.pack("<3i", 0, 0, par)
                      + struct.pack("<4f", q[0], -q[1], q[2], -q[3]) + struct.pack("<3f", pos[0], -pos[1], pos[2])
                      + struct.pack("<4f", 0, 0, 0, 0))
        # parents' child counts
        kids = [0] * nb
        for i in range(1, nb):
            p0 = struct.unpack_from("<i", vb[i], 72)[0]
            if 0 <= p0 < nb and p0 != i:
                kids[p0] += 1
        vb = [v[:68] + struct.pack("<i", kids[i]) + v[72:] for i, v in enumerate(vb)]

        def sample(vals, times, dim, f):
            n = len(vals) // dim
            if n <= 1:
                return list(vals[:dim])
            k = bisect.bisect_right(times, f) - 1
            if k < 0:
                return list(vals[:dim])
            if k >= n - 1:
                return list(vals[(n - 1) * dim:n * dim])
            t0, t1 = times[k], times[k + 1]
            a = (f - t0) / (t1 - t0) if t1 > t0 else 0.0
            v0, v1 = vals[k * dim:(k + 1) * dim], vals[(k + 1) * dim:(k + 2) * dim]
            if dim == 4:
                if sum(x * y for x, y in zip(v0, v1)) < 0:
                    v1 = [-x for x in v1]
                r = [x + (y - x) * a for x, y in zip(v0, v1)]
                m = sum(x * x for x in r) ** 0.5 or 1.0
                return [x / m for x in r]
            return [x + (y - x) * a for x, y in zip(v0, v1)]

        infos, keys, first = [], [], 0
        for seq in seqs:
            frames = max(1, int(seq["frames"]))
            infos.append(seq["name"].encode("latin-1")[:63].ljust(64, b"\0") + b"\0" * 64 + struct.pack(
                "<4i3f3i", nb, 0, 0, frames * nb, 1.0, float(frames), float(seq["rate"] or 30.0), 0, first, frames))
            first += frames
            tr = {n.lower(): t for n, t in zip(seq["bones"], seq["tracks"])}
            for f in range(frames):
                for b, n in enumerate(names):
                    t = tr.get(n.lower()) or {"q": [], "p": [], "t": []}
                    nq, npos = len(t["q"]) // 4, len(t["p"]) // 3
                    tq = t["t"] if len(t["t"]) == nq else list(range(nq))
                    tp = t["t"] if len(t["t"]) == npos else list(range(npos))
                    q = sample(t["q"], tq, 4, f) if nq else rest[b][0]
                    p = sample(t["p"], tp, 3, f) if npos else rest[b][1]
                    keys.append(struct.pack("<3f4ff", *p, *q, 1.0))
        return (chunk("ANIMHEAD", 0, []) + chunk("BONENAMES", 120, vb) + chunk("ANIMINFO", 168, infos)
                + chunk("ANIMKEYS", 32, keys))

    def fp_export(self, kind, cls):
        """Save dialog, then the first-person weapon mesh (kind 'mesh': .psk, .fbx or .obj, as chosen in the dialog)
        or all its animations as one .psa (kind 'psa')."""
        w = self._fp_entry(cls)
        if not w:
            return {"error": "weapon catalog is missing"}
        ukx = os.path.join(cm.KF_DIR or "", "Animations", w["ukx"] + ".ukx")
        try:
            mesh = kf_ukxmesh.read_mesh(ukx, w["mesh"])
            if kind == "psa":
                anims = kf_gamedata.MeshAnims(ukx, w["anim"])
                data = self._psa_bytes([anims.get(n) for n in anims.seqs], mesh["bones"])
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
        if kind == "psa":
            types = (("ActorX animation", "psa"),)
        else:
            types = (("ActorX mesh", "psk"), ("FBX mesh", "fbx"), ("Wavefront mesh", "obj"))
        base = re.sub(r'[<>:"/\\|?*.]', "_", w["anim" if kind == "psa" else "mesh"] or "export")
        start = self._last_dir.get("export") or HERE
        if not os.path.isdir(start):
            start = HERE
        try:
            # the name has no extension, so the dialog adds the one of the format picked in it
            if self._window is not None:
                import webview
                FD = getattr(webview, "FileDialog", None)
                mode = FD.SAVE if FD else webview.SAVE_DIALOG
                res = self._window.create_file_dialog(mode, directory=start, save_filename=base,
                                                      file_types=tuple("%s (*.%s)" % t for t in types))
                path = (res[0] if res else None) if isinstance(res, (list, tuple)) else res
            else:
                import tkinter
                from tkinter import filedialog
                root = tkinter.Tk(); root.withdraw(); root.attributes("-topmost", True)
                path = filedialog.asksaveasfilename(initialdir=start, initialfile=base, defaultextension="." + types[0][1],
                                                    filetypes=[(t, "*." + x) for t, x in types])
                root.destroy()
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
        if not path:
            return {"path": None}
        ext = os.path.splitext(path)[1][1:].lower()
        if ext not in [x for _, x in types]:
            ext = types[0][1]
            path += "." + ext
        try:
            if ext == "obj":
                kf_meshexport.write_obj(mesh, path)
            else:
                if ext == "psk":
                    data = kf_ukxmesh.psk_bytes(mesh)
                elif ext == "fbx":
                    data = kf_meshexport.fbx_bytes(mesh, base)
                with open(path, "wb") as fh:
                    fh.write(data)
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
        self._last_dir["export"] = os.path.dirname(path)
        return {"path": path}

    # -- Voicelines ---------------------------------------------------------------
    def voice_groups(self):
        return list(kf_voice.GROUPS)

    # Killing Floor's own ambience / weapon / specimen sound packages - never a character voicepack
    OFFICIAL_UAX = {n.lower() + ".uax" for n in (
        "AbusementParkSND Amb_Animals Amb_Constructions Amb_ConstructionsTwo Amb_Destruction Amb_Destruction2 "
        "Amb_Vehicles Amb_Weather Amb_Weather01 Amb_Weather02 AmbOutside Artillery FreakCircus_Snd_two Frightyard_snd "
        "Hellride_Snd HillbillyHorrorSND Inf_Player Inf_Weapons Inf_Weapons_Foley Inf_Weapons_Foley_3rd "
        "Inf_Weapons_Foley2 Inf_WeaponsTwo KF_9MMSnd KF_AA12Snd KF_AK47Snd KF_AxeSnd "
        "KF_BaseBloat KF_BaseBloat_CIRCUS KF_BaseBloat_HALLOWEEN KF_BaseBloat_xmas "
        "KF_BaseClot KF_BaseClot_CIRCUS KF_BaseClot_HALLOWEEN KF_BaseClot_xmas "
        "KF_BaseCrawler KF_BaseCrawler_CIRCUS KF_BaseCrawler_HALLOWEEN KF_BaseCrawler_Xmas "
        "KF_BaseFleshpound KF_BaseFleshpound_CIRCUS KF_BaseFleshpound_HALLOWEEN KF_BaseFleshpound_Xmas "
        "KF_BaseGorefast KF_BaseGorefast_CIRCUS KF_BaseGorefast_HALLOWEEN KF_BaseGorefast_xmas "
        "KF_BaseHusk KF_BaseHusk_CIRCUS KF_BaseHusk_HALLOWEEN KF_BaseHusk_Xmas "
        "KF_BasePatriarch KF_BasePatriarch_CIRCUS KF_BasePatriarch_HALLOWEEN KF_BasePatriarch_xmas KF_BasePatriarchTwo "
        "KF_BaseScrake KF_BaseScrake_CIRCUS KF_BaseScrake_HALLOWEEN KF_BaseScrake_Xmas "
        "KF_BaseSiren KF_BaseSiren_CIRCUS KF_BaseSiren_HALLOWEEN KF_BaseSiren_Xmas "
        "KF_BaseStalker KF_BaseStalker_CIRCUS KF_BaseStalker_HALLOWEEN KF_BaseStalker_Xmas "
        "KF_BImpactSnd KF_BullpupSnd KF_ChainsawSnd KF_ChainsawSnd_Xmas KF_ClaymoreSnd KF_DoubleSGSnd KF_DwarfAxeSnd "
        "KF_EnemiesFinalSnd KF_EnemiesFinalSnd_CIRCUS KF_EnemiesFinalSnd_HALLOWEEN KF_EnemiesFinalSnd_Xmas "
        "KF_EnemyGlobalSnd KF_EnemyGlobalSndTwo KF_EnvAmbientSnd KF_EnvAmbientSnd2 KF_FlamethrowerSnd KF_FNFALSnd "
        "KF_FoundrySnd KF_FY_BlowerThrowerSND KF_FY_SealSquealSND KF_FY_SeekerSixSND KF_FY_ZEDV2SND KF_GrenadeSnd "
        "KF_HandcannonSnd KF_HuskGunSnd KF_IJC_HalloweenSnd KF_IndoorAmb1 KF_InterfaceSnd KF_InventorySnd KF_JumpSnd "
        "KF_KatanaSnd KF_KnifeSnd KF_KrissSND KF_KSGSnd KF_LAWSnd KF_M4RifleSnd KF_M4ShotgunSnd KF_M7A3Snd "
        "KF_M14EBRSnd KF_M32Snd KF_M79Snd KF_M99Snd KF_MAC10MPSnd KF_MacheteSnd KF_MedicGrenadeSnd KF_MenuSnd "
        "KF_MK23Snd KF_mkb42Snd KF_MP5Snd KF_MP7Snd KF_NailShotgun KF_OutdoorAmb1 KF_PipeSnd KF_PlayerGlobalSnd "
        "KF_PlayerM1Voc KF_PumpSGSnd KF_RevolverSnd KF_RifleSnd KF_RS_ThompsonSnd KF_SCARSnd "
        "KF_ShotgunDragonsBreathSnd KF_SP_LongmusketSnd KF_SP_OrcaSnd KF_SP_ThompsonSnd KF_SP_ZEDThrowerSnd "
        "KF_Swansong_SND KF_Transit_Dialog_SND KF_XbowSnd KF_ZEDGunSnd KFAmbientSound KFPawnDamageSound "
        "KFPlayerSound kfportal_snd KFWeaponSound Miscsounds PatchSounds ProjectileSounds ROMenuSounds "
        "Steamland_SND SummerBoardwalkDialogue Vehicle_Engines Vehicle_Weapons WoodBreakFX").split()}

    # Killing Floor's own character voicepacks: they can be opened and listened to, never saved, renamed or deleted
    OFFICIAL_VOICE = {"kf_darvoice.uax", "kf_femalevoiceone.uax", "kf_malevoiceone.uax", "kf_malevoicetwo.uax",
                      "kf_mumblevoice.uax"}

    def _is_official_voice(self, fname):
        f = (fname or "").lower()
        return f in self.OFFICIAL_UAX or f in self.OFFICIAL_VOICE

    def voice_uax_list(self):
        folder = os.path.join(cm.KF_DIR or "", "Sounds")
        if not os.path.isdir(folder):
            return []
        return sorted((f for f in os.listdir(folder)
                       if f.lower().endswith(".uax") and f.lower() not in self.OFFICIAL_UAX
                       and f.lower() != "kf_trader.uax"), key=str.lower) \
            + self._ukx_voices()

    _UKX_VOICE = {}                                 # (path, time, size) -> has sound groups

    def _ukx_voices(self):
        """Mods that keep their voice lines inside the mesh package (the game's own are never opened)."""
        folder = os.path.join(cm.KF_DIR or "", "Animations")
        out = []
        for f in os.listdir(folder) if os.path.isdir(folder) else []:
            if not f.lower().endswith(".ukx") or kf_compile.is_official_ukx(f[:-4]):
                continue
            path = os.path.join(folder, f)
            try:
                st = os.stat(path)
                sig = (path, st.st_mtime, st.st_size)
                if sig not in self._UKX_VOICE:
                    self._UKX_VOICE[sig] = any(e[0] == "SoundGroup" for e in kf_ukxmesh.package_index(path)[2])
                if self._UKX_VOICE[sig]:
                    out.append(f)
            except Exception:  # noqa: BLE001
                pass
        return sorted(out, key=str.lower)

    def _line(self, path):
        try:
            info = kf_voice.wav_info(kf_vfs.read_bytes(path))
        except Exception as e:  # noqa: BLE001
            info = {"seconds": 0, "problems": [str(e)]}
        if kf_vfs.is_virtual(path):
            info["problems"] = []                          # already in a game package
        return {"path": path, "name": os.path.splitext(kf_vfs.display_name(path))[0],
                "seconds": round(info["seconds"], 2), "problems": info["problems"],
                "fmt": [info.get("channels", 0), info.get("bits", 0), info.get("rate", 0)]}

    def voice_prepare(self, at=0):
        """Reads what the installed mods say about their voices (slow the first time), a quarter second at a time:
        {'at': how many are done, 'total'}. voice_load_uax finds it in memory then."""
        paths = list(kf_gamedata.custom_packages(cm.KF_DIR).values()) if kf_paths.is_kf_dir(cm.KF_DIR) else []
        end = time.time() + 0.25
        while at < len(paths):
            try:
                kf_voice._slots_in(paths[at])
            except OSError:
                pass
            at += 1
            if time.time() > end:
                break
        return {"at": at, "total": len(paths)}

    def voice_load_uax(self, fname):
        """Sounds and sound groups of Sounds\\<fname>, as voicelines + assignments."""
        uax = os.path.join(cm.KF_DIR, "Animations" if fname.lower().endswith(".ukx") else "Sounds", fname)
        kf_vfs.clear_override(kf_voice.sound_ref(uax, ""))      # a compress that was never saved is dropped
        try:
            u = kf_voice.read_uax(uax)
        except Exception as e:  # noqa: BLE001
            return {"error": "can't read %s (%s)" % (fname, e)}
        ref = lambda n: kf_voice.sound_ref(uax, n)
        # which voice slot each group fills, from the installed mod that uses this .uax;
        # without one, by its name (Follow_me, follow_me ...)
        slots = kf_voice.slot_map(cm.KF_DIR, fname)
        # sound groups inside a sub-package (RikuhachimaAru.Aru_Help) belong to the voice group of that name
        tmpl = {x.lower(): x for x in kf_voice.GROUPS}
        plain, pref = [], {}
        for g in u["groups"]:
            o = u["outer"].get(g) or ""
            if not o:
                plain.append((g, g, ""))
                continue
            shown, p = g, ""
            if g.lower() not in tmpl:
                m = re.match(r"^([^_]+)_(.+)$", g)
                if m and m.group(2).lower() in tmpl:
                    shown, p = tmpl[m.group(2).lower()], m.group(1)
            pref.setdefault(o, []).append((g, shown, p))
        multi = kf_voice.is_multi_set(u, slots)
        if not multi:
            plain += [it for items in pref.values() for it in items]
            pref = {}

        def conv(items):
            canon = {g: slots.get(shown) or kf_voice.stem_group(shown + "_1") or shown for g, shown, _ in items}
            dup = {c for c in canon.values() if list(canon.values()).count(c) > 1}
            groups, objects = {}, {}
            for g, shown, _ in items:
                label = canon[g] if canon[g] not in dup else "%s (%s)" % (canon[g], u["outer"].get(g) or g)
                groups[label] = [ref(n) for n in u["groups"][g]]
                objects[label] = [g, u["outer"].get(g, "")]        # saved back under its own name / package
            return groups, objects

        groups, objects = conv(plain)
        vsets = {}
        for o, items in pref.items():
            g2, o2 = conv(items)
            ps = [p for _, _, p in items]
            vsets[o] = {"groups": g2, "objects": o2, "prefix": max(set(ps), key=ps.count)}
        return {"lines": [{"path": ref(n), "name": n, "seconds": None, "problems": [], "vg": u["sound_outer"].get(n, "") if vsets else "",
                           "cat": u["sound_outer"].get(n, "")} for n in u["sounds"]],
                "cats": sorted({o for o in u["outer"].values() if o}, key=str.lower) if not vsets else [],
                "groups": groups, "objects": objects, "vsets": vsets, "official": self._is_official_voice(fname)}

    def voice_name_ok(self, old, new):
        """Can a voicepack called `old` be renamed to `new`? (checked now; the file itself changes when it is saved)"""
        if not re.match(r"^[A-Za-z][A-Za-z0-9_]*\.uax$", new or ""):
            return {"error": "Use letters, digits and _ only, starting with a letter."}
        if self._is_official_voice(old):
            return {"error": "Official voicepacks can not be edit and saved as it might make the game unstable."}
        why = kf_compile.name_taken(cm.KF_DIR or "", new[:-4], ".uax")
        if why:
            return {"error": "Can not use this name: " + why}
        if os.path.exists(os.path.join(cm.KF_DIR or "", "Sounds", new)):
            return {"error": "%s already exists in your Sounds folder." % new}
        return {"ok": True}

    def voice_rename(self, old, new):
        """Renames a voicepack file inside Sounds."""
        if not re.match(r"^[A-Za-z][A-Za-z0-9_]*\.uax$", new or ""):
            return {"error": "Use letters, digits and _ only, starting with a letter."}
        folder = os.path.join(cm.KF_DIR or "", "Sounds")
        if self._is_official_voice(old):
            return {"error": "Official voicepacks can not be edit and saved as it might make the game unstable."}
        po, pn = os.path.join(folder, os.path.basename(old or "")), os.path.join(folder, new)
        if os.path.splitext(old or "")[0].lower() != new[:-4].lower():
            why = kf_compile.name_taken(cm.KF_DIR or "", new[:-4], ".uax")
            if why:
                return {"error": "Can not use this name: " + why}
        if not os.path.isfile(po):
            return {"error": "%s is not in your Sounds folder." % old}
        if os.path.exists(pn) and os.path.normcase(po) != os.path.normcase(pn):
            return {"error": "%s already exists in your Sounds folder." % new}
        try:
            os.rename(po, pn)
        except OSError as e:
            return {"error": str(e)}
        for q in [q for q in list(kf_vfs._mem) if q.startswith(kf_vfs.SND)]:
            kf_vfs.forget(q)
        return {"ok": True}

    def voice_import(self):
        return [self._line(p) for p in self.pick_files("wav")]

    def voice_pin(self, path):
        """A voiceline was renamed: it keeps this audio, whatever is done to the file it came from."""
        try:
            kf_vfs.pin(path)
        except OSError:
            pass

    def voice_unpin(self, paths):
        """These files are imported again: read from the disk. Returns the ones whose info changed by that."""
        return [self._line(p) for p in paths or [] if kf_vfs.unpin(p)]

    def voice_line(self, path):
        kf_vfs.unpin(path)                             # Reimport: the file as it is now, not a compressed copy of it
        kf_vfs.set_version(path, 0)
        return self._line(path)

    def voice_create(self, fname):
        """A new, empty voicepack in Sounds: the template's sound groups with no sounds yet."""
        if not re.match(r"^[A-Za-z][A-Za-z0-9_]*\.uax$", fname or ""):
            return {"error": "Use letters, digits and _ only, starting with a letter."}
        if os.path.exists(os.path.join(cm.KF_DIR or "", "Sounds", fname)):
            return {"error": "%s already exists in your Sounds folder." % fname}
        return self.voice_build("", {g: [] for g in kf_voice.GROUPS}, fname=fname)

    def voice_delete(self, fname):
        path = os.path.join(cm.KF_DIR or "", "Sounds", os.path.basename(fname or ""))
        if fname and self._is_official_voice(fname):
            return {"error": "Official voicepacks can not be edit and saved as it might make the game unstable."}
        if not fname or not os.path.isfile(path):
            return {"error": "%s is not in your Sounds folder." % fname}
        try:
            kf_compile._recycle([path])
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
        for q in [q for q in list(kf_vfs._mem) if q.startswith(kf_vfs.SND)]:
            kf_vfs.forget(q)
        return {"ok": True}

    def file_stamps(self, paths):
        """Last-modified time of each file in use (a mesh inside a .ukx: that .ukx), for the
        refresh when the window comes back into focus."""
        out = {}
        for path in paths or []:
            f = path
            if path.startswith("kfmesh:"):
                f = path[len("kfmesh:"):].split("|")[0]
            elif kf_vfs.is_virtual(path):
                continue
            try:
                out[path] = os.path.getmtime(f)
            except OSError:
                out[path] = None
        return out

    def voice_lines_info(self, paths):
        return [self._line(p) for p in paths]

    def voice_compress(self, paths, rate, mono, bit8):
        """Lowers the sample rate / channels / bit depth of voicelines. Only the copy in memory changes (it plays that
        way and is what gets written when the voicepack is saved); a rate above a file's own is never used."""
        import kf_audio
        done, skipped, same = [], [], 0
        for p in paths or []:
            try:
                data, info = kf_audio.compress(kf_vfs.read_bytes(p), int(rate) if rate else None, bool(mono), bool(bit8))
            except Exception as e:  # noqa: BLE001
                data, info = None, str(e)
            name = os.path.splitext(kf_vfs.display_name(p))[0]
            if data is None:
                if info == "same":
                    same += 1                       # it already matches: nothing to change
                else:
                    skipped.append("%s: %s" % (name, info))
                continue
            ver = kf_vfs.set_override(p, data)
            done.append(dict(self._line(p), ver=ver))
        return {"lines": done, "skipped": skipped, "same": same}

    def voice_set_versions(self, versions):
        """Undo / redo of a compress: {path: version} -> the voicelines' new info."""
        out = []
        for p, v in (versions or {}).items():
            if kf_vfs.set_version(p, int(v)):
                out.append(self._line(p))
        return out

    def voice_sound(self, path):
        try:
            return {"data": base64.b64encode(kf_vfs.read_bytes(path)).decode()}
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}

    def voice_auto_assign(self, lines, groups=None):
        return kf_voice.auto_assign([(l["path"], l["name"]) for l in lines], groups)

    def voice_exists(self, name):
        return os.path.isfile(os.path.join(cm.KF_DIR or "", "Sounds", "KF_%sVoice.uax" % name))

    def voice_build(self, name, groups, fname=None, objects=None, names=None):
        """Writes KF_<name>Voice.uax - or `fname` (a .uax in Sounds) when saving the one being edited."""
        if (fname or (name and re.match(r"^[A-Za-z]\w*$", name))) and self._is_official_voice(fname or "KF_%sVoice.uax" % name):
            return {"error": "Official voicepacks can not be edit and saved as it might make the game unstable."}
        if fname and fname.lower().endswith(".ukx"):
            return {"error": "The voice lines inside %s can be listened to but not saved back. "
                             "Use Add New to make a .uax voicepack." % fname}
        if fname and not re.match(r"^[A-Za-z][A-Za-z0-9_]*\.uax$", fname):
            return {"error": "%s is not a valid package name: use letters, digits and _, starting with a letter, ending in .uax" % fname}
        if not fname and not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", name or ""):
            return {"error": "Character name must be letters/digits/underscore, starting with a letter."}
        lines = []
        cm.reset_cancel()
        try:
            r = kf_voice.build_voicepack(name, groups, kf_vfs.read_bytes,
                                         lambda p: kf_vfs.display_name(p), log=lines.append, fname=fname,
                                         objects=objects, names=names)
            self._voice_sources_saved(r["path"], groups, r.pop("stored"))
            for p in [p for p in list(kf_vfs._mem) if p.startswith(kf_vfs.SND)]:
                kf_vfs.forget(p)                     # that .uax changed on disk
            kf_vfs.clear_override(kf_voice.sound_ref(os.path.join(cm.KF_DIR or "", "Sounds", fname or "KF_%sVoice.uax" % name), ""))
        except cm.Cancelled:
            return {"cancelled": True, "log": lines}
        except Exception as e:  # noqa: BLE001
            return {"error": str(e), "log": lines}
        r["log"] = lines
        return r

    @staticmethod
    def _voice_source(path):
        """The .wav a voiceline comes from: the file itself, or what was remembered when its voicepack was saved."""
        if path.startswith(kf_vfs.SND):
            uax, name = path[len(kf_vfs.SND):].rsplit("|", 1)
            return kf_paths.voice_sources(uax).get(name.lower())
        return path.split("|", 1)[1] if path.startswith(kf_vfs.WAV) else path

    def _voice_sources_saved(self, uax, groups, stored):
        found = {}
        for p in {p: 1 for g in groups.values() for p in g or [] if p}:
            obj, src = stored.get(p.lower()), self._voice_source(p)
            if obj and src:
                found.setdefault(obj.lower(), src)
        kf_paths.remember_voice_sources(uax, found)

    def voice_source(self, path, name="", others=None):
        """For Reimport: {'path': the .wav it came from, 'dir': where to look for it when it is not found}. Not known or
        gone: the file of the same name in a folder the voicepack's other sounds came from (`others`: the open ones)."""
        src = self._voice_source(path)
        if src and os.path.isfile(src):
            return {"path": src}
        near, names = [self._voice_source(p) for p in others or []], [name]
        if path.startswith(kf_vfs.SND):
            uax, stored = path[len(kf_vfs.SND):].rsplit("|", 1)
            near += kf_paths.voice_sources(uax).values()
            names.insert(0, stored)                    # renamed since: the file still has the old name
        dirs = [os.path.dirname(p) for p in near if p]
        dirs = sorted(dict.fromkeys(dirs), key=dirs.count, reverse=True)      # where most of them came from first
        if src:
            names.insert(0, os.path.splitext(os.path.basename(src))[0])
            dirs.insert(0, os.path.dirname(src))
        for d in dirs:
            for n in names:
                if n and os.path.isfile(os.path.join(d, n + ".wav")):
                    return {"path": os.path.join(d, n + ".wav")}
        return {"path": None, "dir": next((d for d in dirs if os.path.isdir(d)), None)}

    @staticmethod
    def _voice_export_names(items, folder):
        """[(path, file)] - <voiceline name>.wav each; names that clash get _2, _3."""
        out, used = [], set()
        for it in items or []:
            base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", it["name"]).strip(" .") or "Sound"
            n, k = base, 2
            while n.lower() in used:
                n = "%s_%d" % (base, k); k += 1
            used.add(n.lower())
            out.append((it["path"], os.path.join(folder, n + ".wav")))
        return out

    def voice_export_check(self, items, folder):
        """The files an export would replace."""
        return {"exists": [os.path.basename(f) for _, f in self._voice_export_names(items, folder) if os.path.exists(f)]}

    def voice_export(self, items, folder):
        """Writes the voicelines [{path, name}] as they sound now (compressed, not saved yet ...) into `folder`."""
        done, errors = 0, []
        for path, f in self._voice_export_names(items, folder):
            try:
                data = kf_vfs.read_bytes(path)
                with open(f, "wb") as fh:
                    fh.write(data)
                done += 1
            except Exception as e:  # noqa: BLE001
                errors.append("%s: %s" % (os.path.basename(f), e))
        return {"done": done, "errors": errors}

    def voice_hashes(self, paths):
        """{path: hash of its audio}; a voiceline that can't be read is left out."""
        import hashlib
        out = {}
        for p in paths or []:
            try:
                out[p] = hashlib.sha1(kf_vfs.read_bytes(p)).hexdigest()
            except Exception:  # noqa: BLE001
                pass
        return out

    def voice_state(self, name, state=None):
        """Voicelines + assignments are remembered per character (in its project file)."""
        if not name:
            return None
        proj = kf_paths.load_project(name) or {"name": name}
        if state is None:
            if (proj.get("voice") or {}).get("dirty"):
                self._voice_touched.add(name)      # restored unsaved edits: they are part of this run too
            return proj.get("voice")
        self._voice_touched.add(name)
        proj["voice"] = state
        kf_paths.save_project(proj)
        return True

    def char_files(self, name):
        kf = cm.KF_DIR or ""
        return {"ukx": os.path.isfile(os.path.join(kf, "Animations", name + "_A.ukx")),
                "utx": os.path.isfile(os.path.join(kf, "Textures", name + "_T.utx"))}

    def pack_entry(self, ukx, mesh):
        """A character entry for a mesh in a .ukx that nothing registers yet (e.g. just added to a
        pack): skins from the mesh's materials, portrait / sleeves from its group in the texture pack."""
        import kf_pack
        path = os.path.join(cm.KF_DIR, "Animations", ukx + ".ukx")
        try:
            mats = kf_ukxmesh.read_mesh(path, mesh)["materials"]
            paths = kf_pack.mesh_material_paths(path)
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
        full = [paths.get(m.lower()) for m in mats]
        entry = {"mesh": "%s.%s" % (ukx, mesh), "label": mesh, "name": mesh, "has_ukx": True,
                 "body": full[0] if full else None, "face": full[1] if len(full) > 1 else (full[0] if full else None),
                 "species": "(none)", "source": ukx + ".ukx", "mesh_pkg": ukx, "unregistered": True}
        if entry["body"] and "." in entry["body"]:
            parts = entry["body"].split(".")
            tex_pkg, group = parts[0], parts[1] if len(parts) > 2 else None      # a single character's package has no groups
            utx = os.path.join(cm.KF_DIR, "Textures", tex_pkg + ".utx")
            if os.path.isfile(utx) and not kf_compile.is_official_utx(tex_pkg):
                pk = kf_pack.Pkg(utx)
                names = [pk.obj_name(k) for k in kf_pack.group_members(pk, group)[1]] if group else \
                    [pk.name(e["name"]) for e in pk.exports if e["outer"] == 0 and pk.class_name(e) == "Texture"]
                names.sort(key=lambda n: not n.lower().startswith(mesh.lower() + "_"))      # its own first
                for key, pat in (("portrait", r"_portrait\d*$"), ("sleeves", r"firstpersonsleeves|_1stp$")):
                    saved = self._look(entry["mesh"], key)
                    if saved:
                        entry[key] = saved
                        continue
                    n = next((n for n in names if re.search(pat, n, re.I)), None)
                    if not n or not n.lower().startswith(mesh.lower() + "_"):      # its own, in whichever group it was put
                        own = next((p for p in (pk.path(k) for k, e in enumerate(pk.exports, 1) if pk.class_name(e) == "Texture")
                                    if p.split(".")[-1].lower().startswith(mesh.lower() + "_") and re.search(pat, p, re.I)), None)
                        if own:
                            entry[key] = tex_pkg + "." + own
                            continue
                    if n:
                        entry[key] = ".".join(filter(None, (tex_pkg, group, n)))
        return entry

    def _pack_job(self, job, what):
        import kf_pack
        with self._lock:
            if self._running:
                return {"error": "already running"}
            self._running, self._ok, self._lines = True, True, []
            self._cancelled = False
            cm.reset_cancel()

        def say(line):
            with self._lock:
                self._lines.append(line)

        def work():
            try:
                say("=== %s %s in %s ===" % (what, job["character"], job["pack_ukx"]))
                self._pack_change(job, say)
                if job["mode"] in ("add", "save"):
                    self._sleeves_saved("%s.%s" % (job["pack_ukx"], job["character"]), job, say)
                if job["mode"] == "delete":          # vanilla characters it replaced go back to the game's own
                    ref = ("%s.%s" % (job["pack_ukx"], job["character"])).lower()
                    for u in kf_compile.list_upls(cm.KF_DIR):
                        if (u.get("mesh") or "").lower() == ref and u.get("modified"):
                            kf_compile.restore_upl(cm.KF_DIR, u["file"])
                            say("  %s: back to the game's own character" % u["file"])
            except cm.Cancelled:
                self._ok = False; self._cancelled = True
                say("Cancelled.")
            except (Exception, SystemExit) as e:  # noqa: BLE001
                self._ok = False
                say("ERROR " + str(e))
            finally:
                with self._lock:
                    self._running = False

        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    _MOVED = {}                                     # texture path (lower case) -> where a save put it since the page loaded it

    def _pack_change(self, job, say):
        """change_pack, then every texture goes to the group the Texture Viewer shows it in (job["places"]) and the
        deleted ones leave (job["drops"]). Both packages are as before when anything of it fails."""
        import kf_journal
        import kf_pack
        kf, tex = cm.KF_DIR, job["tex_pkg"]
        utx = os.path.join(kf, "Textures", tex + ".utx")
        ukx = os.path.join(kf, "Animations", job["pack_ukx"] + ".ukx")
        head = (kf_vfs.GAME + tex + ".").lower()
        inside = lambda: {p.partition(".")[2].lower(): p.partition(".")[2] for p in kf_pack.texture_paths(utx, tex)}
        if job["mode"] == "delete" or not os.path.isfile(utx):
            return kf_pack.change_pack(job, say)

        def now(p):                                 # a texture that another character's save moved a moment ago
            if isinstance(p, str) and p.lower().startswith(head):
                for _ in range(20):
                    if p[len(head):].lower() in have or p.lower() not in self._MOVED:
                        break
                    p = self._MOVED[p.lower()]
            return p
        have = inside()
        fix = lambda v: {now(k): fix(x) for k, x in v.items()} if isinstance(v, dict) else [fix(x) for x in v] if isinstance(v, list) else now(v)
        job = fix(job)
        char = job["character"]
        # what the other characters use of this one's group must outlive its save
        usage = {k: [m for m in v if m.lower() != char.lower()] for k, v in self.pack_usage(job["pack_ukx"])["usage"].items()}
        if job["mode"] == "save":
            job["extras"] = [(kf_vfs.GAME + tex + "." + p, self._flags_of(utx, p)) for low, p in have.items()
                             if low.startswith(char.lower() + ".") and usage.get((tex + "|" + p.split(".")[-1]).lower())
                             and kf_gamedata.export_class(kf, tex + "." + p) == "Texture"]
        users = self._users_of(tex)
        before = kf_pack.sigs_mats(ukx, char) if job["mode"] == "save" else []
        with kf_journal.note(kf, remove=[], copy=sorted({p for p in [utx, ukx] + users if os.path.isfile(p)})) as note:
            try:
                kf_pack.change_pack(job, say)
                self._arrange(job, tex, utx, users, inside(), say)
                if before:
                    self._skins_saved("%s.%s" % (job["pack_ukx"], char), before, kf_pack.sigs_mats(ukx, char), say)
                self._look_saved("%s.%s" % (job["pack_ukx"], char), job, say)
                if all(s.get("label") for s in job["slots"]):
                    kf_paths.remember_slots("%s.%s" % (job["pack_ukx"], char), [s["label"] for s in job["slots"]])
            except BaseException:
                note.restore()
                kf_vfs._mem.clear()
                kf_compile.clear_memory()
                raise

    def _look_saved(self, mesh_ref, job, say):
        """The portrait / own sleeves are other textures than before: the mods and .upl lines of the character that named the
        old ones name the new ones. One with a portrait of its own choice stays as it is."""
        kf, key, was, made = cm.KF_DIR, kf_paths._sleeve_key(mesh_ref), job.get("was") or {}, job.get("_made") or {}

        def final(p):                               # where a texture of the job is now
            if not p:
                return None
            ref = made.get(p.lower()) or (p[len(kf_vfs.GAME):] if p.startswith(kf_vfs.GAME) else None)
            return ref and self._MOVED.get((kf_vfs.GAME + ref).lower(), kf_vfs.GAME + ref)[len(kf_vfs.GAME):]
        new = {k: final(job.get(k)) for k in ("portrait", "sleeves")}
        kf_paths.remember_look(mesh_ref, new)
        old = {k: (final(was.get(k)) or "").lower() for k in new}
        change = {prop: ((lambda now, k=k: now == old[k]), new[k]) for k, prop in (("portrait", "Portrait"), ("sleeves", "SleeveTexture"))
                  if old[k] and new[k] and new[k].lower() != old[k]}
        if "SleeveTexture" in change:
            kf_paths.remember_sleeves(mesh_ref, None)
        self._retarget(mesh_ref, change, "new " + " and ".join(k for k, prop in (("portrait", "Portrait"), ("sleeves", "SleeveTexture")) if prop in change), say)

    def _skins_saved(self, mesh_ref, before, now, say):
        """A slot uses another texture than before (the shared one, or one of its own again): the mods and .upl lines of the
        character that named the old one are changed. One with skins of its own choice stays as it is."""
        def two(mats):
            mats = [self._MOVED.get((kf_vfs.GAME + (m or "")).lower(), kf_vfs.GAME + (m or ""))[len(kf_vfs.GAME):] for m in mats]
            return [mats[0], mats[1] if len(mats) > 1 else mats[0]]
        old, new = [m.lower() for m in two(before)], two(now)
        if old == [m.lower() for m in new]:
            return

        change = {prop: ((lambda now, i=i: now == old[i]), new[i]) for i, prop in enumerate(("BodySkinName", "FaceSkinName")) if old[i] != new[i].lower()}
        self._retarget(mesh_ref, change, "new textures", say)

    def _retarget(self, mesh_ref, change, what, say):
        """A character's own values in every mod and collection that holds it, and in its .upl lines. change: {"Portrait" /
        "BodySkinName" / "FaceSkinName" / "SleeveTexture": (is this value, lower case, to be changed?, new reference)}.
        Read back from the .u, changed there, compiled in one run; nothing else of them is touched."""
        if not change:
            return
        kf, key = cm.KF_DIR, kf_paths._sleeve_key(mesh_ref)
        same = lambda m: "." in (m or "") and kf_paths._sleeve_key(m) == key
        packs, records, species = kf_gamedata.custom_packages(kf), {}, set()
        for stem, path in packs.items():
            for rec in kf_gamedata.package_records(path):
                if same(rec.get("mesh")):
                    records.setdefault(stem, set()).add(rec["record"].lower())
                    species.add((rec.get("species") or "").split(".")[-1].lower())
        system, upls = os.path.join(kf, "System"), {}
        for f in sorted(os.listdir(system), key=str.lower):
            if f.lower().endswith(".upl"):
                with open(os.path.join(system, f), "rb") as fh:
                    lines = fh.read().decode("latin-1").split("\n")
                hit = [i for i, ln in enumerate(lines) if same((re.search(r"\bMesh=([\w.]+)", ln, re.I) or [None, ""])[1])]
                if hit:
                    upls[f] = (lines, hit)
                    species |= {(re.search(r"\bspecies=([\w.]+)", lines[i], re.I) or [None, ""])[1].split(".")[-1].lower() for i in hit}
        species.discard("")

        def record(text):
            for prop, (stale, new) in change.items():
                if prop != "SleeveTexture":
                    text = re.sub(r"(\b%s\s*=\s*(?:string\()?(?:\w+'|\"))([\w.]+)" % prop,
                                  lambda m: m.group(1) + new if stale(m.group(2).lower()) else m.group(0), text, flags=re.I)
            return text

        def sleeve(text):
            stale, new = change["SleeveTexture"]
            line = re.compile(r"^[ \t]*SleeveTexture\s*=\s*\w+'([\w.]*)'[^\n]*\n", re.I | re.M)
            now = line.search(text)
            if not stale(now.group(1).lower() if now else "") or not re.search(r"^defaultproperties\s*\{", text, re.I | re.M):
                return text
            text = re.sub(r"(^defaultproperties\s*\{[ \t]*\n)", lambda m: m.group(1) + "    SleeveTexture=%s\n" % kf_compile.material_literal(kf, new),
                          line.sub("", text), count=1, flags=re.I | re.M)
            load = '#exec obj load file="%s.utx"' % new.split(".")[0]
            if kf_compile.is_official_sleeves(new) and load.lower() not in text.lower():
                text = re.sub(r"(^class\s[^;]*;[ \t]*\n)", lambda m: m.group(1) + load + "\n", text, count=1, flags=re.I | re.M)
            return text

        texts = {}
        for stem, path in sorted(packs.items()):
            pkg = os.path.splitext(os.path.basename(path))[0]
            try:
                exps = kf_ukxmesh.package_index(path)[2]
            except Exception:  # noqa: BLE001
                continue
            mine = {e[1].lower() for e in exps if e[0] == "Class"} & species if "SleeveTexture" in change else set()
            if stem not in records and not mine:
                continue
            files = {f: c.replace("\r\n", "\n") for f, c in kf_compile.decompile_u(kf, pkg).items()}
            done = {}
            for f, c in files.items():
                name = os.path.splitext(f)[0].lower()
                done[f] = record(c) if name in records.get(stem, ()) else sleeve(c) if name in mine else c
            if done == files:
                continue
            if any(e[0] in ("SkeletalMesh", "Texture", "Sound", "StaticMesh", "MeshAnimation") for e in exps):
                say("  ! %s.u holds models, textures or sounds of its own, so it can't be compiled again: it keeps its old look" % pkg)
                continue
            texts[pkg] = {f: kf_compile.heal_refs(kf, c) for f, c in done.items()}
        if texts:
            say("=== %s: %s ===" % (", ".join(sorted(texts, key=str.lower)), what))
            self._compile_texts(texts, [], what, say)
        for f, (lines, hit) in upls.items():
            was = list(lines)
            for i in hit:
                for prop, keys in (("Portrait", "(?:Locked)?Portrait"), ("BodySkinName", "BodySkin"), ("FaceSkinName", "FaceSkin")):
                    if prop in change:
                        stale, new = change[prop]
                        lines[i] = re.sub(r"\b(%s=)([\w.]+)" % keys, lambda m: m.group(1) + new if stale(m.group(2).lower()) else m.group(0), lines[i], flags=re.I)
            if lines != was:
                with open(os.path.join(system, f), "wb") as fh:
                    fh.write("\n".join(lines).encode("latin-1"))
                say("  %s: %s" % (f, what))

    def _compile_texts(self, texts, pkgs, shown, say):
        """Compiles the packages of `texts` ({package: {file: class text}}) and `pkgs` (from their own sources) in one run: all or none."""
        kf = cm.KF_DIR
        every = sorted(texts, key=str.lower) + pkgs
        say("  compiling %s" % ", ".join(every))
        with kf_compile.scratch_sources(kf, list(texts), say):
            for pkg, files in texts.items():
                cls_dir = os.path.join(kf, pkg, "Classes")
                if os.path.isdir(cls_dir):           # the user's own: saved above, it comes back afterwards
                    shutil.rmtree(cls_dir)
                os.makedirs(cls_dir)
                for f, c in files.items():
                    with open(os.path.join(cls_dir, f), "w", encoding="latin-1", newline="") as fh:
                        fh.write(c)
                say("  %s.u: %s" % (pkg, shown))
            kf_compile.compile_packages(kf, every, say)

    @staticmethod
    def _flags_of(utx, path):
        props = object_props(utx, path.split(".")[-1])[1]
        return {f: bool(props.get(f)) for f in TEXTURE_FLAGS}

    def _users_of(self, tex):
        """The .ukx and .utx files (not the game's own) that take textures out of Textures\\<tex>.utx."""
        import kf_pack
        out = []
        for sub, ext, official in (("Animations", ".ukx", kf_compile.is_official_ukx), ("Textures", ".utx", kf_compile.is_official_utx)):
            d = os.path.join(cm.KF_DIR, sub)
            for f in sorted(os.listdir(d), key=str.lower):
                stem = os.path.splitext(f)[0]
                if not f.lower().endswith(ext) or official(stem) or (ext == ".utx" and stem.lower() == tex.lower()):
                    continue
                try:
                    if kf_pack.imports_package(os.path.join(d, f), tex):
                        out.append(os.path.join(d, f))
                except Exception:  # noqa: BLE001  - a file that can't be read names nothing
                    pass
        return out

    def _arrange(self, job, tex, utx, users, have, say):
        """The group moves and deletions of a pack save; the meshes, mods and .upl lines that name a moved texture follow."""
        import kf_pack
        kf, head = cm.KF_DIR, (kf_vfs.GAME + tex + ".").lower()
        made = {k: v.partition(".")[2].lower() for k, v in (job.get("_made") or {}).items()}
        moves, names = {}, {}
        for p, group in (job.get("places") or {}).items():
            low = made.get(p.lower()) or (p[len(head):].lower() if p.lower().startswith(head) else None)
            if not low or low not in have or (group and not re.match(r"^[A-Za-z0-9_]+$", group)):
                continue
            if have[low].rpartition(".")[0].lower() != group.lower() and kf_gamedata.export_class(kf, tex + "." + have[low]) == "Texture":
                moves[low] = group
        for p, name in (job.get("names") or {}).items():          # renamed ones (shaders and combiners of other characters too)
            low = made.get(p.lower()) or re.sub(r"^\w+:", "", p).partition(".")[2].lower()
            if low in have and re.match(r"^[A-Za-z0-9_]+$", name) and have[low].split(".")[-1] != name:
                names[low] = name
        moves = {low: (moves.get(low, have[low].rpartition(".")[0]), names.get(low, have[low].split(".")[-1])) for low in {**moves, **names}}
        drops = {re.sub(r"^\w+:", "", p).partition(".")[2].lower() for p in job.get("drops") or []
                 if re.sub(r"^\w+:", "", p).lower().startswith(tex.lower() + ".")}
        drops = {d for d in drops if d in have and d not in moves}
        goal = {low: ".".join(filter(None, to)) for low, to in moves.items()}
        for low in names:                                   # names are unique in a pack, whatever the group
            if any(h.split(".")[-1] == names[low].lower() for h in have if h not in moves and h not in drops):
                raise RuntimeError("%s is already the name of another texture" % names[low])
        taken = {v.lower() for v in goal.values()} & (set(have) - set(moves))      # something of that name is in the group already
        if taken or drops:
            named = set(k.partition("|")[2] for k in self.pack_usage(job["pack_ukx"])["usage"])
            full = set()
            for path in users + list(kf_gamedata.custom_packages(kf).values()):
                try:
                    full |= {".".join(p).lower() for p in kf_ukxmesh.import_paths(kf_ukxmesh.package_index(path)[1])}
                except Exception:  # noqa: BLE001
                    continue
            pk = kf_pack.Pkg(utx)
            for k, e in enumerate(pk.exports, 1):         # and what the package's own shaders hold
                if pk.class_name(e) not in ("Texture", "Package") and pk.path(k).lower() not in drops:
                    full |= {(tex + "." + r).lower() for _n, r in kf_pack._refs(pk, e)}
            for low in sorted(drops | taken):
                if (tex + "." + low).lower() in full or (low in drops and low.split(".")[-1] in named
                                                         and sum(h.split(".")[-1] == low.split(".")[-1] for h in have) == 1):
                    if low in taken:
                        raise RuntimeError("%s is in that group already and still used. Rename or delete it first." % have[low])
                    say("  %s stays: it is still used" % have[low])
                    drops.discard(low)
                elif low in taken:
                    drops.add(low)
        if not moves and not drops:
            return
        import kf_guid
        prints = kf_pack.texture_fingerprints(utx)
        data = kf_pack.arrange_utx(utx, moves, drops)
        with open(utx, "wb") as fh:
            fh.write(kf_guid.with_guid(data, os.urandom(16)))
        after = kf_pack.texture_fingerprints(utx)
        for p, (cls, sig) in prints.items():
            low = p.lower()
            if cls == "Texture" and low not in drops and after.get(goal.get(low, p)) != (cls, sig):
                raise RuntimeError("%s did not come through the move unchanged" % p)
        for low in sorted(drops):
            say("  %s deleted" % have[low])
        for low, new in goal.items():
            say("  %s: now %s%s" % (have[low].split(".")[-1], "in " if low not in names else "", (new.rpartition(".")[0] or tex) if low not in names else new))
        if moves:
            for path in users:
                kf_pack.arrange_imports(path, tex, moves)
        kf_vfs._mem.clear()
        kf_compile.clear_memory()
        self._UTX_MEM.clear()
        if not moves:
            return
        gone = {(tex + "." + low).lower(): tex + "." + new for low, new in goal.items()}
        rule = re.compile(r"(?<![\w.])(%s)(?!\w|\.\w)" % "|".join(sorted((re.escape(g) for g in gone), key=len, reverse=True)), re.I)
        self._rewrite_refs([(rule, lambda m: gone[m.group(1).lower()])], say, "the new texture groups", tex)
        for low, new in gone.items():
            self._MOVED[(kf_vfs.GAME + low).lower()] = kf_vfs.GAME + new
        kf_paths.move_sources(gone)
        kf_paths.move_looks(gone)

    def pack_save(self, job):
        """Save / add one character of a character pack (see kf_pack.change_pack)."""
        if not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", job.get("character") or ""):
            return {"error": "The character name must be letters, digits and _, starting with a letter."}
        return self._pack_job(self._no_sleeve_copy(job), "SAVE" if job.get("mode") == "save" else "ADD")

    # -- the game's own sleeves chosen for a character -------------------------
    @staticmethod
    def _chosen_sleeves(mesh_ref):
        ref = kf_paths.chosen_sleeves(mesh_ref) if "." in (mesh_ref or "") else None
        return kf_compile.live_ref(cm.KF_DIR, ref) if ref else None

    @staticmethod
    def _look(mesh_ref, what):
        """The portrait / sleeves texture this character was last saved with, if it is still there."""
        ref = kf_paths.look(mesh_ref, what) if "." in (mesh_ref or "") else None
        return kf_compile.live_ref(cm.KF_DIR, ref) if ref else None

    def _portrait_for(self, mesh_ref, guess):
        """What a mod is compiled with: the portrait the character was saved with, else what its mod has now, else the one
        found by its name."""
        saved = self._look(mesh_ref, "portrait")
        if saved:
            return saved
        key, lewis = kf_paths._sleeve_key(mesh_ref), ((self.default_extras().get("portrait") or {}).get("ref") or "").lower()
        now = next((c["portrait"] for c in kf_gamedata.list_characters(cm.KF_DIR) if c.get("portrait") and not c.get("unregistered")
                    and c["portrait"].lower() != lewis and kf_paths._sleeve_key(c["mesh"]) == key), None)
        return kf_compile.live_ref(cm.KF_DIR, now) or guess

    def _sleeves_for(self, mesh_ref, own, compiled=None):
        """What a mod is compiled with: the game's sleeves chosen for it, else what its mod has now, else its own texture,
        else the ones the Model tab shows (without any, the game would give it another character's).
        compiled: what its mod has now; None = look it up, "" = don't."""
        ref = self._chosen_sleeves(mesh_ref)
        if ref:
            return ref
        if compiled is None:
            key = kf_paths._sleeve_key(mesh_ref)
            compiled = next((c["sleeves"] for c in kf_gamedata.list_characters(cm.KF_DIR)
                             if c.get("sleeves") and kf_paths._sleeve_key(c["mesh"]) == key), None)
        return kf_compile.live_ref(cm.KF_DIR, compiled) or self._look(mesh_ref, "sleeves") or own or (self.default_extras().get("sleeves") or {}).get("ref")

    @staticmethod
    def _no_sleeve_copy(job):
        """One of the game's own textures picked as "custom" sleeves is named, not copied into the character's package."""
        p = job.get("sleeves") or ""
        ref = p[len(kf_vfs.GAME):] if p.startswith(kf_vfs.GAME) else ""
        return dict(job, sleeves=None, sleeves_ref=ref) if ref and kf_compile.is_official_sleeves(ref) else job

    def _sleeves_saved(self, mesh_ref, job, say):
        """After a save: remembers the sleeves, and compiles the mods of this character again when theirs are others
        (the sleeves are named inside the .u; a new picture in the same texture needs no compile)."""
        custom = bool(job.get("sleeves"))
        if not custom and not job.get("sleeves_ref"):
            return
        kf_paths.remember_sleeves(mesh_ref, None if custom else job["sleeves_ref"])
        lewis = ((self.default_extras().get("sleeves") or {}).get("ref") or "").lower()
        if custom:
            pkg, _, mesh = mesh_ref.partition(".")
            info = self.compile_info({"ukx": pkg + ".ukx", "mesh": mesh.split(".")[-1]})
            want = None if info.get("error") else self._sleeves_for(mesh_ref, info["sleeves"], "")
            stale = lambda now: not now or kf_compile.is_official_sleeves(now)
        else:
            want = self._chosen_sleeves(mesh_ref)
            stale = lambda now: now != want.lower() and (bool(now) or want.lower() != lewis)
        if want:
            self._retarget(mesh_ref, {"SleeveTexture": (stale, want)}, "new sleeves", say)

    _UTX_MEM = {}

    def utx_contents(self, pack):
        """Every texture / shader / combiner of a character pack's texture package with its group,
        so the Texture Viewer shows the groups of all the pack's characters."""
        import kf_pack
        try:
            tex = self._tex_pkg_of(pack)
            utx = os.path.join(cm.KF_DIR, "Textures", tex + ".utx")
            internal = not os.path.isfile(utx)
            if internal:                        # a mod that keeps its textures inside the mesh package
                tex, utx = pack, os.path.join(cm.KF_DIR, "Animations", pack + ".ukx")
                if not os.path.isfile(utx):
                    return {"items": []}
            st = os.stat(utx)
            sig = (utx, st.st_mtime_ns, st.st_size)
            if sig not in self._UTX_MEM:
                pk = kf_pack.Pkg(utx)
                items = []
                for n, e in enumerate(pk.exports, 1):
                    cls = pk.class_name(e)
                    if cls in ("Texture", "Shader", "Combiner"):
                        parts = pk.path(n).split(".")
                        path = tex + "." + ".".join(parts)
                        items.append({"key": ("kfgame:" if cls == "Texture" else "fmat:") + path, "path": "kfgame:" + path,
                                      "cls": cls, "group": ".".join(parts[:-1]), "name": parts[-1]})
                self._UTX_MEM.clear()
                self._UTX_MEM[sig] = items
            return {"items": self._UTX_MEM[sig], "internal": internal, "tex": tex}
        except Exception as e:  # noqa: BLE001
            return {"items": [], "error": str(e)}

    def pack_usage(self, pack):
        """{"package|name" (lower case): [mesh names]} - which models of a pack reference each texture,
        shader and combiner, following materials down to their textures."""
        import kf_pack
        try:
            kf = cm.KF_DIR
            ukx = os.path.join(kf, "Animations", pack + ".ukx")
            if not os.path.isfile(ukx):
                return {"usage": {}}
            own = {}
            for _, name, tp in mesh_materials(ukx):
                if tp:
                    own.setdefault(name.lower(), tp + "." + name)
            records = [c for c in kf_gamedata.list_characters(kf) if c["mesh"].split(".")[0].lower() == pack.lower()]
            opened, refs_of = {}, {}                        # package -> (Pkg, objects by name); ref -> the refs it holds

            def holds(ref):
                key = ref.lower()
                if key not in refs_of:
                    refs_of[key] = []
                    pkg = ref.split(".")[0]
                    if pkg.lower() not in opened:
                        path = kf_defaults.find_utx(kf, pkg)
                        try:
                            pk = kf_pack.Pkg(path) if path else None
                        except Exception:  # noqa: BLE001
                            pk = None
                        by = {pk.path(n).lower(): e for n, e in enumerate(pk.exports, 1)} if pk else {}
                        opened[pkg.lower()] = (pk, by, {k.rsplit(".", 1)[-1]: e for k, e in by.items()})
                    pk, by, named = opened[pkg.lower()]
                    e = pk and (by.get(key.split(".", 1)[-1]) or named.get(key.rsplit(".", 1)[-1]))
                    if e and pk.class_name(e) == "MaterialSequence":
                        refs_of[key] = [pkg + "." + r if r.lower() in by else r for r in self._sequence_refs(pk, e)]
                    elif e and pk.class_name(e) not in ("Texture", "SkeletalMesh"):
                        # a reference to the package's own object comes without the package's name
                        refs_of[key] = [pkg + "." + r if r.lower() in by else r for _, r in kf_pack._refs(pk, e)
                                        if r.lower() in by or "." in r]
                return refs_of[key]

            usage = {}
            for mesh in (e[1] for e in kf_ukxmesh.package_index(ukx)[2] if e[0] == "SkeletalMesh"):
                try:
                    if kf_gamedata.mesh_rig_error(ukx, mesh):
                        continue
                    mats = kf_ukxmesh.mesh_header_materials(ukx, mesh)
                except Exception:  # noqa: BLE001
                    continue
                mine = [c for c in records if c["mesh"].split(".")[-1].lower() == mesh.lower()] or [{}]      # a mesh may sit in a group: Pack_A.Aya_A.Aya_Mesh
                todo = []
                for c in mine:
                    skins = [c.get("body"), c.get("face")]
                    todo += [skins[i] if i < 2 and skins[i] else own.get(m.lower()) for i, m in enumerate(mats)]
                    todo += [c.get("portrait"), c.get("sleeves")]
                todo += [own.get(m.lower()) for m in mats]          # the model's own material slots count as used too (a skin override only bypasses them)
                seen = set()
                while todo:
                    ref = todo.pop()
                    if not ref or ref.lower() in seen:
                        continue
                    seen.add(ref.lower())
                    parts = ref.split(".")
                    usage.setdefault((parts[0] + "|" + parts[-1]).lower(), set()).add(mesh)
                    todo += holds(ref)
            return {"usage": {k: sorted(v) for k, v in usage.items()}}
        except Exception as e:  # noqa: BLE001
            return {"usage": {}, "error": str(e)}

    @staticmethod
    def _sequence_refs(pk, e):
        """The frames of a MaterialSequence: they sit inside its SequenceItems array, one level deeper
        than the ordinary properties."""
        import kf_pack
        r, out = kf_pack.R(e["data"]), []

        def block(depth):
            while True:
                name = pk.name(r.ci())
                if name == "None":
                    return
                info = r.u8(); t = info & 0xF; si = (info >> 4) & 7; arr = info & 0x80
                if t == 10:
                    r.ci()
                size = kf_pack.FIXED.get(si)
                if size is None:
                    size = r.u8() if si == 5 else r.u16() if si == 6 else r.i32()
                if arr and t != 3:
                    b0 = r.u8()
                    if b0 >= 0x80:
                        r.bytes(1 if (b0 & 0xC0) == 0x80 else 3)
                if t == 9 and name == "SequenceItems" and not depth:
                    for _ in range(r.ci()):
                        block(1)
                    continue
                v = r.bytes(size)
                if t == 5:
                    ref = kf_pack.R(v).ci()
                    if ref:
                        out.append(pk.path(ref))

        try:
            block(0)
        except Exception:  # noqa: BLE001
            pass
        return out

    def material_info(self, ref):
        """One game shader / combiner as the Detail panel shows it."""
        try:
            kf = cm.KF_DIR
            out = {"material": ref.split(".")[-1], "dds": None}
            path = kf_vfs.game(ref)
            if kf_vfs.exists(path):
                out["dds"] = path
            out.update(self._material_from_game(kf, ref, [], ref))
            return out
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}

    def _tex_pkg_of(self, pack):
        """The texture package a character pack's meshes use (BACharacterPack01_A -> BACharacterPack01_T)."""
        import kf_pack
        derived = re.sub(r"_A$", "", pack, flags=re.I) + "_T"
        ukx = os.path.join(cm.KF_DIR, "Animations", pack + ".ukx")
        try:
            # a mod with its textures inside the .ukx has no texture package of its own (a mesh of it may
            # still borrow from a game one, which must never be taken for the pack's)
            if not os.path.isfile(os.path.join(cm.KF_DIR, "Textures", derived + ".utx")) and \
                    any(e[0] == "Texture" for e in kf_ukxmesh.package_index(ukx)[2]):
                return derived
            has = lambda p: os.path.isfile(os.path.join(cm.KF_DIR, "Textures", p + ".utx"))
            paths = [p for p in kf_pack.mesh_material_paths(ukx).values() if p]
            for path in paths:
                if path.count(".") >= 2 and has(path.split(".")[0]):
                    return path.split(".")[0]
            if not has(derived):                         # the pack was renamed: its textures (without groups) keep their package
                for p in (path.split(".")[0] for path in paths):
                    if p.lower() not in cm.STOCK_PACKAGES and has(p):
                        return p
        except Exception:  # noqa: BLE001
            pass
        return derived

    def pack_move(self, job):
        """Merge: every character of Animations\\<src>.ukx moves into <dst>.ukx (textures into its .utx),
        the old pack goes to the Recycle Bin and scripts / .upl lines that named it are fixed and compiled again.
        With job["character"] only that character moves (Merge) - the pack stays unless it was the last one.
        Duplicate: the characters are copied into <dst> together with the textures they use; the originals and everything that names them stay as they are."""
        import kf_pack
        src, dst, mode, character = job.get("src"), job.get("dst"), job.get("mode"), job.get("character")
        ok_name = re.compile(r"^[A-Za-z0-9_]+$")
        if mode not in ("merge", "duplicate") or not ok_name.match(src or "") or not ok_name.match(dst or ""):
            return {"error": "Invalid package name."}
        if src.lower() == dst.lower():
            return {"error": "Choose a different character pack."}
        kf = cm.KF_DIR
        s_ukx, d_ukx = (os.path.join(kf, "Animations", p + ".ukx") for p in (src, dst))
        for p in (s_ukx, d_ukx):
            if not os.path.isfile(p):
                return {"error": "%s is not in your Killing Floor folder." % os.path.relpath(p, kf)}
        s_tex, d_tex = self._tex_pkg_of(src), self._tex_pkg_of(dst)
        d_utx = os.path.join(kf, "Textures", d_tex + ".utx")
        if not os.path.isfile(d_utx):
            return {"error": "%s has no texture package (Textures\\%s.utx)." % (dst, d_tex)}
        have = [e[1] for e in kf_ukxmesh.package_index(s_ukx)[2] if e[0] == "SkeletalMesh"]
        meshes = [character] if character else have
        if character and character not in have:
            return {"error": "%s is not in %s." % (character, src)}
        whole = not character or len(have) == 1              # the source pack goes away with its last character
        there = {e[1].lower() for e in kf_ukxmesh.package_index(d_ukx)[2] if e[0] == "SkeletalMesh"}
        clash = [m for m in meshes if m.lower() in there]
        if clash:
            return {"error": "%s already has a character named %s." % (dst, ", ".join(clash))}
        with self._lock:
            if self._running:
                return {"error": "already running"}
            self._running, self._ok, self._lines = True, True, []
            self._cancelled = False
            cm.reset_cancel()

        def say(line):
            with self._lock:
                self._lines.append(line)

        def work():
            tmp = os.path.join(HERE, "temp", "merge")
            s_utx = os.path.join(kf, "Textures", s_tex + ".utx")
            saved = kf_pack.backup([d_ukx, d_utx] + ([s_ukx, s_utx] if mode == "merge" and not whole and os.path.isfile(s_utx) else []),
                                   os.path.join(tmp, "backup"))
            try:
                say("=== %s %s -> %s ===" % (mode.upper(), ", ".join(meshes), dst))
                looks = []
                for mesh in meshes:
                    say("-- %s" % mesh)
                    psk = kf_vfs.mesh(s_ukx, mesh)
                    entry = self.pack_entry(src, mesh)
                    if entry.get("error"):
                        raise RuntimeError(entry["error"])
                    entry["sleeves"] = self._sleeves_for(entry["mesh"], entry.get("sleeves"))
                    ct = self.character_textures(entry, psk)
                    for p in ct["problems"]:
                        say("  ! " + p)
                    slots = [s for s in ct["slots"]]
                    if any(not s.get("dds") for s in slots):
                        raise RuntimeError("%s: a material could not be read from %s" % (mesh, src))
                    scale = kf_ukxmesh.read_mesh(s_ukx, mesh)["scale"][0]
                    kf_pack.change_pack({"mode": "add", "keep_names": True, "pack_ukx": dst, "tex_pkg": d_tex,
                                         "character": mesh, "slots": slots, "portrait": ct.get("portrait"),
                                         "sleeves": ct.get("sleeves"), "scale": scale, "psk": psk}, say)
                    looks.append(("%s.%s" % (dst, mesh), None if ct.get("sleeves") else ct["sleeves_ref"]))
                if mode == "merge":
                    cm.check_cancel()
                    if whole:
                        self._fix_references(src, s_tex, dst, d_tex, say)
                        drop = [s_ukx] + ([os.path.join(kf, "Textures", s_tex + ".utx")] if s_tex.lower() != d_tex.lower() else [])
                        kf_compile._recycle([p for p in drop if os.path.isfile(p)])
                        say("  %s moved to the Recycle Bin" % ", ".join(os.path.basename(p) for p in drop))
                    else:
                        kf_pack.change_pack({"mode": "delete", "pack_ukx": src, "tex_pkg": s_tex, "character": character}, say)
                        self._fix_references(src, s_tex, dst, d_tex, say, character)
                for ref, official in looks:
                    kf_paths.remember_sleeves(ref, official)
                    kf_paths.copy_slots("%s.%s" % (src, ref.split(".")[-1]), ref)
                kf_vfs._mem.clear()
            except cm.Cancelled:
                kf_pack.restore(saved)
                self._ok = False; self._cancelled = True
                say("Cancelled - %s was put back." % dst)
            except (Exception, SystemExit) as e:  # noqa: BLE001
                kf_pack.restore(saved)
                kf_vfs._mem.clear()
                self._ok = False
                say("ERROR " + str(e))
                say("  %s was put back" % dst)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
                try:
                    os.rmdir(os.path.dirname(tmp))
                except OSError:
                    pass
                with self._lock:
                    self._running = False

        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    def _fix_references(self, old_a, old_t, new_a, new_t, say, character=None):
        """Scripts of mod packages (<KF>\\<Pkg>\\Classes\\*.uc) and System\\*.upl lines that name the old
        packages now name the new ones (only for one character when `character` is given); the changed
        script packages are compiled again."""
        new_of = {old_a.lower(): new_a, old_t.lower(): new_t}
        if character:
            pat = re.compile(r"\b(%s|%s)\.%s(?![A-Za-z0-9])" % (re.escape(old_a), re.escape(old_t), re.escape(character)), re.I)
            rules = [(pat, lambda m: "%s.%s" % (new_of[m.group(1).lower()], character))]
        else:
            rules = [(re.compile(r"\b(%s|%s)\b" % (re.escape(old_a), re.escape(old_t)), re.I), lambda m: new_of[m.group(1).lower()])]
        self._rewrite_refs(rules, say, "%s / %s" % (new_a, new_t), old_a)

    def _rewrite_refs(self, rules, say, shown, old_name):
        kf = cm.KF_DIR

        def apply(raw):
            for pat, rep in rules:
                raw = pat.sub(rep, raw)
            return raw
        def rewrite(path):
            with open(path, "rb") as fh:
                raw = fh.read()
            new = apply(raw.decode("latin-1")).encode("latin-1")
            if new == raw:
                return False
            before[path] = raw
            with open(path, "wb") as fh:
                fh.write(new)
            return True
        pkgs, texts, before = [], {}, {}
        system = os.path.join(kf, "System")
        try:
            for d in sorted(os.listdir(kf), key=str.lower):
                cls_dir = os.path.join(kf, d, "Classes")
                if re.search(r"_bak\d*$", d, re.I) or not os.path.isdir(cls_dir):
                    continue
                hit = [f for f in os.listdir(cls_dir) if f.lower().endswith(".uc") and rewrite(os.path.join(cls_dir, f))]
                for f in hit:
                    say("  %s\\Classes\\%s: now names %s" % (d, f, shown))
            # the compiled packages: read back from the .u, changed, compiled again. A source folder next to it is not what gets
            # compiled (it may be older than the .u, or only the template a save leaves there)
            for stem, path in sorted(kf_gamedata.custom_packages(kf).items()):
                pkg = os.path.splitext(os.path.basename(path))[0]
                try:
                    _n, imps, exps = kf_ukxmesh.package_index(path)
                    refs = {".".join(p) + "." for p in kf_ukxmesh.import_paths(imps)}
                except Exception:  # noqa: BLE001
                    continue
                if not any(apply(r) != r for r in refs):
                    continue
                if any(e[0] in ("SkeletalMesh", "Texture", "Sound", "StaticMesh", "MeshAnimation") for e in exps):
                    if os.path.isdir(os.path.join(kf, pkg, "Classes")):
                        pkgs.append(pkg)                     # its own sources import them again
                        continue
                    raise RuntimeError("%s.u names %s but holds models, textures or sounds of its own, so it can't be compiled again"
                                       % (pkg, old_name))
                texts[pkg] = {f: kf_compile.heal_refs(kf, apply(c)) for f, c in kf_compile.decompile_u(kf, pkg).items()}
            if texts or pkgs:
                self._compile_texts(texts, pkgs, "now names %s" % shown, say)
            else:
                say("  no compiled mod names %s - nothing to compile" % old_name)
            for f in sorted(os.listdir(system), key=str.lower):
                if f.lower().endswith(".upl") and rewrite(os.path.join(system, f)):
                    say("  %s: now names %s" % (f, shown))
        except BaseException:
            for path, raw in before.items():                 # scripts and .upl files as they were
                with open(path, "wb") as fh:
                    fh.write(raw)
            raise

    def char_rename(self, job):
        """Rename one character inside its pack: its mesh, its texture group and the material names
        (Old_xxx -> New_xxx) are rebuilt under the new name and the old ones removed; scripts and
        .upl lines that name them are fixed and compiled again."""
        import kf_pack
        pack, old, new = job.get("pack"), job.get("old"), job.get("new")
        ok_name = re.compile(r"^[A-Za-z0-9_]+$")
        if not (ok_name.match(pack or "") and ok_name.match(old or "") and ok_name.match(new or "")):
            return {"error": "Use English letters, digits and _ only."}
        if old == new:
            return {"error": "That is already its name."}
        kf = cm.KF_DIR
        ukx = os.path.join(kf, "Animations", pack + ".ukx")
        tex = self._tex_pkg_of(pack)
        utx = os.path.join(kf, "Textures", tex + ".utx")
        if not (os.path.isfile(ukx) and os.path.isfile(utx)):
            return {"error": "%s or its texture package is not in your Killing Floor folder." % pack}
        have = [e[1] for e in kf_ukxmesh.package_index(ukx)[2] if e[0] == "SkeletalMesh"]
        if old not in have:
            return {"error": "%s is not in %s." % (old, pack)}
        if new.lower() in (h.lower() for h in have):
            return {"error": "%s already has a character named %s." % (pack, new)}
        if len(have) < 2:
            return {"error": "Rename the character pack itself instead."}
        with self._lock:
            if self._running:
                return {"error": "already running"}
            self._running, self._ok, self._lines = True, True, []
            self._cancelled = False
            cm.reset_cancel()

        def say(line):
            with self._lock:
                self._lines.append(line)

        def work():
            tmp = os.path.join(HERE, "temp", "rename")
            saved = kf_pack.backup([ukx, utx], os.path.join(tmp, "backup"))
            try:
                say("=== RENAME %s -> %s (%s) ===" % (old, new, pack))
                entry = self.pack_entry(pack, old)
                if entry.get("error"):
                    raise RuntimeError(entry["error"])
                psk = kf_vfs.mesh(ukx, old)
                entry["sleeves"] = self._sleeves_for(entry["mesh"], entry.get("sleeves"))
                ct = self.character_textures(entry, psk)
                slots = []
                for s in ct["slots"]:
                    if not s.get("dds"):
                        raise RuntimeError("a material of %s could not be read" % old)
                    m = s["material"]
                    slots.append(dict(s, material=new + m[len(old):] if m.lower().startswith(old.lower()) else m))
                scale = kf_ukxmesh.read_mesh(ukx, old)["scale"][0]
                kf_pack.change_pack({"mode": "add", "keep_names": True, "pack_ukx": pack, "tex_pkg": tex, "character": new,
                                     "slots": slots, "portrait": ct.get("portrait"), "sleeves": ct.get("sleeves"),
                                     "scale": scale, "psk": psk}, say)
                cm.check_cancel()
                kf_pack.change_pack({"mode": "delete", "pack_ukx": pack, "tex_pkg": tex, "character": old}, say)
                a, t, o, n = (re.escape(x) for x in (pack, tex, old, new))
                rules = [(re.compile(r"\b(%s|%s)\.%s(?![A-Za-z0-9])" % (a, t, o), re.I), lambda m: "%s.%s" % (m.group(1), new)),
                         (re.compile(r"\b(%s\.%s\.)%s_" % (t, n, o), re.I), lambda m: "%s%s_" % (m.group(1), new))]
                self._rewrite_refs(rules, say, "%s" % new, old)
                kf_paths.copy_slots("%s.%s" % (pack, old), "%s.%s" % (pack, new))
                kf_paths.remember_sleeves("%s.%s" % (pack, new), None if ct.get("sleeves") else ct["sleeves_ref"])
                kf_vfs._mem.clear()
            except cm.Cancelled:
                kf_pack.restore(saved)
                self._ok = False; self._cancelled = True
                say("Cancelled - %s was put back." % pack)
            except (Exception, SystemExit) as e:  # noqa: BLE001
                kf_pack.restore(saved)
                kf_vfs._mem.clear()
                self._ok = False
                say("ERROR " + str(e))
                say("  %s was put back" % pack)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
                try:
                    os.rmdir(os.path.dirname(tmp))
                except OSError:
                    pass
                with self._lock:
                    self._running = False

        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    def pack_delete(self, job):
        return self._pack_job(dict(job, mode="delete"), "DELETE")

    def char_delete(self, mesh_pkg, tex_pkg):
        """Delete Character: its mesh package (.ukx) and texture package (.utx) go to the Recycle Bin."""
        kf = cm.KF_DIR or ""
        files = []
        for folder, ext, pkg in (("Animations", ".ukx", mesh_pkg), ("Textures", ".utx", tex_pkg)):
            if pkg and re.match(r"^[A-Za-z0-9_]+$", pkg):
                f = os.path.join(kf, folder, pkg + ext)
                if os.path.isfile(f):
                    files.append(f)
        lines = []
        try:
            if files:
                kf_compile._recycle(files)
            # slots that still use the deleted mesh package go back to the game's own character
            restored = kf_compile.restore_slots_of(kf, mesh_pkg, lines.append) if mesh_pkg and re.match(r"^[A-Za-z0-9_]+$", mesh_pkg) else []
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
        if not files and not restored:
            return {"error": "Nothing to delete: the character's packages are not in your Killing Floor folder."}
        kf_vfs._mem.clear()
        return {"ok": True, "deleted": [os.path.relpath(f, kf) for f in files], "lines": lines}

    def ukx_info(self, pkg):
        """Meshes inside Animations\\<pkg>.ukx and characters/mods that reference it."""
        if not pkg or not re.match(r"^[A-Za-z0-9_]+$", pkg):
            return {"error": "Invalid package name."}
        kf = cm.KF_DIR or ""
        path = os.path.join(kf, "Animations", pkg + ".ukx")
        exists = os.path.isfile(path)
        meshes = []
        if exists:
            try:
                meshes = [e[1] for e in kf_ukxmesh.package_index(path)[2] if e[0] == "SkeletalMesh"]
            except Exception:  # noqa: BLE001
                meshes = []
        refs = []
        by_key = {}

        def add_ref(label, mesh, source):
            k = ((mesh or "").lower(), (source or "").lower())
            if k not in by_key:
                entry = {"label": label, "mesh": mesh, "source": source}
                by_key[k] = entry
                refs.append(entry)
            return by_key[k]

        if kf_paths.is_kf_dir(kf):
            for c in kf_gamedata.list_characters(kf):
                if (c.get("mesh") or "").split(".")[0].lower() == pkg.lower():
                    add_ref(c.get("label") or c.get("name"), c.get("mesh"), c.get("source") or "")
            for u in kf_compile.list_upls(kf):
                if u.get("modified") and (u.get("mesh") or "").split(".")[0].lower() == pkg.lower():
                    k = ((u.get("mesh") or "").lower(), (u.get("file") or "").lower())
                    if k in by_key:
                        if u.get("default"):
                            by_key[k]["replaces"] = u["default"]
                    else:
                        add_ref(u.get("default") or u.get("file"), u.get("mesh"), u.get("file"))
            covered_src = {(r["source"] or "").lower() for r in refs}
            for _p, upath in kf_gamedata.custom_packages(kf).items():
                bn = os.path.basename(upath)
                if bn.lower() in covered_src:
                    continue
                try:
                    _n, imps, _e = kf_ukxmesh.package_index(upath)
                    if any(im[0] == "Package" and im[1] == 0 and im[2].lower() == pkg.lower() for im in imps):
                        add_ref(os.path.splitext(bn)[0], pkg, bn)
                except Exception:  # noqa: BLE001
                    pass
        return {"exists": exists, "file": "Animations\\%s.ukx" % pkg, "meshes": meshes, "refs": refs}

    def ukx_delete(self, pkg):
        """Send Animations\\<pkg>.ukx to the Recycle Bin."""
        if not pkg or not re.match(r"^[A-Za-z0-9_]+$", pkg):
            return {"error": "Invalid package name."}
        kf = cm.KF_DIR or ""
        path = os.path.join(kf, "Animations", pkg + ".ukx")
        if not os.path.isfile(path):
            return {"error": "Animations\\%s.ukx is not in your Killing Floor folder." % pkg}
        try:
            kf_compile._recycle([path])
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
        kf_vfs._mem.clear()
        return {"ok": True, "deleted": os.path.relpath(path, kf)}

    def ukx_rename(self, old_pkg, new_pkg, check=False):
        """Rename Animations\\<old_pkg>.ukx -> <new_pkg>.ukx and its texture package (Foo_A.ukx has Foo_T.utx); the mods and
        .upl lines that name them follow (background job).
        check: only says whether the name can be used."""
        if not old_pkg or not re.match(r"^[A-Za-z0-9_]+$", old_pkg):
            return {"error": "Invalid source package name."}
        if not new_pkg or not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", new_pkg):
            return {"error": "Use letters, digits and _ only, starting with a letter."}
        kf = cm.KF_DIR or ""
        anim = os.path.join(kf, "Animations")
        src = os.path.join(anim, old_pkg + ".ukx")
        dst = os.path.join(anim, new_pkg + ".ukx")
        if not os.path.isfile(src):
            return {"error": "Animations\\%s.ukx is not in your Killing Floor folder." % old_pkg}
        if old_pkg == new_pkg:
            return {"ok": True, "old": old_pkg, "new": new_pkg}
        if old_pkg.lower() != new_pkg.lower():
            why = kf_compile.name_taken(kf, new_pkg, ".ukx")
            if why:
                return {"error": "Can not use this name: " + why}
        if old_pkg.lower() != new_pkg.lower():
            existing = {f.lower() for f in os.listdir(anim)} if os.path.isdir(anim) else set()
            if (new_pkg + ".ukx").lower() in existing:
                return {"error": "%s.ukx already exists in your Animations folder." % new_pkg}
        import kf_journal
        import kf_pack
        old_t, new_t, users = self._rename_tex(old_pkg, new_pkg)
        if old_t and old_t.lower() != new_t.lower():
            why = kf_compile.name_taken(kf, new_t)
            if why:
                return {"error": "Can not use this name: " + why}
        if check:
            return {"ok": True}
        tex = os.path.join(kf, "Textures")
        moves = [(src, dst)] + ([(os.path.join(tex, old_t + ".utx"), os.path.join(tex, new_t + ".utx"))] if old_t else [])

        def move(a, b):
            if a.lower() == b.lower():               # only the capitals change
                tmp = a + ".__tmp_rename__"
                os.rename(a, tmp)
                a = tmp
            os.rename(a, b)

        def go(say):
            say("=== RENAME PACK %s -> %s ===" % (old_pkg, new_pkg))
            real = [(a, b) for a, b in moves if a.lower() != b.lower()]
            patched = users if old_t and old_t.lower() != new_t.lower() else []
            # what is there now is kept until everything that names it was compiled again
            with kf_journal.note(kf, remove=[b for _a, b in real], copy=sorted({a for a, _b in real} | set(patched))) as note:
                done = []
                try:
                    for p in patched:
                        kf_pack.rename_import(p, old_t, new_t)
                        say("  %s: its textures are in %s.utx now" % (os.path.basename(p), new_t))
                    for a, b in moves:
                        move(a, b)
                        done.append((a, b))
                        say("  %s -> %s" % (os.path.basename(a), os.path.basename(b)))
                    kf_vfs._mem.clear()
                    kf_compile.clear_memory()
                    names = {a.lower(): b for a, b in ((old_pkg, new_pkg), (old_t, new_t)) if a and a.lower() != b.lower()}
                    if names:
                        rule = re.compile(r"(?<![\w.])(%s)(?=\.)" % "|".join(re.escape(n) for n in names), re.I)
                        self._rewrite_refs([(rule, lambda m: names[m.group(1).lower()])], say, new_pkg, old_pkg)
                except BaseException:
                    for a, b in reversed(done):
                        move(b, a)
                    note.restore()
                    kf_vfs._mem.clear()
                    kf_compile.clear_memory()
                    say("  %s has its old name again" % ", ".join(os.path.basename(a) for a, _b in moves))
                    raise
            if old_t:
                kf_paths.rename_sources(old_t, new_t)
            kf_paths.rename_sleeves(old_pkg, new_pkg)
            s = kf_paths.load_settings()
            if old_pkg in s.get("packed", []):
                s["packed"] = [new_pkg if n == old_pkg else n for n in s["packed"]]
                kf_paths.save_settings(s)
            if old_pkg.lower() in (str(v).lower() for v in (s.get("u_converted") or {}).values()):      # made from an author's .u
                s["u_converted"] = {k: new_pkg if v.lower() == old_pkg.lower() else v for k, v in s["u_converted"].items()}
                kf_paths.save_settings(s)
        return dict(self._work(go), old=old_pkg, new=new_pkg, tex=[old_t, new_t] if old_t else None)

    def _rename_tex(self, old_pkg, new_pkg):
        """(texture package, its new name, files that take textures from it) for renaming a character pack, or (None, None, [])
        when the pack has no .utx of its own: textures inside the .ukx, or borrowed from another pack."""
        import kf_pack
        kf = cm.KF_DIR
        base = lambda p: re.sub(r"_A$", "", p, flags=re.I) + "_T"
        old_t, new_t = self._tex_pkg_of(old_pkg), base(new_pkg)
        if not os.path.isfile(os.path.join(kf, "Textures", old_t + ".utx")) or kf_compile.is_official_utx(old_t) or old_t == new_t:
            return None, None, []
        users = []
        for sub, ext, official in (("Animations", ".ukx", kf_compile.is_official_ukx), ("Textures", ".utx", kf_compile.is_official_utx)):
            d = os.path.join(kf, sub)
            for f in sorted(os.listdir(d), key=str.lower):
                stem = os.path.splitext(f)[0]
                if not f.lower().endswith(ext) or official(stem) or (ext == ".utx" and stem.lower() == old_t.lower()):
                    continue
                try:
                    if kf_pack.imports_package(os.path.join(d, f), old_t):
                        users.append(os.path.join(d, f))
                except Exception:  # noqa: BLE001  - a file that can't be read names nothing
                    pass
        packs = {os.path.splitext(os.path.basename(p))[0].lower() for p in users if p.lower().endswith(".ukx")}
        if old_t.lower() != base(old_pkg).lower() and packs - {old_pkg.lower()}:
            return None, None, []
        return old_t, new_t, users

    # -- files ----------------------------------------------------------------
    def dropped_paths(self):
        """Full paths of the files just dropped on the window. The page posts the dropped File objects to
        WebView2 ("FilesDropped") right before this call, and pywebview collects their paths in _dnd_state."""
        try:
            from webview.dom import _dnd_state
        except Exception:  # noqa: BLE001
            return []
        paths = [p for _n, p in _dnd_state["paths"]]
        _dnd_state["paths"].clear()
        return paths

    def pick_files(self, kind="wav", start=None):
        """Several files at once (voicelines)."""
        start = start or self._last_dir.get(kind) or HERE
        if self._window is not None:
            import webview
            mode = webview.FileDialog.OPEN if hasattr(webview, "FileDialog") else webview.OPEN_DIALOG
            res = self._window.create_file_dialog(mode, directory=start, allow_multiple=True,
                                                  file_types=("Wave sound (*.wav)",))
            paths = list(res or [])
        else:
            import tkinter
            from tkinter import filedialog
            root = tkinter.Tk(); root.withdraw(); root.attributes("-topmost", True)
            paths = list(filedialog.askopenfilenames(initialdir=start, filetypes=[("Wave sound", "*.wav")]))
            root.destroy()
        if paths:
            self._last_dir[kind] = os.path.dirname(paths[0])
        return paths

    def tex_source(self, ref):
        """The picture file this texture of a package was made from (remembered when it was saved), if it still exists."""
        p = kf_paths.source_of(ref)
        return {"path": p, "exists": bool(p and os.path.isfile(p))}

    def tex_source_set(self, ref, path):
        kf_paths.remember_source(ref.split(":", 1)[-1], path)
        return True

    def pick_file(self, kind):
        types = {"psk": ("Skeletal mesh (*.psk;*.ukx)",), "dds": ("Textures (*.dds;*.png;*.jpg;*.jpeg;*.tga;*.tif;*.tiff;*.bmp;*.gif)", "DDS texture (*.dds)")}[kind]
        start = self._last_dir.get(kind) or HERE
        if self._window is not None:
            import webview
            mode = webview.FileDialog.OPEN if hasattr(webview, "FileDialog") else webview.OPEN_DIALOG
            res = self._window.create_file_dialog(mode, directory=start, file_types=types)
            path = res[0] if res else None
        else:
            path = _tk_pick(kind, start)
        if path:
            self._last_dir[kind] = os.path.dirname(path)
            if kind == "dds":
                self._last_dir["dds"] = os.path.dirname(path)
        return path

    def load_psk(self, path, fresh=False):
        """A character mesh the user loads: refused unless it has the KF character skeleton."""
        try:
            if path.lower().endswith(".ukx"):            # the package's first mesh that is a character
                meshes = [e[1] for e in kf_ukxmesh.package_index(path)[2] if e[0] == "SkeletalMesh"]
                hit = next((m for m in meshes if not kf_gamedata.mesh_rig_error(path, m)), None)
                if meshes and not hit:
                    return {"error": "%s has no mesh with the Killing Floor character skeleton."
                            % os.path.basename(path), "no_rig": True}
                if hit:
                    path = kf_vfs.mesh(path, hit)
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
        g = self._load_psk(path, fresh)
        if g.get("error"):
            return g
        label = path.rsplit("|", 1)[-1] if kf_vfs.is_virtual(path) else os.path.basename(path)
        err = kf_gamedata.rig_error(label, [b["name"] for b in g["bones"]])
        if err:
            return {"error": err, "no_rig": True}
        labels = None
        if path.lower().startswith(kf_vfs.MESH) and "|" in path:       # a mesh of a .ukx: the slot names its .psk had
            ukx, mesh = path[len(kf_vfs.MESH):].rsplit("|", 1)
            labels = kf_paths.slot_names("%s.%s" % (os.path.splitext(os.path.basename(ukx))[0], mesh), len(g["materials"]))
        return dict(g, labels=labels or g["materials"])

    def _load_psk(self, path, fresh=False):
        try:
            if fresh:
                kf_vfs.forget(path)                 # Reimport: read the file again, not the copy in memory
            if path.lower().endswith(".ukx"):
                first = kf_ukxmesh.first_mesh(path)
                if not first:
                    return {"error": "%s has no skeletal mesh" % os.path.basename(path)}
                path = kf_vfs.mesh(path, first)
            p = cb.read_psk(path)
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
        pts, wedges, faces = p["points"], p["wedges"], p["faces"]
        big = cb.too_big(os.path.basename(path), p)
        if big:
            return {"error": big, "too_many": True}
        try:
            bones, raw = kf_anim.psk_skin(path)
        except Exception:  # noqa: BLE001
            bones, raw = [], []
        infl = {}
        for pt, bone, w in raw:
            infl.setdefault(pt, []).append((w, bone))
        pos, uv, sidx, swt = bytearray(), bytearray(), bytearray(), bytearray()
        for pi, u, v, _ in wedges:
            pos += struct.pack("<3f", *pts[pi])            # Unreal space; the view converts
            uv += struct.pack("<2f", u, v)
            top = sorted(infl.get(pi, [(1.0, 0)]), reverse=True)[:4]
            tot = sum(w for w, _ in top) or 1.0
            top += [(0.0, 0)] * (4 - len(top))
            sidx += struct.pack("<4H", *[b for _, b in top])
            swt += struct.pack("<4f", *[w / tot for w, _ in top])
        order = sorted(range(len(faces)), key=lambda i: faces[i][3])
        idx = bytearray()
        groups = []
        for i in order:
            w0, w1, w2, mat = faces[i]
            if not groups or groups[-1]["mat"] != mat:
                groups.append({"start": len(idx) // 4, "count": 0, "mat": mat})
            idx += struct.pack("<3I", w0, w1, w2)
            groups[-1]["count"] += 3
        zs = [q[2] for q in pts]
        enc = lambda x: base64.b64encode(bytes(x)).decode()
        return {"path": path, "name_guess": _name_guess(path), "materials": p["materials"],
                "foot_z": p["foot_z"], "height": max(zs) - min(zs),
                "counts": {"points": len(pts), "faces": len(faces), "bones": len(bones)},
                "positions": enc(pos), "uvs": enc(uv), "indices": enc(idx), "groups": groups,
                "skinIndex": enc(sidx), "skinWeight": enc(swt),
                "bones": [{"name": n, "parent": par, "q": list(q), "p": list(ps)} for n, par, q, ps in bones]}

    def soldier_anim_list(self):
        """The names of every animation of the game's soldier (KF_Soldier_Trip.ukx)."""
        try:
            if getattr(self, "_anims_dir", None) != cm.KF_DIR:
                self._anims, self._anims_dir = kf_gamedata.SoldierAnims(cm.KF_DIR), cm.KF_DIR
            skip = ("hitb", "hitf", "hitr", "hitl", "frag", "chturnl", "chreload", "chcharge", "driving", "blend", "chturnr", "chblend", "isfire", "isidle", "turnl", "turnr", "walkb", "walkf", "walkl", "walkr", "passenger", "chfastattack", "chhardattack", "fastattack", "hardattack", "dualiesattackleft", "dualiesattackright", "chdualiesattackleft", "chdualiesattackright")
            return sorted((v[0] for v in self._anims.seqs.values() if not v[0].lower().replace("_", "").startswith(skip)), key=str.lower)
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}

    def anim(self, name):
        """One soldier animation, read from the game's Animations\\KF_Soldier_Trip.ukx."""
        try:
            if getattr(self, "_anims_dir", None) != cm.KF_DIR:
                self._anims, self._anims_dir = kf_gamedata.SoldierAnims(cm.KF_DIR), cm.KF_DIR
            d = self._anims.get(name)
            if d:
                return d
            err = name + " not found in KF_Soldier_Trip.ukx"
        except Exception as e:  # noqa: BLE001
            err = "can't read Animations\\KF_Soldier_Trip.ukx (%s)" % e
        if name.lower() == "profile_idle":           # bundled copy for when the game folder isn't set
            bundled = os.path.join(kf_paths.ASSETS, "Profile_Idle.json")
            if os.path.exists(bundled):
                info = json.load(open(bundled, encoding="utf-8"))
                data = open(bundled[:-5] + ".bin", "rb").read()
                nb, nf = len(info["bones"]), info["frames"]
                tracks = []
                for bi in range(nb):
                    q, p = [], []
                    for f in range(nf):
                        v = struct.unpack_from("<7f", data, (f * nb + bi) * 28)
                        p += v[:3]; q += v[3:]
                    tracks.append({"q": q, "p": p, "t": list(range(nf))})
                return {"name": info["name"], "rate": info["rate"], "frames": nf,
                        "bones": info["bones"], "tracks": tracks}
        return {"error": err}

    def guess_textures(self, psk_path, materials):
        folder = os.path.dirname(psk_path)
        cands = [os.path.join(folder, "Textures"), folder]
        name = _name_guess(psk_path)
        out = []
        for m in materials:
            base = cb.slot_base(name, m)
            found = None
            for d in cands:
                for fn in (base + "_D.dds", m + ".dds", m.replace("_Shader", "_D") + ".dds"):
                    p = os.path.join(d, fn)
                    if os.path.isfile(p):
                        found = p
                        break
                if found:
                    break
            out.append(found)
        return out

    def load_dds(self, path, check_only=False):
        try:
            data = kf_vfs.read_bytes(path)
            read_dds(data, kf_vfs.display_name(path))
        except (OSError, DDSError) as e:
            return {"error": str(e)}
        return {"ok": True} if check_only else {"data": base64.b64encode(data).decode()}

    def image_source(self, path):
        """A picture as PNG for the crop window: the original file when it is a picture, else the .dds as PNG."""
        try:
            from PIL import Image
            import kf_tex
            raw = open(path, "rb").read() if kf_tex.is_image(path) else kf_vfs.read_bytes(path)
            img = Image.open(io.BytesIO(raw))
            img.load()
            img = img.convert("RGBA")
            buf = io.BytesIO()
            img.save(buf, "PNG")
            return {"data": base64.b64encode(buf.getvalue()).decode(), "w": img.width, "h": img.height}
        except Exception as e:  # noqa: BLE001
            return {"error": "can't read %s: %s" % (os.path.basename(path), e)}

    def store_crop(self, png_b64, name="Portrait", taken=()):
        """The cropped portrait (256x512 PNG from the crop window) -> kept in memory as the .dds it will be saved as."""
        try:
            import kf_tex
            used = {str(t).lower() for t in taken}
            new, n = name, 1
            while new.lower() in used or kf_vfs.exists(kf_vfs.MEMT + new):
                new, n = "%s%d" % (name, n), n + 1
            dds = kf_tex.image_to_dds(base64.b64decode(png_b64), "cropped portrait")
            return {"path": kf_vfs.put_memtex(new, dds)}
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}

    def image_thumb(self, path, size=64):
        """A small PNG of a picture file (the Texture Viewer tile). Skips the DXT conversion the full load does."""
        try:
            import kf_tex
            from PIL import Image
            if not kf_tex.is_image(path) or kf_vfs.is_virtual(path):
                return {"error": "not a picture file"}
            im = Image.open(path)
            w, h = im.size
            im.draft("RGB", (size * 2, size * 2))           # JPEG: decode at reduced size
            im = im.convert("RGBA")
            if kf_tex.forced(path) == "DXT1":
                im = im.convert("RGB")
            im.thumbnail((size, size), Image.BILINEAR)
            buf = io.BytesIO()
            im.save(buf, "PNG", compress_level=1)
            return {"data": base64.b64encode(buf.getvalue()).decode(), "size": [kf_tex._pow2(w), kf_tex._pow2(h)]}
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}

    def load_dds_png(self, path):
        try:
            from PIL import Image
            size = None
            import kf_tex
            if self._is_disk_picture(path) and not kf_tex.forced(path):     # shown as it is; it becomes a .dds only when saved
                img = Image.open(path)
                size = [kf_tex._pow2(img.width), kf_tex._pow2(img.height)]
                if os.path.splitext(path)[1].lower() in (".png", ".jpg", ".jpeg", ".gif", ".bmp"):
                    with open(path, "rb") as fh:             # the browser decodes these itself: no re-encoding
                        return {"data": base64.b64encode(fh.read()).decode(), "size": size}
                img = img.convert("RGBA")
            else:
                img = Image.open(io.BytesIO(kf_vfs.read_bytes(path))).convert("RGBA")
            buf = io.BytesIO()
            img.save(buf, "PNG", compress_level=1)          # lossless; only goes to the view, so speed over size
            return {"data": base64.b64encode(buf.getvalue()).decode(), "size": size}
        except Exception as e:  # noqa: BLE001
            return {"error": "can't preview %s: %s" % (os.path.basename(path), e)}

    # -- export a texture to a picture file ---------------------------------------
    EXPORT_FORMATS = {"png": "PNG image (*.png)", "jpg": "JPEG image (*.jpg;*.jpeg)", "dds": "DDS texture (*.dds)",
                      "tga": "Targa image (*.tga)", "tif": "TIFF image (*.tif;*.tiff)", "bmp": "Bitmap (*.bmp)"}
    EXPORT_NO_ALPHA = ("jpg",)                             # formats that can't keep the alpha channel

    @staticmethod
    def _export_fmt(path):
        ext = os.path.splitext(path)[1].lower().lstrip(".")
        ext = {"jpeg": "jpg", "tiff": "tif"}.get(ext, ext)
        return ext if ext in ("png", "jpg", "dds", "tga", "tif", "bmp") else None

    def export_folder(self, kind="export"):
        """Folder dialog for exporting several textures (or voicelines: kind 'voiceexport')."""
        start = self._last_dir.get(kind) or HERE
        if not os.path.isdir(start):
            start = HERE
        try:
            if self._window is not None:
                import webview
                mode = webview.FileDialog.FOLDER if hasattr(webview, "FileDialog") else webview.FOLDER_DIALOG
                res = self._window.create_file_dialog(mode, directory=start)
                path = (res[0] if res else None) if isinstance(res, (list, tuple)) else res
            else:
                import tkinter
                from tkinter import filedialog
                root = tkinter.Tk(); root.withdraw(); root.attributes("-topmost", True)
                path = filedialog.askdirectory(initialdir=start) or None
                root.destroy()
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
        if path:
            self._last_dir[kind] = path
        return {"path": path or None}

    def export_pick(self, name, multi=False, default_dir="Character_T"):
        """A Save dialog. One texture: the file to write. Several: the folder it is in is used, and the extension
        picks the format (every texture is written there under its own name)."""
        start = self._last_dir.get("export") or self._last_dir.get("dds") or HERE
        base = re.sub(r'[<>:"/\\|?*]', "_", re.sub(r"\.(dds|png|jpe?g|tga|tiff?|bmp)$", "", name or "texture", flags=re.I))
        try:
            if self._window is not None:
                import webview
                FD = getattr(webview, "FileDialog", None)
                mode = FD.SAVE if FD else webview.SAVE_DIALOG
                res = self._window.create_file_dialog(mode, directory=start, save_filename=("" if multi else base + ".png"),
                                                      file_types=tuple(self.EXPORT_FORMATS.values()))
                path = (res[0] if res else None) if isinstance(res, (list, tuple)) else res
            else:
                import tkinter
                from tkinter import filedialog
                root = tkinter.Tk(); root.withdraw(); root.attributes("-topmost", True)
                path = filedialog.asksaveasfilename(initialdir=start, initialfile=base + ".png")
                root.destroy()
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
        if not path:
            return {"path": None}
        fmt = self._export_fmt(path)
        if multi:
            parent = os.path.dirname(path)
            stem = os.path.splitext(os.path.basename(path))[0] if fmt else os.path.basename(path)
            stem = re.sub(r'[<>:"/\\|?*]', "_", stem).strip() or default_dir
            self._last_dir["export"] = parent
            return {"path": os.path.join(parent, stem), "fmt": fmt or "png"}
        if not fmt:
            path += ".png"
        self._last_dir["export"] = os.path.dirname(path)
        return {"path": path, "fmt": self._export_fmt(path)}

    @staticmethod
    def _export_source(path):
        """(Pillow image, the .dds bytes it came from or None, the picture file it came from or None)."""
        from PIL import Image
        import kf_tex
        if not kf_vfs.is_virtual(path) and kf_tex.is_image(path):
            return Image.open(path), None, path
        raw = kf_vfs.read_bytes(path)
        try:
            return Image.open(io.BytesIO(raw)), raw, None
        except Exception:  # noqa: BLE001
            return None, raw, None                          # a .dds Pillow can't show: fine for a .dds export

    def _export_names(self, items, target, fmt):
        """[(item, file path)] - one file, or one per texture in the folder (clashing names get _2, _3)."""
        if not os.path.isdir(target) and len(items) == 1:
            return [(items[0], target)]
        used, out = {}, []
        for it in items:
            base = re.sub(r'[<>:"/\\|?*]', "_", re.sub(r"\.(dds|png|jpe?g|tga|tiff?|bmp|gif)$", "", it["name"] or "texture", flags=re.I)) or "texture"
            n = used.get(base.lower(), 0) + 1
            used[base.lower()] = n
            out.append((it, os.path.join(target, "%s%s.%s" % (base, "" if n == 1 else "_%d" % n, fmt))))
        return out

    def export_check(self, items, target, fmt=None):
        """What to warn about before exporting: pictures whose alpha would be lost, files that already exist."""
        fmt = self._export_fmt(target) if (not fmt and not os.path.isdir(target)) else fmt
        if fmt not in self.EXPORT_FORMATS:
            return {"error": "Unknown format"}
        alpha, exists = [], []
        for it, dest in self._export_names(items, target, fmt):
            if len(items) > 1 and os.path.exists(dest):
                exists.append(os.path.basename(dest))
            if fmt in self.EXPORT_NO_ALPHA:
                try:
                    im = self._export_source(it["path"])[0]
                    if im is not None and "A" in im.convert("RGBA").getbands() and im.convert("RGBA").getchannel("A").getextrema()[0] < 255:
                        alpha.append(it["name"])
                except Exception:  # noqa: BLE001
                    pass
        return {"fmt": fmt, "alpha": alpha, "exists": exists}

    def export_run(self, items, target, fmt=None):
        import kf_tex
        fmt = self._export_fmt(target) if (not fmt and not os.path.isdir(target)) else fmt
        if fmt not in self.EXPORT_FORMATS:
            return {"error": "Unknown format"}
        done, errors = 0, []
        if len(items) > 1:
            try:
                os.makedirs(target, exist_ok=True)
            except OSError as e:
                return {"error": str(e)}
        for it, dest in self._export_names(items, target, fmt):
            try:
                im, raw, src = self._export_source(it["path"])
                if fmt == "dds":
                    data = raw if raw is not None else kf_tex.image_to_dds(open(src, "rb").read(), it["name"])
                    with open(dest, "wb") as fh:
                        fh.write(data)
                else:
                    if im is None:
                        raise ValueError("this .dds format can only be exported as .dds")
                    im.load()
                    if fmt == "jpg":
                        im.convert("RGB").save(dest, "JPEG", quality=95)
                    else:
                        im.convert("RGBA").save(dest, {"png": "PNG", "tga": "TGA", "bmp": "BMP", "tif": "TIFF"}[fmt])
                done += 1
            except Exception as e:  # noqa: BLE001
                errors.append("%s: %s" % (it["name"], e))
        return {"done": done, "errors": errors}

    # -- build ----------------------------------------------------------------
    def check(self, job):
        errors, warnings = cb.check(job)
        return {"errors": errors, "warnings": warnings}

    def create(self, job):
        job = self._no_sleeve_copy(job)
        with self._lock:
            if self._running:
                return {"error": "already running"}
            self._running, self._ok, self._lines = True, True, []
            self._cancelled = False
            cm.reset_cancel()

        def say(line):
            with self._lock:
                self._lines.append(line)

        def work():
            try:
                cb.create_character(job, log=say)
                kf_paths.save_project(dict(kf_paths.load_project(job["name"]) or {}, **job))   # keeps the voice setup
                if all(x.get("label") for x in job["slots"]):
                    kf_paths.remember_slots("%s.%s" % (job.get("ukx_pkg") or job["name"] + "_A", job["name"]), [x["label"] for x in job["slots"]])
                self._sleeves_saved("%s.%s" % (job.get("ukx_pkg") or job["name"] + "_A", job["name"]), job, say)
            except cm.Cancelled:
                self._ok = False; self._cancelled = True
                say("Cancelled.")
            except cb.BuildError as e:
                self._ok = False
                for l in str(e).splitlines():
                    say("ERROR " + l)
            except Exception:  # noqa: BLE001
                self._ok = False
                say("ERROR " + traceback.format_exc())
            finally:
                with self._lock:
                    self._running = False

        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    # -- Compile tab ----------------------------------------------------------------
    def compile_meshes(self):
        """Custom character meshes; 'pkg' = a <Name>Mod / <Name>ModSP package was made for it."""
        if not kf_paths.is_kf_dir(cm.KF_DIR):
            return []
        out = kf_compile.list_meshes(cm.KF_DIR)
        # used = some mod character (a .upl line, a record class or a species class in a mod's .u) shows this mesh - packs included
        used = {(c.get("mesh") or "").lower() for c in kf_gamedata.list_characters(cm.KF_DIR)}
        for m in out:
            n = re.sub(r"[^A-Za-z0-9_]", "_", m["name"])
            m["pkg"] = m["ref"].lower() in used or bool(kf_compile._u_path(cm.KF_DIR, n + "Mod") or kf_compile._u_path(cm.KF_DIR, n + "ModSP"))
        return out

    def compile_voice_used(self):
        """The .uax (or .ukx, when the voicepack is inside one) files that some mod package takes its sounds from (lower-case file names)."""
        if not kf_paths.is_kf_dir(cm.KF_DIR):
            return []
        sounds = os.path.join(cm.KF_DIR, "Sounds")
        have = {f.lower() for f in os.listdir(sounds)} if os.path.isdir(sounds) else set()
        anims = os.path.join(cm.KF_DIR, "Animations")
        have |= {f.lower() for f in os.listdir(anims) if f.lower().endswith(".ukx")} if os.path.isdir(anims) else set()      # a voicepack that sits inside a .ukx
        used = set()
        for path in kf_gamedata.custom_packages(cm.KF_DIR).values():
            try:
                _n, imps, _e = kf_ukxmesh.package_index(path)
            except Exception:  # noqa: BLE001
                continue
            used |= {im[2].lower() + ext for im in imps if im[0] == "Package" and im[1] == 0 for ext in (".uax", ".ukx") if im[2].lower() + ext in have}
        return sorted(used)

    def compile_info(self, mesh):
        """Skins, texture package, portrait and sleeves of a character mesh {'ukx', 'mesh'}."""
        kf = cm.KF_DIR
        try:
            err = kf_gamedata.mesh_rig_error(os.path.join(kf, "Animations", mesh["ukx"]), mesh["mesh"])
            if err:
                return {"error": err}
            skins = kf_compile.mesh_skins(kf, mesh["ukx"], mesh["mesh"])
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
        tex_pkg = (skins[0] or "").split(".")[0] if skins and skins[0] else os.path.splitext(mesh["ukx"])[0]
        if os.path.isfile(os.path.join(kf, "Textures", tex_pkg + ".utx")):
            tex_file, folder = tex_pkg + ".utx", "Textures"
        else:                                                    # textures kept inside the .ukx
            tex_file, folder = mesh["ukx"], "Animations"
        sk = (skins[0] or "") if skins else ""
        group = sk.split(".")[1] if sk.count(".") >= 2 else None          # this character's group in a shared texture package
        look = lambda words: (kf_compile.find_texture(kf, tex_file, words, folder, group, mesh["mesh"])
                              or kf_compile.find_texture(kf, mesh["ukx"], words, "Animations"))
        return {"skins": skins, "tex_file": tex_file, "tex_folder": folder,
                "portrait": look(["portrait"]), "sleeves": look(["sleeve", "1stp"])}

    def compile_upls(self, name, exact=False):
        return kf_compile.list_upls(cm.KF_DIR, (name or "") + ("" if exact else "Mod"))

    def compile_voice_groups(self, uax):
        """The voice groups (sub-packages with sound groups) of a voicepack."""
        try:
            u = kf_voice.read_uax(kf_compile.voice_path(cm.KF_DIR or "", os.path.basename(uax or "")))
            if not kf_voice.is_multi_set(u, kf_voice.slot_map(cm.KF_DIR, os.path.basename(uax or ""))):
                return {"groups": [], "single": True}        # one voice over several sub-packages: no group to pick
        except Exception:  # noqa: BLE001
            return {"groups": []}
        return {"groups": sorted({o for g, o in u["outer"].items() if o and g in u["groups"]}, key=str.lower)}

    def compile_scan(self, entries):
        """For each mod character: what its references miss - 'model', 'texture', 'voicepack'."""
        kf = cm.KF_DIR
        cache = {}

        def pkg_names(pkg):
            key = pkg.lower()
            if key not in cache:
                cache[key] = None
                for folder, ext in (("Textures", ".utx"), ("Animations", ".ukx"), ("System", ".u")):
                    f = os.path.join(kf, folder, pkg + ext)
                    if os.path.isfile(f):
                        try:
                            cache[key] = set(kf_ukxmesh.export_paths(f))
                        except Exception:  # noqa: BLE001
                            cache[key] = None
                        break
            return cache[key]

        out = []
        for e in entries or []:
            bad = []
            mesh = e.get("mesh") or ""
            mp, _, mn = mesh.partition(".")
            ukx = os.path.join(kf, "Animations", mp + ".ukx")
            if not os.path.isfile(ukx):
                ukx = os.path.join(kf, "System", mp + ".u")        # a one-file mod keeps its mesh inside the script package
            if not os.path.isfile(ukx):
                bad.append("model")
            else:
                try:        # the exact Group.Mesh path must be a SkeletalMesh in that .ukx
                    if kf_ukxmesh.export_paths(ukx).get(mn.lower()) != "SkeletalMesh":
                        bad.append("model")
                except Exception:  # noqa: BLE001
                    pass
            for ref in (e.get("body"), e.get("face")):
                if not ref or "." not in ref:
                    continue
                names = pkg_names(ref.split(".")[0])
                if names is None or ref.split(".", 1)[1].lower() not in names:
                    if "texture" not in bad:
                        bad.append("texture")
            try:
                if kf_compile.mod_info(kf, e).get("voice_missing"):
                    bad.append("voicepack")
            except Exception:  # noqa: BLE001
                pass
            out.append(bad)
        return out

    def compile_voice(self, uax, group=None):
        try:
            refs = kf_compile.voice_refs(cm.KF_DIR, uax, group)
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
        return {"refs": refs, "missing": [g for g in kf_voice.GROUPS if g not in refs]}

    def compile_mods(self):
        """The mod characters (the same list as the Change Character menu); missing_mesh = its .ukx is gone."""
        if not kf_paths.is_kf_dir(cm.KF_DIR):
            return []
        out = kf_gamedata.list_characters(cm.KF_DIR)
        import kf_convert
        gone = kf_convert.hidden(cm.KF_DIR)              # meshes that were taken out of an author's .u: the new character is listed instead
        elsewhere = lambda c: any(p.lower() != c["mesh"].split(".")[0].lower() for p in c.get("colls") or [])      # a collection still uses it
        out = [c for c in out if (c.get("mesh") or "").lower() not in gone or elsewhere(c)]
        for c in out:
            pkg = (c.get("mesh") or "").split(".")[0]
            c["missing_mesh"] = not (pkg and kf_gamedata.ukx_exists(cm.KF_DIR, c["mesh"]))
        # a packed collection holds copies: each one says so when the character it was copied from is still there
        packs = {n.lower() for n in kf_paths.load_settings().get("packed", [])}
        if packs:
            in_pack = lambda c: (c.get("mesh") or "").split(".")[0].lower() in packs
            shown = {c["label"].lower() for c in out if not in_pack(c) and not c["missing_mesh"]}
            for c in out:
                if in_pack(c):
                    c["copy"] = c["label"].lower() in shown
                    shown.add(c["label"].lower())
        return out

    def convert_info(self, entry):
        """What converting the .u a character sits in would make (see kf_convert)."""
        import kf_convert
        try:
            p = kf_convert.plan(cm.KF_DIR, entry["mesh"].split(".")[0])
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
        return p if p.get("error") else dict(p, members=[n for n, _ in p["members"]])

    def convert_u(self, entry):
        import kf_convert
        self._converted = None

        def go(say):
            self._converted = kf_convert.run(cm.KF_DIR, self, entry["mesh"].split(".")[0], say, lambda p, t: say("@@%d|%s" % (p, t)))
        return self._work(go)

    def convert_result(self):
        """The finished conversion, and the slots / collections that still use the author's version."""
        import kf_convert
        r = self._converted
        if not r:
            return {"error": "nothing was converted"}
        use = kf_convert.users(cm.KF_DIR, r["pairs"])
        return dict(r, slots=sorted({f for f, _ in use["slots"]}), collections=sorted(use["collections"]), hidden=sorted(kf_convert.hidden(cm.KF_DIR)))

    def convert_move(self):
        import kf_convert
        pairs = self._converted["pairs"]
        return self._work(lambda say: kf_convert.move(cm.KF_DIR, self, pairs, say, lambda p, t: say("@@%d|%s" % (p, t))))

    def compile_mod_info(self, entry):
        try:
            return kf_compile.mod_info(cm.KF_DIR, entry)
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}

    def compile_rename(self, entry, new, check=False):
        """Another name for a mod character (its script packages and classes). check: only says whether it can be used."""
        try:
            plan = kf_compile.rename_plan(cm.KF_DIR, entry, new)
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
        if check:
            return {"ok": True}

        def go(say):
            mark, plog = kf_compile.progress_log(say, len(plan), new)
            mark(2, new)
            kf_compile.rename_mod(cm.KF_DIR, entry, new, plog)
            mark(100, new)
        return self._work(go)

    def compile_delete_plan(self, entry):
        try:
            return kf_compile.delete_plan(cm.KF_DIR, entry)
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}

    def compile_delete(self, entry, with_assets=False):
        lines = []
        try:
            kf_compile.delete_mod(cm.KF_DIR, entry, bool(with_assets), lines.append)
        except Exception as e:  # noqa: BLE001
            return {"error": str(e), "lines": lines}
        return {"ok": True, "lines": lines}

    def compile_delete_collection(self, name):
        lines = []
        if not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", name or ""):
            return {"error": "Invalid collection name."}
        try:
            kf_compile.delete_collection(cm.KF_DIR, name, lines.append)
        except Exception as e:  # noqa: BLE001
            return {"error": str(e), "lines": lines}
        return {"ok": True, "lines": lines}

    def compile_sp_check(self, entry):
        """True when assigning this character would use a Server Perks-only package (perks would be off)."""
        try:
            return {"sp_only": kf_compile.sp_only(cm.KF_DIR, entry.get("species") or "", entry)}
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}

    def compile_assign(self, upl, entry, mode="sp"):
        """mode "sp": assign as it is; "client": make a client-sided version first when only a Server Perks one exists."""
        lines = []
        upl = os.path.basename(upl)
        try:
            kf_compile.assign(cm.KF_DIR, upl, entry, lines.append, mode)
        except kf_compile.NeedsClient as need:
            return self._client_then_assign(str(need), upl, entry)
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
        return {"ok": True, "lines": lines}

    def _client_then_assign(self, name, upl, entry):
        """No client-sided package yet, but the character's mesh, textures and voicepack are known:
        compile <Name>Mod (Species, SoundGroup, VoicePack) in the background, then assign it."""
        job = self._client_job(name, entry)
        if job.get("error"):
            return job
        return self._make_clients([job], [(upl, entry, name)])

    def compile_clients(self, entries):
        """Client-sided versions (<Name>Mod) of several Server Perks-only characters, all in one UCC run."""
        jobs, seen = [], set()
        for e in entries or []:
            if not kf_compile.sp_only(cm.KF_DIR, e.get("species") or "", e):
                continue
            name = kf_compile.base_name(e)
            if name.lower() in seen:
                continue
            seen.add(name.lower())
            job = self._client_job(name, e)
            if job.get("error"):
                return {"error": "%s: %s" % (name, job["error"])}
            jobs.append(job)
        return self._make_clients(jobs, []) if jobs else {"ok": True}

    def _client_job(self, name, entry):
        mesh = entry.get("mesh") or ""
        if "." not in mesh:
            return {"error": "The character's mesh is not known."}
        info_m = kf_compile.mod_info(cm.KF_DIR, entry)
        ukx = mesh.split(".")[0] + ".ukx"
        if entry.get("body"):                      # what the character list already knows
            info = {"skins": [entry["body"], entry.get("face") or entry["body"]], "portrait": entry.get("portrait"),
                    "sleeves": entry.get("sleeves"), "tex_folder": "Textures", "tex_file": entry["body"].split(".")[0] + ".utx"}
        else:
            info = self.compile_info({"ukx": ukx, "mesh": mesh.split(".", 1)[1]})
            if info.get("error"):
                return info
        voice = self.compile_voice(info_m["uax"], info_m.get("voice_group")) if info_m.get("uax") else {"refs": {}}
        if voice.get("error"):
            return voice
        return {"name": name, "mode": "client", "mesh_ref": mesh, "skins": info["skins"], "ukx": ukx,
               "utx": info["tex_file"] if info["tex_folder"] == "Textures" else ukx,
               "portrait": info["portrait"], "sleeves": self._sleeves_for(mesh, info["sleeves"], ""), "voice": voice["refs"],
               "female": info_m.get("female"), "bio": info_m.get("bio")}

    def _make_clients(self, jobs, assigns):
        pkgs = [j["name"] + "Mod" for j in jobs]
        with self._lock:
            if self._running:
                return {"error": "already running"}
            self._running, self._ok, self._lines = True, True, []
            self._cancelled = False
            cm.reset_cancel()

        def say(line):
            with self._lock:
                self._lines.append(line)

        def work():
            try:
                mark, plog = kf_compile.progress_log(say, len(jobs), pkgs[0])
                mark(2, "Checking %s" % pkgs[0])
                plog("  %s missing - making from the character's mesh, textures and voicepack" % ", ".join(p + ".u" for p in pkgs))
                with kf_compile.scratch_sources(cm.KF_DIR, pkgs, plog):
                    for j in jobs:
                        kf_compile.write_sources(cm.KF_DIR, j, plog)
                    bad = kf_compile.check_sound_refs(cm.KF_DIR, pkgs)
                    if bad:
                        raise kf_compile._sound_refs_error(bad)
                    kf_compile.compile_packages(cm.KF_DIR, pkgs, plog)
                for upl, entry, name in assigns:
                    mark(95, "System\\" + upl)
                    fresh = dict(entry, species="%sMod.%sSpecies" % (name, name))
                    kf_compile.assign(cm.KF_DIR, upl, fresh, say)
                mark(100, "Done")
            except cm.Cancelled:
                self._ok = False; self._cancelled = True
                say("Cancelled.")
            except (Exception, SystemExit) as e:  # noqa: BLE001
                self._ok = False
                say("ERROR " + str(e))
            finally:
                with self._lock:
                    self._running = False

        threading.Thread(target=work, daemon=True).start()
        return {"started": True, "package": ", ".join(pkgs)}

    def _ask_export_dir(self):
        start = self._last_dir.get("modfolder") or os.path.dirname(cm.KF_DIR or HERE)
        if self._window is not None:
            import webview
            fmode = webview.FileDialog.FOLDER if hasattr(webview, "FileDialog") else webview.FOLDER_DIALOG
            res = self._window.create_file_dialog(fmode, directory=start)
            dest = res[0] if res else None
        else:
            import tkinter
            from tkinter import filedialog
            root = tkinter.Tk(); root.withdraw(); root.attributes("-topmost", True)
            dest = filedialog.askdirectory(initialdir=start) or None
            root.destroy()
        if dest:
            self._last_dir["modfolder"] = dest
        return dest

    def compile_export_client(self, name, pairs):
        """Client-side export: pairs = [{'upl': vanilla .upl, 'entry': listed mod character}]. Asks where, then writes
        <name>\\Client Sided there; the game's own .upl files stay as they are."""
        if not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", name or ""):
            return {"error": "The name must be letters, digits and _, starting with a letter."}
        if not pairs or any(not p.get("upl") for p in pairs):
            return {"error": "Every mod character needs a vanilla character to replace."}
        dest = self._ask_export_dir()
        if not dest:
            return {"cancelled": True}
        lines = []
        try:
            r = kf_compile.make_client_folder(cm.KF_DIR, name, [(p["upl"], p["entry"]) for p in pairs], dest, lines.append)
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
        return self._reveal_export(r, lines)

    def compile_export_collection_sp(self, name, entries):
        """Server Perks export of a character collection: <name>\\Server Perk."""
        dest = self._ask_export_dir()
        if not dest:
            return {"cancelled": True}
        lines = []
        try:
            r = kf_compile.make_collection_server_folder(cm.KF_DIR, name, entries, dest, lines.append)
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
        return self._reveal_export(r, lines)

    def _reveal_export(self, r, lines):
        try:                                       # show it: Explorer opens the folder
            if os.name == "nt":
                # (the quotes go around the path only: Explorer opens Documents when the whole argument is quoted)
                subprocess.Popen('explorer /select,"%s"' % os.path.normpath(r["folder"]))
        except Exception:  # noqa: BLE001
            pass
        return dict(r, lines=lines)

    def compile_folder(self, mode, entry):
        """Asks where, then writes <Name>\\Client Sided or <Name>\\Server Perk there."""
        dest = self._ask_export_dir()
        if not dest:
            return {"cancelled": True}
        lines = []
        try:
            r = kf_compile.make_mod_folder(cm.KF_DIR, mode, entry, dest, lines.append)
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
        return self._reveal_export(r, lines)

    def compile_sources(self, share):
        """The .uc files of a shared package (<Pkg> and <Pkg>SP) for the Sources viewer."""
        if not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", share or ""):
            return {"folders": {}}
        folders, from_u, sides = kf_compile.shared_sources(cm.KF_DIR, share)
        return {"folders": folders, "from_u": from_u, "sides": sides}

    def compile_source_read(self, folder, fname):
        if not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", folder or "") or os.path.basename(fname or "") != fname or not fname.lower().endswith(".uc"):
            return {"error": "not a source file"}
        try:
            return {"text": open(os.path.join(cm.KF_DIR, folder, "Classes", fname), encoding="latin-1").read()}
        except OSError:
            pass
        try:                                   # no source folder: what the compiled .u itself holds
            text = kf_compile.decompile_u(cm.KF_DIR, folder).get(fname)
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
        return {"text": text} if text else {"error": "not found"}

    def pick_export_dir(self):
        """A folder to export into (None when cancelled)."""
        start = self._last_dir.get("srcexp") or os.path.expanduser("~")
        if self._window is not None:
            import webview
            mode = webview.FileDialog.FOLDER if hasattr(webview, "FileDialog") else webview.FOLDER_DIALOG
            res = self._window.create_file_dialog(mode, directory=start)
            dest = res[0] if res else None
        else:
            import tkinter
            from tkinter import filedialog
            root = tkinter.Tk(); root.withdraw(); root.attributes("-topmost", True)
            dest = filedialog.askdirectory(initialdir=start) or None
            root.destroy()
        if dest:
            self._last_dir["srcexp"] = dest
        return dest

    def compile_sources_export(self, pkg, files, dest):
        """Writes <dest>\\<pkg>\\Classes\\*.uc ; files = [[source folder, file name], ...]."""
        if not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", pkg or "") or not dest:
            return {"error": "bad package name"}
        out = os.path.join(dest, pkg, "Classes")
        try:
            os.makedirs(out, exist_ok=True)
            n = 0
            for folder, fname in files:
                r = self.compile_source_read(folder, fname)
                if r.get("error"):
                    return {"error": "%s: %s" % (fname, r["error"])}
                with open(os.path.join(out, fname), "w", encoding="latin-1", newline="") as fh:
                    fh.write(r["text"])
                n += 1
        except OSError as e:
            return {"error": str(e)}
        return {"ok": True, "path": os.path.join(dest, pkg), "count": n}

    def _voice_entries(self):
        """[(entry, mod_info)] of the mod characters that are really there, one per character."""
        out, seen = [], set()
        for e in self.compile_mods():
            if e.get("missing_mesh") or e.get("has_ukx") is False:
                continue
            try:
                info = kf_compile.mod_info(cm.KF_DIR, e)
            except Exception:  # noqa: BLE001
                continue
            if info["name"].lower() in seen:
                continue
            seen.add(info["name"].lower())
            out.append((e, info))
        return out

    def voice_users(self, uax):
        """Who takes its sounds from this voicepack: {"collections": [...], "mods": [...]} (names)."""
        colls, mods = set(), set()
        for _e, info in self._voice_entries():
            if (info.get("uax") or "").lower() != (uax or "").lower():
                continue
            (colls.add(info["package"]) if info.get("package") else mods.add(info["name"]))
        return {"collections": sorted(colls, key=str.lower), "mods": sorted(mods, key=str.lower)}

    def voice_recompile(self, kind, label, old, new):
        """Compiles a collection / a character again so that it takes its sounds from `new` instead of `old`
        (started like any compile: poll() until it is not running)."""
        vmap = {old.lower(): new}
        if kind == "coll":
            return self.compile_collection(label, [e for e, i in self._voice_entries() if i.get("package") == label], None, vmap)
        for e, info in self._voice_entries():
            if info["name"] == label and not info.get("package"):
                pkg, _, mesh = (e.get("mesh") or "").partition(".")
                return self.compile_create({"name": label, "package": None, "ukx": pkg + ".ukx", "mesh": mesh, "uax": new,
                                            "voice_group": info.get("voice_group") or None, "female": info.get("female"),
                                            "bio": info.get("bio") or ""})
        return {"error": "%s was not found." % label}

    def _own_look(self, entry, ci):
        """The skins, portrait and sleeves the listed character has now win over what is guessed from its texture package
        (several characters can share one mesh or one package); one the game can't find any more keeps the guess."""
        kf = cm.KF_DIR
        there = lambda ref: kf_compile.live_ref(kf, ref)
        ci["skins"] = [there(s) or s for s in ci["skins"]]
        body = there(entry.get("body"))
        if body:
            ci["skins"] = [body, there(entry.get("face")) or body] + list(ci["skins"][2:])
            pkg = body.split(".")[0]
            if os.path.isfile(os.path.join(kf, "Textures", pkg + ".utx")):
                ci["tex_file"], ci["tex_folder"] = pkg + ".utx", "Textures"
        for k in ("portrait", "sleeves"):
            ci[k] = there(entry.get(k)) or ci[k]
        ci["sleeves"] = self._sleeves_for(entry["mesh"], ci["sleeves"], "")

    def compile_collection(self, name, entries, removed=None, voice_map=None):
        """Several listed mod characters into one package: <Name>.u (client) + <Name>SP.u (Server Perks)."""
        if not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", name or "") or name.lower() in cm.STOCK_PACKAGES:
            return {"error": "The collection name must be letters, digits and _, starting with a letter."}
        if not entries:
            return {"error": "The collection has no character."}
        jobs = self._collection_jobs(name, entries, voice_map)
        if isinstance(jobs, dict):
            return jobs
        gone = kf_compile.member_names(cm.KF_DIR, name, entries, removed or [])[1]
        return self._work(lambda say: kf_compile.create_collection(cm.KF_DIR, name, jobs, say, gone))

    def _work(self, fn):
        """Runs fn(say) in the background; poll() until it is not running."""
        with self._lock:
            if self._running:
                return {"error": "already running"}
            self._running, self._ok, self._lines = True, True, []
            self._cancelled = False
            cm.reset_cancel()

        def say(line):
            with self._lock:
                self._lines.append(line)

        def work():
            try:
                fn(say)
            except cm.Cancelled:
                self._ok = False; self._cancelled = True
                say("Cancelled.")
            except (Exception, SystemExit) as e:  # noqa: BLE001
                self._ok = False
                say("ERROR " + str(e))
            finally:
                with self._lock:
                    self._running = False

        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    def collection_pack_info(self, name, entries):
        """What packing a collection into one model package, texture package and voicepack would write."""
        import kf_onepack
        if not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", name or ""):
            return {"error": "Invalid collection name."}
        n = kf_onepack.file_names(name)
        why = kf_onepack.clash(cm.KF_DIR, name, entries or [])
        if why:
            return {"error": why + "."}
        return {"files": ["Animations\\%s.ukx" % n["ukx"], "Textures\\%s.utx" % n["utx"]]
                + (["Sounds\\%s.uax" % n["uax"]] if any(kf_onepack.own_voice(cm.KF_DIR, e) for e in entries or []) else []),
                "replace": [os.path.relpath(p, cm.KF_DIR) for p in kf_onepack.existing(cm.KF_DIR, name)],
                "dropped": kf_onepack.left_out(cm.KF_DIR, name, [e.get("mesh") for e in entries or []])}

    def collection_pack(self, name, entries):
        """Every member's model, textures and voice go into <Name>_A.ukx, <Name>_T.utx and <Name>Voice.uax, and the
        collection is compiled again so that it names only those. The members' own packages stay as they are."""
        import kf_onepack
        info = self.collection_pack_info(name, entries)
        if info.get("error"):
            return info
        if not entries:
            return {"error": "The collection has no character."}

        def go(say):
            kf = cm.KF_DIR
            mark = lambda pct, text: say("@@%d|%s" % (pct, text))
            mark(1, "Reading %s" % name)
            jobs = self._collection_jobs(name, entries, None)
            if isinstance(jobs, dict):
                raise RuntimeError(jobs["error"])
            members = []
            for e, job in zip(entries, jobs):
                cm.check_cancel()
                pkg, _, path = job["mesh_ref"].partition(".")
                mesh = path.split(".")[-1]
                ukx = kf_gamedata.mesh_file(kf, pkg)
                own = dict(e, has_ukx=True, name=job["name"], label=e.get("label") or job["name"], body=job["skins"][0],
                           face=job["skins"][1] if len(job["skins"]) > 1 else None, portrait=job["portrait"], sleeves=job["sleeves"])
                psk = kf_vfs.mesh(ukx, mesh)
                ct = self.character_textures(own, psk)
                bad = [s["material"] for s in ct["slots"] if not s.get("dds")]
                if bad or not ct["slots"]:
                    raise RuntimeError("%s: %s" % (job["name"], "; ".join(ct["problems"]) or "its materials could not be read"))
                head = kf_ukxmesh.read_mesh(ukx, mesh, bones_only=True)
                # a portrait / sleeves of the game itself is not copied: every player has it
                mine = {k: ct.get(k) if job[k] and not kf_compile.is_official_sleeves(job[k]) else None
                        for k in ("portrait", "sleeves")}
                members.append(dict(mine, job=job, slots=ct["slots"], psk=psk, scale=head["scale"], origin=head["origin"], rot=head["rot"]))
            say("=== PACK %s: %d characters into one ===" % (name, len(members)))
            for p in kf_onepack.build(kf, name, members, say, mark):
                say("  %s" % os.path.relpath(p, kf))
        return self._work(go)

    def _collection_jobs(self, share, entries, voice_map):
        """One compile job per listed character, or {"error": ...}."""
        jobs, seen = [], set()
        for e, own_name in zip(entries, kf_compile.member_names(cm.KF_DIR, share, entries)[0]):
            try:
                info = dict(kf_compile.mod_info(cm.KF_DIR, e), name=own_name)
            except Exception as ex:  # noqa: BLE001
                return {"error": "%s: %s" % (e.get("label") or e.get("name"), ex)}
            if info["name"].lower() in seen:
                return {"error": "Two characters are both called %s." % info["name"]}
            seen.add(info["name"].lower())
            pkg, _, mesh = (e.get("mesh") or "").partition(".")
            ukx = pkg + ".ukx"
            if kf_gamedata.mesh_in_u(cm.KF_DIR, e.get("mesh") or ""):
                return {"error": "%s: its model is inside %s.u. Open it in the Model tab and convert it first." % (info["name"], pkg)}
            if not kf_gamedata.ukx_exists(cm.KF_DIR, pkg):
                return {"error": "%s: its model (%s) is not in your Killing Floor folder. Put it back, or take %s out of the "
                                 "collection too." % (info["name"], ukx, info["name"])}
            ci = self.compile_info({"ukx": ukx, "mesh": mesh})
            if ci.get("error"):
                return {"error": "%s: %s" % (info["name"], ci["error"])}
            uax = info.get("uax")
            if uax and voice_map and uax.lower() in voice_map:
                uax = voice_map[uax.lower()]
            voice = self.compile_voice(uax, info.get("voice_group")) if uax else {"refs": {}}
            if voice.get("error"):
                return {"error": "%s: %s" % (info["name"], voice["error"])}
            self._own_look(e, ci)
            lost = [s for s in ci["skins"][:2] if s and not kf_compile.live_ref(cm.KF_DIR, s)]
            if lost:
                return {"error": "%s: %s is not in your Killing Floor folder. Put its texture package back, or take %s out of "
                                 "the collection." % (info["name"], lost[0], info["name"])}
            jobs.append({"name": info["name"], "ukx": ukx, "mesh": mesh, "uax": uax, "voice_group": info.get("voice_group"),
                         "female": info.get("female"), "bio": info.get("bio") or "", "mesh_ref": pkg + "." + mesh,
                         "skins": ci["skins"], "utx": ci["tex_file"] if ci["tex_folder"] == "Textures" else ukx,
                         "portrait": ci["portrait"], "sleeves": ci["sleeves"], "voice": voice["refs"]})
        return jobs

    def _mesh_ref(self, job):
        """The mesh's real path (it may sit in a group: Pack.Group.Mesh), else Pack.Mesh."""
        ref = os.path.splitext(job["ukx"])[0] + "." + job["mesh"]
        for m in kf_compile.list_meshes(cm.KF_DIR):
            if m.get("ukx", "").lower() == job["ukx"].lower() and m.get("mesh") == job["mesh"] and m.get("ref"):
                return m["ref"]
        return ref

    def _mod_job(self, job, compiled=None):
        """compile_create's job with everything the sources need, or {"error": ...}. compiled: see _sleeves_for."""
        info = self.compile_info({"ukx": job["ukx"], "mesh": job["mesh"]})
        if info.get("error"):
            return info
        voice = self.compile_voice(job["uax"], job.get("voice_group")) if job.get("uax") else {"refs": {}}
        if voice.get("error"):
            return voice
        ref = self._mesh_ref(job)
        return dict(job, mesh_ref=ref, skins=info["skins"], utx=info["tex_file"] if info["tex_folder"] == "Textures" else job["ukx"],
                    portrait=self._portrait_for(ref, info["portrait"]), sleeves=self._sleeves_for(ref, info["sleeves"], compiled), voice=voice["refs"])

    def compile_create(self, job):
        """job: name, ukx, mesh, uax, female, bio, package (optional: the package several characters share).
        Writes and compiles <Name>Mod and <Name>ModSP, or the shared <Package> and <Package>SP."""
        if not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", job.get("name") or ""):
            return {"error": "The package name must be letters, digits and _, starting with a letter."}
        if job.get("package") and (not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", job["package"])
                                   or job["package"].lower() in cm.STOCK_PACKAGES):
            return {"error": "The shared package name must be letters, digits and _, starting with a letter."}
        full = self._mod_job(job)
        if full.get("error"):
            return full
        with self._lock:
            if self._running:
                return {"error": "already running"}
            self._running, self._ok, self._lines = True, True, []
            self._cancelled = False
            cm.reset_cancel()

        def say(line):
            with self._lock:
                self._lines.append(line)

        def work():
            try:
                kf_compile.create_mod(cm.KF_DIR, full, say)
            except cm.Cancelled:
                self._ok = False; self._cancelled = True
                say("Cancelled.")
            except (Exception, SystemExit) as e:  # noqa: BLE001
                self._ok = False
                say("ERROR " + str(e))
            finally:
                with self._lock:
                    self._running = False

        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    def compile_upl_read(self, upl):
        """The text of a vanilla character's .upl, one field per line (for the viewer)."""
        if not re.match(r"^[^\\/:]+\.upl$", upl or "", re.I):
            return {"error": "not a .upl file"}
        try:
            text = open(os.path.join(cm.KF_DIR, "System", upl), encoding="latin-1").read()
        except OSError as e:
            return {"error": str(e)}
        return {"text": kf_compile.format_upl(text)}

    def compile_upl_info(self, upl):
        try:
            return kf_compile.upl_info(cm.KF_DIR, os.path.basename(upl))
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}

    def compile_restore(self, upl, forget=False):
        if not re.match(r"^[^\\/:]+\.upl$", upl or "", re.I):
            return {"error": "not a .upl file"}
        try:
            kf_compile.restore_upl(cm.KF_DIR, upl, not forget)
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
        return {"ok": True}

    def compile_reapply(self, upl):
        """Undo of a reset: the mod character goes back on its vanilla slot."""
        if not re.match(r"^[^\\/:]+\.upl$", upl or "", re.I):
            return {"error": "not a .upl file"}
        try:
            kf_compile.reapply_upl(cm.KF_DIR, upl)
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
        return {"ok": True}

    def compile_exists(self, pkg):
        return os.path.isfile(os.path.join(cm.KF_DIR or "", "System", pkg + ".u"))

    def compile_run(self, job):
        """job: name, mode ('client' | 'serverperks'), ukx, mesh, uax, upl (client), bio, female."""
        if not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", job.get("name") or ""):
            return {"error": "The package name must be letters, digits and _, starting with a letter."}
        info = self.compile_info({"ukx": job["ukx"], "mesh": job["mesh"]})
        if info.get("error"):
            return info
        voice = self.compile_voice(job["uax"], job.get("voice_group")) if job.get("uax") else {"refs": {}}
        if voice.get("error"):
            return voice
        full = dict(job, mesh_ref=self._mesh_ref(job), skins=info["skins"],
                    utx=info["tex_file"] if info["tex_folder"] == "Textures" else job["ukx"],
                    portrait=info["portrait"], sleeves=self._sleeves_for(self._mesh_ref(job), info["sleeves"]), voice=voice["refs"])
        if full["utx"] == job["ukx"]:            # no separate .utx to #exec load
            full["utx"] = job["ukx"]
        with self._lock:
            if self._running:
                return {"error": "already running"}
            self._running, self._ok, self._lines = True, True, []
            self._cancelled = False
            cm.reset_cancel()

        def say(line):
            with self._lock:
                self._lines.append(line)

        def work():
            try:
                kf_compile.run(cm.KF_DIR, full, say)
            except cm.Cancelled:
                self._ok = False; self._cancelled = True
                say("Cancelled.")
            except (Exception, SystemExit) as e:  # noqa: BLE001  (ucc_command exits when UCC.exe is missing)
                self._ok = False
                say("ERROR " + str(e))
            finally:
                with self._lock:
                    self._running = False

        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    def poll(self):
        with self._lock:
            lines, self._lines = self._lines, []
            self._said = getattr(self, "_said", [])
            self._said += [l for l in lines if l.startswith("ERROR ") or re.search(r"\) : Error, |^\s*Error: ", l)]
            why = ""
            if not self._running:                    # what the "failed" box shows: the compiler's own words, else the last error
                said, self._said = self._said, []
                ucc = [l.strip() for l in said if not l.startswith("ERROR ")]
                err = [l[6:] for l in said if l.startswith("ERROR ")]
                why = "" if self._ok else re.sub(r"^.*\\Classes\\", "", ucc[0]) if ucc else err[-1] if err else ""
            return {"why": why, "lines": lines, "running": self._running, "ok": self._ok, "cancelled": getattr(self, "_cancelled", False),
                    "no_ucc": any(cm.NO_UCC in l for l in lines)}

    def cancel(self):
        """The Cancel button of the Saving... box."""
        cm.request_cancel()
        return {"ok": True}


def _name_guess(path):
    import re
    n = os.path.splitext(kf_vfs.display_name(path))[0] if not kf_vfs.is_virtual(path) else kf_vfs.display_name(path)
    n = re.sub(r"[^A-Za-z0-9_]", "_", n)
    return n if n[:1].isalpha() else "C_" + n


def _tk_pick(kind, start):
    import tkinter
    from tkinter import filedialog
    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    ft = [("Skeletal mesh", "*.psk *.ukx")] if kind == "psk" else [("Textures", "*.dds *.png *.jpg *.jpeg *.tga *.tif *.tiff *.bmp *.gif"), ("DDS texture", "*.dds")]
    p = filedialog.askopenfilename(initialdir=start, filetypes=ft)
    root.destroy()
    return p or None


# ----------------------------------------------------------------------------
# browser mode (also used for testing)
# ----------------------------------------------------------------------------
def serve(api, port=8765, open_browser=True):
    from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler

    class H(SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=WEB, **k)

        def log_message(self, *a):
            pass

        def do_POST(self):
            if not self.path.startswith("/api/"):
                return self.send_error(404)
            method = self.path[5:]
            fn = getattr(api, method, None)
            if fn is None or method.startswith("_"):
                return self.send_error(404)
            n = int(self.headers.get("Content-Length") or 0)
            args = json.loads(self.rfile.read(n) or b"[]")
            try:
                res = fn(*args)
            except Exception as e:  # noqa: BLE001
                return self.send_error(500, str(e))
            body = json.dumps(res).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    url = "http://127.0.0.1:%d/index.html" % port
    print("KF1CharacterModTool running at " + url + "  (Ctrl+C to quit)")
    if open_browser:
        import webbrowser
        webbrowser.open(url)
    srv.serve_forever()


def _install_timing(api):
    """Notes every API call that takes 0.3 s or more, so a slow start can be pinned down from the Log tab."""
    import functools
    import time
    api._slow = []
    for n in dir(api):
        if n.startswith("_") or n == "startup_timing":
            continue
        f = getattr(api, n)
        if not callable(f):
            continue

        def wrap(f=f, n=n):
            @functools.wraps(f)
            def w(*a, **k):
                t = time.time()
                try:
                    return f(*a, **k)
                finally:
                    d = time.time() - t
                    if d >= 0.3 and len(api._slow) < 40:
                        api._slow.append((n, d))
            return w
        setattr(api, n, wrap())


def _unblock_own_dlls():
    """Built program only: Windows marks every file of a downloaded .zip as "from the internet" and .NET then refuses
    to load Python.Runtime.dll, so the window never opens. Takes that mark off this program's own .dll files."""
    root = getattr(sys, "_MEIPASS", None)
    if not (getattr(sys, "frozen", False) and root):
        return
    for folder, _dirs, files in os.walk(root):
        for n in files:
            if n.lower().endswith(".dll"):
                try:
                    os.remove(os.path.join(folder, n) + ":Zone.Identifier")
                except OSError:                    # not marked, or the folder is read-only
                    pass


def main():
    _unblock_own_dlls()
    kf_vfs.cleanup_old()            # earlier versions kept a cache in AppData
    setup_paths()
    api = Api()
    import kf_journal
    kf_journal.recover(api._lines.append)          # a compile that was cut off: the game folder is tidied first
    _install_timing(api)
    if "--browser" in sys.argv or "--serve" in sys.argv:
        return serve(api, open_browser="--serve" not in sys.argv)
    try:
        import webview
    except ImportError:
        msg = ("The KF1CharacterModTool window needs the pywebview package.\n\n"
               "Run KF1CharacterModTool.bat - it offers to install it - or run:\n    python -m pip install pywebview")
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, msg, "KF1CharacterModTool", 0x10)
        except Exception:  # noqa: BLE001
            print(msg)
        return
    window = webview.create_window("KF1CharacterModTool", os.path.join(WEB, "index.html"), js_api=api,
                                   width=1600, height=920, min_size=(1280, 760), background_color="#0c0c0c")
    api._window = window

    def on_closing():
        if api._quit:
            return True
        threading.Thread(target=api._ask_quit, daemon=True).start()     # asking the page from this thread would hang it
        return False
    window.events.closing += on_closing

    def center_window():
        """Centre the window in the work area (the screen without the taskbar), so it never opens low or half off the screen."""
        try:
            import ctypes
            from ctypes import wintypes
            u = ctypes.windll.user32
            hwnd = 0
            for _ in range(40):                                              # the window may not exist yet
                hwnd = u.FindWindowW(None, "KF1CharacterModTool")
                if hwnd:
                    break
                time.sleep(0.1)
            if not hwnd:
                return
            wa, r = wintypes.RECT(), wintypes.RECT()
            u.SystemParametersInfoW(0x30, 0, ctypes.byref(wa), 0)          # SPI_GETWORKAREA
            u.GetWindowRect(hwnd, ctypes.byref(r))
            w, h = r.right - r.left, r.bottom - r.top
            aw, ah = wa.right - wa.left, wa.bottom - wa.top
            w, h = min(w, aw), min(h, ah)
            x, y = wa.left + (aw - w) // 2, wa.top + (ah - h) // 2
            u.SetWindowPos(hwnd, 0, x, y, w, h, 0x0004 | 0x0010)            # SWP_NOZORDER | SWP_NOACTIVATE
        except Exception:  # noqa: BLE001
            pass

    def setup(win):
        center_window()
        # Files dragged from the disk: the page's own drop listener posts the File objects to WebView2 and then
        # asks Api.dropped_paths() for their full paths. pywebview's DOM drop event (document.events.drop) is not
        # used: it serializes the whole event, document tree included, to JSON (~90 MB) and takes seconds.
        # pywebview only collects the paths of a "FilesDropped" message while a drop listener is counted.
        try:
            from webview.dom import _dnd_state
            _dnd_state["num_listeners"] = max(1, _dnd_state["num_listeners"])
        except Exception:  # noqa: BLE001  (older pywebview: the page uses the dropped file paths itself, or the menu import)
            pass

    webview.start(setup, window)


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001  - pythonw has no console, so keep a crash log
        with open(os.path.join(kf_paths.APP_DIR, "kf_character_tool_error.log"), "w", encoding="utf-8") as fh:
            fh.write(traceback.format_exc())
        raise

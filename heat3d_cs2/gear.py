"""
CS2's catalogue and model pack, from the user's own installation.

- `catalog`: every weapon, grenade and piece of equipment (`scripts/weapons.vdata`: class, price, damage, magazine,
  fire rate, armour penetration, speed; names from `scripts/items/items_game.txt` and the English localisation) and
  every agent (the player models), with their side.
- `models`: the agents' third-person bodies and the weapons' world models, exported by Source2Viewer's command line,
  one `.glb` each, with `model-pack.json`. What is drawn is what the game draws by default: the model's meshes in its
  default mesh groups (`m_nDefaultMeshGroupMask`: an agent's third-person body and gloves, not the first-person arms
  or the defuse kit it shows only while carrying one; a gun's `body_hd`, not its `body_legacy`), at the model's
  finest level of detail, whole. The game's own coarser levels (`m_refLODGroupMasks`) are the pack's coarse and far
  levels; only where the model has none (no agent or weapon has today) is a level simplified.

Source2Viewer writes glTF in metres, Y up, the game's X (forward) as glTF Z and the game's Y (left) as glTF X; the
viewer's figure frame is x forward, y up, z right: (z, y, -x) of the glTF, a rotation, so the winding stays.

A weapon's world model is drawn in the frame of the hand that holds it (the `ag1_hand_r` / `weapon_hand_r` bone it
is merged onto). A gun's barrel points along the hand's forward, so it lies along x as it comes; a knife, a grenade
and the health shot are held through the fist, so their length runs along the fist, the model's up. Those are turned
forward (`item_turn`), and the armour and defuser, drawn side-on, are turned to face forward, so every item lies
like the guns: long side along x, business end toward +x, y up.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from .mapexport import GAME_FOLDER, find_source2viewer, steam_libraries
from .modelpack import Pack, levels_dir, merge, write_catalog
from .vpk import Vpk

SOURCE = "heat3d-cs2"


def _version() -> str:
    """The tool's version, recorded as the units' `source`: a unit written by another version is written again.
    The package's own (a release executable has no VERSION file: all its units read "?" and stayed "unchanged")."""
    from . import __version__

    return __version__
WEAPON_CLASS = {
    "WEAPONTYPE_PISTOL": "pistol", "WEAPONTYPE_SUBMACHINEGUN": "smg", "WEAPONTYPE_RIFLE": "rifle",
    "WEAPONTYPE_SHOTGUN": "shotgun", "WEAPONTYPE_SNIPER_RIFLE": "sniper", "WEAPONTYPE_MACHINEGUN": "lmg",
    "WEAPONTYPE_KNIFE": "knife", "WEAPONTYPE_GRENADE": "grenade", "WEAPONTYPE_C4": "c4", "WEAPONTYPE_TASER": "taser",
    "WEAPONTYPE_EQUIPMENT": "equipment", "WEAPONTYPE_STACKABLEITEM": "equipment", "WEAPONTYPE_BREACHCHARGE": "equipment",
    "WEAPONTYPE_SHIELD": "equipment", "WEAPONTYPE_FISTS": "melee", "WEAPONTYPE_MELEE": "melee",
}
VISUAL_CLASS = {"pistol": "pistol", "submachinegun": "smg", "rifle": "rifle", "shotgun": "shotgun",
                "sniperrifle": "sniper", "machinegun": "lmg", "knife": "knife", "grenade": "grenade", "c4": "c4",
                "taser": "taser", "equipment": "equipment", "stackableitem": "equipment", "fists": "melee",
                "melee": "melee", "breachcharge": "equipment", "shield": "equipment"}
#: The agents' model folders and the units they belong to, for the agents whose item has no name of its own.
FACTIONS = {"ctm_fbi": "FBI", "ctm_sas": "SAS", "ctm_st6": "SEAL Team 6", "ctm_swat": "SWAT", "ctm_gign": "GIGN",
            "ctm_gsg9": "GSG-9", "ctm_idf": "IDF", "ctm_gendarmerie": "Gendarmerie Nationale", "ctm_diver": "SEAL Frogmen",
            "ctm_heavy": "Heavy Assault (CT)", "tm_phoenix": "Phoenix", "tm_leet": "Elite Crew", "tm_balkan": "Sabre",
            "tm_anarchist": "Anarchists", "tm_pirate": "Pirates", "tm_professional": "The Professionals",
            "tm_separatist": "Separatists", "tm_jumpsuit": "Jumpsuit", "tm_jungle_raider": "Guerrilla Warfare",
            "tm_phoenix_heavy": "Heavy Assault (T)"}
NUMBERS = {"m_nPrice": "price", "m_nDamage": "damage", "m_iMaxClip1": "magazine", "m_flCycleTime": "cycle",
           "m_flArmorRatio": "armourRatio", "m_flPenetration": "penetration", "m_flRange": "range",
           "m_flRangeModifier": "rangeModifier", "m_flMaxSpeed": "maxSpeed", "m_nKillAward": "killAward",
           "m_flHeadshotMultiplier": "headshot", "m_nNumBullets": "pellets", "m_bIsFullAuto": "fullAuto"}


def find_game(given: str | None = None) -> Path:
    """The CS2 install's `game/csgo` folder."""
    folders = [Path(given)] if given else [lib / "steamapps" / "common" / GAME_FOLDER for lib in steam_libraries()]
    for f in folders:
        for c in (f / "game" / "csgo", f / "csgo", f):
            if (c / "pak01_dir.vpk").is_file() and (c / "gameinfo.gi").is_file():
                return c
    raise FileNotFoundError("no CS2 install found (game/csgo/pak01_dir.vpk) - pass --game <CS2 folder>")


def game_build(csgo: Path) -> str:
    try:
        inf = dict(l.split("=", 1) for l in (csgo / "steam.inf").read_text().splitlines() if "=" in l)
        return f"{inf.get('PatchVersion', '?')}-{inf.get('ClientVersion', '?')}"
    except OSError:
        return "unknown"


# --- KeyValues (items_game.txt, the localisation) -------------------------------------------------------------------

_KV_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])|//[^\n]*|\[[^\]\n]*\]|([^\s{}"]+)')


def parse_kv(text: str) -> dict:
    """KeyValues text as nested dicts; a key given twice keeps both, the later one's fields merged over."""
    root: dict = {}
    stack = [root]
    key = None
    for m in _KV_TOKEN.finditer(text):
        s, brace, bare = m.group(1), m.group(2), m.group(3)
        if brace == "{":
            d = stack[-1].get(key)
            if not isinstance(d, dict):
                d = {}
                stack[-1][key] = d
            stack.append(d)
            key = None
        elif brace == "}":
            if len(stack) > 1:
                stack.pop()
            key = None
        elif s is not None or bare is not None:
            tok = s if s is not None else bare
            if key is None:
                key = tok
            else:
                stack[-1][key] = tok
                key = None
    return root


def localisation(vpk: Vpk) -> dict[str, str]:
    raw = vpk.read("resource/csgo_english.txt")
    text = raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8-sig", "replace")
    tokens = parse_kv(text).get("lang", {}).get("Tokens", {})
    return {k.lower(): v for k, v in tokens.items() if isinstance(v, str)}


def _resolved(defs: dict, prefabs: dict, depth: int = 0) -> dict:
    """An item with its prefabs' fields under its own (prefab chains, several prefabs per item)."""
    out: dict = {}
    for p in (defs.get("prefab") or "").split():
        if p in prefabs and depth < 12:
            for k, v in _resolved(prefabs[p], prefabs, depth + 1).items():
                out[k] = v
    for k, v in defs.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = {**out[k], **v}
        else:
            out[k] = v
    return out


def _side(item: dict) -> str:
    c = {k.lower() for k, v in (item.get("used_by_classes") or {}).items() if str(v) != "0"}
    t, ct = "terrorists" in c, "counter-terrorists" in c
    return "both" if t and ct else "T" if t else "CT" if ct else ""


# --- weapons.vdata (KV3 text, decompiled by Source2Viewer) ----------------------------------------------------------

_VALUE = re.compile(r'^\t\t(m_\w+) = (.+)$')


def _kv3_value(s: str):
    s = s.strip()
    if s.startswith("["):
        vals = [_kv3_value(x) for x in s.strip("[] ").split(",") if x.strip()]
        return vals[0] if len(vals) == 1 else vals
    if ":" in s and s.split(":", 1)[0].isidentifier() and '"' in s:
        s = s.split(":", 1)[1]
    s = s.strip('"')
    if s in ("true", "false"):
        return s == "true"
    try:
        return int(s)
    except ValueError:
        try:
            return float(s)
        except ValueError:
            return s


def weapons_vdata(text: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    cur = None
    for line in text.splitlines():
        m = re.match(r"^\t(\w+) = ?$", line)
        if m:
            cur = out.setdefault(m.group(1), {})
            continue
        m = _VALUE.match(line)
        if m and cur is not None:
            cur[m.group(1)] = _kv3_value(m.group(2))
    return out


def _s2v_text(tool: Path, pak: Path, inner: str) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out.txt"
        run = subprocess.run([str(tool), "-i", str(pak), "-d", "-f", inner, "-o", str(out)],
                             capture_output=True, text=True, timeout=300, cwd=tmp)
        if not out.is_file():
            raise RuntimeError(f"Source2Viewer did not decompile {inner}:\n{run.stdout[-600:]}{run.stderr[-600:]}")
        return out.read_text(encoding="utf-8", errors="replace")


#: Item names the catalogue lists: the guns, knives, grenades, kit and the Zeus (`weapon_*`), the armour, defuse
#: kit and the like (`item_*`); the agents are `customplayer_*` items with an agent's body.
WEAPON_PREFIXES = ("weapon_", "item_")


def catalogue_entries(ig: dict) -> list[tuple[str, str, dict]]:
    """
    (kind, id, the item over its prefabs) of everything the catalogue lists, from `items_game.txt` alone
    (so `catalog_items` needs no Source2Viewer): once per id, the base item where a name is given twice.
    """
    prefabs = ig.get("prefabs", {})
    chosen: dict[str, tuple[str, dict, bool]] = {}
    for _num, defs in (ig.get("items") or {}).items():
        if not isinstance(defs, dict):
            continue
        it = _resolved(defs, prefabs)
        nm = str(it.get("name", ""))
        if nm.startswith(WEAPON_PREFIXES):
            kind, uid = "weapon", nm
        elif nm.startswith("customplayer_") and str(defs.get("model_player", "")).startswith("agents/"):
            kind, uid = "person", nm[len("customplayer_"):]
        else:
            continue
        base = str(defs.get("baseitem", "0")) == "1"
        if uid not in chosen or (base and not chosen[uid][2]):
            chosen[uid] = (kind, it, base)
    return [(k, uid, it) for uid, (k, it, _b) in chosen.items()]


def install_items(csgo: Path) -> dict[str, list[str]]:
    """The ids the install's catalogue would list, by kind ("weapon", "person"), read straight from the package."""
    vpk = Vpk(csgo / "pak01_dir.vpk")
    ig = parse_kv(vpk.read("scripts/items/items_game.txt").decode("utf-8-sig", "replace")).get("items_game", {})
    out: dict[str, list[str]] = {}
    for kind, uid, _it in catalogue_entries(ig):
        out.setdefault(kind, []).append(uid)
    return {k: sorted(v) for k, v in out.items()}


def build_catalog(csgo: Path, tool: Path, vdata_text: str | None = None) -> tuple[list[dict], dict]:
    """The catalogue's items, and per item the model path inside the package (for `models`)."""
    pak = csgo / "pak01_dir.vpk"
    vpk = Vpk(pak)
    loc = localisation(vpk)
    ig = parse_kv(vpk.read("scripts/items/items_game.txt").decode("utf-8-sig", "replace")).get("items_game", {})
    if vdata_text is None:
        try:
            vdata_text = _s2v_text(tool, pak, "scripts/weapons.vdata_c")
        except RuntimeError:
            print("note: this Source2Viewer cannot read the game's weapons.vdata (Source2Viewer 21.1 or newer reads it, "
                  "or pass --vdata <decompiled weapons.vdata>); written without prices, damage and the other numbers, "
                  "and without the knives', grenades' and kit's models")
            vdata_text = ""
    vdata = weapons_vdata(vdata_text)
    name_of = lambda tok: loc.get(str(tok or "").lstrip("#").lower(), "")  # noqa: E731
    items: list[dict] = []
    models: dict[str, str] = {}
    for kind, nm, it in catalogue_entries(ig):
        if kind == "weapon":
            v = vdata.get(nm, {})
            cls = WEAPON_CLASS.get(str(v.get("m_WeaponType", "")), "") or VISUAL_CLASS.get(
                str((it.get("visuals") or {}).get("weapon_type", "")).lower(), "")
            if not cls:
                cls = "knife" if "knife" in nm or "bayonet" in nm else "equipment"
            label = name_of(it.get("item_name")) or nm.replace("weapon_", "").upper()
            nums = {o: v[k] for k, o in NUMBERS.items() if k in v}
            model = str(v.get("m_szWorldModel") or it.get("model_world") or it.get("model_player") or "")
            e = {"id": nm, "kind": "weapon", "name": label, "class": cls, "nation": _side(it), "key": label,
                 "numbers": nums}
            if v.get("m_nPrimaryAmmoType"):
                e["ammo"] = v["m_nPrimaryAmmoType"]
            items.append(e)
            if model:
                models[nm] = model
        else:
            label = name_of(it.get("item_name")) or nm
            folder = max((f for f in FACTIONS if nm.startswith(f)), key=len, default=nm)
            group = label.split(" | ", 1)[1] if " | " in label else FACTIONS.get(folder, folder)
            if label.lower().startswith("default ") or label == nm:
                variant = nm[len(folder):].strip("_").replace("variant", "").replace("var", "")
                label = f"{group} ({variant.upper()})" if variant else group
            items.append({"id": nm, "kind": "person", "name": label, "class": "agent", "group": group,
                          "nation": _side(it), "key": nm, "numbers": {}, "rarity": it.get("item_rarity", "")})
            models[nm] = it["model_player"]
    return items, models


# --- models ---------------------------------------------------------------------------------------------------------

def _read_glb(path: Path) -> list[tuple[str, np.ndarray, np.ndarray]]:
    """Every mesh primitive of a glb, with its node's world transform applied: (mesh name, verts, faces)."""
    b = path.read_bytes()
    n = struct.unpack("<I", b[12:16])[0]
    g = json.loads(b[20:20 + n])
    binoff = 20 + n + 8
    out = []

    def acc(i):
        a = g["accessors"][i]
        bv = g["bufferViews"][a["bufferView"]]
        dt = {5126: np.float32, 5125: np.uint32, 5123: np.uint16, 5121: np.uint8}[a["componentType"]]
        w = {"VEC3": 3, "SCALAR": 1, "VEC4": 4, "VEC2": 2}[a["type"]]
        at = binoff + bv.get("byteOffset", 0) + a.get("byteOffset", 0)
        stride = bv.get("byteStride")
        if stride and stride != w * np.dtype(dt).itemsize:
            raw = np.frombuffer(b, np.uint8, a["count"] * stride, at).reshape(-1, stride)[:, :w * np.dtype(dt).itemsize]
            return np.ascontiguousarray(raw).view(dt).reshape(a["count"], w)
        return np.frombuffer(b, dt, a["count"] * w, at).reshape(a["count"], w) if w > 1 else np.frombuffer(b, dt, a["count"], at)

    def walk(i, m):
        nd = g["nodes"][i]
        local = np.array(nd["matrix"], np.float64).reshape(4, 4).T if "matrix" in nd else np.eye(4)
        if "matrix" not in nd and ("translation" in nd or "rotation" in nd or "scale" in nd):
            from math import isfinite  # noqa: F401
            x, y, z, w = nd.get("rotation", [0, 0, 0, 1])
            r = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                          [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                          [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
            local = np.eye(4)
            local[:3, :3] = r * np.array(nd.get("scale", [1, 1, 1]))
            local[:3, 3] = nd.get("translation", [0, 0, 0])
        m = m @ local
        if "mesh" in nd:
            mesh = g["meshes"][nd["mesh"]]
            for p in mesh["primitives"]:
                if p.get("mode", 4) != 4 or "indices" not in p:
                    continue
                v = acc(p["attributes"]["POSITION"]).astype(np.float64)
                v = v @ m[:3, :3].T + m[:3, 3]
                out.append((mesh.get("name") or nd.get("name") or "", v, acc(p["indices"]).astype(np.int64).reshape(-1, 3)))
        for c in nd.get("children", []):
            walk(c, m)

    for r in g["scenes"][g.get("scene", 0)]["nodes"]:
        walk(r, np.eye(4))
    return out


def to_frame(v: np.ndarray) -> np.ndarray:
    return np.stack([v[:, 2], v[:, 1], -v[:, 0]], 1)


#: Turns from a model's own frame (already in the figure frame) to the item lying along x; `v @ M.T`.
#: Held through the fist: the fist's axis (up) turned forward, so the blade tip or the grenade's top points to +x and
#: the knife's edge, which faces the hand's forward, points down.
FIST_FORWARD = np.array([[0.0, 1.0, 0.0], [-1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
#: The health shot is held the same way, needle down, button under the thumb: the needle turned to +x.
NEEDLE_FORWARD = np.array([[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
#: Drawn side-on (front toward +z): the armour stands as worn and the defuser kit lies, each turned to face +x.
SIDE_FORWARD = np.array([[0.0, 0.0, 1.0], [0.0, 1.0, 0.0], [-1.0, 0.0, 0.0]])
TURN_BY_CLASS = {"knife": FIST_FORWARD, "grenade": FIST_FORWARD}
TURN_BY_MODEL = {"weapon_healthshot": NEEDLE_FORWARD, "defuser": SIDE_FORWARD, "w_eq_armor": SIDE_FORWARD,
                 "w_eq_armor_helmet": SIDE_FORWARD}


def item_turn(cls: str, model: str = "") -> np.ndarray | None:
    """The turn that lays an item like the guns, or None where the model already lies so (guns, C4, taser)."""
    stem = re.sub(r"\.vmdl(_c)?$", "", model.replace("\\", "/").rsplit("/", 1)[-1].lower())
    return TURN_BY_MODEL.get(stem, TURN_BY_CLASS.get(cls))


def export_glb(tool: Path, pak: Path, inner: str, tmp: Path, materials: bool = True) -> Path:
    """The model as Source2Viewer's glTF; with `materials`, its textures as PNGs beside it (s2tex reads them)."""
    out = tmp / (Path(inner).stem + ".glb")
    more = ["--gltf_export_materials"] if materials else []
    run = subprocess.run([str(tool), "-i", str(pak), "-d", "-f", inner, "--gltf_export_format", "glb", *more, "-o", str(out)],
                         capture_output=True, text=True, timeout=600, cwd=tmp)
    if not out.is_file():
        raise RuntimeError(f"not exported: {(run.stdout + run.stderr).strip().splitlines()[-1:]}")
    return out


_SKIP_AGENT = re.compile(r"firstperson|defusekit|_arms$|viewmodel", re.I)


def _kv3_list(text: str, key: str) -> list[str]:
    m = re.search(rf"\b{key} =\s*\[([^\]]*)\]", text)
    return re.findall(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", m.group(1)) if m else []


def parse_model_blocks(text: str) -> dict | None:
    """
    What a model draws by default, from its compiled DATA and CTRL blocks as Source2Viewer prints them (`-b DATA,CTRL`):
    {"meshes": [{name, index, groups, lods}], "default": mask, "levels": n}. A mesh is drawn when its mesh-group mask
    (`m_refMeshGroupMasks`) shares a bit with `m_nDefaultMeshGroupMask`, and at level of detail k when its LOD mask
    (`m_refLODGroupMasks`) has bit k; the model has one level per `m_lodGroupSwitchDistances` entry (one without them).
    None where the blocks do not name every mesh (meshes kept in separate files).
    """
    names = {int(i): n for n, i in re.findall(r'm_Name = "([^"]*)"\s+m_nMeshIndex = (\d+)', text)}
    groups = [int(x) for x in _kv3_list(text, "m_refMeshGroupMasks")]
    lods = [int(x) for x in _kv3_list(text, "m_refLODGroupMasks")]
    m = re.search(r"m_nDefaultMeshGroupMask = (\d+)", text)
    if not groups or m is None or any(i not in names for i in range(len(groups))):
        return None
    levels = max(1, len(_kv3_list(text, "m_lodGroupSwitchDistances")))
    meshes = [{"name": names[i], "index": i, "groups": g, "lods": lods[i] if i < len(lods) else 0xFF}
              for i, g in enumerate(groups)]
    return {"meshes": meshes, "default": int(m.group(1)), "levels": levels}


def model_info(tool: Path, pak: Path, inner: str) -> dict | None:
    """`parse_model_blocks` of a model in the package (None where Source2Viewer cannot print its blocks)."""
    try:
        run = subprocess.run([str(tool), "-i", str(pak), "-f", inner, "-b", "DATA,CTRL"], capture_output=True,
                             text=True, encoding="utf-8", errors="replace", timeout=300)
    except (OSError, subprocess.SubprocessError):
        return None
    return parse_model_blocks(run.stdout or "")


#: A gun's two builds: `body_hd` (what the game draws by default) and `body_legacy` (an older build of the gun, drawn
#: for some finishes).
HD, LEGACY = "body_hd", "body_legacy"


def _mesh_name(n: str) -> str:
    """A glTF mesh's model mesh name: Source2Viewer names them `<model>.<mesh>`."""
    return n.split(".", 1)[1] if "." in n else n


def game_levels(kind: str, meshes: list, info: dict | None, cls: str = "", model: str = "",
                frame: dict | None = None) -> list[tuple[str, dict]]:
    """
    The model's own levels of detail as [(source, parts)] in the figure frame, finest first: each level the meshes
    the game draws by default at that level (`parse_model_blocks`). A gun's `body_legacy` is not one of them: it is
    another build of the gun (for some finishes, with its own shape), not drawn by default nor by distance. Without
    `info`, or where no exported mesh carries a name `info` knows, one level from `unit_parts`.
    """
    by_name = {m["name"]: m for m in (info or {}).get("meshes", [])}
    if info is None or not any(_mesh_name(n) in by_name for n, _, _ in meshes):
        parts = unit_parts(kind, meshes, cls, model, frame)
        return [("lod0", parts)] if parts else []
    shown = {n for n, m in by_name.items() if m["groups"] & info["default"]}
    levels: list[tuple[str, list]] = []
    for k in range(info["levels"]):
        keep = [(v, f) for n, v, f in meshes if _mesh_name(n) in shown and by_name[_mesh_name(n)]["lods"] >> k & 1]
        if keep:
            levels.append((f"lod{k}", keep))
    out: list[tuple[str, dict]] = []
    lift = None
    for src, keep in levels:
        v, f = merge(keep)
        if not len(f):
            continue
        v = to_frame(v)
        if kind == "person":
            lift = float(v[:, 1].min()) if lift is None else lift  # stands on its feet (the finest level's)
            if frame is not None:
                frame.setdefault("lift", lift)
        out.append((src, {"hull": (_placed(v, kind, cls, model, lift), f)}))
        if frame is not None and "fn" not in frame:
            # The same placing for the materials (s2tex.Painter), from Source2Viewer's frame; only the finest
            # level's meshes are painted from.
            frame["fn"] = lambda g, lift=lift: _placed(to_frame(g), kind, cls, model, lift)
            frame["keep"] = lambda n, keep={_mesh_name(n) for n, _, _ in meshes if _mesh_name(n) in shown and by_name[_mesh_name(n)]["lods"] & 1}: _mesh_name(n) in keep
    return out


def _placed(v: np.ndarray, kind: str, cls: str, model: str, lift: float | None) -> np.ndarray:
    """Figure-frame positions stood on the feet (a person, by `lift`) or laid like the guns (an item)."""
    v = np.array(v, np.float64)
    if kind == "person":
        v[:, 1] -= lift or 0.0
    elif (turn := item_turn(cls, model)) is not None:
        v = v @ turn.T
    return v


#: CS2's hit groups, as the demos' damage events name them, and how a hit capsule is put in one: by where its
#: centre is, as a share of the model's height (y) and off the middle (z, metres; negative = the model's left).
HIT_GROUPS = ("head", "chest", "stomach", "left_arm", "right_arm", "left_leg", "right_leg")


def _components(v: np.ndarray, f: np.ndarray) -> list[np.ndarray]:
    """The triangles of each separate piece of a mesh (the hit capsules), by shared vertices."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    n = len(v)
    e = np.concatenate([f[:, [0, 1]], f[:, [1, 2]]])
    _, lab = connected_components(coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(n, n)), directed=False)
    tl = lab[f[:, 0]]
    return [np.nonzero(tl == k)[0] for k in np.unique(tl)]


def hit_regions(meshes: list) -> list:
    """The agent's hit capsules (its physics model) grouped into CS2's hit groups, as `dm` nodes."""
    v, f = merge([(v, f) for _, v, f in meshes])
    if not len(f):
        return []
    from .modelpack import weld

    v, f = weld(to_frame(v), f, 1e-4)
    h = float(v[:, 1].max() - v[:, 1].min()) or 1.0
    base = float(v[:, 1].min())
    groups: dict[str, list] = {}
    for tri in _components(v, f):
        c = v[np.unique(f[tri])].mean(0)
        y = (c[1] - base) / h
        side = "left" if c[2] < 0 else "right"
        if y > 0.83:
            g = "head"
        elif abs(c[2]) > 0.17 and y > 0.42:
            g = f"{side}_arm"
        elif y < 0.48:
            g = f"{side}_leg"
        elif y > 0.63:
            g = "chest"
        else:
            g = "stomach"
        groups.setdefault(g, []).append(f[tri])
    out = []
    for g in HIT_GROUPS:
        if g in groups:
            ff = np.concatenate(groups[g])
            vv, f2 = weld(v, ff, 1e-5)
            vv[:, 1] -= base
            out.append((g, vv, f2, {"part": "hull", "group": g}))
    return out


def node_worlds(path: Path) -> dict[str, np.ndarray]:
    """Every node of a glb by name with its world matrix (4x4, glTF frame): the skeleton's joints as exported."""
    b = path.read_bytes()
    n = struct.unpack("<I", b[12:16])[0]
    g = json.loads(b[20:20 + n])
    out: dict[str, np.ndarray] = {}

    def local(nd: dict) -> np.ndarray:
        if "matrix" in nd:
            return np.array(nd["matrix"], np.float64).reshape(4, 4).T
        x, y, z, w = nd.get("rotation", [0, 0, 0, 1])
        m = np.eye(4)
        m[:3, :3] = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                              [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                              [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]) * np.array(
            nd.get("scale", [1, 1, 1]))
        m[:3, 3] = nd.get("translation", [0, 0, 0])
        return m

    def walk(i: int, m: np.ndarray, depth: int = 0) -> None:
        nd = g["nodes"][i]
        m = m @ local(nd)
        out.setdefault(nd.get("name", ""), m)
        for c in nd.get("children", []) if depth < 512 else []:
            walk(c, m, depth + 1)

    for r in g.get("scenes", [{}])[g.get("scene", 0)].get("nodes", []):
        walk(r, np.eye(4))
    return out


def agent_rig(path: Path, lift: float | None) -> dict | None:
    """
    An agent's `rig` (rig.py): its skeleton's joints as the glTF export writes them, in the figure frame and stood on
    its feet like the mesh (`lift`). The export is written without animations, in the model's bind pose, so the pose
    is named by its arms: `tpose` or `apose`. None where the skeleton is not a person's.
    """
    from . import rig

    def frame(p: np.ndarray) -> np.ndarray:
        v = to_frame(np.asarray(p, np.float64))
        v[:, 1] -= lift or 0.0
        return v

    pts, bones = rig.points_from_bones(node_worlds(path), frame)
    return rig.rig_block(pts, bones, pose=rig.bind_pose_name(pts), armed=False)


def unit_parts(kind: str, meshes: list, cls: str = "", model: str = "", frame: dict | None = None) -> dict:
    if kind == "person":
        keep = [(v, f) for n, v, f in meshes if not _SKIP_AGENT.search(n.rsplit(".", 1)[-1])]
    else:
        # A weapon's world model: everything, but one body where it has two of the same shape (`body_hd`, the one
        # the game draws by default, and `body_legacy`); the viewer's frame puts the barrel along x.
        groups = {n.rsplit(".", 1)[-1] for n, _, _ in meshes}
        drop = LEGACY if {HD, LEGACY} <= groups else None
        keep = [(v, f) for n, v, f in meshes if n.rsplit(".", 1)[-1] != drop]
    v, f = merge(keep)
    if not len(f):
        return {}
    v = to_frame(v)
    lift = float(v[:, 1].min()) if kind == "person" else None  # stands on its feet
    if frame is not None:
        frame["fn"] = lambda g: _placed(to_frame(g), kind, cls, model, lift)
        if lift is not None:
            frame["lift"] = lift
    return {"hull": (_placed(v, kind, cls, model, lift), f)}


def run_catalog(game: str | None, out: str | None, s2v: str | None, vdata: str | None = None) -> int:
    csgo = find_game(game)
    tool = find_source2viewer(s2v)
    items, models = build_catalog(csgo, tool, Path(vdata).read_text(encoding="utf-8", errors="replace") if vdata else None)
    folder = Path(out) if out else (levels_dir() / "cs2" if levels_dir() else None)
    if folder is None:
        raise ValueError("no output folder: pass --out or set HEAT3D_LEVELS")
    # The model pack beside the catalogue's folder (`<levels>/model-packs/cs2`), when there is one.
    pack = folder.parent / "model-packs" / "cs2" / "model-pack.json"
    have = {}
    if pack.is_file():
        have = json.loads(pack.read_text(encoding="utf-8")).get("units", {})
    for it in items:
        if it["id"] in have:
            it["model"] = f"model-packs/cs2/{have[it['id']]['file']}"
    ver = _version()
    write_catalog(folder / "catalog.json", "cs2", game_build(csgo), f"{SOURCE} {ver}", items)
    kinds: dict[str, int] = {}
    for it in items:
        kinds[it["kind"]] = kinds.get(it["kind"], 0) + 1
    print(f"catalogue: {len(items)} items {kinds} -> {folder / 'catalog.json'}")
    return 0


def _painter(path: Path, tmp: Path, frame: dict, tool: Path | None = None, pak: Path | None = None):
    """The model's materials (s2tex) for the pack writer, or None where the export has none. With `tool` and `pak`,
    the maps the glTF export leaves out are read from the package."""
    from . import glb as glbfile
    from . import s2tex

    if "fn" not in frame:
        return None
    try:
        doc, blob = glbfile.read(path)
        if not doc.get("materials"):
            return None
        if tool is not None and pak is not None:
            have = {p.stem.lower() for p in tmp.rglob("*.png")}
            s2tex.fetch(tool, [pak], s2tex.wanted_textures([doc]), have, tmp / "more")
        painter = s2tex.Painter(s2tex.Images(tmp, s2tex.MODEL_SIDE, s2tex.MODEL_SURFACE_SIDE))
        painter.add_glb(doc, blob, frame["fn"], frame.get("keep"))
        return None if painter.empty else painter
    except Exception as ex:  # noqa: BLE001 - a model whose materials do not read is still written, in one colour
        print(f"    materials not read: {ex}", flush=True)
        return None


def run_models(game: str | None, out: str | None, s2v: str | None, only: list[str] | None, force: bool) -> int:
    csgo = find_game(game)
    tool = find_source2viewer(s2v)
    # weapons.vdata names the world model of the knives, grenades and kit too (items_game.txt only the guns').
    items, models = build_catalog(csgo, tool)
    folder = Path(out) if out else (levels_dir() / "model-packs" / "cs2" if levels_dir() else None)
    if folder is None:
        raise ValueError("no output folder: pass --out or set HEAT3D_LEVELS")
    ver = _version()
    gb = game_build(csgo)
    pack = Pack(folder, "cs2", gb, f"{SOURCE} {ver}")
    vpk = Vpk(csgo / "pak01_dir.vpk")
    done = failed = same = 0
    by_id = {i["id"]: i for i in items}
    with tempfile.TemporaryDirectory() as tmpd:
        tmp = Path(tmpd)
        for uid, model in sorted(models.items()):
            if only and not any(o.lower() in uid.lower() for o in only):
                continue
            it = by_id[uid]
            inner = model if model.endswith("_c") else model + "_c"
            if inner.lower() not in vpk.entries:
                print(f"  {uid}: model {inner} not in the package")
                failed += 1
                continue
            arc, off, ln, _ = vpk.entries[inner.lower()]
            fp = hashlib.sha1(f"{inner}:{arc}:{off}:{ln}".encode()).hexdigest()[:16]
            if not force and pack.fresh(uid, fp):
                same += 1
                continue
            try:
                glb = export_glb(tool, csgo / "pak01_dir.vpk", inner, tmp)
                info = model_info(tool, csgo / "pak01_dir.vpk", inner)
                frame: dict = {}
                levels = game_levels(it["kind"], _read_glb(glb), info, it["class"], inner, frame)
                rig = agent_rig(glb, frame.get("lift")) if it["kind"] == "person" else None
                painter = _painter(glb, tmp, frame, tool, csgo / "pak01_dir.vpk")
                phys = glb.with_name(glb.stem + "_physics.glb")
                dm = hit_regions(_read_glb(phys)) if it["kind"] == "person" and phys.is_file() else None
                for f in tmp.iterdir():
                    if f.is_file():
                        f.unlink()
                    elif f.name == "more":
                        shutil.rmtree(f, ignore_errors=True)
                domain = "person" if it["kind"] == "person" else "item"
                e = pack.add(uid, {}, domain, it["class"], key=it["key"], fingerprint=fp, dm=dm, levels=levels,
                             extra={"name": it["name"], "nation": it["nation"], "model": inner,
                                    **({"rig": rig} if rig else {})}, painter=painter)
                done += 1
                print(f"  {uid}: {e['tris']} tris, {e['height']} m tall, {e['length']} m long, {e['dm']} hit groups", flush=True)
            except Exception as ex:  # noqa: BLE001
                failed += 1
                print(f"  {uid}: FAILED {ex}", flush=True)
            if (done + failed) % 20 == 0:
                pack.save()
    pack.save()
    print(f"models: {done} written, {same} unchanged, {failed} failed; {pack.bytes / 1e6:.1f} MB; {pack.index_path}")
    return 0 if done or same or not failed else 1

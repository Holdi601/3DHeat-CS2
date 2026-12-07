"""
A local model pack and catalogue in 3DHeat's formats, shared by the `models` and `catalog` commands.

Model pack: a folder with `model-pack.json` (`{format: "3dheat-model-pack", version: 1, game, gameBuild, source,
units: {<unit id>: {file, name, names, displayName, kind, type, domain, key, aliases, parts, box, pivots, length,
width, height, tris}}}`; `name` is the real vehicle's name, the same in every game's pack) and one
`.glb` per unit. A unit's file has a root node `unit` (extras: the index entry) with children `lod0`, `lod1`,
`lod2` (full, coarse, far; extras {triangles, sourceLod, simplified}), each holding one mesh node per part: `hull`,
`gear` (wheels and tracks), `turret`
(extras {joint: "yaw", pivot}), `gun` (extras {joint: "pitch", pivot, parent}) and `rotor` (extras {joint: "spin",
pivot}); a part over `VERT_CAP` vertices is split into `hull`, `hull.2`, ... (the viewer draws them alike, 16-bit
indices each); and an optional child `dm` with one node per hit region, `dm:<name>`, extras {part, group}. Positions
are float32 metres in the viewer's figure frame (x forward, y up, z right) about the unit's own origin.

Levels of detail (`lod_chain`): lod0 is the game's finest level whole, lod1 the game's next level, lod2 the game's
first further level with at least `FAR_MIN` triangles; only a level the game does not have is simplified (from the
game's coarsest level before it, to the `COARSE` budgets).

Catalogue: `catalog.json` (`{format: "3dheat-catalog", version: 1, game, gameBuild, source, items: [{id, kind,
name, class, nation, key, model, numbers}]}`). `key` is the real-world name of the vehicle or weapon (like
"T-72B3"), which lets one game's unit be drawn with another game's model of the same real vehicle.

Everything written here stays on this machine: the files are made from the user's own installation.
"""

from __future__ import annotations

import hashlib
import json
import re
import struct
from pathlib import Path

import numpy as np

PACK_FORMAT = "3dheat-model-pack"
CATALOG_FORMAT = "3dheat-catalog"
PARTS = ("hull", "gear", "turret", "gun", "rotor")
#: Triangles per level of detail (full, coarse, far), by domain, for `lods_of` (a model simplified to a budget).
BUDGET = {"person": (8000, 2000, 500), "ground": (14000, 2600, 700), "air": (16000, 3000, 800),
          "heli": (16000, 3000, 800), "sea": (30000, 6000, 1500), "item": (3000, 800, 200)}
#: Triangles of a coarse (lod1) and far (lod2) level the game does not have itself, made by simplifying the game's
#: coarsest level before it (never more than half the level before); lod0 is always the game's finest level whole.
COARSE = {"person": (4000, 1000), "ground": (2600, 700), "air": (3000, 800), "heli": (3000, 800), "sea": (6000, 1500),
          "item": (4000, 2000)}
#: The far level (lod2) has at least this many triangles where the level before it has more.
FAR_MIN = 600
#: Most vertices in one part's mesh: a part over it is split (`hull`, `hull.2`, ...) for the viewer's 16-bit indices.
VERT_CAP = 65000


def norm_key(s: str) -> str:
    """A real-vehicle key as compared across games: lower case, letters and digits only ("T-72B3" -> "t72b3")."""
    return re.sub(r"[^a-z0-9]", "", s.lower())


def weld(v: np.ndarray, f: np.ndarray, step: float = 1e-4) -> tuple[np.ndarray, np.ndarray]:
    """Joins vertices closer than `step`, drops degenerate triangles and unused vertices."""
    v = np.asarray(v, np.float64)
    f = np.asarray(f, np.int64).reshape(-1, 3)
    if not len(f):
        return np.zeros((0, 3), np.float32), np.zeros((0, 3), np.int64)
    q = np.round(v / step).astype(np.int64)
    _, first, inv = np.unique(q, axis=0, return_index=True, return_inverse=True)
    f2 = inv.reshape(-1)[f]
    ok = (f2[:, 0] != f2[:, 1]) & (f2[:, 1] != f2[:, 2]) & (f2[:, 0] != f2[:, 2])
    f2 = f2[ok]
    used, inv2 = np.unique(f2, return_inverse=True)
    return v[first][used].astype(np.float32), inv2.reshape(-1, 3)


def merge(items: list[tuple[np.ndarray, np.ndarray]]) -> tuple[np.ndarray, np.ndarray]:
    vs, fs, at = [], [], 0
    for v, f in items:
        if not len(f):
            continue
        vs.append(np.asarray(v, np.float64))
        fs.append(np.asarray(f, np.int64).reshape(-1, 3) + at)
        at += len(v)
    if not vs:
        return np.zeros((0, 3)), np.zeros((0, 3), np.int64)
    return np.concatenate(vs), np.concatenate(fs)


def tris(parts: dict) -> int:
    return sum(len(f) for _, f in parts.values())


def simplify(parts: dict, budget: int) -> dict:
    """Quadric simplification of the parts to `budget` triangles in all; the gun and rotor keep more of theirs."""
    total = tris(parts)
    if total <= budget:
        return parts
    import fast_simplification

    weight = {"gun": 3.0, "turret": 1.5, "rotor": 2.0}
    ratio = budget / total
    keep = {n: min(len(f), int(len(f) * min(1.0, ratio * weight[n]))) for n, (_, f) in parts.items() if n in weight}
    rest = sum(len(f) for n, (_, f) in parts.items() if n not in weight)
    rest_ratio = max(0.02, (budget - sum(keep.values())) / rest) if rest else 1.0
    out = {}
    for name, (v, f) in parts.items():
        want = max(12, keep.get(name, int(len(f) * rest_ratio)))
        if len(f) <= want:
            out[name] = (v, f)
            continue
        lo, hi = v.min(0), v.max(0)
        pad = 0.01 * float((hi - lo).max()) + 1e-3
        try:
            v2, f2 = fast_simplification.simplify(np.asarray(v, np.float64), np.asarray(f, np.int64),
                                                  target_reduction=1 - want / len(f), agg=5)
        except Exception:  # noqa: BLE001
            out[name] = (v, f)
            continue
        if not len(f2):
            out[name] = (v, f)
            continue
        bad = ~((v2 >= lo - pad) & (v2 <= hi + pad)).all(1)
        if bad.any():
            f2 = f2[~bad[f2].any(1)]
        out[name] = weld(v2, f2, 1e-5)
    return out


def lods_of(parts: dict, domain: str) -> list[dict]:
    """Three levels of detail from one full-detail part set, each within its budget and 16-bit indexable."""
    out = []
    src = parts
    for budget in BUDGET.get(domain, BUDGET["ground"]):
        lod = simplify(src, budget)
        while any(len(v) >= 65535 for v, _ in lod.values()):
            lod = simplify(lod, int(tris(lod) * 0.7))
        out.append(lod)
        src = lod
    return out


def split_part(v: np.ndarray, f: np.ndarray, cap: int = VERT_CAP) -> list[tuple[np.ndarray, np.ndarray]]:
    """One part's mesh in pieces of at most `cap` vertices each, cut by its faces in their order (no face is lost,
    none is changed: a vertex on a cut is in both pieces)."""
    f = np.asarray(f, np.int64).reshape(-1, 3)
    if len(v) <= cap:
        return [(v, f)]
    out, k = [], 0
    while k < len(f):
        j = min(len(f), k + int(cap * 1.8))
        used = np.unique(f[k:j])
        while len(used) > cap and j - k > 1:
            j = k + max(1, int((j - k) * 0.85))
            used = np.unique(f[k:j])
        out.append((np.asarray(v)[used], np.searchsorted(used, f[k:j]).astype(np.int64).reshape(-1, 3)))
        k = j
    return out


def fit16(parts: dict, cap: int = VERT_CAP) -> dict:
    """Parts with every mesh under `cap` vertices: a bigger part split into `name`, `name.2`, `name.3`, ..."""
    out: dict = {}
    for name, (v, f) in parts.items():
        pieces = split_part(v, f, cap)
        for k, piece in enumerate(pieces):
            nm = name if k == 0 else f"{name}.{k + 1}"
            while k and (nm in parts or nm in out):
                nm += "_"
            out[nm] = piece
    return out


def _decimate(v: np.ndarray, f: np.ndarray, want: int) -> tuple[np.ndarray, np.ndarray]:
    """One mesh down to about `want` triangles: gently first (quadric aggressiveness 3, which keeps the shape best),
    harder (7) where that stops short; a collapse that puts a corner off the mesh's box drops the triangles on it; a
    mesh that does not simplify stays as it is."""
    import fast_simplification

    if len(f) <= want:
        return v, f
    lo, hi = v.min(0), v.max(0)
    pad = 0.01 * float((hi - lo).max()) + 1e-4
    best = (v, f)
    for agg in (3, 7):
        try:
            v2, f2 = fast_simplification.simplify(np.asarray(v, np.float64), np.asarray(f, np.int64),
                                                  target_count=max(4, want), agg=agg)
        except Exception:  # noqa: BLE001
            continue
        if not len(f2):
            continue
        bad = ~((v2 >= lo - pad) & (v2 <= hi + pad)).all(1)
        if bad.any():
            f2 = f2[~bad[f2].any(1)]
        best = weld(v2, f2, 1e-6)
        if len(best[1]) <= want * 1.15:
            break
    return best


def decimate(parts: dict, budget: int) -> dict:
    """The parts down to about `budget` triangles in all, each part by the same share."""
    total = tris(parts)
    if total <= budget:
        return parts
    out = {}
    for name, (v, f) in parts.items():
        v2, f2 = _decimate(np.asarray(v), np.asarray(f, np.int64), max(4, int(round(len(f) * budget / total))))
        if len(f2):
            out[name] = (np.asarray(v2, np.float32), f2)
    return out


def simplify_to(parts: dict, want: int, floor: int = 0) -> dict:
    """`decimate` to `want` triangles, retried with a higher aim while it lands under `floor`."""
    lod = decimate(parts, want)
    aim = want
    for _ in range(4):
        if tris(lod) >= floor or aim >= tris(parts):
            break
        aim = min(tris(parts), int(aim * 1.3) + 1)
        lod = decimate(parts, aim)
    return lod


def lod_chain(levels: list[tuple[str, dict]], domain: str) -> list[tuple[dict, str, bool]]:
    """
    The pack's three levels from the game's own: `levels` is [(source, parts)], finest first (as the game has them;
    one level where the model has no others). Returns [(parts, source, simplified)] for lod0, lod1, lod2:
    lod0 = the finest level whole; lod1 = the game's next level with fewer triangles; lod2 = the first level after it
    with at least `FAR_MIN` triangles (else the next smaller one). A level the game does not have is simplified from
    the game's coarsest level before it, to `COARSE` and at most half the level before it (not under `FAR_MIN`
    unless the level before is; never more than the level before).
    Every part of every level is split to fit `VERT_CAP`.
    """
    levels = [(src, {p: x for p, x in parts.items() if len(x[1])}) for src, parts in levels]
    levels = [(src, parts) for src, parts in levels if parts]
    if not levels:
        raise ValueError("no geometry")
    chain = [levels[0]]
    rest = [lv for lv in levels[1:] if tris(lv[1]) < tris(levels[0][1])]
    if rest:
        chain.append(rest[0])
        later = [lv for lv in rest[1:] if tris(lv[1]) < tris(rest[0][1])]
        far = [lv for lv in later if tris(lv[1]) >= FAR_MIN]
        if far or later:
            chain.append((far or later)[0])
    out: list[tuple[dict, str, bool]] = [(p, s, False) for s, p in chain]
    budgets = COARSE.get(domain, COARSE["ground"])
    while len(out) < 3:
        src, base = chain[-1]  # simplified from the game's own coarsest level so far, not from a simplified one
        prev = out[-1][0]
        have = tris(prev)
        want = max(min(budgets[len(out) - 1], have // 2), min(FAR_MIN, have))
        lod = simplify_to(base, want, min(FAR_MIN, have)) if want < have else prev
        if tris(lod) >= have:
            lod = prev
        out.append((lod, src, lod is not prev or out[-1][2]))
    return [(fit16(p), s, simp) for p, s, simp in out]


class _Bin:
    def __init__(self):
        self.chunks: list[bytes] = []
        self.size = 0
        self.views: list[dict] = []
        self.accessors: list[dict] = []

    def add(self, data: bytes, target: int) -> int:
        pad = (-self.size) % 4
        if pad:
            self.chunks.append(b"\0" * pad)
            self.size += pad
        view = {"buffer": 0, "byteOffset": self.size, "byteLength": len(data)}
        if target:
            view["target"] = target
        self.views.append(view)
        self.chunks.append(data)
        self.size += len(data)
        return len(self.views) - 1

    def mesh(self, v: np.ndarray, f: np.ndarray) -> dict:
        v = np.ascontiguousarray(v, np.float32)
        pv = self.add(v.tobytes(), 34962)
        self.accessors.append({"bufferView": pv, "componentType": 5126, "count": len(v), "type": "VEC3",
                               "min": v.min(0).tolist(), "max": v.max(0).tolist()})
        pa = len(self.accessors) - 1
        idx = np.ascontiguousarray(np.asarray(f).reshape(-1), np.uint16 if len(v) < 65536 else np.uint32)
        iv = self.add(idx.tobytes(), 34963)
        self.accessors.append({"bufferView": iv, "componentType": 5123 if idx.dtype == np.uint16 else 5125,
                               "count": len(idx), "type": "SCALAR"})
        return {"primitives": [{"attributes": {"POSITION": pa}, "indices": len(self.accessors) - 1, "mode": 4}]}


def _rank(name: str):
    base, _, k = name.partition(".")
    return (PARTS.index(base) if base in PARTS else len(PARTS), int(k) if k.isdigit() else 0, name)


def write_unit_glb(path: Path, lods: list[dict], pivots: dict, meta: dict, asset_extras: dict,
                   dm: list | None = None, lod_extras: list[dict] | None = None, painter=None) -> int:
    """Writes one unit; `dm` is a list of (name, verts, faces, extras), `lod_extras` more extras per level. With
    `painter` (s2tex.Painter) every part of every level is drawn in the model's materials: one primitive per
    material with its base colour texture and the material's colour per vertex, the finest level with the
    material's normal and metal/roughness maps too. Returns the file's size."""
    b = _Bin()
    mats = None
    if painter is not None:
        from .s2tex import Materials

        mats = Materials(painter, b.add)
    meshes: list[dict] = []
    nodes: list[dict] = [{"name": "unit", "children": [], "extras": meta}]

    def node(name: str, parent: int, v=None, f=None, extras=None, painted: bool = False, finest: bool = False) -> int:
        n: dict = {"name": name}
        if v is not None and len(f):
            meshes.append({"primitives": mats.primitives(b.accessors, v, f, surface=finest)} if painted and mats
                          else b.mesh(v, f))
            n["mesh"] = len(meshes) - 1
        if extras:
            n["extras"] = extras
        nodes.append(n)
        nodes[parent].setdefault("children", []).append(len(nodes) - 1)
        return len(nodes) - 1

    for k, lod in enumerate(lods):
        li = node(f"lod{k}", 0, extras={"triangles": tris(lod), **((lod_extras or [{}] * len(lods))[k])})
        for name in sorted(lod, key=_rank):
            part = name.split(".")[0]
            if part not in PARTS or not len(lod[name][1]):
                continue
            v, f = lod[name]
            ex = None
            if part == "turret" and "turret" in pivots:
                ex = {"joint": "yaw", "pivot": pivots["turret"]}
            elif part == "gun" and "gun" in pivots:
                ex = {"joint": "pitch", "pivot": pivots["gun"], "parent": "turret" if "turret" in pivots else None}
            elif part == "rotor" and "rotor" in pivots:
                ex = {"joint": "spin", "pivot": pivots["rotor"]}
            node(name, li, v, f, ex, painted=True, finest=k == 0)
    if dm:
        di = node("dm", 0)
        for name, v, f, ex in dm:
            node(f"dm:{name}", di, v, f, ex)
    gltf = {
        "asset": {"version": "2.0", "generator": asset_extras.get("source", ""), "extras": asset_extras},
        "scene": 0, "scenes": [{"nodes": [0]}], "nodes": nodes, "meshes": meshes,
        "buffers": [{"byteLength": b.size}], "bufferViews": b.views, "accessors": b.accessors,
    }
    if mats is not None:
        mats.into(gltf)
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * ((-len(js)) % 4)
    binb = b"".join(b.chunks)
    binb += b"\0" * ((-len(binb)) % 4)
    total = 12 + 8 + len(js) + 8 + len(binb)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".glb.part")
    with tmp.open("wb") as fh:
        fh.write(struct.pack("<III", 0x46546C67, 2, total))
        fh.write(struct.pack("<II", len(js), 0x4E4F534A) + js)
        fh.write(struct.pack("<II", len(binb), 0x004E4942) + binb)
    tmp.replace(path)
    return total


def write_json(p: Path, data: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.part")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


class Pack:
    """A model pack folder: its index, kept up to date as units are written."""

    def __init__(self, folder: Path, game: str, game_build: str, source: str):
        self.folder = Path(folder)
        self.index_path = self.folder / "model-pack.json"
        self.index = {"format": PACK_FORMAT, "version": 1, "game": game, "gameBuild": game_build, "source": source,
                      "units": {}}
        if self.index_path.is_file():
            try:
                old = json.loads(self.index_path.read_text(encoding="utf-8"))
                if old.get("format") == PACK_FORMAT and old.get("game") == game:
                    self.index["units"] = old.get("units", {})
            except (OSError, ValueError):
                pass
        self.index.update({"gameBuild": game_build, "source": source})
        self.bytes = 0

    def fresh(self, unit: str, fingerprint: str) -> bool:
        e = self.index["units"].get(unit)
        return bool(e and e.get("fingerprint") == fingerprint and e.get("source") == self.index["source"]
                    and (self.folder / e["file"]).is_file())

    def add(self, unit: str, parts: dict, domain: str, kind: str, key: str = "", pivots: dict | None = None,
            aliases: list | None = None, dm: list | None = None, fingerprint: str = "", extra: dict | None = None,
            anchor: str | None = None, levels: list[tuple[str, dict]] | None = None, painter=None) -> dict:
        """
        Writes the unit from `parts` ({part: (verts, faces)}, figure frame): simplified to three levels within
        `BUDGET`. With `levels` ([(source, parts)], the game's own levels, finest first) the levels are `lod_chain`'s:
        the game's finest level whole and the game's own coarser ones (`parts` is not used).
        """
        pivots = pivots or {}
        lod_extras = None
        if levels is not None:
            welded = []
            for src, ps in levels:
                ps = {p: weld(*ps[p]) for p in ps if len(ps[p][1])}
                welded.append((src, {p: x for p, x in ps.items() if len(x[1])}))
            chain = lod_chain(welded, domain)
            lods = [p for p, _, _ in chain]
            lod_extras = [{"sourceLod": s, "simplified": simp} for _, s, simp in chain]
        else:
            parts = {p: weld(*parts[p]) for p in parts if len(parts[p][1])}
            parts = {p: x for p, x in parts.items() if len(x[1])}
            if not parts:
                raise ValueError("no geometry")
            lods = lods_of(parts, domain)
        allv = np.concatenate([v for v, _ in lods[0].values()])
        lo, hi = allv.min(0), allv.max(0)
        fname = re.sub(r"[^a-z0-9_.-]", "_", unit.lower()) + ".glb"
        meta = {
            "kind": kind, "domain": domain, "key": key,
            "anchor": anchor or ("centre" if domain in ("air",) else "ground"),
            "box": [round(float(x), 4) for x in (*lo, *hi)], "pivots": pivots,
            "length": round(float(hi[0] - lo[0]), 3), "width": round(float(hi[2] - lo[2]), 3),
            "height": round(float(hi[1] - lo[1]), 3),
            "parts": sorted(lods[0], key=_rank), "tris": [tris(x) for x in lods], "dm": len(dm or []),
        }
        if lod_extras:
            meta["lodSources"] = [e["sourceLod"] for e in lod_extras]
            meta["simplified"] = [e["simplified"] for e in lod_extras]
        if extra:
            meta.update(extra)
        size = write_unit_glb(self.folder / fname, lods, pivots, {"unit": unit, **meta},
                              {"source": self.index["source"], "version": 1, "game": self.index["game"],
                               "gameBuild": self.index["gameBuild"], "unit": unit, "scale": 1}, dm, lod_extras,
                              painter)
        self.bytes += size
        entry = {**meta, "file": fname, "aliases": sorted(set(aliases or [])), "fingerprint": fingerprint,
                 "gameBuild": self.index["gameBuild"], "source": self.index["source"],
                 "sha256": hashlib.sha256((self.folder / fname).read_bytes()).hexdigest()}
        # `name` is the real vehicle's name (what other games' units are matched on), `names` further names,
        # `type` the class word the viewer picks a stand-in figure by.
        display = entry.get("name") or ""
        entry["displayName"] = display
        entry["name"] = key or display
        entry["names"] = [display] if display and display != entry["name"] else []
        entry["type"] = kind + (" helicopter" if kind.startswith("heli") else "")
        self.index["units"][unit] = entry
        return entry

    def save(self) -> None:
        write_json(self.index_path, self.index)


def write_catalog(path: Path, game: str, game_build: str, source: str, items: list[dict]) -> None:
    write_json(path, {"format": CATALOG_FORMAT, "version": 1, "game": game, "gameBuild": game_build,
                      "source": source, "items": sorted(items, key=lambda i: (i.get("kind", ""), i["id"]))})


def levels_dir(given: str | None = None) -> Path | None:
    import os

    lv = given or os.environ.get("HEAT3D_LEVELS")
    return Path(lv) if lv else None

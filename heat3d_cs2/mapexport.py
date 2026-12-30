"""
A CS2 map as level geometry: the world's collision mesh, in the frame the
demo tables are drawn in.

The collision mesh is what the players stand on and hide behind - walls,
floors, boxes, without the decoration - which is what a heatmap wants under
it. It is read from the map's own `.vpk` in the installed game by
Source2Viewer's command line (ValveResourceFormat, MIT licensed,
https://github.com/ValveResourceFormat/ValveResourceFormat), which decodes
Source 2's compiled physics; nothing here ships or reads anything else.

Source2Viewer writes glTF in metres with Y up: (Y, Z, X) of the game's
inches, scaled by 0.0254. That is undone, and the result written the way the
viewer draws the demo tables (see output.HINTS): game units, (X, Z, -Y). Clip
brushes - the invisible walls that stop players and grenades - and the sky
are left out. Each surface is split into ground (facing up, walkable) and
structure, by the triangle's normal.

What bullets pass through untouched - chain-link fences, grates, some
ladders, the groups the map marks `passbullets` - is kept apart, as its own
parts (`ground:passbullets:<surface>`, `structure:passbullets:<surface>`):
drawn like the rest, but no wall to a shot traced through the map
(wallbang.py).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from . import glb

GAME_FOLDER = "Counter-Strike Global Offensive"
STEAM_DEFAULTS = (r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam", "~/.steam/steam", "~/.local/share/Steam")
LIBRARY_PATH = re.compile(r'"path"\s*"([^"]+)"')
#: glTF metres of Source2Viewer's export -> game inches.
INCH = 0.0254
#: A face whose normal is at least this far up is ground: CS2's players walk slopes up to about 45 degrees.
GROUND = 0.7
SOURCE2VIEWER_URL = "https://github.com/ValveResourceFormat/ValveResourceFormat/releases"


def steam_libraries() -> list[Path]:
    from .app import paths

    # Every Steam this user has (registry, flatpak, Steam Deck, macOS), then the usual folders.
    roots: list[Path] = list(paths.steam_libraries())
    for base in STEAM_DEFAULTS:
        base = Path(base).expanduser()
        config = base / "config" / "libraryfolders.vdf"
        if base.is_dir():
            roots.append(base)
        if config.exists():
            for found in LIBRARY_PATH.finditer(config.read_text(encoding="utf-8", errors="replace")):
                roots.append(Path(found.group(1).replace("\\\\", "\\")))
    seen, out = set(), []
    for r in roots:
        key = str(r).lower()
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


def find_vpk(name: str, game: str | None = None) -> Path:
    """The map's .vpk: a path as given, or by name in the CS2 install."""
    given = Path(name)
    if given.suffix.lower() == ".vpk" and given.exists():
        return given
    folders = [Path(game)] if game else [lib / "steamapps" / "common" / GAME_FOLDER for lib in steam_libraries()]
    for folder in folders:
        candidate = folder / "game" / "csgo" / "maps" / f"{given.stem}.vpk"
        if candidate.exists():
            return candidate
    raise FileNotFoundError(f"no {given.stem}.vpk found in an installed CS2 - pass --game <CS2 folder> or the .vpk path")


def find_source2viewer(given: str | None = None) -> Path:
    for candidate in (given, os.environ.get("HEAT3D_SOURCE2VIEWER"), shutil.which("Source2Viewer-CLI"), shutil.which("Source2Viewer-CLI.exe")):
        if candidate and Path(candidate).exists():
            return Path(candidate)
    raise FileNotFoundError(
        "Source2Viewer-CLI not found: download the command line build for your system from "
        f"{SOURCE2VIEWER_URL}, then put it on PATH, set HEAT3D_SOURCE2VIEWER, or pass --source2viewer"
    )


def to_game(gl: np.ndarray) -> np.ndarray:
    """Source2Viewer's glTF metres (Y up) -> the game's inches (Z up)."""
    return np.stack([gl[:, 2], gl[:, 0], gl[:, 1]], axis=1) / INCH


def to_viewer(game: np.ndarray) -> np.ndarray:
    """The game's frame -> the frame the demo tables are drawn in: (X, Z, -Y)."""
    return np.stack([game[:, 0], game[:, 2], -game[:, 1]], axis=1)


#: The interaction a physics group has when bullets pass through it as if it were not there.
PASS_BULLETS = "passbullets"
#: The game's surface names (its `surfaceproperties`), for the ones Source2Viewer gives only as a hash
#: (`vrf_unknown_key_<hash>`): the hash is MurmurHash2 of the lower-case name.
SURFACE_NAMES = """
alienflesh armorflesh asphalt audioblocker audioblocker_inneredge audioblocker_middleedge audioblocker_outeredge balloon
beans blockbullets bloodyflesh boulder brakingrubbertire brass_bell_large brass_bell_medium brass_bell_small
brass_bell_smallest brass_bell_smallest_g brick canister cardboard cardboard_smallbox carpet ceiling_tile chain chainlink
clay cloth computer concrete concrete_block concrete_polished default default_silent defuser dirt dufflebag_survivalcase
flesh floating_metal_barrel floatingstandable foliage fruit glass glassbottle glassfloor grass grate gravel grenade ice
item jalopy jalopytire jeeptire ladder metal metal_barrel metal_barrel_explodingsurvival metal_barrelsoundoverride
metal_bouncy metal_box metal_dumpster metal_sand_barrel metal_sheet_corrugated metal_sheetmetal metal_shield
metal_survivalcase metal_survivalcase_unpunchable metal_vehiclesoundoverride metal_ventslat metaldogtags metalgrate
metalpanel metalrailing metalvehicle metalvent mud no_decal paintcan paper papercup papertowel plaster plaster_drywall
plastic plastic_autocover plastic_barrel plastic_barrel_buoyant plastic_box plastic_dumpster plastic_milkcrate
plastic_solid plastic_survivalcase plastic_tape plasticbottle player player_control_clip playerflesh popcan porcelain
pottery potterylarge puddle quicksand rock roller rubber rubbertire sand sheetrock slidingrubbertire
slidingrubbertire_front slidingrubbertire_jalopyfront slidingrubbertire_jalopyrear slidingrubbertire_rear slime
slipperymetal slipperyslide slipperyslime slowgrass snow soccerball solidmetal strongman_bell stucco sugarcane tile
tile_survivalcase tile_survivalcase_gib upholstery wade water watermelon weapon weapon_magazine weaponc4 weaponflashbang
weaponheavy weaponhegrenade weaponincendiary weaponknife weaponmagazine weaponmolotov weaponpistol weaponrifle
weaponshotgun weaponsmg weaponsniper wet wet_concrete wet_mud wet_sand wood wood_basket wood_box wood_crate wood_dense
wood_furniture wood_ladder wood_lowdensity wood_panel wood_plank wood_solid wood_tree
""".split()
UNKNOWN = re.compile(r"vrf_unknown_key_(\d+)")


def murmur2(data: bytes, seed: int = 0x31415926) -> int:
    """MurmurHash2, as Source 2 hashes its names."""
    m, h = 0x5BD1E995, (seed ^ len(data)) & 0xFFFFFFFF
    whole = len(data) - len(data) % 4
    for i in range(0, whole, 4):
        k = int.from_bytes(data[i : i + 4], "little") * m & 0xFFFFFFFF
        k = (k ^ (k >> 24)) * m & 0xFFFFFFFF
        h = (h * m & 0xFFFFFFFF) ^ k
    rest = data[whole:]
    if rest:
        for j in range(len(rest) - 1, -1, -1):
            h ^= rest[j] << (8 * j)
        h = h * m & 0xFFFFFFFF
    h = (h ^ (h >> 13)) * m & 0xFFFFFFFF
    return h ^ (h >> 15)


_BY_HASH = {murmur2(n.encode()): n for n in SURFACE_NAMES}


def surface_name(text: str) -> str:
    """A surface name with Source2Viewer's `vrf_unknown_key_<hash>` put back to the game's name, where it is known."""
    return UNKNOWN.sub(lambda m: _BY_HASH.get(int(m.group(1)), m.group(0)), text)


def surface_of(node: str, extras: dict | None = None) -> str | None:
    """
    The surface a physics group is made of, in lower case; `passbullets:<surface>`
    for one bullets pass through; None for clip brushes and the sky. The
    node's extras (Source2Viewer's `SurfaceProperty`, `InteractAs`) are used
    where there are any, else its name.
    """
    node = node.lower()
    extras = extras or {}
    interact = [str(i).lower() for i in extras.get("InteractAs") or []]
    if "clip" in node or "sky" in node or any("clip" in i or i == "sky" for i in interact):
        return None
    passes = PASS_BULLETS in interact or PASS_BULLETS in node
    named = str(extras.get("SurfaceProperty") or "").lower()
    if named and named != "default":
        surface = named
    elif passes:
        surface = re.sub(r"^.*passbullets_?", "", node)
    else:
        surface = re.sub(r"^physics(_group)?_?", "", node)
    surface = surface_name(surface or "world")
    return f"{PASS_BULLETS}:{surface}" if passes else surface


def parts_from(meshes: list[tuple]) -> list[tuple[str, np.ndarray, np.ndarray]]:
    """
    Ground and structure parts by surface, in the viewer's frame, from
    (node name, positions, triangles) or (node name, extras, positions,
    triangles).
    """
    grouped: dict[str, list[tuple[np.ndarray, np.ndarray]]] = {}
    for mesh in meshes:
        node, extras, gl, triangles = mesh if len(mesh) == 4 else (mesh[0], None, mesh[1], mesh[2])
        surface = surface_of(node, extras)
        if surface is None or not len(triangles):
            continue
        game = to_game(gl)
        a, b, c = (game[triangles[:, k]] for k in range(3))
        normal = np.cross(b - a, c - a)
        length = np.linalg.norm(normal, axis=1)
        up = np.divide(normal[:, 2], length, out=np.zeros(len(length)), where=length > 0)
        for kind, keep in (("ground", up >= GROUND), ("structure", up < GROUND)):
            if keep.any():
                grouped.setdefault(f"{kind}:{surface}", []).append((to_viewer(game), triangles[keep]))
    parts = []
    for name, pieces in sorted(grouped.items()):
        offset, points, tris = 0, [], []
        for p, t in pieces:
            points.append(p)
            tris.append(t + offset)
            offset += len(p)
        parts.append((name, np.concatenate(points), np.concatenate(tris)))
    return parts


def _collision(tool: Path, vpk: Path, tmp: Path) -> list[tuple[str, np.ndarray, np.ndarray]]:
    stem = vpk.stem
    run = subprocess.run(
        [str(tool), "-i", str(vpk), "-d", "-f", f"maps/{stem}/world_physics.vmdl_c", "--gltf_export_format", "glb", "-o", str(tmp)],
        capture_output=True,
        text=True,
    )
    # It writes the model (empty: the world has no render mesh of its own)
    # and its physics beside it; the physics is the big one.
    found = sorted(Path(tmp).rglob("*.glb"), key=lambda f: f.stat().st_size, reverse=True)
    if run.returncode != 0 or not found:
        raise RuntimeError(f"Source2Viewer did not export {stem}'s collision mesh:\n{run.stdout[-800:]}{run.stderr[-800:]}")
    doc, blob = glb.read(found[0])
    return parts_from(glb.meshes(doc, blob, extras=True))


def gameinfo(vpk: Path) -> Path | None:
    """The install's `game/csgo/gameinfo.gi` beside a map's .vpk, for the shared materials in `pak01`."""
    for folder in vpk.parents:
        if (folder / "gameinfo.gi").exists():
            return folder / "gameinfo.gi"
    return None


#: The level's look: what `map` writes since 1.8.0 (the world as the game draws it, in its textures); 3 since
#: 1.9.0 (normal and metal/roughness maps).
LEVEL_FORMAT = 3
#: The 3D skybox's nodes and the sky: drawn far away and small in the game, not part of the playable map.
SKY_NODE = re.compile(r"skybox|sky_|_sky\b|3dsky", re.I)


def _world(tool: Path, vpk: Path, tmp: Path):
    """The map's world as the game draws it, by Source2Viewer with its materials and textures."""
    stem = vpk.stem
    args = [str(tool), "-i", str(vpk), "-d", "-f", f"maps/{stem}/world.vwrld_c", "--gltf_export_format", "glb",
            "--gltf_export_materials", "-o", str(tmp)]
    gi = gameinfo(vpk)
    if gi is not None:
        args[3:3] = ["--game", str(gi)]
    run = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    found = [f for f in Path(tmp).rglob("world.glb")]
    if run.returncode != 0 or not found:
        raise RuntimeError(f"Source2Viewer did not export {stem}'s world:\n{run.stdout[-800:]}{run.stderr[-800:]}")
    return found[0]


def export_map(name: str, out: str | Path, game: str | None = None, source2viewer: str | None = None,
               textures: bool = True, lod_steps: bool = True) -> str:
    """
    The map as a level: the world as the game draws it, in its textures
    (scene 0, what the viewer draws), and the collision mesh by surface in a
    second scene named `collision` (what the wallbang trace reads). Without
    `textures`, the collision mesh alone, as before 1.8.0. With `lod_steps`
    the drawn structures are then cut into cells with simplified shapes for
    the distance (3DHeat-GameFiles lod-steps): 3DHeat's Level detail gets
    steps, Full stays the map as written.
    """
    from . import s2tex

    vpk = find_vpk(name, game)
    tool = find_source2viewer(source2viewer)
    stem = vpk.stem
    with tempfile.TemporaryDirectory() as tmp:
        parts = _collision(tool, vpk, Path(tmp) / "physics")
        if not parts:
            raise RuntimeError(f"{stem}'s collision mesh has nothing but clip brushes")
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        if not textures:
            glb.write(out, parts)
            triangles = sum(len(t) for _, _, t in parts)
            ground = sum(len(t) for n, _, t in parts if n.startswith("ground:"))
            passing = sum(len(t) for n, _, t in parts if f":{PASS_BULLETS}:" in n)
            return f"{out}: {stem}, {triangles:,} triangles ({ground:,} ground, {passing:,} bullets pass) in {len(parts)} parts"
        world = _world(tool, vpk, Path(tmp) / "world")
        doc, blob = glb.read(world)
        # Masks and second-layer maps the glTF export leaves out, straight from the packages.
        gi = gameinfo(vpk)
        have = {p.stem.lower() for p in (Path(tmp) / "world").rglob("*.png")}
        s2tex.fetch(tool, [vpk] + ([gi.parent / "pak01_dir.vpk"] if gi is not None else []),
                    s2tex.wanted_textures([doc]), have, Path(tmp) / "world" / "more")
        images = s2tex.Images(Path(tmp) / "world", s2tex.LEVEL_SIDE, s2tex.LEVEL_SURFACE_SIDE)
        stats: dict = {}
        pieces, looks = s2tex.world_parts(doc, blob, images, GROUND, skip_node=SKY_NODE.search, stats=stats)
        del doc, blob
        pieces = s2tex.thin(pieces, looks, stats=stats)
        w = s2tex.Writer("heat3d_cs2")
        drawn = textured = 0
        for (cls, key), piece in sorted(pieces.items()):
            pos, tris, uv, col = piece.arrays()
            look = looks[key]
            mat = w.material(look, images)
            w.part(f"{cls}:{look.name}", to_viewer(to_game(pos.astype(np.float64))), tris,
                   uv if look.image is not None else None, col, mat)
            drawn += len(tris)
            textured += len(tris) if look.image is not None else 0
        for pname, p, t in parts:
            w.flat_part(pname, p, t, scene=1)
        w.scenes[0]["name"] = "level"
        w.scenes[1]["name"] = "collision"
        w.write(out, extras={"heat3dLevelFormat": LEVEL_FORMAT})
    steps = ""
    if lod_steps:
        from heat3d_gamefiles.lodcells import add_lod_steps

        st = add_lod_steps(out)
        steps = f", detail steps: {st['skipped']}" if st.get("skipped") else f", {st['cells']} cells with {len(st['steps'])} detail steps"
    size = sum(len(b) for b, _ in images.blobs)
    failed = f", {len(images.failed)} textures not decoded" if images.failed else ""
    return (f"{out}: {stem}, {drawn:,} triangles drawn ({textured:,} textured, {len(images.blobs)} images, "
            f"{size / 1e6:.1f} MB), {sum(len(t) for _, _, t in parts):,} collision triangles{failed}{steps}")

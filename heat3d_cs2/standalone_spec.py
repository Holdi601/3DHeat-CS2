"""
The standalone app's description of this tool (app/spec.py): the CS2 install
it reads, the checks before a map can be exported, the install's maps (new ones
after a game update are found by app/manifest.py), and the demo conversion, the
catalogue and the model pack as tasks. `python -m heat3d_cs2.standalone_spec`
runs the app from a checkout; the release executables run the same.
"""

from __future__ import annotations

import struct
from pathlib import Path

from . import __version__
from .app import paths
from .app.spec import Check, GameSpec, Input, MapSource, Replays, Spec, Task, game_folders

#: The install's folder name in a Steam library.
STEAM_FOLDER = "Counter-Strike Global Offensive"
#: Map name prefixes of the game's modes (defuse, hostage, arms race, ...); the rest are menus and previews.
MAP_PREFIXES = ("de_", "cs_", "ar_", "gd_", "dz_")


def tool(argv: list[str] | None = None) -> int:
    """The tool's own command line (`python -m heat3d_cs2`), runnable from the frozen program too."""
    import multiprocessing

    # `demos` converts matches in worker processes; a frozen program starts them through itself.
    multiprocessing.freeze_support()
    from .cli import main

    return main(argv)


def _as_root(p: Path) -> Path | None:
    """The install's top folder from it, its `game` or its `game/csgo` folder."""
    for r in (p, p.parent, p.parent.parent):
        if (r / "game" / "csgo" / "pak01_dir.vpk").is_file():
            return r
    return None


def _find(given: str | None) -> Path | None:
    if given:
        return _as_root(Path(given).expanduser())
    from .mapexport import steam_libraries

    candidates = [*paths.steam_game_dirs(STEAM_FOLDER),
                  *(lib / "steamapps" / "common" / STEAM_FOLDER for lib in steam_libraries())]
    for c in candidates:
        root = _as_root(c)
        if root is not None:
            return root
    return None


#: Map groups' members that are no level to play: the lobby's map vote, the training course.
NOT_PLAYED = ("lobby_", "training")


def played_maps(csgo: Path) -> dict[str, str]:
    """
    The maps the game's own map groups list (`gamemodes.txt`: every mode's map pool, online and
    offline), with their English names. A mode with a map of its own name (Rush's `rush_001`) is
    found here, not by its prefix. Empty when the package cannot be read.
    """
    from .gear import localisation, parse_kv
    from .vpk import Vpk

    try:
        vpk = Vpk(csgo / "pak01_dir.vpk")
        modes = parse_kv(vpk.read("gamemodes.txt").decode("utf-8-sig", "replace"))
        try:
            loc = localisation(vpk)
        except KeyError:
            loc = {}
    except (OSError, KeyError, ValueError, struct.error):
        return {}
    g = next((v for v in modes.values() if isinstance(v, dict)), {})
    names: dict[str, str] = {}
    for group in (g.get("mapgroups") or {}).values():
        for m in (group.get("maps") or {}) if isinstance(group, dict) else ():
            if not m.lower().startswith(NOT_PLAYED):
                names[m.lower()] = ""
    for m, d in (g.get("maps") or {}).items():
        if m.lower() in names and isinstance(d, dict):
            names[m.lower()] = loc.get(str(d.get("nameID", "")).lstrip("#").lower(), "")
    return names


def _maps(game: Path) -> list[MapSource]:
    csgo = game / "game" / "csgo"
    played = played_maps(csgo)
    out = []
    for p in sorted((csgo / "maps").glob("*.vpk")):
        stem = p.stem.lower()
        if stem.endswith(("_vanity", "_preview")) or not (stem.startswith(MAP_PREFIXES) or stem in played):
            continue
        # The English name for the search ("Dust II"), the file's name as the id.
        out.append(MapSource(p.stem, p.stem, [p], note=played.get(stem, "")))
    return out


def _extract(game: Path, m: MapSource, out: Path, log) -> list[Path]:
    from . import cli

    out.mkdir(parents=True, exist_ok=True)
    level = out / f"{m.id}.glb"
    code = cli.main(["map", m.id, "-o", str(level), "--game", str(game)])
    if code != 0 or not level.is_file():
        raise RuntimeError(f"heat3d_cs2 map {m.id} exited {code}")
    # Bomb sites, buy zones and spawns beside it; a map without any is not an error.
    try:
        cli.main(["layouts", m.id, "-o", str(out), "--game", str(game)])
    except Exception as e:
        log(f"{m.id}: no layouts ({type(e).__name__}: {e})")
    return [p for p in (level, out / f"{m.id}.layouts.json") if p.is_file()]


#: The other content an install gives: (id, title, kind). Both are made from the game's package.
CONTENT = (("catalog", "Weapons, grenades, kit and agents catalogue", "catalog"),
           ("models", "Agents' and weapons' models (local model pack)", "models"))


def _contents(game: Path) -> list[MapSource]:
    pak = game / "game" / "csgo" / "pak01_dir.vpk"
    return [MapSource(cid, title, [pak], kind=kind) for cid, title, kind in CONTENT]


def _pack_folder(out: Path) -> Path:
    """The model pack's folder beside the catalogue's (`<levels>/model-packs/cs2` for `<levels>/cs2`)."""
    return out.parent / "model-packs" / "cs2"


def _existing(out: Path, m: MapSource) -> list[Path]:
    """What a map or content entry extracted before there were manifests left behind."""
    kind = m.kind
    if kind == "catalog":
        return [out / "catalog.json"]
    if kind == "models":
        return [_pack_folder(out) / "model-pack.json"]
    return [out / f"{m.id}.glb"]


def _extract_content(game: Path, m: MapSource, out: Path, log) -> list[Path]:
    import json

    from .gear import run_catalog, run_models

    csgo = str(game / "game" / "csgo")
    if m.id == "catalog":
        out.mkdir(parents=True, exist_ok=True)
        if run_catalog(csgo, str(out), None) != 0:
            raise RuntimeError("heat3d_cs2 catalog failed")
        return [out / "catalog.json"]
    if m.id == "models":
        pack = _pack_folder(out)
        if run_models(csgo, str(pack), None, None, False) != 0:
            raise RuntimeError("heat3d_cs2 models: no model written")
        index = pack / "model-pack.json"
        units = json.loads(index.read_text(encoding="utf-8")).get("units", {})
        return [index, *(pack / u["file"] for u in units.values() if (pack / u.get("file", "")).is_file())]
    raise ValueError(f"no such content: {m.id}")


def _catalog_items(game: Path) -> dict[str, list[str]]:
    """The weapons (guns, knives, grenades, kit, Zeus) and agents the install holds, by the catalogue's kinds."""
    from .gear import install_items

    return install_items(game / "game" / "csgo")


def _build(game: Path) -> str | None:
    from .gear import game_build

    b = game_build(game / "game" / "csgo")
    return None if b == "unknown" else b


#: The oldest Source2Viewer that reads every map of the current game (de_cbble since 2026-11-24 needs 21.1).
MIN_SOURCE2VIEWER = (21, 1)


def _s2v_version(tool: Path) -> tuple[int, ...] | None:
    """Source2Viewer-CLI's version (`--version` prints "Version: 21.1.7798+..."), or None when it does not say."""
    import re
    import subprocess

    try:
        run = subprocess.run([str(tool), "--version"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"Version:\s*(\d+)\.(\d+)", run.stdout or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def _checks(found: dict, levels: Path) -> list[Check]:
    from .mapexport import SOURCE2VIEWER_URL, find_source2viewer

    try:
        s2v, ok = str(find_source2viewer()), True
        old = _s2v_version(Path(s2v))
        if old is not None and old < MIN_SOURCE2VIEWER:
            # Still usable: most maps export; the ones the game rebuilt since do not.
            s2v += (f" (version {'.'.join(map(str, old))}: maps the game rebuilt since November 2026, such as "
                    f"de_cbble, need {'.'.join(map(str, MIN_SOURCE2VIEWER))} or newer from {SOURCE2VIEWER_URL})")
    except FileNotFoundError:
        s2v, ok = (f"not found; maps, the catalogue and the model pack need it (demos do not). Download its "
                   f"command-line build for this system from {SOURCE2VIEWER_URL}, then put it on PATH or set "
                   "HEAT3D_SOURCE2VIEWER to it."), False
    return [Check("source2viewer", "Source2Viewer-CLI (reads the maps of your own CS2 install)", ok, s2v)]


def _game_args() -> list[str]:
    game = game_folders(SPEC).get("cs2")
    return ["--game", str(game)] if game else []


def _replays(levels: Path) -> str:
    """Where the game puts the matches downloaded in it: `game/csgo/replays` in the install."""
    game = game_folders(SPEC).get("cs2")
    folder = game / "game" / "csgo" / "replays" if game else None
    return str(folder) if folder and folder.is_dir() else ""

def _replay_info(path: Path) -> dict:
    """`info <replay> --json`: the header only (replay_info.py)."""
    from .replay_info import info

    return info(path)


SPEC = Spec(
    id="heat3d-cs2",
    name="3DHeat CS2",
    repo="Holdi601/3DHeat-CS2",
    version=__version__,
    tools={"heat3d_cs2": "heat3d_cs2.standalone_spec:tool"},
    default_tool="heat3d_cs2",
    description="Counter-Strike 2 demos and maps for the 3DHeat viewer",
    module="heat3d_cs2.standalone_spec",
    games=[GameSpec(
        key="cs2", label="Counter-Strike 2", find=_find, subdir="cs2", build=_build,
        maps=_maps, extract=_extract,
        existing_outputs=_existing,
        # 1.3.0: what bullets pass (fences, grates) is its own part, for the wallbang trace.
        # 1.8.0: the map as the game draws it, in its textures; the collision mesh in its own scene.
        # 1.9.0: normal and metal/roughness maps on maps and models.
        output_version="1.9.0",
        platforms=("windows-x64", "linux-x64"),
        # The catalogue and the model pack as content: a game update that brings a weapon or an agent shows.
        contents=_contents, extract_content=_extract_content, catalog_items=_catalog_items,
    )],
    checks=_checks,
    tasks=[
        Task(
            "demos", "Convert demos",
            [Input("src", "Folder with .dem demos", "folder", default=_replays),
             Input("out", "Where the matches go", "folder", default=lambda levels: str(paths.data_dir() / "matches" / "cs2"))],
            lambda v, levels: ["heat3d_cs2", "demos", v["src"], "-o", v["out"]],
            help="each match becomes one .3dheat file the viewer opens",
        ),
        Task(
            "catalog", "Weapons, items and agents catalogue", [],
            lambda v, levels: ["heat3d_cs2", "catalog", *_game_args()],
            help="catalog.json in the levels folder's cs2 folder, from your install",
        ),
        Task(
            "models", "Agents' and weapons' models (local model pack)", [],
            lambda v, levels: ["heat3d_cs2", "models", *_game_args()],
            help="a model pack in the levels folder, from your install; it stays on this machine",
        ),
    ],
    min_free_gb=2.0,
    replays=Replays("cs2", (".dem",), lambda r, out: ["heat3d_cs2", "demos", str(r), "-o", str(out)], info=_replay_info),
    notice="Not affiliated with or endorsed by Valve Corporation.",
)

if __name__ == "__main__":
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import heat3d_update

    from .app.entry import main

    raise SystemExit(main(SPEC, apply_source=heat3d_update.apply))

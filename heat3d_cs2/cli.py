"""
Command line.

    python -m heat3d_cs2 demos <demo files or folders> -o <folder> [--every 8] [--jobs N] [--no-bulk] [--loose] [--levels <folder>]
    python -m heat3d_cs2 view <demo files or folders> -o <folder> [--jobs N] [--levels <folder>]
    python -m heat3d_cs2 map <map name | path to its .vpk> -o <map>.glb
    python -m heat3d_cs2 scoreboard <match.3dheat | match.json>

`demos` groups a match's parts by name (`...-p1.dem`, `...-p2.dem` are one
match) and writes `<map>/<match>.parquet` and `<map>/<match>.match.json` for
each, with the sidecars beside them (`<match>.events|props|strings|packets|view.parquet`),
skipping what is already written unless `--force`. Each match is then packed
into one file, `<map>/<match>.3dheat` (container.py); `--loose` keeps the
separate files instead. `view` writes only the `view` sidecar (view.py: every
tick's view and line of sight) beside matches written before 1.5.0.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path

from . import heat3d_check
from .match_name import find_in, ids, is_held, map_name, other_teams, settle, stem_of

PART = re.compile(r"[-_]p(\d+)$", re.IGNORECASE)


def matches_in(paths: list[str]) -> dict[str, list[Path]]:
    """Match name -> its demo files, from files and folders (recursively)."""
    files: list[Path] = []
    for p in map(Path, paths):
        if p.is_dir():
            # `.dem` in any case, as for a file given by name.
            files += sorted(f for f in p.rglob("*") if f.suffix.lower() == ".dem" and f.is_file())
        elif p.suffix.lower() == ".dem":
            files.append(p)
    out: dict[str, list[Path]] = {}
    for f in files:
        out.setdefault(PART.sub("", f.stem), []).append(f)
    return out


def _version() -> str | None:
    """The tool's version: the package's own (a release executable has no VERSION file beside it)."""
    from . import __version__

    return __version__


def convert(name: str, files: list[Path], folder: Path, every: int, bulk: bool = True, container: bool = True,
            levels: str | None = None) -> str:
    from .demo import read_part
    from .match import build_match, chains
    from .output import write

    lines = []
    # Files named as one match can be two: each chain of parts is its own.
    raws_all = [read_part(f, every) for f in files]
    groups = chains(raws_all)
    if not groups:
        return f"{name}: no round in {len(files)} file(s) - nothing written"
    used = {id(r) for g in groups for r in g}
    alone = [Path(r.path).name for r in raws_all if id(r) not in used]
    if alone:
        # A file with no round of any match in it (a pause, warmup) is in no match, nor its sidecars.
        lines.append(f"{name}: no round in {', '.join(alone)} - not written")
    for k, raws in enumerate(groups):
        label = name if k == 0 else f"{name}-{chr(ord('a') + k)}"
        match = build_match(raws, label, levels)
        if not match.rounds:
            lines.append(f"{label}: no complete round in {len(raws)} file(s) - nothing written")
            continue
        # A folder per map: a heatmap is of one map, so loading one folder is loading one map.
        data, doc = write(match, folder / (match.map or "unknown"), bulk=bulk, levels=levels)
        score = " ".join(f"{t} {s}" for t, s in match.rounds[-1].score.items()) if match.rounds else "no rounds"
        cut = f", {len(match.incomplete)} incomplete round(s) left out" if match.incomplete else ""
        late = f", recorded from round {match.rounds[0].number}" if match.rounds and match.rounds[0].number > 1 else ""
        check = json.loads(doc.read_text(encoding="utf-8"))["selfCheck"]["completeness"]
        if container:
            from .container import pack

            data = pack(data, {"game": "cs2", "source": "demo", "converter": {"name": "heat3d_cs2", "version": _version()},
                               "match": match.name, "map": match.map, "mode": None, "started": None})
        # Named by what it is (match_name.py); emptied folders go once every match is written (`_demos`).
        data = settle(data, folder, "cs2", prune=False)[0]
        gone = [t for t, c in check["types"].items() if c["lost"]]
        lost = f", lost {check['lost']:,} ({', '.join(gone)})" if check["lost"] else ", lost 0"
        lines.append(f"{label}: {match.map}, {len(match.rounds)} rounds ({score}), {len(match.rows):,} rows{cut}{late}{lost}"
                     f" -> {data}")
        said = io.StringIO()  # with the match's line: matches are converted several at a time
        heat3d_check.report(data, said)
        lines.append(said.getvalue().rstrip())
    return "\n".join(lines)


def written(folder: Path) -> set[str]:
    """
    The ids (match_name.py) of the matches already written under `folder`: a
    table with its summary beside it. A run stopped between the two left the
    match unfinished.
    """
    if not folder.exists():
        return set()
    names = {p.stem for p in folder.rglob("*.parquet") if p.with_name(p.stem + ".match.json").is_file()}
    # A container is written whole or not at all.
    names |= {p.stem for p in folder.rglob("*.3dheat")}
    return {i for n in names for i in ids("cs2", n)}


def _demos(args) -> int:
    folder = Path(args.out)
    done = written(folder)
    found = matches_in(args.paths)
    todo = {n: f for n, f in found.items() if args.force or not is_held("cs2", n, done)}
    for n, there in other_teams(folder, "cs2", [n for n in found if n not in todo]):
        print(f"{n}: skipped, but the file of that id has other teams: {there} (another match? --force converts it)", file=sys.stderr)
    if args.map:
        todo = {n: f for n, f in todo.items() if args.map.lower() in n.lower()}
    if not todo:
        print("nothing to do: no demos found, or every match already written (--force redoes them)")
        return 0
    jobs = max(1, min(args.jobs or max(1, (os.cpu_count() or 2) // 2), len(todo)))
    print(f"{len(todo)} match(es), {jobs} at a time")
    failed = each(convert, todo, jobs, folder, args.every, not args.no_bulk, not args.loose, args.levels)
    for d in [p for p in folder.iterdir() if p.is_dir()] if folder.is_dir() else []:
        try:
            d.rmdir()  # only an empty one goes
        except OSError:
            pass
    return 1 if failed else 0


#: What a match whose converter process died is told as (the system ended it: mostly out of memory).
DIED = "its converter process was ended from outside (out of memory?)"


def worked(fn, name: str, files: list[Path], *rest) -> str:
    """
    `fn` in a worker process, its failure as a plain error with the reason. The demo parser's own exceptions (and its
    panics) cannot be sent back to the program that waits, which then said "Can't pickle ..." instead of the reason.
    """
    try:
        return fn(name, files, *rest)
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as e:  # noqa: BLE001 - a parser panic is no Exception
        said = str(e).strip() or type(e).__name__
        if type(e).__module__ in ("DemoParser", "pyo3_runtime"):
            said = (f"{', '.join(Path(f).name for f in files)} could not be read: no whole Counter-Strike 2 demo (cut off, "
                    f"damaged, or from a newer version of the game); the reader said: {said}")
        elif not isinstance(e, (RuntimeError, ValueError)):
            said = f"{type(e).__name__}: {said}"
    raise RuntimeError(said)


def each(fn, todo: dict, jobs: int, *rest) -> int:
    """
    `fn(name, files, *rest)` for every match, `jobs` at a time, each result
    printed; returns how many failed. A match that fails, or whose process
    dies (the system ends it when it runs out of memory, which breaks the
    whole pool), is reported and the others go on: after a broken pool each
    match it took down is run again alone, so only the one that dies alone
    fails.
    """
    failed = 0

    def run(items: dict, n: int) -> dict:
        nonlocal failed
        broken: dict = {}
        with ProcessPoolExecutor(n) as pool:
            futures = {}
            for name, files in items.items():
                try:
                    futures[pool.submit(worked, fn, name, files, *rest)] = (name, files)
                except BrokenProcessPool:
                    broken[name] = files
            for done in as_completed(futures):
                name, files = futures[done]
                try:
                    print(done.result(), flush=True)
                except BrokenProcessPool:
                    broken[name] = files
                except Exception as e:  # one bad demo does not stop the rest
                    failed += 1
                    print(f"{name}: failed - {e}", flush=True)
        return broken

    broken = run(todo, jobs)
    if len(todo) == 1:
        alone = broken
    else:
        alone = {}
        for name, files in broken.items():
            alone.update(run({name: files}, 1))
    for name in alone:
        failed += 1
        print(f"{name}: failed - {DIED}", flush=True)
    return failed


def view_only(name: str, files: list[Path], folder: Path, levels: str | None = None) -> str:
    """The `view` sidecar of a match alone, beside a table (or container) already written (`view`)."""
    from .demo import read_part
    from .match import build_match, chains
    from .view import write_view

    lines = []
    for k, raws in enumerate(chains([read_part(f, 8) for f in files])):
        label = name if k == 0 else f"{name}-{chr(ord('a') + k)}"
        match = build_match(raws, label, levels)
        if not match.rounds:
            lines.append(f"{label}: no complete round - nothing written")
            continue
        there = find_in(folder, "cs2", label)
        out, stem = (there[0].parent, stem_of(there[0].name)) if there else (folder / map_name("cs2", match.map), label)
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"{stem}.view.parquet"
        rows = write_view(match, path, levels)
        lines.append(f"{label}: {match.map}, {rows:,} view rows -> {path}")
    return "\n".join(lines)


def _view(args) -> int:
    folder = Path(args.out)
    have = {i for p in folder.rglob("*.view.parquet") for i in ids("cs2", stem_of(p.name))} if folder.exists() else set()
    todo = {n: f for n, f in matches_in(args.paths).items() if args.force or not is_held("cs2", n, have)}
    if args.map:
        todo = {n: f for n, f in todo.items() if args.map.lower() in n.lower()}
    if not todo:
        print("nothing to do: no demos found, or every match has its view sidecar already (--force redoes them)")
        return 0
    jobs = max(1, min(args.jobs or max(1, (os.cpu_count() or 2) // 4), len(todo)))
    print(f"{len(todo)} match(es), {jobs} at a time")
    failed = each(view_only, todo, jobs, folder, args.levels)
    return 1 if failed else 0


def _map(args) -> int:
    from .mapexport import export_map

    out = export_map(args.name, args.out, game=args.game, source2viewer=args.source2viewer,
                     textures=not args.collision_only, lod_steps=not args.no_lod_steps)
    print(out)
    return 0


def _layouts(args) -> int:
    from .layouts import build_layouts, write_layouts
    from .mapexport import find_vpk

    out = Path(args.out)
    names = list(args.names)
    if names == ["all"]:
        # Every map that has a level in the output folder already.
        names = sorted(p.stem for p in out.glob("*.glb"))
    failed = 0
    for name in names:
        try:
            find_vpk(name, args.game)
            doc = build_layouts(name, game=args.game, source2viewer=args.source2viewer, version=_version() or "")
        except (FileNotFoundError, RuntimeError) as exc:
            print(f"{name}: {exc}", file=sys.stderr)
            failed += 1
            continue
        target = out if out.suffix.lower() == ".json" and len(names) == 1 else out / f"{doc['level']}.layouts.json"
        write_layouts(doc, target)
        counts = ", ".join(f"{l['id']} {len(l['objectives'])} objectives {len(l['spawns'])} spawns" for l in doc["layouts"])
        print(f"{target}: {counts}")
    return 1 if names and failed == len(names) else 0


def _movemap(args) -> int:
    from . import movemap
    from .app import paths

    levels = Path(args.levels) if args.levels else Path(paths.levels_dir()) / "cs2"
    out = Path(args.out) if args.out else levels
    names = list(args.names)
    if names == ["all"]:
        names = sorted(p.stem for p in levels.glob("*.glb"))
    if args.check:
        bad = 0
        for name in names:
            f = Path(name) if name.endswith(".movemap.bin") else out / f"{name}.movemap.bin"
            head, g, obs = movemap.read(f)
            if obs is None:
                print(f"{f.name}: no demo times in it", file=sys.stderr)
                continue
            acc = movemap.accuracy(head, g, obs)
            print(json.dumps({"map": head["level"], **acc}))
            worst = max(acc.get(k, {}).get("under90", 0) for k in ("spawnT", "spawnCT", "transits"))
            bad += worst > movemap.CHECK_UNDER90
        return 1 if bad else 0
    failed = 0
    for name in names:
        print(f"{name}:")
        tables = movemap._tables(Path(args.demos), name) if args.demos else []
        try:
            movemap.build(name, out / f"{name}.movemap.bin", levels / f"{name}.glb", tables, args.source, game=args.game,
                          source2viewer=args.source2viewer, layouts=levels / f"{name}.layouts.json")
        except (FileNotFoundError, RuntimeError, ValueError) as exc:
            print(f"{name}: {exc}", file=sys.stderr)
            failed += 1
    return 1 if names and failed == len(names) else 0


def _catalog(args) -> int:
    from .gear import run_catalog

    return run_catalog(args.game, args.out, args.source2viewer, args.vdata)


def _models(args) -> int:
    from .gear import run_models

    return run_models(args.game, args.out, args.source2viewer, args.only, args.force)


def _scoreboard(args) -> int:
    from .stats import scoreboard_text

    print(scoreboard_text(read_match_document(Path(args.match))))
    return 0


def read_match_document(path: Path) -> dict:
    """The match document of a `.3dheat` container, or of a loose `<match>.match.json`."""
    if path.suffix.lower() == ".3dheat":
        import zipfile

        with zipfile.ZipFile(path) as z:
            roles = json.loads(z.read("manifest.json")).get("roles", {}) if "manifest.json" in z.namelist() else {}
            names = [roles["match"]] if roles.get("match") else [n for n in z.namelist() if n.endswith(".match.json")]
            if not names:
                raise ValueError(f"{path}: no .match.json inside")
            return json.loads(z.read(names[0]).decode("utf-8"))
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="heat3d_cs2", description="CS2 demos and maps for the 3DHeat viewer")
    sub = parser.add_subparsers(dest="verb", required=True)
    d = sub.add_parser("demos", help="demos -> one heatmap table and one match document per match")
    d.add_argument("paths", nargs="+", help="demo files or folders")
    d.add_argument("-o", "--out", required=True, help="folder to write into")
    d.add_argument("--every", type=int, default=8, help="sample players every N ticks (64 a second; default 8: 8 a second)")
    d.add_argument("--jobs", type=int, default=0, help="matches converted at once (default: half the cores)")
    d.add_argument("--map", help="only matches whose file name contains this text")
    d.add_argument("--force", action="store_true", help="rewrite matches already written")
    d.add_argument("--no-bulk", action="store_true",
                   help="leave the entity stream, the players' commands and the animation (over half a demo's size) "
                        "out of the packets sidecar; the self-check counts them lost")
    d.add_argument("--container", action="store_true", help="pack each match into one .3dheat file (the default)")
    d.add_argument("--loose", action="store_true",
                   help="keep each match as separate files (table, match.json, sidecars), not one .3dheat container")
    d.add_argument("--levels", help="the levels folder with the maps' .glb (`map`), for tracing what the hits went through "
                                    "(default HEAT3D_LEVELS, else the 3DHeat levels folder; without a map's .glb its hits are "
                                    "not traced, and whether one went through something is told by its damage alone)")
    d.set_defaults(run=_demos)
    w = sub.add_parser("view", help="demos -> only the `view` sidecar (every tick's view and line of sight), beside "
                                    "matches already written")
    w.add_argument("paths", nargs="+", help="demo files or folders")
    w.add_argument("-o", "--out", required=True, help="the folder the matches were written into (by `demos`)")
    w.add_argument("--jobs", type=int, default=0, help="matches read at once (default: a quarter of the cores)")
    w.add_argument("--map", help="only matches whose file name contains this text")
    w.add_argument("--force", action="store_true", help="rewrite view sidecars already written")
    w.add_argument("--levels", help="the levels folder with the maps' .glb (as for `demos`); without a match's map, the "
                                    "line-of-sight columns stay empty")
    w.set_defaults(run=_view)
    m = sub.add_parser("map", help="a map as the game draws it, in its textures (its collision mesh beside, for the "
                                   "wallbang trace) -> .glb in the demos' frame")
    m.add_argument("name", help="the map's name (like de_x) or the path to its .vpk")
    m.add_argument("-o", "--out", required=True, help=".glb to write")
    m.add_argument("--game", help="the CS2 install folder, when Steam does not know it")
    m.add_argument("--source2viewer", help="Source2Viewer-CLI executable, when it is not on PATH")
    m.add_argument("--collision-only", action="store_true",
                   help="only the collision mesh, untextured (the level as tools before 1.8.0 wrote it; small and quick)")
    m.add_argument("--no-lod-steps", action="store_true",
                   help="keep the drawn map as one mesh (default: its structures in cells with simplified shapes for the "
                        "distance, so 3DHeat's Level detail has steps; Full stays the map as written)")
    m.set_defaults(run=_map)
    y = sub.add_parser("layouts", help="a map's bomb sites, buy zones, hostage spots and spawns -> <map>.layouts.json")
    y.add_argument("names", nargs="+", help="maps by name (like de_x) or .vpk path; `all` for every map with a .glb in the output folder")
    y.add_argument("-o", "--out", required=True, help="the folder to write into (beside the maps' .glb), or a .json for one map")
    y.add_argument("--game", help="the CS2 install folder, when Steam does not know it")
    y.add_argument("--source2viewer", help="Source2Viewer-CLI executable, when it is not on PATH")
    y.set_defaults(run=_layouts)
    v = sub.add_parser("movemap", help="how fast players get anywhere on a map: its walkable graph (the map's collision and "
                                       "player clips) and the times your demo tables show -> <map>.movemap.bin")
    v.add_argument("names", nargs="+", help="maps by name (like de_x); `all` for every map with a .glb in the levels folder")
    v.add_argument("--levels", help="the folder with the maps' .glb and .layouts.json (default <HEAT3D_LEVELS>/cs2)")
    v.add_argument("--demos", help="a folder of demo tables (`demos` output; a map's tables are found by name) for the times "
                                   "players took; without it, the graph alone")
    v.add_argument("--source", default="public", choices=["pro", "public"],
                   help="what the demos are, shown beside every time: pro matches or public games (default public)")
    v.add_argument("-o", "--out", help="the folder to write into (default: the levels folder)")
    v.add_argument("--game", help="the CS2 install folder, when Steam does not know it (for the player clips)")
    v.add_argument("--source2viewer", help="Source2Viewer-CLI executable, when it is not on PATH")
    v.add_argument("--check", action="store_true",
                   help="print how close the graph comes to the demos' fastest times for maps already written; exit 1 when "
                        "players beat it by more than 10 %% in more than 10 %% of spots or place pairs")
    v.set_defaults(run=_movemap)
    c = sub.add_parser("catalog", help="every weapon, item and agent of your CS2 install -> catalog.json")
    c.add_argument("-o", "--out", help="the folder to write into (default <HEAT3D_LEVELS>/cs2)")
    c.add_argument("--game", help="the CS2 install folder, when Steam does not know it")
    c.add_argument("--source2viewer", help="Source2Viewer-CLI executable, when it is not on PATH")
    c.add_argument("--vdata", help="a decompiled scripts/weapons.vdata, when Source2Viewer cannot read this game build's")
    c.set_defaults(run=_catalog)
    k = sub.add_parser("models", help="the agents' and weapons' models of your CS2 install -> a local model pack")
    k.add_argument("-o", "--out", help="the pack folder (default <HEAT3D_LEVELS>/model-packs/cs2)")
    k.add_argument("--game", help="the CS2 install folder, when Steam does not know it")
    k.add_argument("--source2viewer", help="Source2Viewer-CLI executable, when it is not on PATH")
    k.add_argument("--only", nargs="+", help="only the units whose id contains one of these words")
    k.add_argument("--force", action="store_true", help="rewrite units already written for this game build")
    k.set_defaults(run=_models)
    s = sub.add_parser("scoreboard", help="print a match's scoreboard")
    s.add_argument("match", help="<match>.3dheat, or <match>.match.json from --loose")
    s.set_defaults(run=_scoreboard)
    args = parser.parse_args(argv)
    if getattr(args, "game", None):
        # Source2Viewer runs in a folder of its own: a path relative to this one would name nothing there.
        args.game = os.path.abspath(os.path.expanduser(args.game))
    try:
        return args.run(args)
    except (FileNotFoundError, ValueError, RuntimeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

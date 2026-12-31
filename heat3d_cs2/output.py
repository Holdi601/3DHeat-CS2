"""
What a match is written as: one Parquet table for the heatmap and one JSON
document for the match analysis - and beside them, in sidecars, everything
else the demo holds (`keep.py`).

The table carries its own reading instructions in the Parquet footer, under
the key `heat3d`: which column is the position, the time, the player, the
side, the look direction, and which way round the world is. CS2's world is
right-handed with Z up, so it is drawn with the vertical as Y and the game's
Y negated - otherwise every map comes out mirrored, A site on the wrong side.
A viewer that knows the key needs no form filled in; anything else reads an
ordinary table.

Every row also says which end of the map its side plays (`mapSide`, 1 or 2,
and `mapSideFrom`), by the shared spawn rule (`mapside.py`) round by round:
where the CT and the T players first stand in the round. The CT end of a map
does not move, so CT keeps one `mapSide` over a whole map, and a team
(`team`) changes it with its side at half time.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from . import demo, heat3d_check, mapside
from .match import NUMERIC, ROW_COLUMNS, Match
from .stats import summary

#: How a viewer should read the table. See the module docstring.
HINTS = {
    "version": 1,
    "kind": "cs2-demo",
    "axes": {"up": "z", "flipX": False, "flipY": True, "flipZ": False, "scale": 1},
    # A player is 32 units across: the size a box replay draws one.
    "entity": {"size": 32},
    "columns": {
        "x": "x",
        "y": "y",
        "z": "z",
        "time": "time",
        "timeUnit": "seconds",
        "personId": "player",
        "teamId": "side",
        "sessionId": "roundId",
        "lookMode": "vector",
        "dirX": "dirX",
        "dirY": "dirY",
        "dirZ": "dirZ",
        "extra": ["event", "match", "round", "roundTime", "phase", "weapon", "place", "won", "matchWon", "roundEndReason", "buy", "opening", "team",
                  "other", "damage", "health", "armor", "money", "text", "detail", "hitgroup", "armorDamage",
                  "hitLocalX", "hitLocalY", "hitLocalZ", "hitDirX", "hitDirY", "hitDirZ", "hitMiss", "hitFrom",
                  "wallbang", "wallCount", "wallThickness", "wallSurfaces", "wallGrates", "mapSide", "mapSideFrom"],
    },
}

#: Columns stored as small integers or 32-bit floats; the rest are strings or float64.
INT16 = {"round", "health", "armor", "armorDamage", "penetrated", "ammo", "ammoReserve", "shotsFired", "zoom",
         "moveType", "ping", "killsTotal", "deathsTotal", "assistsTotal", "headshotKillsTotal", "enemiesFlashedTotal",
         "objectiveTotal", "aceRoundsTotal", "threeKillRoundsTotal", "mvps", "score", "state_utility", "earn_round_cs2",
         "wallCount", "wallGrates"}
INT32 = {"money", "equipment", "entity", "damageTotal", "utilityDamageTotal", "aliveTimeTotal", "moneySavedTotal",
         "cashSpent", "cashSpentTotal", "roundStartEquipment", "agentItem"}
FLOAT64 = {"time"}
#: 0/1 flags, stored as int8.
FLAGS = {"wallbang", "headshot", "opening", "traded", "noscope", "attackerBlind", "won", "matchWon", "throughSmoke", "helmet", "defuser",
         "scoped", "walking", "airborne", "buyZone", "bombZone", "defusing", "spotted", "state_helmet", "state_defuser",
         "state_kevlar", "state_scoped", "state_flashed"}


def map_side(rows) -> tuple[np.ndarray, list[str]]:
    """
    `mapSide` and `mapSideFrom` of every row (`mapside.map_sides`), one part a
    round (`roundId`). The spawns are each player's first `position` row of
    the round; a row of no side but of a team (a grenade's flight) gets the
    side its team plays that round, the thrower's.
    """
    c = HINTS["columns"]
    side = rows["side"].fillna("").astype(str).to_numpy(dtype=object)
    team = rows["team"].fillna("").astype(str).to_numpy(dtype=object)
    rid = rows[c["sessionId"]].fillna("").astype(str).to_numpy(dtype=object)
    plays: dict[tuple[str, str], str] = {}
    for r, t, s in zip(rid, team, side):
        if t and s:
            plays.setdefault((r, t), s)
    fill = np.array([s or (plays.get((r, t), "") if t else "") for r, t, s in zip(rid, team, side)], dtype=object)
    east, south = mapside.world_ground(rows[c["x"]].to_numpy(dtype=float), rows[c["y"]].to_numpy(dtype=float),
                                       rows[c["z"]].to_numpy(dtype=float), HINTS["axes"])
    return mapside.map_sides(rid, rows[c["personId"]].fillna("").astype(str).to_numpy(dtype=object), fill, east, south,
                             rows[c["time"]].to_numpy(dtype=float), rows["round"].to_numpy(dtype=float),
                             spawn_rows=(rows["event"] == "position").to_numpy())


def side_check(rows, side: np.ndarray) -> dict:
    """
    The match document's `selfCheck.mapSide`: rows per side, and per round
    which side and team play side 1 and 2, by the round's players' positions
    up to its end (in a halftime break, counted to the round before, the teams
    already stand on their new sides).
    """
    out = {"rows": {str(k): int((side == k).sum()) for k in (1, 2, 0)}, "rounds": []}
    known = (side > 0) & (rows["side"].fillna("").astype(str) != "").to_numpy()
    known &= ((rows["event"] == "position") & (rows["phase"] != "after")).to_numpy()
    sub = pd.DataFrame({"round": rows["round"].to_numpy()[known], "side": rows["side"].astype(str).to_numpy()[known],
                        "team": rows["team"].fillna("").astype(str).to_numpy()[known], "mapSide": side[known]})
    for rnd, g in sub.groupby("round", sort=True):
        entry = {"round": int(rnd)}
        for k in (1, 2):
            h = g[g["mapSide"] == k]
            entry[str(k)] = {"side": "|".join(sorted(set(h["side"]))), "team": "|".join(sorted(set(h["team"]) - {""}))}
        out["rounds"].append(entry)
    return out


def table(match: Match) -> pa.Table:
    rows = match.rows
    arrays = []
    fields = []
    for c in ROW_COLUMNS:
        col = rows[c]
        if c in NUMERIC:
            values = col.to_numpy(dtype=float)
            if c in INT16 or c in INT32:
                kind = pa.int16() if c in INT16 else pa.int32()
                mask = ~np.isfinite(values)
                ints = np.where(mask, 0, values).astype(np.int64)
                arrays.append(pa.array(ints, type=kind, mask=mask))
                fields.append(pa.field(c, kind))
            elif c in FLAGS:
                mask = ~np.isfinite(values)
                arrays.append(pa.array(np.where(mask, 0, values).astype(np.int8), type=pa.int8(), mask=mask))
                fields.append(pa.field(c, pa.int8()))
            else:
                kind = pa.float64() if c in FLOAT64 else pa.float32()
                arrays.append(pa.array(values, type=kind, from_pandas=True))
                fields.append(pa.field(c, kind))
        else:
            arrays.append(pa.array(col.fillna("").astype(str).to_numpy(), type=pa.string()).dictionary_encode())
            fields.append(pa.field(c, pa.dictionary(pa.int32(), pa.string())))
    side, fro = map_side(rows)
    arrays += [pa.array(side, type=pa.int8()), pa.array(np.asarray(fro, dtype=object), type=pa.string()).dictionary_encode()]
    fields += [pa.field(mapside.SIDE, pa.int8()), pa.field(mapside.SIDE_FROM, pa.dictionary(pa.int32(), pa.string()))]
    schema = pa.schema(fields, metadata={"heat3d": json.dumps(HINTS)})
    return pa.Table.from_arrays(arrays, schema=schema)


def write(match: Match, folder: str | Path, bulk: bool = True, levels: str | Path | None = None,
          game: str | None = None, source2viewer: str | None = None) -> tuple[Path, Path]:
    """
    `<match>.parquet` and `<match>.match.json` in `folder`, and beside them
    the sidecars with everything else the demo holds (`keep.py`; `bulk`
    False leaves out the entity stream, the players' commands and the
    animation, which the self-check then counts lost). The document is
    written last: a match with its table and document is a finished one.
    Each shot's inaccuracy and its parts from the install's weapon files
    (`sizes.py`; `game` and `source2viewer` where Steam or PATH do not know them).
    """
    from . import sizes
    from .keep import write_sidecars

    values, why = sizes.read_install(game, source2viewer)
    match.rows, sizes_check = sizes.apply(match.rows, values, why)

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    data = folder / f"{match.name}.parquet"
    doc = folder / f"{match.name}.match.json"
    demo.trim()
    t = table(match)
    document = summary(match)
    for raw, *_ in match.sources:
        # The sidecars need only where the samples end, and the memory: they read the demo again.
        raw.samples, raw.grenades = raw.samples[["tick"]].copy(), None
    document["selfCheck"] = {"completeness": write_sidecars(match, folder, bulk=bulk, levels=levels),
                             "mapSide": side_check(match.rows, t.column(mapside.SIDE).to_numpy()),
                             "aim": match.aim, "sizes": sizes_check}
    pq.write_table(heat3d_check.stamp(t, document, "cs2"), data, compression="snappy", row_group_size=256_000)
    doc.write_text(json.dumps(document, indent=1, ensure_ascii=False), encoding="utf-8")
    return data, doc

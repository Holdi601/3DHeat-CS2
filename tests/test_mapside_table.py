"""
The map side in the written table: `mapSide` and `mapSideFrom` on every row,
round by round from where the CT and T players first stand - so CT keeps one
side of the map while a team changes it with its side at half time.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from heat3d_cs2.match import build_match
from heat3d_cs2.output import HINTS, map_side, write

from .fixtures import two_rounds


def test_the_written_table_says_each_rows_map_side(tmp_path):
    match = build_match([two_rounds()], "alpha-vs-bravo-m1-test")
    data, doc = write(match, tmp_path)
    t = pq.read_table(data)
    assert {"mapSide", "mapSideFrom"} <= set(HINTS["columns"]["extra"])
    assert str(t.schema.field("mapSide").type) == "int8"
    rows = t.to_pandas()
    rows["mapSideFrom"] = rows["mapSideFrom"].astype(str)
    side = rows["side"].astype(str)
    # The synthetic CTs (Bravo) spawn south of the Ts: CT is side 1, T side 2, in both rounds.
    assert set(rows.loc[side == "CT", "mapSide"]) == {1}
    assert set(rows.loc[side == "T", "mapSide"]) == {2}
    assert set(rows.loc[side != "", "mapSideFrom"]) == {"spawn"}
    nobody = (side == "") & (rows["team"].astype(str) == "")
    assert (rows.loc[nobody, "mapSide"] == 0).all() and set(rows.loc[nobody, "mapSideFrom"]) <= {"unknown"}
    check = json.loads(doc.read_text(encoding="utf-8"))["selfCheck"]["mapSide"]
    assert check["rows"]["1"] + check["rows"]["2"] + check["rows"]["0"] == t.num_rows
    assert check["rounds"] == [
        {"round": r, "1": {"side": "CT", "team": "Bravo"}, "2": {"side": "T", "team": "Alpha"}} for r in (1, 2)
    ]


def halftime_rows() -> pd.DataFrame:
    """Two rounds, the teams swapped in the second; CT spawns north (game +y), T south. A grenade flies first."""
    rows = []
    for rnd, swapped in ((1, False), (2, True)):
        for player, clan in (("a1", "Alpha"), ("a2", "Alpha"), ("b1", "Bravo"), ("b2", "Bravo")):
            ct = (clan == "Bravo") != swapped
            y = 1000.0 if ct else -1000.0
            t0 = 100.0 * rnd
            if player == "a1":
                # Thrown before the thrower's first position sample, from the other end: not a spawn.
                rows.append({"round": rnd, "roundId": f"m #{rnd:02d}", "time": t0, "event": "grenade", "player": player,
                             "side": "", "team": clan, "x": 0.0, "y": -y, "z": 0.0})
            for k in range(3):
                rows.append({"round": rnd, "roundId": f"m #{rnd:02d}", "time": t0 + 0.5 + k, "event": "position",
                             "player": player, "side": "CT" if ct else "T", "team": clan,
                             "x": float(k), "y": y - 50.0 * k, "z": 0.0})
    rows.append({"round": 2, "roundId": "m #02", "time": 250.0, "event": "chat", "player": "", "side": "", "team": "",
                 "x": np.nan, "y": np.nan, "z": np.nan})
    return pd.DataFrame(rows)


def test_ct_keeps_its_end_while_the_teams_swap_at_half_time():
    rows = halftime_rows()
    side, fro = map_side(rows)
    rows["mapSide"], rows["mapSideFrom"] = side, fro
    pos = rows[rows["event"] == "position"]
    # Game +y is north (flipY): T spawns south, so T is side 1 in every round.
    assert set(pos.loc[pos["side"] == "T", "mapSide"]) == {1}
    assert set(pos.loc[pos["side"] == "CT", "mapSide"]) == {2}
    by_round = pos.groupby(["round", "team"])["mapSide"].agg(set).to_dict()
    assert by_round == {(1, "Alpha"): {1}, (1, "Bravo"): {2}, (2, "Alpha"): {2}, (2, "Bravo"): {1}}
    # The grenade's rows have no side: they get the side the thrower's team plays that round.
    nades = rows[rows["event"] == "grenade"]
    assert list(nades["mapSide"]) == [1, 2] and set(nades["mapSideFrom"]) == {"spawn"}
    chat = rows[rows["event"] == "chat"]
    assert list(chat["mapSide"]) == [0] and list(chat["mapSideFrom"]) == ["unknown"]

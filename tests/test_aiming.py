"""Aim and shells rows (aiming.py), on synthetic players only."""

import json

import numpy as np
import pandas as pd

from heat3d_cs2 import aiming, impact


def _rows(pitch=0.0, yaw=0.0, inaccuracy=0.0, seed=1, hurt=False, enemy_x=500.0):
    """A CT at the origin looking along +x, a T `enemy_x` units away facing it, one shot at t=5."""
    rows = []
    for t in np.arange(0.0, 10.0, 0.125):
        rows.append({"time": float(t), "event": "position", "player": "ct", "steamid": "1", "side": "CT", "x": 0.0,
                     "y": 0.0, "z": 0.0, "dirX": 1.0, "dirY": 0.0, "duck": 0.0})
        rows.append({"time": float(t), "event": "position", "player": "t", "steamid": "2", "side": "T", "x": enemy_x,
                     "y": 0.0, "z": 0.0, "dirX": -1.0, "dirY": 0.0, "duck": 0.0})
    detail = {"origin_x": 0.0, "origin_y": 0.0, "origin_z": impact.EYE, "angles_x": pitch, "angles_y": yaw,
              "inaccuracy": inaccuracy, "spread": 0.0, "seed": seed, "item_def_index": 7}
    rows.append({"time": 5.0, "event": "shot", "player": "ct", "steamid": "1", "side": "CT", "x": 0.0, "y": 0.0,
                 "z": 0.0, "detail": json.dumps(detail), "weapon": "AK-47"})
    if hurt:
        rows.append({"time": 5.0, "event": "hurt", "player": "t", "steamid": "2", "side": "T", "x": enemy_x, "y": 0.0,
                     "z": 0.0, "dirX": -1.0, "dirY": 0.0, "other": "ct", "hitgroup": "chest"})
    return pd.DataFrame(rows)


def _salvo(df):
    s = df[df["event"] == "salvo"]
    assert len(s) == 1
    return s.iloc[0]


def test_line_gap_through_and_past_a_capsule():
    caps = [(np.array([0.0, 0.0, 0.0]), np.array([0.0, 10.0, 0.0]), 2.0)]
    o = np.array([-50.0, 5.0, 0.0])
    gaps = aiming.line_gap(o, np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [-1.0, 0.0, 0.0]]), caps)
    assert gaps[0] < 0  # through it
    assert abs(gaps[1] - 48.0) < 1e-6  # alongside, 50 away
    assert gaps[2] > 40  # pointing away: behind the eye does not count


def test_an_aimed_hit():
    sal, marks, check = aiming.salvo_rows(_rows(hurt=True, pitch=1.5))
    s = _salvo(sal)
    assert s["targetHow"] == "hit" and s["hits"] == 1 and s["reason"] == ""
    assert s["aimOnBody"] == 1 and s["bulletOnBody"] == 1
    assert s["hitsExpected"] == s["hitsBest"] == 1 - aiming.CEILING  # no spread: the aim decides
    assert abs(s["aimDistance"] - 500.0) < 5 and s["unitMetres"] == impact.METRES
    assert check["hits"] == 1 and len(marks) == 1


def test_a_miss_off_the_body_is_the_aims():
    # 3 degrees to the right (yaw counter-clockwise, so -3): 26 units off at 500.
    s = _salvo(aiming.salvo_rows(_rows(yaw=-3.0))[0])
    assert s["targetHow"] == "nearest" and s["hits"] == 0 and s["reason"] == "aim"
    assert s["aimSide"] > 20 and s["hitsExpected"] == 0.0 and s["hitsBest"] == 1 - aiming.CEILING


def test_a_miss_the_spread_caused_is_luck():
    # A wide spread, and a seed that throws the bullet far off: the aim was on the chest.
    seed = next(k for k in range(1, 5000) if np.hypot(*impact.spread(k, 0.2, 0.0)) > 0.12)
    sal, marks, _ = aiming.salvo_rows(_rows(pitch=1.5, inaccuracy=0.2, seed=seed))
    s = _salvo(sal)
    assert s["aimOnBody"] == 1 and s["bulletOnBody"] == 0 and s["reason"] == "luck"
    assert 0.0 < s["hitsExpected"] < 1.0
    volley, h, v = next(iter(marks.values()))
    assert volley == 1 and np.hypot(h, v) > 0.5  # far out in the spread's radius


def test_no_enemy_near_the_aim():
    s = _salvo(aiming.salvo_rows(_rows(yaw=90.0))[0])
    assert s["targetHow"] == "none" and s["reason"] == ""


def test_the_match_table_takes_the_columns():
    from heat3d_cs2 import match

    assert set(aiming.COLUMNS) <= set(match.ROW_COLUMNS)
    assert "hitsExpected" in match.NUMERIC and "reason" not in match.NUMERIC

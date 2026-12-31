"""Each shot's inaccuracy and its parts (sizes.py), with made-up weapon values: no value of the game is kept here."""

import json
import math

import numpy as np
import pandas as pd

from heat3d_cs2 import sizes

#: A made-up weapon: item 900, two modes.
WEAPON = {"m_flInaccuracyStand": [0.010, 0.002], "m_flInaccuracyCrouch": [0.006, 0.001], "m_flInaccuracyJump": [0.300, 0.300],
          "m_flInaccuracyFire": [0.020, 0.020], "m_flRecoveryTimeStand": 0.5, "m_flRecoveryTimeStandFinal": 1.0,
          "m_flRecoveryTimeCrouch": 0.4, "m_flRecoveryTimeCrouchFinal": 0.8, "m_nRecoveryTransitionStartBullet": 2,
          "m_nRecoveryTransitionEndBullet": 4, "m_flRecoilMagnitude": [25.0, 25.0], "m_flRecoilAngleVariance": [60.0, 60.0]}
VALUES = {900: WEAPON}


def shot(t, inacc, ri=0, mode=0, item=900, who="a"):
    return {"time": t, "event": "shot", "steamid": who, "duck": np.nan, "airborne": np.nan,
            "detail": json.dumps({"inaccuracy": inacc, "recoil_index": ri, "item_def_index": item, "mode": mode})}


def sample(t, duck=0.0, air=0.0, who="a"):
    return {"time": t, "event": "position", "steamid": who, "duck": duck, "airborne": air, "detail": ""}


def run(rows, values=VALUES):
    out, check = sizes.apply(pd.DataFrame(rows), values, "test")
    return out[out["event"] == "shot"].reset_index(drop=True), check


def test_standing_first_shot_is_all_base():
    s, check = run([sample(0.0), shot(0.1, 0.010)])
    assert check["split"] == 1 and check["unknownWeapons"] == 0
    assert math.isclose(s.inaccBase[0], 0.010) and s.inaccScope[0] == 0 and s.inaccAir[0] == 0 and s.inaccFire[0] == 0
    assert abs(s.inaccRest[0]) < 1e-12
    assert s.recoilMagnitude[0] == 25.0 and s.recoilAngleVariance[0] == 60.0


def test_crouch_scope_and_air():
    s, _ = run([sample(0.0, duck=1.0), shot(0.1, 0.001, mode=1)])
    assert math.isclose(s.inaccBase[0], 0.006) and math.isclose(s.inaccScope[0], 0.001 - 0.006)
    s, _ = run([sample(0.0, duck=1.0, air=1.0), shot(0.1, 0.4)])
    # In the air the standing value, crouched or not, and the jump value; the rest holds the climb or fall.
    assert math.isclose(s.inaccBase[0], 0.010) and math.isclose(s.inaccAir[0], 0.300)
    assert math.isclose(s.inaccRest[0], 0.4 - 0.310)


def test_fire_falls_away_by_a_tenth_in_the_recovery_time():
    s, _ = run([sample(0.0), shot(1.0, 0.010), shot(1.5, 0.012, ri=1)])
    assert s.inaccFire[0] == 0
    assert math.isclose(s.inaccFire[1], 0.020 * 0.1, rel_tol=1e-9)
    # A long pause starts afresh; another weapon too.
    s, _ = run([sample(0.0), shot(1.0, 0.010), shot(1.0 + sizes.FRESH + 0.1, 0.010)])
    assert s.inaccFire[1] == 0


def test_recovery_grows_from_the_transition_bullets():
    s, _ = run([sample(0.0), shot(1.0, 0.010, ri=2), shot(1.75, 0.0, ri=3)])
    # Bullet 3 is half-way from 2 to 4: recovery 0.75 s, so a tenth left after 0.75 s.
    assert math.isclose(s.inaccFire[1], 0.020 * 0.1, rel_tol=1e-9)


def test_players_are_apart_and_unknown_weapons_keep_the_total():
    s, check = run([sample(0.0, who="a"), sample(0.0, who="b"), shot(1.0, 0.010, who="a"), shot(1.1, 0.010, who="b"),
                    shot(1.2, 0.05, item=1)])
    assert s.inaccFire[1] == 0
    assert check["unknownWeapons"] == 1 and s.inaccuracy[2] == 0.05 and np.isnan(s.inaccBase[2])


def test_without_install_only_the_total():
    s, check = run([sample(0.0), shot(0.1, 0.02, ri=2)], values=None)
    assert check == {"source": "test", "parts": False, "shots": 1}
    assert s.inaccuracy[0] == 0.02 and s.recoilIndex[0] == 2
    assert all(np.isnan(s[c][0]) for c in ("inaccBase", "inaccScope", "inaccAir", "inaccFire", "inaccRest", "recoilMagnitude"))


def test_no_install_found_says_so(tmp_path):
    sizes.read_install.cache_clear()
    values, why = sizes.read_install(str(tmp_path))
    assert values is None and "no CS2 install" in why


def test_by_item_needs_every_field():
    part = {k: v for k, v in WEAPON.items() if k != "m_flInaccuracyJump"}
    assert sizes.by_item({"weapon_x": WEAPON, "weapon_y": part}, {900: "weapon_x", 901: "weapon_y", 902: "weapon_z"}) == {900: WEAPON}

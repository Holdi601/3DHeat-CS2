"""
How wide each shot's spread was, and what made it so: the server's own inaccuracy, and its parts from the weapon files of the
user's own CS2 install (the 3DHeat viewer's aim and shells view, docs/aim.md).

Every shot's `fire_bullets` holds the inaccuracy the server drew the bullet with: exact, it puts the bullet's line on the
impact the demo records. That total goes on the `shot` row as `inaccuracy`, with the recoil index (`recoilIndex`: the
shot's place in its burst). With the install's `scripts/weapons.vdata` (decompiled by Source2Viewer at conversion, never
stored), the total is split:

- `inaccBase`: standing or crouched, from the game's files (the weapon's stand and crouch values, by how far the player was
  crouched; in the air the standing value);
- `inaccScope`: what the scope or the weapon's second mode changes against that, from the game's files;
- `inaccAir`: in the air, the weapon's jump value, from the game's files;
- `inaccFire`: what the shots before it in the burst still add, worked out: each shot adds the weapon's fire value, which
  falls away by a tenth in the weapon's recovery time (crouched or standing, longer from the transition bullets on);
- `inaccRest`: movement and the rest, the recorded total less the parts above. The game's speed curve is not in the files,
  and the published one of the older game was a third off on running shots, so movement is not worked out.

And from the files, per shot: `recoilMagnitude` and `recoilAngleVariance` of its weapon and mode; the measured kick is the
view sidecar's `punchPitch` and `punchYaw`. No recoil sum is worked out.

Without an install, or when Source2Viewer cannot read the file, only the total and the recoil index are written, and
`selfCheck.sizes` says why. The values are the user's game's and stay in their converted files: no table of them is kept in
this package.

Checked on a local demo (2,828 shots) against the server's own value: base, scope, fire and air within a median of 2 % (p90
about 20 %); see docs/aim.md.
"""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

#: The columns written on `shot` rows.
COLUMNS = ["inaccuracy", "recoilIndex", "inaccBase", "inaccScope", "inaccAir", "inaccFire", "inaccRest",
           "recoilMagnitude", "recoilAngleVariance"]
#: The weapon file's fields read here.
FIELDS = ("m_flInaccuracyStand", "m_flInaccuracyCrouch", "m_flInaccuracyJump", "m_flInaccuracyFire",
          "m_flRecoveryTimeStand", "m_flRecoveryTimeStandFinal", "m_flRecoveryTimeCrouch", "m_flRecoveryTimeCrouchFinal",
          "m_nRecoveryTransitionStartBullet", "m_nRecoveryTransitionEndBullet", "m_flRecoilMagnitude",
          "m_flRecoilAngleVariance")
#: A gap longer than this between two shots of one player starts afresh (the fire part has long fallen away).
FRESH = 3.0


def _two(v, mode: int) -> float:
    """A weapon value given for each mode (`[unscoped, scoped]`) or once."""
    if isinstance(v, list):
        return float(v[min(mode, len(v) - 1)]) if v else float("nan")
    return float(v)


def by_item(vdata: dict[str, dict], names: dict[int, str]) -> dict[int, dict]:
    """The weapon values per item number, for the items whose weapon has every field."""
    out = {}
    for item, name in names.items():
        v = vdata.get(name)
        if v and all(f in v for f in FIELDS):
            out[int(item)] = {f: v[f] for f in FIELDS}
    return out


@lru_cache(maxsize=4)
def read_install(game: str | None = None, tool: str | None = None) -> tuple[dict[int, dict] | None, str]:
    """
    The weapon values per item number from the install (`gear`: Steam's libraries, or `game`), and how they were got; None
    and the reason when they could not be read.
    """
    from . import gear
    from .mapexport import find_source2viewer
    from .vpk import Vpk

    try:
        csgo = gear.find_game(game)
    except FileNotFoundError:
        return None, "no CS2 install found: only the recorded total is written"
    try:
        s2v = find_source2viewer(tool)
    except FileNotFoundError:
        return None, "Source2Viewer not found: only the recorded total is written"
    pak = csgo / "pak01_dir.vpk"
    try:
        vdata = gear.weapons_vdata(gear._s2v_text(s2v, pak, "scripts/weapons.vdata_c"))
        ig = gear.parse_kv(Vpk(pak).read("scripts/items/items_game.txt").decode("utf-8-sig", "replace")).get("items_game", {})
    except (RuntimeError, OSError, KeyError) as e:
        return None, f"the weapon files could not be read ({type(e).__name__}): only the recorded total is written"
    prefabs = ig.get("prefabs", {})
    names = {}
    for num, defs in (ig.get("items") or {}).items():
        if isinstance(defs, dict) and str(num).isdigit():
            nm = gear._resolved(defs, prefabs).get("name", "")
            if nm.startswith("weapon_"):
                names[int(num)] = nm
    values = by_item(vdata, names)
    if not values:
        return None, "the weapon files hold no inaccuracy values this reader knows: only the recorded total is written"
    return values, f"weapon files of the install, build {gear.game_build(csgo)}"


def _details(rows: pd.DataFrame, shots: np.ndarray) -> pd.DataFrame:
    keys = ("inaccuracy", "recoil_index", "item_def_index", "mode")
    out = {k: np.full(len(shots), np.nan) for k in keys}
    for j, text in enumerate(rows["detail"].to_numpy()[shots]):
        if not text:
            continue
        try:
            d = json.loads(text)
        except (TypeError, ValueError):
            continue
        for k in keys:
            v = d.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out[k][j] = float(v)
    return pd.DataFrame(out)


def _states(rows: pd.DataFrame, shots: np.ndarray) -> pd.DataFrame:
    """Each shot's crouch (0-1) and whether in the air, from the shooter's last state sample at or before it."""
    samples = rows["duck"].notna().to_numpy() & (rows["event"].to_numpy() == "position")
    s = pd.DataFrame({"t": rows["time"].to_numpy(dtype=float)[samples], "who": rows["steamid"].astype(str).to_numpy()[samples],
                      "duck": rows["duck"].to_numpy(dtype=float)[samples],
                      "air": rows["airborne"].to_numpy(dtype=float)[samples]}).sort_values("t")
    q = pd.DataFrame({"t": rows["time"].to_numpy(dtype=float)[shots], "who": rows["steamid"].astype(str).to_numpy()[shots],
                      "k": np.arange(len(shots))}).sort_values("t")
    if not len(s):
        return pd.DataFrame({"duck": np.zeros(len(shots)), "air": np.zeros(len(shots))})
    m = pd.merge_asof(q, s, on="t", by="who", direction="backward").sort_values("k")
    return pd.DataFrame({"duck": m["duck"].fillna(0.0).clip(0, 1).to_numpy(), "air": m["air"].fillna(0.0).to_numpy()})


def breakdown(shots: pd.DataFrame, values: dict[int, dict] | None) -> pd.DataFrame:
    """
    The columns for shots given in time order with `time`, `who`, `inaccuracy`, `recoil_index`, `item_def_index`, `mode`,
    `duck` (0-1) and `air` (0/1). Without `values` only the total and the recoil index.
    """
    n = len(shots)
    out = {c: np.full(n, np.nan) for c in COLUMNS}
    out["inaccuracy"] = shots["inaccuracy"].to_numpy(dtype=float)
    out["recoilIndex"] = shots["recoil_index"].to_numpy(dtype=float)
    if not values:
        return pd.DataFrame(out)
    last: dict[str, tuple[float, float, float]] = {}  # who -> (time, item, penalty after that shot)
    for j, r in enumerate(shots.itertuples(index=False)):
        if not np.isfinite(r.item_def_index) or int(r.item_def_index) not in values:
            continue
        w = values[int(r.item_def_index)]
        m = 1 if np.isfinite(r.mode) and r.mode >= 1 else 0
        duck, air = (0.0 if r.air else float(r.duck)), bool(r.air)
        lean = lambda key: _two(w[key], 0)  # noqa: E731
        base0 = lean("m_flInaccuracyStand") + (lean("m_flInaccuracyCrouch") - lean("m_flInaccuracyStand")) * duck
        stand, crouch = _two(w["m_flInaccuracyStand"], m), _two(w["m_flInaccuracyCrouch"], m)
        base = stand + (crouch - stand) * duck
        jump = _two(w["m_flInaccuracyJump"], m) if air else 0.0
        floor = base + jump
        ri = float(r.recoil_index) if np.isfinite(r.recoil_index) else 0.0
        a0, a1 = float(w["m_nRecoveryTransitionStartBullet"]), float(w["m_nRecoveryTransitionEndBullet"])
        f = min(1.0, max(0.0, (ri - a0) / max(1.0, a1 - a0)))
        rs = float(w["m_flRecoveryTimeStand"]) + (float(w["m_flRecoveryTimeStandFinal"]) - float(w["m_flRecoveryTimeStand"])) * f
        rc = float(w["m_flRecoveryTimeCrouch"]) + (float(w["m_flRecoveryTimeCrouchFinal"]) - float(w["m_flRecoveryTimeCrouch"])) * f
        rec = max(1e-3, rs + (rc - rs) * duck)
        pen = floor
        before = last.get(r.who)
        if before is not None and before[1] == r.item_def_index and 0 <= r.time - before[0] < FRESH:
            pen = floor + max(0.0, before[2] - floor) * math.exp(-(r.time - before[0]) * math.log(10) / rec)
        fire = pen - floor
        out["inaccBase"][j] = base0
        out["inaccScope"][j] = base - base0
        out["inaccAir"][j] = jump
        out["inaccFire"][j] = fire
        if np.isfinite(out["inaccuracy"][j]):
            out["inaccRest"][j] = out["inaccuracy"][j] - pen
        out["recoilMagnitude"][j] = _two(w["m_flRecoilMagnitude"], m)
        out["recoilAngleVariance"][j] = _two(w["m_flRecoilAngleVariance"], m)
        last[r.who] = (r.time, r.item_def_index, pen + _two(w["m_flInaccuracyFire"], m))
    return pd.DataFrame(out)


def apply(rows: pd.DataFrame, values: dict[int, dict] | None, why: str) -> tuple[pd.DataFrame, dict]:
    """The match's rows with the columns filled on its `shot` rows, and `selfCheck.sizes`."""
    for c in COLUMNS:
        if c not in rows:
            rows[c] = np.nan
    shots = np.flatnonzero((rows["event"].to_numpy() == "shot") & rows["detail"].fillna("").astype(bool).to_numpy())
    check = {"source": why, "parts": bool(values), "shots": int(len(shots))}
    if not len(shots):
        return rows, check
    order = np.argsort(rows["time"].to_numpy(dtype=float)[shots], kind="stable")
    shots = shots[order]
    d = _details(rows, shots)
    st = _states(rows, shots)
    q = pd.concat([pd.DataFrame({"time": rows["time"].to_numpy(dtype=float)[shots],
                                 "who": rows["steamid"].astype(str).to_numpy()[shots]}), d, st], axis=1)
    cols = breakdown(q, values)
    for c in COLUMNS:
        rows.loc[rows.index[shots], c] = cols[c].to_numpy()
    if values:
        known = cols["inaccRest"].notna()
        check["split"] = int(known.sum())
        check["unknownWeapons"] = int((~known & cols["inaccuracy"].notna()).sum())
    return rows, check

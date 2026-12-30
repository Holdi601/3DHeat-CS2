"""
Where each bullet was aimed, where the weapon's spread sent it, and whether a miss was the aim or the spread (the
3DHeat viewer's aim and shells view, its docs/aim-and-shells.md).

A demo holds every shot's own account (`fire_bullets`, on the `shot` rows' `detail`): the eye it left from, the
angles it was aimed along, and the weapon's inaccuracy, spread and the shot's seed. The game draws the bullet's
deviation from that seed with Valve's random stream, and the same draw is made here (`impact.spread`), so each
bullet's own line is known, not only the aim.

Each shot gets a `salvo` row: its target is the enemy it hurt with that shot, else the enemy whose body the aim
passed nearest (within NEAR_DEGREES). Both lines are traced against the target's body (the capsules of
`impact.BODY`, posed for a crouch and facing as the target did, moved back by REWIND seconds for the server's lag
compensation) at the target's range, square to the line of fire:

- `aimSide`, `aimUp`: where the aim passed, right of and over the chest's middle (game units);
- the bullet's own place in the spread on the shot's `shot` row (`volley`, `aimH`, `aimV`: its offset from the aim
  in units of the spread's radius at that range, `dispH` metres);
- `hitsExpected`: the chance this shot hits, from the share of the weapon's spread for it (DRAWS fixed draws of the
  same distribution) that meets the body (`CEILING`); `hitsBest`: the same aimed at the chest's middle;
- `reason` for a miss: `luck` (the aim was on the body, the spread took the bullet off it), `aim` (the aim was off
  and so was the bullet), `blocked` (the bullet's line met the body but no hit came: a wall, another player, or
  the lag compensation); for a hit, `lucky` where only the spread put it on.

Walls are not checked: a target behind one is named as any other. Shotguns are left out (which pellet struck is
not known), and so are knives and grenades (they are not `shot` rows).
"""

from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd

from . import impact

#: Metres per game unit.
METRES = impact.METRES
#: A miss's target: the enemy whose body the aim passed nearest, within this angle (degrees) and range (units).
NEAR_DEGREES = 5.0
NEAR_RANGE = 4000.0
#: A second enemy within this many times the nearest's miss angle makes the target ambiguous.
AMBIGUOUS = 1.5
#: Positions are sampled every few ticks: a target's place is taken between its samples, if they are this close
#: (seconds).
NEAR_SAMPLE = 0.3
#: The victim's place this long before the shot (seconds): the server's lag compensation. Fitted on the hits of 12
#: local demos (2,794 hits): the bullet's own line met the victim's body on 81 % of them taken 0.04 s back, 82 % at
#: 0.06 and 0.08 s, 71 % with no rewind.
REWIND = 0.06
#: A shot's hit chance from the share of its spread that meets the body, p: p (1 - CEILING p). Even a bullet whose
#: line meets the body misses now and then (a wall, another player, the body's shape against these capsules). Fitted
#: on the same demos (12,028 shots with a target): fitted on one half, it predicted the other's hits within 5 %.
CEILING = 0.169
#: Fixed draws of the weapon's spread for a shot's hit chance.
DRAWS = 256
#: The body's size for the viewer's picture (game units): shoulder width, depth, standing height.
BODY_WIDTH, BODY_DEPTH, BODY_HEIGHT = 32.0, 16.0, 72.0
#: Where the chest's middle is (units over the feet, standing).
CHEST = 51.0
#: Spread the viewer calls high or low (units over or under the chest's middle).
UP_OFF = 18.0

#: The columns the `salvo` rows add (and `volley`, `aimH`, `aimV` on `shot` rows).
COLUMNS = ["volley", "aimH", "aimV", "shells", "aimDistance", "dispH", "dispV", "unitMetres", "ellipseSide",
           "ellipseAlong", "targetHow", "alsoNear", "targetYaw", "targetLength", "targetBeam", "targetHeight",
           "aimSide", "aimUp", "leadX", "leadY", "leadSide", "turnSide", "targetTurned", "targetSideSpeed", "hits",
           "hitsExpected", "hitsBest", "luckJudged", "endsSeen", "salvoHit", "seconds", "toX", "toY", "toZ",
           "fromX", "fromY", "fromZ", "reason", "upLift", "upOff", "aimOnBody", "bulletOnBody"]
TEXT = {"targetHow", "alsoNear", "reason"}

_rng = np.random.default_rng(20261230)
#: (r0, a0, r1, a1) per draw, as Valve's stream draws them: radius shares and angles.
_DRAW = np.stack([_rng.random(DRAWS), _rng.random(DRAWS) * 2 * np.pi, _rng.random(DRAWS), _rng.random(DRAWS) * 2 * np.pi], 1)


def capsules(duck: float) -> list[tuple[np.ndarray, np.ndarray, float]]:
    """Every part of the body, posed for a crouch of `duck`, in the body's own frame (x forward, y up, z right)."""
    return [(impact.posed(a, duck), impact.posed(b, duck), r) for part in impact.BODY.values() for a, b, r in part]


def line_gap(o: np.ndarray, d: np.ndarray, caps: list[tuple[np.ndarray, np.ndarray, float]]) -> np.ndarray:
    """
    For lines from `o` along unit directions `d` (n x 3): how far each passes outside the nearest capsule (units,
    <= 0 through it), counting only the stretch ahead of `o`.
    """
    d = np.atleast_2d(d)
    best = np.full(len(d), np.inf)
    for a, b, r in caps:
        e = b - a
        w0 = o - a
        B = d @ e
        C = float(e @ e) or 1e-9
        D = d @ w0
        E = float(e @ w0)
        den = C - B * B
        t = np.where(den > 1e-9, (E - B * D) / np.where(den > 1e-9, den, 1.0), 0.0)
        t = np.clip(t, 0.0, 1.0)
        s = np.maximum(B * t - D, 0.0)
        # Once more from the ray's clamped place (parallel lines, or the nearest point behind the eye).
        t = np.clip((E + B * s) / C, 0.0, 1.0)
        s = np.maximum(B * t - D, 0.0)
        p = o + s[:, None] * d - (a + t[:, None] * e)
        best = np.minimum(best, np.linalg.norm(p, axis=1) - r)
    return best


def directions(pitch: float, yaw: float, right: np.ndarray, up: np.ndarray) -> np.ndarray:
    """`impact.bullet` for many spreads at once: the aim's direction moved by tangents right and up (n x 3)."""
    p, y = np.radians(pitch), np.radians(yaw)
    d = impact.direction(pitch, yaw)
    r = np.array([np.sin(y), -np.cos(y), 0.0])
    u = np.array([np.sin(p) * np.cos(y), np.sin(p) * np.sin(y), np.cos(p)])
    v = d[None, :] + right[:, None] * r[None, :] + up[:, None] * u[None, :]
    return v / np.linalg.norm(v, axis=1, keepdims=True)


def spread_draws(inaccuracy: float, spread: float) -> tuple[np.ndarray, np.ndarray]:
    """The fixed draws of a shot's spread (tangents right, up), as `impact.spread` draws one."""
    r0 = _DRAW[:, 0] * inaccuracy
    r1 = _DRAW[:, 2] * (spread if np.isfinite(spread) else 0.0)
    return np.cos(_DRAW[:, 1]) * r0 + np.cos(_DRAW[:, 3]) * r1, np.sin(_DRAW[:, 1]) * r0 + np.sin(_DRAW[:, 3]) * r1


class _Tracks:
    """Each player's position rows, for a place, facing and crouch between samples."""

    def __init__(self, rows: pd.DataFrame) -> None:
        self.by: dict[str, tuple[np.ndarray, np.ndarray, str]] = {}
        p = rows[rows["event"] == "position"]
        cols = ["time", "x", "y", "z", "dirX", "dirY"] + (["duck"] if "duck" in p else [])
        for (pid, side), g in p.groupby([p["player"].astype(str), p["side"].astype(str)], sort=False):
            g = g.sort_values("time")
            a = g[cols].to_numpy(dtype=float)
            if a.shape[1] == 6:
                a = np.column_stack([a, np.zeros(len(a))])
            old = self.by.get(pid)
            self.by[pid] = (np.concatenate([old[0], a]) if old else a, None, side)
        for pid, (a, _, side) in list(self.by.items()):
            a = a[np.argsort(a[:, 0], kind="stable")]
            self.by[pid] = (a, a[:, 0], side)

    def at(self, pid: str, t: float) -> np.ndarray | None:
        """(x, y, z, yaw degrees, duck, vx, vy) at `t`, or None away from its samples."""
        got = self.by.get(pid)
        if got is None:
            return None
        a, ts, _ = got
        i = int(np.searchsorted(ts, t, side="right")) - 1
        if i < 0 or i + 1 >= len(ts):
            if 0 <= i < len(ts) and t - ts[i] <= NEAR_SAMPLE / 2:
                r = a[i]
                return np.array([r[1], r[2], r[3], math.degrees(math.atan2(r[5], r[4])), r[6], 0.0, 0.0])
            return None
        r0, r1 = a[i], a[i + 1]
        dt = ts[i + 1] - ts[i]
        if dt <= 0 or dt > NEAR_SAMPLE:
            return None
        f = (t - ts[i]) / dt
        x, y, z = (r0[1:4] + (r1[1:4] - r0[1:4]) * f)
        yaw = math.degrees(math.atan2(r0[5] + (r1[5] - r0[5]) * f, r0[4] + (r1[4] - r0[4]) * f))
        duck = r0[6] + (r1[6] - r0[6]) * f
        return np.array([x, y, z, yaw, duck, (r1[1] - r0[1]) / dt, (r1[2] - r0[2]) / dt])

    def side(self, pid: str) -> str:
        got = self.by.get(pid)
        return got[2] if got else ""


def _local(o: np.ndarray, d: np.ndarray, at: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """A line from `o` along `d` (n x 3) in the frame of a body at `at` (x, y, z, yaw)."""
    f, u, r = impact.frame(at[3])
    rel = o - at[:3]
    lo = np.array([rel @ f, rel @ u, rel @ r])
    ld = np.stack([d @ f, d @ u, d @ r], 1)
    return lo, ld


def _plane(o: np.ndarray, d: np.ndarray, centre: np.ndarray) -> tuple[float, float, float]:
    """Where the line from `o` along unit `d` passes the upright plane through `centre` square to its level
    direction: (right, up) of `centre` in units, and the distance flown to it."""
    hx, hy = d[0], d[1]
    hl = math.hypot(hx, hy) or 1e-9
    fx, fy = hx / hl, hy / hl
    rng = (centre[0] - o[0]) * fx + (centre[1] - o[1]) * fy
    s = rng / hl
    p = o + d * s
    side = (p[0] - centre[0]) * fy - (p[1] - centre[1]) * fx
    return side, p[2] - centre[2], s


def salvo_rows(rows: pd.DataFrame) -> tuple[pd.DataFrame, dict[int, tuple[float, float, float]], dict]:
    """
    The `salvo` rows of a match's long table (one per aimed bullet with a target or none), the `volley`, `aimH`,
    `aimV` of each `shot` row (by its index), and a check: shots, judged, hits, expected, reasons.
    """
    check: dict = {"shots": 0, "judged": 0, "hits": 0, "expected": 0.0, "reasons": {}, "targets": {}, "pellets": 0,
                   "noDetail": 0, "aimOnHits": 0, "bulletOnHits": 0}
    if rows is None or not len(rows) or "detail" not in rows:
        return pd.DataFrame(columns=["time", "event"] + COLUMNS), {}, check
    tracks = _Tracks(rows)
    shots = rows[rows["event"] == "shot"]
    hurts = rows[rows["event"] == "hurt"].reindex(columns=list(rows.columns) + [
        c for c in ("other", "hitgroup", "duck", "dirX", "dirY") if c not in rows.columns])
    hurt_by: dict[tuple[float, str], list[tuple[str, str]]] = {}
    # Where each victim stood when hit (the hurt row's own place, exact at the tick), for a victim between samples.
    hurt_at: dict[tuple[float, str], np.ndarray] = {}
    groups = hurts["hitgroup"].fillna("").astype(str) if "hitgroup" in hurts else pd.Series("", index=hurts.index)
    duck = hurts["duck"].to_numpy(dtype=float) if "duck" in hurts else np.zeros(len(hurts))
    for t, victim, attacker, group, x, y, z, dx, dy, dk in zip(
            hurts["time"].to_numpy(dtype=float), hurts["player"].astype(str), hurts["other"].astype(str), groups,
            hurts["x"].to_numpy(dtype=float), hurts["y"].to_numpy(dtype=float), hurts["z"].to_numpy(dtype=float),
            hurts["dirX"].to_numpy(dtype=float), hurts["dirY"].to_numpy(dtype=float), duck):
        hurt_by.setdefault((round(t, 4), attacker), []).append((victim, group))
        if np.isfinite(x) and np.isfinite(dx):
            hurt_at[(round(t, 4), victim)] = np.array([x, y, z, math.degrees(math.atan2(dy, dx)),
                                                     dk if np.isfinite(dk) else 0.0, 0.0, 0.0])
    out: list[dict] = []
    marks: dict[int, tuple[float, float, float]] = {}
    count: dict[str, int] = {}
    sids = shots["steamid"].fillna("").astype(str) if "steamid" in shots else pd.Series("", index=shots.index)
    for idx, t, shooter, side, text, sid in zip(shots.index, shots["time"].to_numpy(dtype=float), shots["player"].astype(str),
                                               shots["side"].astype(str), shots["detail"].fillna("").astype(str), sids):
        try:
            b = json.loads(text) if text else None
        except ValueError:
            b = None
        if not b or b.get("origin_x") is None or b.get("angles_x") is None:
            check["noDetail"] += 1
            continue
        item = b.get("item_def_index")
        if item is not None and int(item) in impact.PELLETS:
            check["pellets"] += 1
            continue
        check["shots"] += 1
        o = np.array([b["origin_x"], b["origin_y"], b["origin_z"]], dtype=float)
        pitch, yaw = float(b["angles_x"]), float(b["angles_y"])
        inacc = float(b.get("inaccuracy") or 0.0)
        spr = float(b["spread"]) if b.get("spread") is not None else float("nan")
        seed = float(b["seed"]) if b.get("seed") is not None else float("nan")
        aim = impact.direction(pitch, yaw)
        br, bu = impact.spread(seed, inacc, spr, float(item) if item is not None else float("nan"))
        bullet = impact.bullet(pitch, yaw, br, bu)
        hurt = [v for v, g in hurt_by.get((round(t, 4), shooter), []) if g.lower() not in impact.NOT_A_PLACE]
        # Candidates: enemies alive now, by how far the aim passed their body (as an angle).
        found: list[tuple[float, str, np.ndarray, float]] = []
        for pid in tracks.by:
            if pid == shooter or tracks.side(pid) in ("", side):
                continue
            at = tracks.at(pid, t - REWIND)
            if at is None and pid in hurt:
                at = tracks.at(pid, t)
                if at is None:
                    at = hurt_at.get((round(t, 4), pid))
            if at is None:
                continue
            rng = float(np.linalg.norm(at[:3] - o))
            if rng < 16 or rng > NEAR_RANGE:
                continue
            lo, ld = _local(o, aim[None, :], at)
            gap = float(line_gap(lo, ld, capsules(at[4]))[0])
            ang = math.degrees(math.atan2(max(gap, 0.0), rng))
            if pid in hurt or ang <= NEAR_DEGREES:
                found.append((ang if pid not in hurt else -1.0, pid, at, rng))
        found.sort(key=lambda f: f[0])
        how = "hit" if found and found[0][0] < 0 else "nearest" if found else "none"
        also = ""
        if how == "nearest" and len(found) > 1 and found[1][0] <= AMBIGUOUS * max(found[0][0], 0.2):
            how += "+ambiguous"
            also = found[1][1]
        count[shooter] = count.get(shooter, 0) + 1
        row = {"time": t, "event": "salvo", "player": shooter, "steamid": sid, "side": side, "volley": count[shooter], "shells": 1,
               "unitMetres": METRES, "ellipseSide": 0.0, "ellipseAlong": 0.0, "luckJudged": 0, "targetHow": how,
               "alsoNear": also, "fromX": o[0], "fromY": o[1], "fromZ": o[2], "upLift": 0.0, "upOff": UP_OFF,
               "weapon": shots.at[idx, "weapon"] if "weapon" in shots else ""}
        h = math.hypot(aim[0], aim[1]) or 1e-9
        row.update(dirX=aim[0] / h, dirY=aim[1] / h, dirZ=0.0)
        if how == "none":
            p = o + aim * 400.0
            row.update(x=p[0], y=p[1], z=p[2], aimDistance=400.0, hits=float("nan"), other="", reason="")
            out.append(row)
            check["targets"]["none"] = check["targets"].get("none", 0) + 1
            continue
        _, target, at, rng = found[0]
        duck = at[4]
        caps = capsules(duck)
        f, u, r = impact.frame(at[3])
        centre = at[:3] + u * impact.posed((0.0, CHEST, 0.0), duck)[1]
        aside, aup, s = _plane(o, aim, centre)
        bside, bup, _ = _plane(o, bullet, centre)
        lo, ld = _local(o, np.stack([aim, bullet]), at)
        gaps = line_gap(lo, ld, caps)
        aim_on, bullet_on = bool(gaps[0] <= 0), bool(gaps[1] <= 0)
        # The spread's chance with this aim, and aimed at the chest's middle.
        dr, du = spread_draws(inacc, spr)
        _, lds = _local(o, directions(pitch, yaw, dr, du), at)
        share = float(np.mean(line_gap(lo, lds, caps) <= 0))
        p_hit = share * (1 - CEILING * share)
        to = centre - o
        bp = math.degrees(-math.atan2(to[2], math.hypot(to[0], to[1])))
        by = math.degrees(math.atan2(to[1], to[0]))
        _, ldb = _local(o, directions(bp, by, dr, du), at)
        best = float(np.mean(line_gap(lo, ldb, caps) <= 0))
        p_best = best * (1 - CEILING * best)
        hit = 1 if target in hurt else 0
        radius = math.tan(inacc + (spr if np.isfinite(spr) else 0.0)) * s
        reason = ("lucky" if not aim_on and bullet_on else "") if hit else (
            "blocked" if bullet_on else "luck" if aim_on else "aim")
        place = o + aim * s
        fx, fy = aim[0] / h, aim[1] / h
        vel = at[5:7]
        row.update(x=place[0], y=place[1], z=place[2], aimDistance=s, other=target, toX=centre[0], toY=centre[1],
                   toZ=centre[2], targetYaw=math.atan2(f[0], f[1]), targetLength=BODY_WIDTH, targetBeam=BODY_DEPTH,
                   targetHeight=BODY_HEIGHT - impact.CROUCH_DROP * duck, aimSide=aside, aimUp=aup,
                   leadX=at[0], leadY=at[1], leadSide=aside, turnSide=0.0, targetTurned=0,
                   targetSideSpeed=float(vel[0] * fy - vel[1] * fx), hits=hit, hitsExpected=p_hit, hitsBest=p_best,
                   endsSeen=1, seconds=0.0, dispH=radius * METRES, dispV=radius * METRES, reason=reason,
                   aimOnBody=1 if aim_on else 0, bulletOnBody=1 if bullet_on else 0)
        out.append(row)
        if radius > 0:
            marks[idx] = (float(count[shooter]), (bside - aside) / radius, (bup - aup) / radius)
        else:
            marks[idx] = (float(count[shooter]), 0.0, 0.0)
        # Where the bullet passed the target (its end for the view).
        end = o + bullet * s
        out.append({"time": t, "event": "impact", "player": shooter, "steamid": sid, "side": side, "volley": count[shooter],
                    "x": end[0], "y": end[1], "z": end[2], "reason": "hit" if hit else "", "salvoHit": hit,
                    "other": target if hit else ""})
        check["judged"] += 1
        check["hits"] += hit
        check["expected"] += p_hit
        check["aimOnHits"] += int(hit and aim_on)
        check["bulletOnHits"] += int(hit and bullet_on)
        key = reason or "hit"
        check["reasons"][key] = check["reasons"].get(key, 0) + 1
        k = how.split("+")[0]
        check["targets"][k] = check["targets"].get(k, 0) + 1
    check["expected"] = round(check["expected"], 1)
    return pd.DataFrame(out), marks, check
